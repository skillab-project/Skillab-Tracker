"""Targeted recovery copies for explicitly requested manual Kariera batches."""
import gzip
import json
from pathlib import Path
import tempfile
from unittest.mock import MagicMock, patch

from django.test import TestCase

from api.models import Job, Organization, EscoSkill, IscoOccupation
from api.tasks import kariera
from api.test_kariera import (
    COMPANY_URL, JOB_URL, SKILL_ID, OCCUPATION_ID,
    enrichment, posting_html, record, response, seed_reference,
)


class KarieraSnapshotTest(TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.patch_root = patch.object(kariera, "SNAPSHOT_ROOT", self.root)
        self.patch_root.start()
        self.addCleanup(self.patch_root.stop)
        seed_reference(EscoSkill, SKILL_ID)
        seed_reference(IscoOccupation, OCCUPATION_ID)

    def session(self):
        pages = {
            kariera.START_URL: response(kariera.START_URL, f'<a class="job-title-link" href="{JOB_URL}">Developer</a>'),
            JOB_URL: response(JOB_URL, posting_html()),
            COMPANY_URL: response(COMPANY_URL, '<h1>Test Company</h1>'),
        }
        session = MagicMock()
        session.__enter__.return_value = session
        session.get.side_effect = lambda url, **kwargs: pages[url]
        return session

    def test_snapshot_contains_only_selected_old_rows_and_relations(self):
        job, org = record()
        with enrichment():
            kariera._persist_batch([job], [org])
        saved = Job._base_manager.get(source=kariera.SOURCE)
        saved.title = "Original title"
        saved.description = "Original description"
        saved.save()
        Job.objects.create(source=kariera.SOURCE, source_id="unselected", title="Leave alone")
        Job.objects.create(source="lesjeudis.com", source_id="other", title="Other source")
        changed, organization = record()
        new, new_org = record("new-job", "new-company")
        path = kariera._snapshot_batch([changed, new], [organization, new_org], self.root)
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            snapshot = json.load(handle)
        self.assertEqual(len(snapshot["jobs"]), 1)
        self.assertEqual(snapshot["jobs"][0]["title"], "Original title")
        self.assertEqual(snapshot["jobs"][0]["description"], "Original description")
        self.assertNotIn("search_vector", snapshot["jobs"][0])
        self.assertEqual(snapshot["job_skills"][0]["skill_id"], SKILL_ID)
        self.assertEqual(snapshot["job_occupations"][0]["occupation_id"], OCCUPATION_ID)
        self.assertEqual(len(snapshot["organizations"]), 1)
        self.assertEqual(len(snapshot["organization_skills"]), 1)
        saved.refresh_from_db()
        self.assertEqual(saved.title, "Original title")

    def test_snapshot_cannot_write_outside_its_designated_directory(self):
        job, org = record()
        with self.assertNumQueries(0):
            with self.assertRaises(kariera.KarieraReadError):
                kariera._snapshot_batch([job], [org], self.root.parent)

    def test_snapshot_rejects_other_sources_before_querying(self):
        job, org = record()
        job.source = "lesjeudis.com"
        with self.assertNumQueries(0):
            with self.assertRaises(kariera.KarieraReadError):
                kariera._snapshot_batch([job], [org], self.root)

    def test_snapshot_failure_prevents_any_batch_persistence(self):
        session = self.session()
        with (
            patch.object(kariera, "_new_session", return_value=session),
            patch.object(kariera.gzip, "open", side_effect=OSError("snapshot disk unavailable")),
            patch.object(kariera, "_persist_batch") as persist,
        ):
            with self.assertRaisesRegex(OSError, "snapshot disk"):
                kariera._import_kariera_jobs(limit=1, snapshot_dir=str(self.root))
        persist.assert_not_called()
        self.assertFalse(Job._base_manager.exists())
        self.assertEqual(list(self.root.iterdir()), [])
        session.__exit__.assert_called_once()

    def test_manual_batch_stops_if_company_is_shared_with_another_source(self):
        org = Organization.objects.create(
            name="Shared Company", source=kariera.SOURCE, source_id="test-company"
        )
        other = Job.objects.create(
            source="lesjeudis.com", source_id="other", title="Preserve me", organization=org
        )
        job, organization = record()
        with self.assertRaisesRegex(kariera.KarieraReadError, "another source"):
            kariera._snapshot_batch([job], [organization], self.root)
        other.refresh_from_db()
        self.assertEqual(other.title, "Preserve me")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_manual_import_creates_snapshot_before_writing_new_rows(self):
        session = self.session()
        with enrichment(), patch.object(kariera, "_new_session", return_value=session):
            result = kariera._import_kariera_jobs(limit=1, snapshot_dir=str(self.root))
        self.assertEqual((result["processed"], result["persisted"], result["skipped"]), (1, 1, 0))
        self.assertEqual(len(result["snapshots"]), 1)
        with gzip.open(result["snapshots"][0], "rt", encoding="utf-8") as handle:
            snapshot = json.load(handle)
        self.assertEqual(snapshot["jobs"], [])
        self.assertEqual(snapshot["organizations"], [])
        self.assertEqual(snapshot["job_source_ids"], ["361559"])
        self.assertEqual(Job._base_manager.get(source=kariera.SOURCE).source_id, "361559")
