import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sensor_macros


class MultipleSourcesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.local = self.root / "gate.json"
        self.local.write_text('{"state":"Open","at":1000}', encoding="utf-8")
        self.config = {
            "sources": {
                "entry": {"source": "gate.json", "timestamp_field": "at", "max_age_seconds": 200},
                "power": {
                    "source": "https://example.test/ups",
                    "timestamp_field": "last.observed",
                    "bearer_env": "TEST_UPS",
                    "max_age_seconds": 10,
                },
                "spare": {"source": "ignored.json"},
            },
            "outputs": {
                "gate.txt": "{entry.state}",
                "power.txt": "{power.charge}%",
                "mixed.txt": "{entry.state} | {power.charge}%",
            },
        }

    def run_cycle(self, remote: bytes, now=1001):
        with (
            patch("sensor_macros.time.time", return_value=now),
            patch.dict(os.environ, {"TEST_UPS": "example-bearer"}),
            patch("sensor_macros.build_opener") as opener,
        ):
            opener.return_value.open.return_value = io.BytesIO(remote)
            report = sensor_macros.publish(self.config, self.root)
            opener.return_value.open.assert_called_once()
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "Bearer example-bearer")
            self.assertIsInstance(opener.call_args.args[0], sensor_macros.NoRedirect)
            for private in ("example.test", "example-bearer", "Open", "ignored.json"):
                self.assertNotIn(private, json.dumps(report))
            self.assertNotIn("spare", report["sources"])
            return report

    def text(self, name):
        return (self.root / "macros" / name).read_text(encoding="utf-8")

    def test_isolated_staleness_and_recovery(self):
        data = b'{"last":{"observed":1000},"charge":81}'
        self.assertTrue(self.run_cycle(data)["ok"])
        self.assertEqual(self.text("mixed.txt"), "Open | 81%")
        result = self.run_cycle(data, now=1011)
        self.assertEqual(result["sources"], {"entry": "ok", "power": "stale"})
        self.assertEqual(self.text("gate.txt"), "Open")
        self.assertEqual(self.text("mixed.txt"), "STALE")
        self.assertEqual(self.text("power.txt"), "STALE")
        self.assertTrue(self.run_cycle(data.replace(b"1000", b"1011"), now=1011)["ok"])

    def test_unavailable_source_does_not_hide_unrelated_sensor(self):
        result = self.run_cycle(b"not-json")
        self.assertEqual(result["outputs"]["power.txt"], "unavailable")
        self.assertEqual(self.text("gate.txt"), "Open")
        self.assertEqual(self.text("mixed.txt"), "NO DATA")
        self.local.unlink()
        self.run_cycle(b'{"last":{"observed":1000},"charge":61}')
        self.assertEqual(self.text("power.txt"), "61%")
        self.assertEqual(self.text("gate.txt"), "NO DATA")

    def test_invalid_configuration_prevents_all_fetches(self):
        with patch("sensor_macros.snapshot") as fetch:
            for override in [
                {"source": "extra.json"},
                {"outputs": {"x.txt": "{absent.name}"}},
                {"outputs": {"x.txt": "{entry}"}},
                {
                    "sources": {"entry": {"source": "macros/x.txt"}},
                    "outputs": {"x.txt": "{entry.name}"},
                },
                {
                    "sources": {
                        "entry": {
                            "source": "http://example.test",
                            "bearer_env": "TOKEN",
                            "timestamp_field": "date",
                        }
                    },
                    "outputs": {"x.txt": "{entry.name}"},
                },
            ]:
                with self.assertRaises(ValueError):
                    sensor_macros.publish(self.config | override, self.root)
            fetch.assert_not_called()

    def test_missing_field_only_affects_one_macro(self):
        self.config["outputs"]["other.txt"] = "{entry.absent}"
        result = self.run_cycle(b'{"last":{"observed":1000},"charge":42}')
        self.assertFalse(result["ok"])
        self.assertEqual(result["outputs"]["other.txt"], "missing")
        self.assertEqual(self.text("mixed.txt"), "Open | 42%")
