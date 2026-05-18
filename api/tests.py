from unittest import TestCase
from django.test import Client

from api.models import Profile
from api.tasks.eures import _extract_address, _format_location, _location_code_from_address
from api.tasks.nace_sectors import (
    _occupation_uris_for_profile,
    _sector_ids_for_occupation_uris,
)
from api.tasks.revelio_occupation_uris import _normalize_occupation_uris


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
