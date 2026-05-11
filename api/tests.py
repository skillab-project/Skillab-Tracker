from unittest import TestCase
from django.test import Client

from api.tasks.eures import _extract_address, _format_location, _location_code_from_address
from api.tasks.revelio import _profile_kwargs_from_row
from api.tasks.revelio_occupations import _normalize_revelio_occupation_value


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


class RevelioOccupationPayloadTest(TestCase):
    def test_revelio_profiles_default_to_empty_occupation_list(self):
        profile_kwargs = _profile_kwargs_from_row(
            {"user_id": 123, "profile_title": "Data Analyst"}
        )

        self.assertEqual(profile_kwargs["occupation"], [])

    def test_normalize_revelio_occupation_value_returns_clean_uri_list(self):
        occupations = _normalize_revelio_occupation_value(
            [
                "http://data.europa.eu/esco/occupation/abc",
                "http://data.europa.eu/esco/isco/C2144",
                "http://data.europa.eu/esco/occupation/abc",
                "",
                None,
            ]
        )

        self.assertEqual(
            occupations,
            [
                "http://data.europa.eu/esco/occupation/abc",
                "http://data.europa.eu/esco/isco/C2144",
            ],
        )

    def test_normalize_revelio_occupation_value_uses_empty_list_for_null(self):
        self.assertEqual(_normalize_revelio_occupation_value(None), [])
