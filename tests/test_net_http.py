import threading
import traceback
import unittest
from unittest.mock import Mock, patch

import requests

from net_http import HttpClient


class HttpClientTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        with patch("net_http.requests.Session", return_value=self.session):
            self.client = HttpClient()
        self.addCleanup(self.client.close)

    @staticmethod
    def response(status=200, data=None):
        response = Mock(status_code=status)
        response.json.return_value = {"ok": True} if data is None else data
        return response

    def test_success_closes_response_and_passes_request_options(self):
        response = self.response()
        self.session.get.return_value = response
        self.assertEqual(self.client.get_json("https://example.test", headers={"Auth": "test"}, timeout=3), {"ok": True})
        self.session.get.assert_called_once_with("https://example.test", headers={"Auth": "test"}, timeout=3, allow_redirects=False)
        response.close.assert_called_once()

    def test_transient_http_status_is_retried(self):
        failed, successful = self.response(503), self.response()
        self.session.get.side_effect = [failed, successful]
        with self.assertLogs("http", level="WARNING"):
            self.assertEqual(self.client.get_json("https://example.test", backoff_sec=0), {"ok": True})
        self.assertEqual(self.session.get.call_count, 2)
        failed.close.assert_called_once()
        successful.close.assert_called_once()

    def test_permanent_error_does_not_retry_or_expose_credentials(self):
        secret = "synthetic-private-token"
        response = self.response(401)
        response.text = f"Auth: {secret}"
        self.session.get.return_value = response
        with self.assertLogs("http", level="WARNING") as logs:
            try:
                self.client.get_json(f"https://example.test?api_key={secret}", headers={"Auth": secret}, backoff_sec=0)
            except RuntimeError:
                rendered = traceback.format_exc()
            else:
                self.fail("Expected an HTTP failure")
        self.assertNotIn(secret, "\n".join(logs.output) + rendered)
        self.assertIn("HTTP 401", rendered)
        self.session.get.assert_called_once()

    def test_connection_errors_retry_but_never_expose_requests_error(self):
        secret = "synthetic-private-token"
        self.session.get.side_effect = requests.ConnectionError(f"https://example.test?appid={secret}")
        with self.assertLogs("http", level="WARNING") as logs:
            try:
                self.client.get_json("https://example.test", backoff_sec=0)
            except RuntimeError:
                rendered = traceback.format_exc()
            else:
                self.fail("Expected an HTTP failure")
        self.assertEqual(self.session.get.call_count, 3)
        self.assertNotIn(secret, rendered + "\n".join(logs.output))

    def test_invalid_json_and_non_object_json_are_not_retried(self):
        for payload in ([], "text", 5, False, None):
            with self.subTest(payload=payload):
                self.session.get.reset_mock()
                response = self.response()
                response.json.return_value = payload
                self.session.get.return_value = response
                with self.assertLogs("http", level="WARNING"), self.assertRaisesRegex(RuntimeError, "must be an object"):
                    self.client.get_json("https://example.test", backoff_sec=0)
                self.session.get.assert_called_once()
        response.json.side_effect = ValueError("synthetic-private-token")
        self.session.get.reset_mock()
        with self.assertLogs("http", level="WARNING"), self.assertRaisesRegex(RuntimeError, "invalid JSON"):
            self.client.get_json("https://example.test", backoff_sec=0)
        self.session.get.assert_called_once()

    def test_invalid_request_is_not_retried(self):
        self.session.get.side_effect = requests.exceptions.InvalidURL("synthetic-private-token")
        with self.assertLogs("http", level="WARNING"), self.assertRaisesRegex(RuntimeError, "HTTP request failed"):
            self.client.get_json("https://example.test", backoff_sec=0)
        self.session.get.assert_called_once()

    def test_tls_verification_failure_is_not_retried(self):
        self.session.get.side_effect = requests.exceptions.SSLError("synthetic-private-token")
        with self.assertLogs("http", level="WARNING"), self.assertRaisesRegex(RuntimeError, "TLS verification failed"):
            self.client.get_json("https://example.test", backoff_sec=0)
        self.session.get.assert_called_once()

    def test_redirects_cannot_forward_auth_to_another_origin(self):
        response = self.response(302)
        response.headers = {"Location": "https://other-origin.test"}
        self.session.get.return_value = response
        with self.assertLogs("http", level="WARNING"), self.assertRaisesRegex(RuntimeError, "redirects are disabled"):
            self.client.get_json("https://example.test", headers={"Auth": "test-token"})
        self.session.get.assert_called_once_with("https://example.test", headers={"Auth": "test-token"}, timeout=10.0, allow_redirects=False)
        response.close.assert_called_once()

    def test_shared_session_requests_are_serialized(self):
        release, entered = threading.Event(), threading.Event()
        state_lock = threading.Lock()
        active = 0
        maximum = 0
        results = []

        def request(*_args, **_kwargs):
            nonlocal active, maximum
            with state_lock:
                active += 1
                maximum = max(maximum, active)
            entered.set()
            if not release.wait(3):
                raise AssertionError("Test request was not released")
            with state_lock:
                active -= 1
            return self.response()

        self.session.get.side_effect = request
        workers = [threading.Thread(target=lambda: results.append(self.client.get_json("https://example.test"))) for _ in range(4)]
        try:
            for worker in workers:
                worker.start()
            self.assertTrue(entered.wait(2))
        finally:
            release.set()
            for worker in workers:
                worker.join(3)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(maximum, 1)
        self.assertEqual(len(results), 4)

    def test_close_is_idempotent_and_rejects_new_requests(self):
        self.client.close()
        self.client.close()
        self.session.close.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            self.client.get_json("https://example.test")
        self.session.get.assert_not_called()

    def test_close_does_not_wait_for_active_request(self):
        entered, release, closed = threading.Event(), threading.Event(), threading.Event()
        errors = []

        def request(*_args, **_kwargs):
            entered.set()
            if not release.wait(3):
                raise AssertionError("Test request was not released")
            return self.response()

        def fetch():
            try:
                self.client.get_json("https://example.test")
            except RuntimeError as error:
                errors.append(str(error))

        self.session.get.side_effect = request
        worker = threading.Thread(target=fetch)
        worker.start()
        closer = threading.Thread(target=lambda: (self.client.close(), closed.set()))
        try:
            self.assertTrue(entered.wait(2))
            closer.start()
            self.assertTrue(closed.wait(1))
            self.session.close.assert_not_called()
        finally:
            release.set()
            worker.join(3)
            if closer.ident is not None:
                closer.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, ["HTTP client is closed"])
        self.session.close.assert_called_once()

    def test_close_interrupts_retry_backoff(self):
        entered = threading.Event()
        errors = []

        def fail(*_args, **_kwargs):
            entered.set()
            raise requests.Timeout("synthetic-private-token")

        def fetch():
            try:
                self.client.get_json("https://example.test", backoff_sec=60)
            except RuntimeError as error:
                errors.append(str(error))

        self.session.get.side_effect = fail
        with self.assertLogs("http", level="WARNING"):
            worker = threading.Thread(target=fetch)
            worker.start()
            self.assertTrue(entered.wait(2))
            self.client.close()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, ["HTTP client is closed"])
        self.session.get.assert_called_once()

    def test_invalid_retry_parameters_fail_before_network(self):
        for options in ({"retries": -1}, {"retries": True}, {"timeout": 0}, {"timeout": float("inf")}, {"backoff_sec": -1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.client.get_json("https://example.test", **options)
        self.session.get.assert_not_called()
