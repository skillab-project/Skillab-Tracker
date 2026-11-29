"""Kariera regression tests; no requests to external sites or services."""

import json
from contextlib import ExitStack
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from django.db import IntegrityError
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from api.models import (
    EscoSkill,
    IscoOccupation,
    Job,
    JobOccupation,
    JobSkill,
    Organization,
    OrganizationSkill,
)
from api.tasks import kariera, lesjeudis


JOB_URL = "https://www.kariera.gr/en/jobs/engineering-jobs/361559"
COMPANY_URL = "https://www.kariera.gr/en/companies/test-company"
SKILL_ID = "validation-python"
OCCUPATION_ID = "validation-developer"


def posting_html(**changes):
    posting = {
        "@type": "JobPosting",
        "identifier": {"@type": "PropertyValue", "value": "361559"},
        "title": "Software developer ",
        "description": "<p>Build APIs with <strong>Python</strong> and SQL.</p>",
        "datePosted": "2026-11-16T10:00:00Z",
        "employmentType": "FULL_TIME",
        "experienceRequirements": "Mid-level",
        "hiringOrganization": {"@type": "Organization", "name": "Test Company"},
        "jobLocation": {"address": {"addressLocality": "Athens"}},
    }
    posting.update(changes)
    return (
        '<html><script type="application/ld+json">'
        + json.dumps({"@graph": [posting]})
        + '</script><a href="'
        + COMPANY_URL
        + '">Test Company</a></html>'
    )


def response(url, body, status=200, headers=None):
    return SimpleNamespace(
        url=url,
        content=body.encode(),
        status_code=status,
        headers=headers or {},
    )


def record(identifier="361559", company="test-company"):
    job = Job(
        title="Software developer",
        description="Develop Python applications",
        source=kariera.SOURCE,
        source_id=identifier,
        upload_date=date(2026, 11, 16),
        location="Athens, Greece",
        location_code="EL",
    )
    organization = Organization(
        name="Test Company",
        description="",
        url=COMPANY_URL,
        country="Greece",
        source=kariera.SOURCE,
        source_id=company,
    )
    job.organization_source_id = company
    return job, organization


def enrichment(job_skills=None):
    stack = ExitStack()
    stack.enter_context(
        patch.object(kariera, "translate_texts_fast", side_effect=list)
    )

    def skills(objects, fields):
        if fields == ["title", "description"] and job_skills is not None:
            return job_skills
        return [[SKILL_ID] if obj is not None else [] for obj in objects]

    stack.enter_context(
        patch.object(kariera, "get_skills_from_iterable", side_effect=skills)
    )
    stack.enter_context(
        patch.object(
            kariera,
            "get_occupations_from_iterable",
            side_effect=lambda objects, fields: [[OCCUPATION_ID] for _ in objects],
        )
    )
    return stack


def seed_reference(model, identifier):
    fields = {
        field.name: []
        for field in model._meta.fields
        if field.get_internal_type() == "JSONField"
    }
    model.objects.create(id=identifier, label=identifier, **fields)


class KarieraPageTest(SimpleTestCase):
    def test_structured_job_preserves_identity_and_complete_text(self):
        job, company = kariera._parse_job(
            BeautifulSoup(posting_html(), "html.parser"), JOB_URL
        )
        self.assertEqual((job.source, job.source_id), ("kariera.gr", "361559"))
        self.assertEqual(job.title, "Software developer")
        self.assertEqual(job.description, "Build APIs with Python and SQL.")
        self.assertEqual(job.upload_date, date(2026, 11, 16))
        self.assertEqual((job.location_code, job.type), ("EL", "Full-time"))
        self.assertEqual(company, COMPANY_URL)

    def test_invalid_required_fields_are_rejected(self):
        for changes in [
            {"identifier": {"value": "999"}},
            {"description": ""},
            {"datePosted": "invalid"},
            {"title": "x" * 256},
        ]:
            with self.subTest(changes=changes):
                with self.assertRaises(kariera.KarieraReadError):
                    kariera._parse_job(
                        BeautifulSoup(posting_html(**changes), "html.parser"),
                        JOB_URL,
                    )

    def test_missing_company_profile_is_optional(self):
        soup = BeautifulSoup(posting_html(), "html.parser")
        soup.a.decompose()
        job, company = kariera._parse_job(soup, JOB_URL)
        self.assertIsNone(company)
        self.assertTrue(job.description)

    def test_pagination_preserves_the_sites_state_token(self):
        following = "/en/jobs?limit=100&page=2&pageStateToken=abc%2F123"
        html = (
            f'<a class="job-title-link" href="{JOB_URL}">Developer</a>'
            f'<a aria-label="Go to next page" href="{following}">Next</a>'
        )
        jobs, next_url = kariera._listing(
            BeautifulSoup(html, "html.parser"), kariera.START_URL
        )
        self.assertEqual(jobs, [JOB_URL])
        self.assertEqual(next_url, "https://www.kariera.gr" + following)

    def test_unrecognized_page_does_not_mean_zero_jobs(self):
        with self.assertRaises(kariera.KarieraReadError):
            kariera._listing(BeautifulSoup("<html></html>", "html.parser"), JOB_URL)

    def test_challenge_is_rejected_even_with_status_200(self):
        for status, body in [(403, "blocked"), (200, "<title>Just a moment...</title>")]:
            with self.subTest(status=status):
                session = Mock()
                session.get.return_value = response(JOB_URL, body, status)
                with self.assertRaises(kariera.KarieraReadError):
                    kariera._get_page(session, JOB_URL)

    def test_client_timeout_and_headers_are_local_to_the_request(self):
        session = Mock()
        session.get.return_value = response(JOB_URL, posting_html())
        kariera._get_page(session, JOB_URL)
        self.assertEqual(session.get.call_args.kwargs["timeout"], 30)
        self.assertEqual(session.get.call_args.kwargs["impersonate"], "chrome")
        self.assertEqual(
            session.get.call_args.kwargs["headers"], kariera.REQUEST_HEADERS
        )

    def test_network_timeout_becomes_an_explicit_failure(self):
        session = Mock()
        session.get.side_effect = TimeoutError("unavailable")
        with self.assertRaises(kariera.KarieraReadError):
            kariera._get_page(session, JOB_URL)

    def test_lesjeudis_is_called_once_after_kariera_success_or_failure(self):
        for error in [None, RuntimeError("source unavailable")]:
            with self.subTest(error=error):
                with (
                    patch.object(kariera, "_import_kariera_jobs", side_effect=error),
                    patch.object(lesjeudis, "insert_jobs") as les,
                    patch.object(kariera.logger, "exception"),
                ):
                    if error is None:
                        kariera.insert_jobs()
                    else:
                        with self.assertRaises(RuntimeError) as raised:
                            kariera.insert_jobs()
                        self.assertIs(raised.exception, error)
                les.assert_called_once_with()

    def test_changing_tokens_cannot_keep_reimporting_the_same_jobs(self):
        second = kariera.START_URL + "&page=2&token=second"
        third = kariera.START_URL + "&page=3&token=third"
        page = f'<a class="job-title-link" href="{JOB_URL}">Developer</a>'
        pages = {
            kariera.START_URL: response(
                kariera.START_URL,
                page + f'<a aria-label="Go to next page" href="{second}">Next</a>',
            ),
            second: response(
                second,
                page + f'<a aria-label="Go to next page" href="{third}">Next</a>',
            ),
            JOB_URL: response(JOB_URL, posting_html()),
            COMPANY_URL: response(COMPANY_URL, "<h1>Test Company</h1>"),
        }
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        session.get.side_effect = lambda url, **kwargs: pages[url]
        with (
            patch.object(kariera, "_new_session", return_value=session),
            patch.object(kariera, "_persist_batch", return_value=1),
        ):
            with self.assertRaisesRegex(kariera.KarieraReadError, "no new jobs"):
                kariera._import_kariera_jobs()
        session.__exit__.assert_called_once()
        self.assertNotIn(third, [call.args[0] for call in session.get.call_args_list])


class KarieraPersistenceTest(TestCase):
    def setUp(self):
        seed_reference(EscoSkill, SKILL_ID)
        seed_reference(IscoOccupation, OCCUPATION_ID)
        self.other = Job.objects.create(
            title="Other source", description="Preserve me", source="lesjeudis.com",
            source_id="unrelated-job",
        )

    def test_repeat_import_keeps_ids_and_correct_relations(self):
        with enrichment():
            job, org = record()
            kariera._persist_batch([job], [org])
            saved = Job._base_manager.get(source=kariera.SOURCE)
            identity = (saved.pk, saved.organization_id)
            job, org = record()
            kariera._persist_batch([job], [org])
        saved.refresh_from_db()
        self.assertEqual((saved.pk, saved.organization_id), identity)
        self.assertEqual(Job._base_manager.filter(source=kariera.SOURCE).count(), 1)
        self.assertEqual(list(saved.skills.values_list("skill_id", flat=True)), [SKILL_ID])
        self.assertEqual(
            list(saved.occupations.values_list("occupation_id", flat=True)),
            [OCCUPATION_ID],
        )
        self.assertEqual(OrganizationSkill.objects.count(), 1)
        self.other.refresh_from_db()
        self.assertEqual(self.other.description, "Preserve me")

    def test_missing_company_details_preserve_existing_values(self):
        Organization.objects.create(
            name="Test Company", description="Existing company details",
            url="https://example.org/company", source=kariera.SOURCE,
            source_id="test-company",
        )
        with enrichment():
            job, org = record()
            kariera._persist_batch([job], [org])
        saved = Organization.objects.get(source=kariera.SOURCE)
        self.assertEqual(saved.description, "Existing company details")
        self.assertEqual(saved.url, "https://example.org/company")

    def test_translation_result_mismatch_does_not_write_a_partial_batch(self):
        job, org = record()
        with enrichment(), patch.object(kariera, "translate_texts_fast", return_value=[]):
            with self.assertRaises(kariera.KarieraReadError):
                kariera._persist_batch([job], [org])
        self.assertFalse(Job._base_manager.filter(source=kariera.SOURCE).exists())
        self.assertFalse(Organization.objects.exists())

    def test_skill_result_mismatch_does_not_write_a_partial_batch(self):
        job, org = record()
        with enrichment(job_skills=[]):
            with self.assertRaises(kariera.KarieraReadError):
                kariera._persist_batch([job], [org])
        self.assertFalse(Job._base_manager.filter(source=kariera.SOURCE).exists())
        self.assertFalse(Organization.objects.exists())

    def test_filtering_unskilled_jobs_keeps_company_alignment(self):
        first, first_org = record("361559", "first-company")
        second, second_org = record("361560", "second-company")
        with enrichment(job_skills=[[], [SKILL_ID]]):
            self.assertEqual(
                kariera._persist_batch([first, second], [first_org, second_org]), 1
            )
        saved = Job._base_manager.get(source=kariera.SOURCE)
        self.assertEqual(saved.source_id, "361560")
        self.assertEqual(saved.organization.source_id, "second-company")
        self.assertFalse(Organization.objects.filter(source_id="first-company").exists())

    def test_mixed_sources_or_unaligned_records_are_rejected(self):
        job, org = record()
        with self.assertRaises(kariera.KarieraReadError):
            kariera._persist_batch([job], [])
        job.source = "lesjeudis.com"
        with self.assertRaises(kariera.KarieraReadError):
            kariera._persist_batch([job], [org])
        self.assertEqual(Job._base_manager.count(), 1)


class KarieraAtomicityTest(TransactionTestCase):
    def test_foreign_key_failure_rolls_back_jobs_and_organizations(self):
        seed_reference(EscoSkill, SKILL_ID)
        seed_reference(IscoOccupation, OCCUPATION_ID)
        job, org = record()
        with enrichment(job_skills=[["missing-reference"]]):
            with self.assertRaises(IntegrityError):
                kariera._persist_batch([job], [org])
        self.assertFalse(Job._base_manager.exists())
        self.assertFalse(Organization.objects.exists())
        self.assertFalse(OrganizationSkill.objects.exists())
        self.assertFalse(JobSkill.objects.exists())
        self.assertFalse(JobOccupation.objects.exists())
