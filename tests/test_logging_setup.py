import logging
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from logging_setup import Journal, redact, setup_logging


class JournalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.path = self.directory / "app.log"

    def test_revision_and_debug_are_scoped_to_application_loggers(self):
        root = logging.getLogger()
        app = logging.getLogger("app")
        http = logging.getLogger("http")
        third_party = logging.getLogger("urllib3.connectionpool")
        targets = [root, app, http, third_party, logging.getLogger("requests")]
        before = [(log.level, log.propagate, log.handlers[:]) for log in targets]
        with setup_logging(self.directory) as journal:
            initial = journal.snapshot()
            self.assertEqual(initial["entries"], [])
            self.assertFalse(initial["debug"])
            self.assertTrue(initial["path"].endswith("app.log"))
            app.debug("disabled message")
            self.assertEqual(
                journal.snapshot(initial["revision"]), {"revision": initial["revision"]}
            )
            journal.set_debug(True)
            self.assertTrue(journal.snapshot(initial["revision"])["debug"])
            self.assertEqual(root.level, before[0][0])
            self.assertEqual(third_party.level, before[3][0])
            self.assertEqual(logging.getLogger("requests").level, before[4][0])
            http.debug("retry")
            logging.getLogger("scheduler").warning("delay")
            logging.getLogger("frontend").error("page failure")
            journal.set_debug(False)
            app.debug("disabled message")
            logging.getLogger("ui_webview").info("closed")
            view = journal.snapshot()
            self.assertEqual(
                [e["level"] for e in view["entries"]], ["DEBUG", "WARNING", "ERROR", "INFO"]
            )
            self.assertIn("page failure", view["last_error"])
            view["entries"][0]["text"] = "modified"
            self.assertIn("retry", journal.snapshot()["entries"][0]["text"])
        self.assertNotIn("disabled message", self.path.read_text(encoding="utf-8"))
        self.assertEqual(before, [(log.level, log.propagate, log.handlers[:]) for log in targets])

    def test_sensitive_data_is_removed_from_nested_errors_memory_and_disk(self):
        log = logging.getLogger("scheduler")
        url = "https://private.example.test/part?lat=13.852&lon=-5.4&appid=private-key"
        header = {"Authorization": "Bearer private-token"}
        filename = r"C:\Users\private-profile\macro.txt"
        with setup_logging(self.directory, debug=True) as journal:
            try:
                try:
                    raise ValueError(url)
                except ValueError as cause:
                    raise RuntimeError(header) from cause
            except RuntimeError:
                log.exception("Job failed for %r", filename)
            view = journal.snapshot()
            self.assertEqual(len(view["entries"]), 1)
            self.assertEqual(view["last_error"], view["entries"][0]["text"])
        with setup_logging(self.directory) as journal:
            restored = journal.snapshot()
        self.assertEqual(restored["entries"], view["entries"])
        self.assertEqual(restored["last_error"], view["last_error"])
        for text in [str(view), self.path.read_text(encoding="utf-8"), str(restored)]:
            for value in ("private-", "private.example", "13.852", "-5.4"):
                self.assertNotIn(value, text)
            self.assertIn("Job failed", text)
            self.assertIn("ValueError", text)
            self.assertIn("RuntimeError", text)
            self.assertIn("Traceback", text)

    def test_redact_credential_and_request_forms(self):
        for text in (
            "https://hidden.server.test/secret?other=value",
            r"https:\/\/hidden.host.test\/path",
            "https%3A%2F%2Fhidden.host",
            "GET /weather?freeform=hidden HTTP/1.1",
            "GET /hidden/53.0304/36.243 HTTP/1.1",
            "//hidden.example.com/",
            "Authorization: Basic hidden",
            "Auth: custom hidden value",
            'headers={"Auth": "hidden"}',
            r"headers={\"X-API-Key\": \"hidden\"}",
            "auth_header='hidden value'",
            "API key = hidden",
            "appid=hidden",
            "token: hidden",
            "accessToken = hidden",
            "Bearer hidden",
            "query={'id': 'hidden'}",
            "latitude=hidden",
            "lon: hidden",
            "C:/Users/hidden/logs/app.log",
            "C:/Users/O'hidden/logs/app.log",
            "/home/hidden/overlay",
            "/Users/hidden/overlay",
        ):
            with self.subTest(text=text):
                self.assertNotIn("hidden", redact(text))
        self.assertNotIn("13.852", redact("coordinates (13.852, -5.4)"))
        self.assertNotIn("abcdef", redact("secret abcdef0123456789abcdef0123456789"))
        self.assertEqual(redact("HTTP 401 (attempt 1/3)"), "HTTP 401 (attempt 1/3)")

    def test_legacy_and_rotated_history_serve_only_the_latest_400_records(self):
        self.path.with_name("app.log.2").write_text(
            "2025-01-01 10:00:00 INFO app: oldest\n", encoding="utf-8"
        )
        self.path.with_name("app.log.1").write_text(
            "2025-01-02 10:00:00 ERROR app: prior\nTraceback\nAuth: hidden\n",
            encoding="utf-8",
        )
        self.path.write_text("2025-01-03 10:00:00 INFO app: current\n", encoding="utf-8")
        with setup_logging(self.directory) as journal:
            initial = journal.snapshot()
            self.assertEqual(len(initial["entries"]), 3)
            self.assertIn("oldest", initial["entries"][0]["text"])
            self.assertIn("Traceback", initial["last_error"])
            self.assertNotIn("hidden", str(initial))
            log = logging.getLogger("app_controller")
            for index in range(410):
                log.info("update #%d", index)
            view = journal.snapshot()
            self.assertEqual(len(view["entries"]), 400)
            self.assertIn("update #10", view["entries"][0]["text"])
        with setup_logging(self.directory) as journal:
            self.assertEqual(journal.snapshot()["entries"], view["entries"])

    def test_rotation_keeps_five_backups(self):
        with setup_logging(self.directory) as journal:
            self.assertEqual(journal._disk.maxBytes, 2_000_000)
            self.assertEqual(journal._disk.backupCount, 5)
            journal._disk.maxBytes = 100
            for index in range(8):
                logging.getLogger("remote_config").info("rotation #%d", index)
        self.assertTrue((self.directory / "app.log.5").exists())
        self.assertFalse((self.directory / "app.log.6").exists())
        with setup_logging(self.directory) as journal:
            entries = journal.snapshot()["entries"]
        self.assertEqual(len(entries), 6)
        self.assertIn("rotation #7", entries[-1]["text"])

    def test_directory_and_write_failures_leave_the_journal_operational(self):
        log = logging.getLogger("app")
        invalid = self.directory / "file"
        invalid.touch()
        with setup_logging(invalid) as journal:
            self.assertEqual(journal.snapshot()["path"], "")
            self.assertIn("memory", journal.snapshot()["last_error"])
            log.warning("still alive")
            self.assertIn("still alive", journal.snapshot()["entries"][-1]["text"])
        with setup_logging(self.directory) as journal:
            with patch.object(journal._disk, "shouldRollover", side_effect=OSError("private")):
                log.info("first")
            log.critical("second")
            view = journal.snapshot()
            self.assertEqual(view["path"], "")
            self.assertEqual([e["level"] for e in view["entries"]], ["INFO", "ERROR", "CRITICAL"])
            self.assertNotIn("private", str(view))
            self.assertIn("second", view["last_error"])

    def test_concurrent_logging_and_snapshots(self):
        log = logging.getLogger("weather_service")
        with setup_logging(self.directory, debug=True) as journal:

            def work(i):
                log.debug("weather update %d", i)
                return journal.snapshot()["revision"]

            with ThreadPoolExecutor(max_workers=4) as pool:
                revisions = list(pool.map(work, range(60)))
            self.assertEqual(max(revisions), 60)
            self.assertEqual(len(journal.snapshot()["entries"]), 60)

    def test_unattached_journal_has_no_disk_or_global_effects(self):
        logger = logging.getLogger("scheduler")
        before = logger.level
        journal = Journal()
        self.addCleanup(journal.close)
        journal.set_debug(True)
        self.assertEqual(journal.snapshot()["path"], "")
        self.assertEqual(logger.level, before)
