"""Kariera translation must complete before any enrichment or writes."""
import asyncio
from types import SimpleNamespace
from urllib.parse import quote_plus
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TestCase

from api.models import Job, Organization
from api.tasks import kariera, _helpers
from api.test_kariera import record


def result(segments=None, status=200):
    return SimpleNamespace(status_code=status, json=lambda: [segments or [["English text", "original"]]])


class KarieraTranslationTest(SimpleTestCase):
    def setUp(self):
        self.client = MagicMock()
        self.client.__enter__.return_value = self.client
        self.factory = patch.object(kariera.kariera_http, "Session", return_value=self.client)
        self.factory.start()
        self.addCleanup(self.factory.stop)
        self.sleep = patch.object(kariera.time, "sleep").start()
        self.addCleanup(patch.stopall)
        self.client.get.return_value = result()

    def test_deduplicates_and_skips_empty_text_preserving_order(self):
        self.assertEqual(
            kariera.translate_texts_fast(["original", "", "original", "  "]),
            ["English text", "", "English text", "  "],
        )
        self.assertEqual(self.client.get.call_count, 1)
        args = self.client.get.call_args
        self.assertEqual(args.args, (kariera.TRANSLATION_URL,))
        self.assertEqual(args.kwargs["params"], {"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": "original"})
        self.assertEqual(args.kwargs["timeout"], 30)
        self.assertFalse(args.kwargs["allow_redirects"])
        self.client.__exit__.assert_called_once()

    def test_joins_all_translation_segments(self):
        self.client.get.return_value = result([["First. ", "a"], ["Second.", "b"]])
        self.assertEqual(kariera.translate_texts_fast(["original"]), ["First. Second."])

    def test_long_text_chunks_preserve_every_character(self):
        for text in ["word " * 2000, "x" * 10001, "x" * 4000 + " " + "y" * 4000]:
            chunks = list(kariera._translation_chunks(text))
            self.assertEqual("".join(chunks), text)
            self.assertTrue(all(0 < len(chunk) <= 4000 for chunk in chunks))

    def test_unicode_chunks_fit_the_encoded_request_limit_without_truncation(self):
        for text in ["Ελληνικό κείμενο " * 600, "漢字" * 2500, "😀" * 4000, "a & + % / Ελληνικά 😀 " * 500]:
            with self.subTest(text=text[:20]):
                chunks = list(kariera._translation_chunks(text))
                self.assertEqual("".join(chunks), text)
                self.assertTrue(all(0 < len(chunk) <= 4000 for chunk in chunks))
                self.assertTrue(all(len(quote_plus(chunk)) <= 12000 for chunk in chunks))

    def test_unicode_without_spaces_is_split_at_the_encoded_boundary(self):
        chunks = list(kariera._translation_chunks("α" * 4000))
        self.assertEqual([len(chunk) for chunk in chunks], [2000, 2000])

    def test_exact_encoded_boundary_is_not_split(self):
        self.assertEqual(list(kariera._translation_chunks("α" * 2000)), ["α" * 2000])

    def test_leading_space_does_not_create_an_empty_translation_request(self):
        chunks = list(kariera._translation_chunks(" " + "α" * 4000))
        self.assertEqual("".join(chunks), " " + "α" * 4000)
        self.assertTrue(all(chunk.strip() for chunk in chunks))

    def test_unicode_request_chunks_are_sent_in_order(self):
        self.client.get.side_effect = [result([["First part", "a"]]), result([["Second part", "b"]])]
        self.assertEqual(kariera.translate_texts_fast(["α" * 4000]), ["First part Second part"])
        values = [call.kwargs["params"]["q"] for call in self.client.get.call_args_list]
        self.assertEqual("".join(values), "α" * 4000)
        self.assertTrue(all(len(quote_plus(value)) <= 12000 for value in values))

    def test_chunks_are_translated_in_order(self):
        self.client.get.side_effect = [result([["One", "a"]]), result([["Two", "b"]])]
        with patch.object(kariera, "TRANSLATION_CHUNK_SIZE", 4):
            self.assertEqual(kariera.translate_texts_fast(["abcdxyz"]), ["One Two"])
        self.assertEqual([call.kwargs["params"]["q"] for call in self.client.get.call_args_list], ["abcd", "xyz"])

    def test_requests_are_paced_without_concurrent_calls(self):
        with patch.object(kariera.time, "monotonic", side_effect=[10, 10.2, 11]):
            kariera.translate_texts_fast(["one", "two"])
        self.sleep.assert_called_once()
        self.assertAlmostEqual(self.sleep.call_args.args[0], .8)

    def test_provider_errors_are_not_retried(self):
        for status in [403, 429, 500, 302]:
            with self.subTest(status=status):
                self.client.get.reset_mock()
                self.client.get.return_value = result(status=status)
                with self.assertRaisesRegex(kariera.KarieraReadError, str(status)):
                    kariera.translate_texts_fast(["original"])
                self.assertEqual(self.client.get.call_count, 1)

    def test_invalid_or_untranslated_response_stops(self):
        for data in [None, {}, [], [None], [[]], [[[None]]], [[[""]]], [[["Ελληνικά"]]]]:
            with self.subTest(data=data):
                self.client.get.return_value = SimpleNamespace(status_code=200, json=lambda: data)
                with self.assertRaises(kariera.KarieraReadError):
                    kariera.translate_texts_fast(["Ελληνικά"])

    def test_network_error_closes_private_client(self):
        self.client.get.side_effect = TimeoutError("private test timeout")
        with self.assertRaisesRegex(kariera.KarieraReadError, "TimeoutError"):
            kariera.translate_texts_fast(["original"])
        self.client.__exit__.assert_called_once()

    def test_existing_english_text_can_remain_unchanged(self):
        self.client.get.return_value = result([["Software developer", "Software developer"]])
        self.assertEqual(kariera.translate_texts_fast(["Software developer"]), ["Software developer"])

    def test_preserves_default_event_loop_and_shared_translator(self):
        loop = asyncio.get_event_loop()
        shared = _helpers.translator
        kariera.translate_texts_fast(["original"])
        self.assertIs(asyncio.get_event_loop(), loop)
        self.assertIs(_helpers.translator, shared)


class KarieraTranslationPersistenceTest(TestCase):
    def test_translation_failure_preserves_existing_rows(self):
        job, org = record()
        Organization.objects.create(source=kariera.SOURCE, source_id=org.source_id, name="Original company")
        Job.objects.create(source=kariera.SOURCE, source_id=job.source_id, title="Original title", description="Original description")
        Job.objects.create(source="lesjeudis.com", source_id="other", title="Other source")
        with (
            patch.object(kariera, "translate_texts_fast", side_effect=RuntimeError("HTTP 429")),
            patch.object(kariera, "get_skills_from_iterable") as skills,
        ):
            with self.assertRaisesRegex(kariera.KarieraReadError, "before writes"):
                kariera._persist_batch([job], [org])
        skills.assert_not_called()
        self.assertEqual(Job._base_manager.get(source=kariera.SOURCE).title, "Original title")
        self.assertEqual(Organization.objects.get(source=kariera.SOURCE).name, "Original company")
        self.assertEqual(Job._base_manager.get(source="lesjeudis.com").title, "Other source")
