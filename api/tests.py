from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import DatabaseError
from django.http import JsonResponse
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings

from api.middleware import HeavyEndpointProtectionMiddleware
from api.models import Job, JobSector, LawPolicy, NaceSector, Profile, ProfileSector
from api.schemas import JobFilter, LogicEnum, ProfileFilter
from skillab.auth import GlobalAuth
from api.tasks.eur_lex import (
    EUROVOC_EXPERT_QUERY_TEMPLATE,
    backfill_eur_lex_eurovoc_descriptors,
    _build_expert_query,
    _extract_eurovoc_descriptors,
)
from api.tasks.eures import _extract_address, _format_location, _location_code_from_address
from api.tasks.nace_sectors import (
    _occupation_uris_for_profile,
    _sector_ids_for_occupation_uris,
)
from api.tasks.revelio_occupation_uris import _normalize_occupation_uris


class HeavyEndpointProtectionMiddlewareTest(SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.factory = RequestFactory()

    @override_settings(
        TRACKER_HEAVY_ENDPOINT_PATHS=("/api/jobs", "/api/profiles", "/api/articles"),
        TRACKER_HEAVY_ENDPOINT_STATEMENT_TIMEOUT_MS=60000,
    )
    def test_protected_paths_match_only_configured_endpoints(self):
        middleware = HeavyEndpointProtectionMiddleware(lambda request: JsonResponse({}))

        self.assertTrue(middleware._is_protected_path("/api/jobs"))
        self.assertTrue(middleware._is_protected_path("/api/jobs/sources"))
        self.assertTrue(middleware._is_protected_path("/api/profiles"))
        self.assertFalse(middleware._is_protected_path("/api/courses"))
        self.assertFalse(middleware._is_protected_path("/api/jobs-extra"))

    @override_settings(
        TRACKER_HEAVY_ENDPOINT_PATHS=("/api/jobs",),
        TRACKER_HEAVY_ENDPOINT_STATEMENT_TIMEOUT_MS=60000,
    )
    def test_statement_timeout_returns_504_for_protected_endpoint(self):
        middleware = HeavyEndpointProtectionMiddleware(
            lambda request: (_ for _ in ()).throw(
                DatabaseError("canceling statement due to statement timeout")
            )
        )

        with patch.object(middleware, "_set_statement_timeout") as set_timeout:
            with patch.object(middleware, "_reset_statement_timeout") as reset_timeout:
                response = middleware(self.factory.post("/api/jobs"))

        self.assertEqual(response.status_code, 504)
        set_timeout.assert_called_once_with(60000)
        reset_timeout.assert_called_once_with()

    @override_settings(
        TRACKER_HEAVY_ENDPOINT_PATHS=("/api/jobs",),
        TRACKER_HEAVY_ENDPOINT_STATEMENT_TIMEOUT_MS=60000,
    )
    def test_database_errors_are_not_hidden_for_unprotected_endpoints(self):
        middleware = HeavyEndpointProtectionMiddleware(
            lambda request: (_ for _ in ()).throw(
                DatabaseError("canceling statement due to statement timeout")
            )
        )

        with self.assertRaises(DatabaseError):
            middleware(self.factory.post("/api/courses"))


class JobsTest(TestCase):
    def setUp(self):
        super().setUp()
        self.client = Client()

    def test_jobs_keyword(self):
        # This test checks whether the job search API correctly filters jobs based on a given keyword, in this case "software".

        keyword = "software"
        response = self.client.post("/api/jobs", data={"keywords": [keyword]})

        self.assertEqual(response.status_code, 200, "Response wasn't ok.")

        jobs = response.json()["items"]

        for job in jobs:
            self.assertTrue(
                keyword in (job["title"] + job["description"]).lower(),
                f"Some job didn't include the filtered keyword in its title or description. Job ID: {job['id']}",
            )

    def test_courses_unique_ids(self):
        # This test verifies that the `/api/courses` endpoint returns a list of courses
        # where each course has a unique ID (i.e., no duplicate courses are present).

        course_ids = set()
        page = 1

        while True:
            response = self.client.post(f"/api/courses?page={page}")
            self.assertEqual(
                response.status_code, 200, f"Response wasn't ok for page {page}."
            )

            data = response.json()
            courses = data["items"]

            if not courses:
                break

            for course in courses:
                self.assertNotIn(
                    course["id"],
                    course_ids,
                    f"Duplicate course ID found: {course['id']}",
                )
                course_ids.add(course["id"])

            page += 1


class EuresLocationParsingTest(TestCase):
    def test_extract_address_parses_stringified_json(self):
        address = _extract_address(
            '[{"countryCode": "DE", "regionCode": "DE300", "city": "Berlin", "addressLine": "", "postalCode": "12205"}]'
        )

        self.assertEqual(
            address,
            {
                "country_code": "DE",
                "region_code": "DE300",
                "city": "Berlin",
                "address_line": "",
                "postal_code": "12205",
            },
        )

    def test_location_code_prefers_country_code(self):
        location_code = _location_code_from_address(
            {"country_code": "DE", "region_code": "DE300"}
        )

        self.assertEqual(location_code, "DE")

    def test_location_code_falls_back_to_region_prefix(self):
        location_code = _location_code_from_address(
            {"country_code": "", "region_code": "ES425"}
        )

        self.assertEqual(location_code, "ES")

    def test_format_location_skips_code_like_city(self):
        location = _format_location(
            {"city": "ES425", "country_code": "ES"},
            "ES",
        )

        self.assertIsNone(location)

    def test_format_location_uses_city_and_location_code(self):
        location = _format_location(
            {"city": "Berlin", "country_code": "DE"},
            "DE",
        )

        self.assertEqual(location, "Berlin, DE")


class RevelioOccupationUrisTest(TestCase):
    def test_normalize_occupation_uris_returns_clean_unique_list(self):
        occupation_uris = _normalize_occupation_uris(
            [
                "http://data.europa.eu/esco/occupation/abc",
                "http://data.europa.eu/esco/isco/C2144",
                "http://data.europa.eu/esco/occupation/abc",
                "",
                None,
            ]
        )

        self.assertEqual(
            occupation_uris,
            [
                "http://data.europa.eu/esco/occupation/abc",
                "http://data.europa.eu/esco/isco/C2144",
            ],
        )

    def test_normalize_occupation_uris_uses_empty_list_for_null(self):
        self.assertEqual(_normalize_occupation_uris(None), [])

    def test_normalize_occupation_uris_wraps_single_string(self):
        self.assertEqual(
            _normalize_occupation_uris("http://data.europa.eu/esco/isco/C2330"),
            ["http://data.europa.eu/esco/isco/C2330"],
        )

    def test_profiles_endpoint_filters_by_occupation_uris(self):
        occupation_uri = "http://data.europa.eu/esco/occupation/258e46f9-0075-4a2e-adae-1ff0477e0f30"
        other_uri = "http://data.europa.eu/esco/occupation/other"
        Profile.objects.create(
            full_name="Matching profile",
            source="revelio",
            source_id="profile-1",
            occupation_uris=[occupation_uri, "http://data.europa.eu/esco/isco/C2512"],
        )
        Profile.objects.create(
            full_name="Other profile",
            source="revelio",
            source_id="profile-2",
            occupation_uris=[other_uri],
        )

        response = Client().post(
            "/api/profiles", data={"occupation_uris": [occupation_uri]}
        )

        self.assertEqual(response.status_code, 200)
        profiles = response.json()["items"]
        self.assertEqual([profile["source_id"] for profile in profiles], ["profile-1"])


class NaceSectorMappingTest(TestCase):
    def test_sector_ids_for_occupation_uris_deduplicates_labels(self):
        sector_ids = _sector_ids_for_occupation_uris(
            ["occupation-1", "occupation-2"],
            {
                "occupation-1": ["nace-lvl1:G", "nace-lvl2:G46"],
                "occupation-2": ["nace-lvl1:G", "nace-lvl2:J62"],
            },
        )

        self.assertEqual(sector_ids, ["nace-lvl1:G", "nace-lvl2:G46", "nace-lvl2:J62"])

    def test_profile_occupation_uris_include_exact_text_match(self):
        occupation_uris = _occupation_uris_for_profile(
            ["occupation-uri-1"],
            "Data scientist",
            {"data scientist": ["occupation-uri-2"]},
        )

        self.assertEqual(occupation_uris, ["occupation-uri-1", "occupation-uri-2"])


class EurLexEuroVocTest(TestCase):
    def test_extract_eurovoc_descriptors_returns_structured_unique_values(self):
        import bs4 as bs

        soup = bs.BeautifulSoup(
            """
            <result>
                <NOTICE>
                    <WORK>
                        <WORK_IS_ABOUT_CONCEPT_EUROVOC>
                            <WORK_IS_ABOUT_CONCEPT_EUROVOC_CONCEPT>
                                <IDENTIFIER>3060</IDENTIFIER>
                                <PREFLABEL>consortium</PREFLABEL>
                                <URI>
                                    <TYPE>EUROVOC</TYPE>
                                    <VALUE>http://eurovoc.europa.eu/3060</VALUE>
                                </URI>
                            </WORK_IS_ABOUT_CONCEPT_EUROVOC_CONCEPT>
                            <WORK_IS_ABOUT_CONCEPT_EUROVOC_CONCEPT>
                                <IDENTIFIER>3060</IDENTIFIER>
                                <PREFLABEL>consortium</PREFLABEL>
                                <URI>
                                    <TYPE>EUROVOC</TYPE>
                                    <VALUE>http://eurovoc.europa.eu/3060</VALUE>
                                </URI>
                            </WORK_IS_ABOUT_CONCEPT_EUROVOC_CONCEPT>
                            <WORK_IS_ABOUT_CONCEPT_EUROVOC_CONCEPT>
                                <IDENTIFIER>668</IDENTIFIER>
                                <PREFLABEL>education</PREFLABEL>
                                <URI>
                                    <TYPE>EUROVOC</TYPE>
                                    <VALUE>http://eurovoc.europa.eu/668</VALUE>
                                </URI>
                            </WORK_IS_ABOUT_CONCEPT_EUROVOC_CONCEPT>
                        </WORK_IS_ABOUT_CONCEPT_EUROVOC>
                    </WORK>
                </NOTICE>
            </result>
            """,
            "html.parser",
        )

        descriptors = _extract_eurovoc_descriptors(soup.find("result"))

        self.assertEqual(
            descriptors,
            [
                {
                    "identifier": "3060",
                    "label": "consortium",
                    "uri": "http://eurovoc.europa.eu/3060",
                },
                {
                    "identifier": "668",
                    "label": "education",
                    "uri": "http://eurovoc.europa.eu/668",
                },
            ],
        )

    def test_eurovoc_query_uses_select_dc(self):
        query = _build_expert_query(
            keyword="skill",
            from_date="21/07/2026",
            expert_query_template=EUROVOC_EXPERT_QUERY_TEMPLATE,
        )

        self.assertEqual(
            query,
            "SELECT DC WHERE DTS_SUBDOM = ALL_ALL AND DD >= 21/07/2026 "
            "AND (TI ~ skill OR TE ~ skill)",
        )

    def test_law_policy_endpoint_returns_eurovoc_descriptors(self):
        user = User.objects.create_user(username="eurovoc-test-user")
        LawPolicy.objects.create(
            title="Policy",
            source="eur_lex",
            source_id="policy-1",
            eurovoc_descriptors=[
                {
                    "identifier": "3060",
                    "label": "consortium",
                    "uri": "http://eurovoc.europa.eu/3060",
                }
            ],
        )

        response = Client().post(
            "/api/law-policies",
            data={"sources": ["eur_lex"]},
            HTTP_AUTHORIZATION=f"Bearer {GlobalAuth.generate_token(user)}",
        )

        self.assertEqual(response.status_code, 200)
        policies = response.json()["items"]
        self.assertEqual(
            policies[0]["eurovoc_descriptors"],
            [
                {
                    "identifier": "3060",
                    "label": "consortium",
                    "uri": "http://eurovoc.europa.eu/3060",
                }
            ],
        )

    def test_backfill_updates_existing_eur_lex_policies_only(self):
        policy = LawPolicy.objects.create(
            title="Policy",
            source="eur_lex",
            source_id="policy-1",
        )
        other_source_policy = LawPolicy.objects.create(
            title="Other policy",
            source="other",
            source_id="policy-2",
        )

        with patch(
            "api.tasks.eur_lex.query_eur_lex_eurovoc_descriptors",
            side_effect=[
                {
                    "policy-1": [
                        {
                            "identifier": "668",
                            "label": "education",
                            "uri": "http://eurovoc.europa.eu/668",
                        }
                    ],
                    "policy-2": [
                        {
                            "identifier": "3060",
                            "label": "consortium",
                            "uri": "http://eurovoc.europa.eu/3060",
                        }
                    ],
                }
            ],
        ):
            result = backfill_eur_lex_eurovoc_descriptors(limit_pages=1)

        policy.refresh_from_db()
        other_source_policy.refresh_from_db()

        self.assertFalse(result["completed"])
        self.assertEqual(result["policies_updated"], 1)
        self.assertEqual(
            policy.eurovoc_descriptors,
            [
                {
                    "identifier": "668",
                    "label": "education",
                    "uri": "http://eurovoc.europa.eu/668",
                }
            ],
        )
        self.assertIsNone(other_source_policy.eurovoc_descriptors)


class SectorFilterLogicTest(TestCase):
    def setUp(self):
        self.sector_a = NaceSector.objects.create(
            id="test-sector-a", code="A", label="Sector A", level=1
        )
        self.sector_b = NaceSector.objects.create(
            id="test-sector-b", code="B", label="Sector B", level=1
        )
        self.sector_c = NaceSector.objects.create(
            id="test-sector-c", code="C", label="Sector C", level=1
        )

        self.job_a = Job.objects.create(
            title="Job A", source="sector-filter-test", source_id="job-a"
        )
        self.job_ab = Job.objects.create(
            title="Job AB", source="sector-filter-test", source_id="job-ab"
        )
        self.job_c = Job.objects.create(
            title="Job C", source="sector-filter-test", source_id="job-c"
        )
        JobSector.objects.create(job=self.job_a, sector=self.sector_a)
        JobSector.objects.create(job=self.job_ab, sector=self.sector_a)
        JobSector.objects.create(job=self.job_ab, sector=self.sector_b)
        JobSector.objects.create(job=self.job_c, sector=self.sector_c)

        self.profile_a = Profile.objects.create(
            full_name="Profile A", source="sector-filter-test", source_id="profile-a"
        )
        self.profile_ab = Profile.objects.create(
            full_name="Profile AB", source="sector-filter-test", source_id="profile-ab"
        )
        self.profile_c = Profile.objects.create(
            full_name="Profile C", source="sector-filter-test", source_id="profile-c"
        )
        ProfileSector.objects.create(profile=self.profile_a, sector=self.sector_a)
        ProfileSector.objects.create(profile=self.profile_ab, sector=self.sector_a)
        ProfileSector.objects.create(profile=self.profile_ab, sector=self.sector_b)
        ProfileSector.objects.create(profile=self.profile_c, sector=self.sector_c)

    def test_job_sector_filter_defaults_to_or(self):
        filters = JobFilter(sectors=["Sector A", "Sector B"])

        source_ids = set(
            filters.filter(Job.objects.all())
            .distinct()
            .values_list("source_id", flat=True)
        )

        self.assertEqual(source_ids, {"job-a", "job-ab"})

    def test_job_sector_filter_and_requires_all_sectors(self):
        filters = JobFilter(
            sectors=["Sector A", "Sector B"], sectors_logic=LogicEnum.and_
        )

        source_ids = list(
            filters.filter(Job.objects.all())
            .distinct()
            .values_list("source_id", flat=True)
        )

        self.assertEqual(source_ids, ["job-ab"])

    def test_profile_sector_filter_and_requires_all_sectors(self):
        filters = ProfileFilter(
            sectors=["Sector A", "Sector B"], sectors_logic=LogicEnum.and_
        )

        source_ids = list(
            filters.filter(Profile.objects.all())
            .distinct()
            .values_list("source_id", flat=True)
        )

        self.assertEqual(source_ids, ["profile-ab"])
