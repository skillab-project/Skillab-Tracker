"""Bounded recovery and cleanup for Kariera's private HTTP client."""

from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from curl_cffi.requests.exceptions import RequestException
from django.test import SimpleTestCase

from api.tasks import kariera


def page(status=200, *, challenge=False, ray="test-ray", retry_after=None, url=None):
    headers = {}
    if challenge:
        headers.update({"cf-mitigated": "challenge", "cf-ray": ray})
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return SimpleNamespace(
        url=url or kariera.START_URL, status_code=status, headers=headers,
        content=b"<html><title>Jobs</title></html>",
    )


def client(*responses):
    value = Mock()
    value.get.side_effect = list(responses)
    return value


class KarieraTransportTest(SimpleTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(kariera, "MIN_REQUEST_INTERVAL", 0))
        self.sleep = self.stack.enter_context(patch.object(kariera.time, "sleep"))
        self.factory = self.stack.enter_context(patch.object(kariera.kariera_http, "Session"))
        self.stack.enter_context(patch.object(kariera.logger, "warning"))

    def test_success_reuses_one_connection_and_closes_it(self):
        underlying = client(page(), page())
        self.factory.return_value = underlying
        with kariera._new_session() as session:
            kariera._get_page(session, kariera.START_URL)
            kariera._get_page(session, kariera.START_URL)
            self.assertEqual((session.request_count, session.challenge_count), (2, 0))
        self.factory.assert_called_once_with()
        underlying.close.assert_called_once_with()
        self.sleep.assert_not_called()

    def test_two_challenges_recover_using_fresh_sessions(self):
        clients = [client(page(403, challenge=True)), client(page(503, challenge=True)), client(page())]
        self.factory.side_effect = clients
        with kariera._new_session() as session:
            soup, url = kariera._get_page(session, kariera.START_URL)
            self.assertEqual(soup.title.get_text(), "Jobs")
            self.assertEqual((session.request_count, session.challenge_count), (3, 2))
        self.assertEqual(self.factory.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [call(5), call(15)])
        for transport in clients:
            transport.close.assert_called_once_with()
            self.assertEqual(transport.get.call_args.kwargs["timeout"], 30)

    def test_persistent_challenge_stops_after_three_attempts(self):
        clients = [client(page(403, challenge=True, ray=f"ray-{i}")) for i in range(3)]
        self.factory.side_effect = clients
        with kariera._new_session() as session:
            with self.assertRaisesRegex(kariera.KarieraReadError, "ray-2"):
                kariera._get_page(session, kariera.START_URL)
        self.assertEqual(self.factory.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [call(5), call(15)])
        for transport in clients:
            transport.close.assert_called_once_with()

    def test_plain_permission_refusal_is_not_retried(self):
        underlying = client(page(403))
        self.factory.return_value = underlying
        with kariera._new_session() as session:
            with self.assertRaisesRegex(kariera.KarieraReadError, "HTTP 403"):
                kariera._get_page(session, kariera.START_URL)
        self.factory.assert_called_once_with()
        self.sleep.assert_not_called()

    def test_rate_limit_is_not_retried_even_with_challenge_header(self):
        underlying = client(page(429, challenge=True, retry_after="60"))
        self.factory.return_value = underlying
        with kariera._new_session() as session:
            with self.assertRaisesRegex(kariera.KarieraReadError, "HTTP 429"):
                kariera._get_page(session, kariera.START_URL)
        underlying.get.assert_called_once()
        self.sleep.assert_not_called()

    def test_retry_after_is_respected_within_the_bound(self):
        clients = [client(page(403, challenge=True, retry_after="9")), client(page())]
        self.factory.side_effect = clients
        with kariera._new_session() as session:
            kariera._get_page(session, kariera.START_URL)
        self.sleep.assert_called_once_with(9)

    def test_long_retry_after_stops_instead_of_retrying_early(self):
        self.factory.return_value = client(page(403, challenge=True, retry_after="120"))
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError):
                kariera._get_page(session, kariera.START_URL)
        self.factory.assert_called_once_with()
        self.sleep.assert_not_called()

    def test_date_retry_after_stops_conservatively(self):
        self.factory.return_value = client(page(403, challenge=True, retry_after="Wed, 25 Nov 2026 12:00:00 GMT"))
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError):
                kariera._get_page(session, kariera.START_URL)
        self.factory.assert_called_once_with()
        self.sleep.assert_not_called()

    def test_invalid_retry_after_is_not_ignored(self):
        self.factory.return_value = client(page(403, challenge=True, retry_after="invalid"))
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError):
                kariera._get_page(session, kariera.START_URL)
        self.sleep.assert_not_called()

    def test_unrelated_timeout_type_is_not_blindly_retried(self):
        underlying = client(TimeoutError("source timeout"))
        self.factory.return_value = underlying
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError) as error:
                kariera._get_page(session, kariera.START_URL)
        self.assertIsInstance(error.exception.__cause__, TimeoutError)
        underlying.close.assert_called_once_with()
        underlying.get.assert_called_once()
        self.sleep.assert_not_called()

    def test_curl_read_timeout_recovers_using_a_fresh_transport(self):
        timeout = kariera.KarieraTimeout("source timed out", code=28)
        old, replacement = client(timeout), client(page(), page())
        self.factory.side_effect = [old, replacement]
        with kariera._new_session() as session:
            kariera._get_page(session, kariera.START_URL)
            kariera._get_page(session, kariera.START_URL)
            self.assertEqual((session.request_count, session.timeout_count), (3, 1))
        self.sleep.assert_called_once_with(5)
        old.close.assert_called_once()
        replacement.close.assert_called_once()
        self.assertEqual(replacement.get.call_count, 2)
        self.assertEqual(old.get.call_args, replacement.get.call_args)

    def test_persistent_curl_timeouts_stop_after_three_attempts(self):
        errors = [kariera.KarieraTimeout("timeout-" + str(i), code=28) for i in range(3)]
        clients = [client(error) for error in errors]
        self.factory.side_effect = clients
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError) as raised:
                kariera._get_page(session, kariera.START_URL)
            self.assertIs(raised.exception.__cause__, errors[-1])
            self.assertEqual((session.request_count, session.timeout_count), (3, 3))
        self.assertEqual(self.sleep.call_args_list, [call(5), call(15)])
        for transport in clients:
            transport.get.assert_called_once()
            transport.close.assert_called_once()

    def test_timeouts_and_challenges_share_one_attempt_budget(self):
        for responses in [
            [kariera.KarieraTimeout("timeout", code=28), page(403, challenge=True), page()],
            [page(403, challenge=True), kariera.KarieraTimeout("timeout", code=28), page()],
        ]:
            with self.subTest(responses=responses):
                self.factory.reset_mock()
                self.sleep.reset_mock()
                clients = [client(value) for value in responses]
                self.factory.side_effect = clients
                with kariera._new_session() as session:
                    kariera._get_page(session, kariera.START_URL)
                    self.assertEqual((session.request_count, session.timeout_count, session.challenge_count), (3, 1, 1))
                self.assertEqual(self.factory.call_count, 3)
                self.assertEqual(self.sleep.call_args_list, [call(5), call(15)])

    def test_final_timeout_after_challenge_still_stops_at_three_requests(self):
        last = kariera.KarieraTimeout("last timeout", code=28)
        clients = [client(page(403, challenge=True)), client(kariera.KarieraTimeout("timeout", code=28)), client(last)]
        self.factory.side_effect = clients
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError) as raised:
                kariera._get_page(session, kariera.START_URL)
            self.assertIs(raised.exception.__cause__, last)
        self.assertEqual(self.factory.call_count, 3)

    def test_rate_limit_after_timeout_is_not_retried(self):
        self.factory.side_effect = [client(kariera.KarieraTimeout("timeout", code=28)), client(page(429))]
        with kariera._new_session() as session:
            with self.assertRaisesRegex(kariera.KarieraReadError, "HTTP 429"):
                kariera._get_page(session, kariera.START_URL)
        self.assertEqual(self.factory.call_count, 2)
        self.sleep.assert_called_once_with(5)

    def test_other_curl_failures_are_not_retried(self):
        failure = RequestException("TLS certificate failure", code=60)
        self.factory.return_value = client(failure)
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError) as raised:
                kariera._get_page(session, kariera.START_URL)
            self.assertIs(raised.exception.__cause__, failure)
        self.factory.assert_called_once()
        self.sleep.assert_not_called()

    def test_closed_client_cannot_be_reopened(self):
        session = kariera._new_session()
        session.close()
        session.close()
        with self.assertRaisesRegex(kariera.KarieraReadError, "closed"):
            session.get(kariera.START_URL)
        self.factory.assert_not_called()

    def test_challenge_with_status_200_is_also_recovered(self):
        self.factory.side_effect = [client(page(200, challenge=True)), client(page())]
        with kariera._new_session() as session:
            kariera._get_page(session, kariera.START_URL)
        self.assertEqual(self.factory.call_count, 2)
        self.sleep.assert_called_once_with(5)

    def test_html_challenge_without_header_is_rejected(self):
        blocked = page()
        blocked.content = b"<title>Just a moment...</title>"
        self.factory.return_value = client(blocked)
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError):
                kariera._get_page(session, kariera.START_URL)
        self.factory.assert_called_once_with()
        self.sleep.assert_not_called()

    def test_recovered_session_is_used_for_later_pages(self):
        old = client(page(403, challenge=True))
        replacement = client(page(), page())
        self.factory.side_effect = [old, replacement]
        with kariera._new_session() as session:
            kariera._get_page(session, kariera.START_URL)
            kariera._get_page(session, kariera.START_URL)
        self.assertEqual(old.get.call_count, 1)
        self.assertEqual(replacement.get.call_count, 2)
        self.assertEqual(self.factory.call_count, 2)
        old.close.assert_called_once_with()
        replacement.close.assert_called_once_with()

    def test_pacing_waits_only_the_remaining_interval(self):
        self.factory.return_value = client(page(), page())
        with (
            patch.object(kariera, "MIN_REQUEST_INTERVAL", 1),
            patch.object(kariera.time, "monotonic", side_effect=[10, 10.25, 11]),
        ):
            with kariera._new_session() as session:
                session.get(kariera.START_URL)
                session.get(kariera.START_URL)
        self.sleep.assert_called_once_with(0.75)

    def test_unexpected_error_in_the_import_still_closes_the_client(self):
        underlying = client(page())
        self.factory.return_value = underlying
        with self.assertRaisesRegex(RuntimeError, "import stopped"):
            with kariera._new_session() as session:
                session.get(kariera.START_URL)
                raise RuntimeError("import stopped")
        underlying.close.assert_called_once_with()

    def test_external_source_is_rejected_before_any_network_call(self):
        with kariera._new_session() as session:
            with self.assertRaises(kariera.KarieraReadError):
                kariera._get_page(session, "https://example.com/jobs")
        self.factory.assert_not_called()

    def test_website_default_headers_are_preserved_except_identity(self):
        self.assertEqual(set(kariera.REQUEST_HEADERS), {"User-Agent"})
        self.assertIn("SkillabTracker", kariera.REQUEST_HEADERS["User-Agent"])
        self.assertEqual(kariera.START_URL, "https://www.kariera.gr/en/jobs")
