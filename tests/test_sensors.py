import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sensor_macros


class SensorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source.json"
        self.source.write_text('{"ups":{"charge":0},"gate":false}', encoding="utf-8")
        self.target = self.root / "macros" / "ups.txt"
        self.config = {
            "source": "source.json",
            "outputs": {"ups.txt": "UPS {ups.charge}%", "gate.txt": "{gate}"},
        }

    def test_update(self):
        self.assertTrue(sensor_macros.publish(self.config, self.root)["ok"])
        self.assertEqual(self.target.read_text(), "UPS 0%")
        self.source.write_text('{"ups":{"charge":50}}')
        result = sensor_macros.publish(self.config, self.root)
        self.assertEqual(result["outputs"], {"gate.txt": "missing", "ups.txt": "ok"})
        self.assertEqual(self.target.read_text(), "UPS 50%")
        self.assertEqual((self.target.parent / "gate.txt").read_text(), "NO DATA")

    def test_stale_and_unavailable(self):
        os.utime(self.source, (1, 1))
        self.assertFalse(sensor_macros.publish(self.config, self.root)["ok"])
        self.assertEqual(self.target.read_text(), "STALE")
        self.source.write_text("broken")
        self.assertFalse(sensor_macros.publish(self.config, self.root)["ok"])
        self.assertEqual(self.target.read_text(), "NO DATA")

    @patch("sensor_macros.time.time", return_value=1000)
    @patch("sensor_macros.build_opener")
    def test_remote_timestamp(self, opener, now):
        self.config.update(source="https://example.test/data", timestamp_field="date")
        for date, expected in [("1970-01-01T00:16:39Z", "ok"), (1031, "stale"), (0, "stale")]:
            payload = json.dumps({"date": date, "ups": {"charge": 60}}).encode()
            opener.return_value.open.return_value = io.BytesIO(payload)
            report = sensor_macros.publish(self.config, self.root)
            self.assertEqual(report["outputs"]["ups.txt"], expected)

    def test_unsafe_config(self):
        for name in ("../oops.txt", "NUL.txt", "x:secret.txt", "app.py"):
            with self.assertRaises(ValueError):
                sensor_macros.validate({"source": "demo.json", "outputs": {name: "bad"}})
        for settings in [
            {"source": "https://example.test"},
            {"source": "http://example.test", "bearer_env": "API", "timestamp_field": "ts"},
            {"source": "macros/ups.txt"},
            {"outputs": {"a.txt": "{oops!r}"}},
        ]:
            with self.assertRaises(ValueError):
                sensor_macros.publish(self.config | settings, self.root)

    def test_failed_replace_preserves_previous(self):
        sensor_macros.publish(self.config, self.root)
        before = self.target.read_bytes()
        self.source.write_text("{}")
        with patch("sensor_macros.os.replace", side_effect=PermissionError):
            report = sensor_macros.publish(self.config, self.root)
        self.assertEqual(report["outputs"]["ups.txt"], "write_error")
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(len(list(self.target.parent.iterdir())), 2)

    def test_reject_unsafe_data(self):
        for value in (None, float("inf"), "Hello\nworld", "a" * 257, [], {}):
            with self.assertRaises(ValueError):
                sensor_macros.render("{sensor}", {"sensor": value})
