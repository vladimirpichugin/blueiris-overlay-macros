import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import sensor_macros

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "sensors"


class SensorCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = self.root / "private-settings.json"
        self.readings = self.root / "readings.sample.json"
        self.settings.write_bytes((EXAMPLES / "settings.sample.json").read_bytes())
        self.readings.write_bytes((EXAMPLES / "readings.sample.json").read_bytes())

    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(ROOT / "app.py"), "--sensors", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_isolated_demo(self):
        process = self.invoke("--demo")
        self.assertEqual(process.returncode, 0)
        data = json.loads(process.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["preview"]["overview.txt"], "Gate Closed | UPS 98%")
        self.assertFalse((self.root / "macros").exists())

    def test_sample_config_and_source_failure_exit_codes(self):
        process = self.invoke("--config", str(self.settings))
        self.assertEqual(process.returncode, 0)
        self.assertEqual(
            json.loads(process.stdout),
            {"ok": True, "outputs": {"entrance.txt": "ok", "power.txt": "ok"}},
        )
        self.assertNotIn("Closed", process.stdout)
        output = self.root / "macros" / "entrance.txt"
        self.assertEqual(output.read_text(encoding="utf-8"), "Gate Closed | Outside 18.5 C")
        self.readings.unlink()
        process = self.invoke("--config", str(self.settings))
        self.assertEqual(process.returncode, 1)
        self.assertEqual(json.loads(process.stdout)["outputs"]["entrance.txt"], "unavailable")
        self.assertEqual(output.read_text(encoding="utf-8"), "NO DATA")

    def test_read_only_validation_and_missing_bearer(self):
        config = {
            "source": "https://example.test/data",
            "timestamp_field": "observed",
            "bearer_env": "SENSOR_TEST_TOKEN",
            "outputs": {"ups.txt": "{charge}"},
        }
        self.settings.write_text(json.dumps(config), encoding="utf-8-sig")
        with patch("sensor_macros.build_opener") as opener:
            self.assertEqual(sensor_macros.load_config(self.settings), config)
            self.assertFalse((self.root / "macros").exists())
            with patch.dict("os.environ", {"SENSOR_TEST_TOKEN": ""}):
                report = sensor_macros.run_once(self.settings)
            opener.assert_not_called()
        self.assertEqual(report["outputs"]["ups.txt"], "unavailable")
        self.assertNotIn("SENSOR_TEST_TOKEN", json.dumps(report))

    def test_invalid_config_and_unusable_output_are_redacted(self):
        self.settings.write_text('{"private":', encoding="utf-8")
        for action in (sensor_macros.load_config, sensor_macros.run_once):
            with self.assertRaises(ValueError) as error:
                action(self.settings)
            self.assertNotIn("private", str(error.exception))
        process = self.invoke("--config", str(self.settings))
        self.assertEqual(process.returncode, 2)
        self.assertFalse(json.loads(process.stdout)["ok"])
        self.assertNotIn("private", process.stdout + process.stderr)
        self.settings.write_bytes((EXAMPLES / "settings.sample.json").read_bytes())
        (self.root / "macros").write_bytes(b"existing file")
        with self.assertRaises(ValueError) as error:
            sensor_macros.run_once(self.settings)
        self.assertNotIn(str(self.root), str(error.exception))
        self.assertEqual((self.root / "macros").read_bytes(), b"existing file")

    def test_polling_refreshes_without_reloading_and_stops_cleanly(self):
        with (
            patch("sensor_macros.time.sleep", side_effect=[None, KeyboardInterrupt]) as sleep,
            patch("sensor_macros.load_config", wraps=sensor_macros.load_config) as load,
            redirect_stdout(io.StringIO()) as output,
        ):
            code = sensor_macros.main(["--config", str(self.settings), "--interval", "15"])
        self.assertEqual(code, 0)
        load.assert_called_once_with(self.settings)
        self.assertEqual([call.args for call in sleep.call_args_list], [(15,), (15,)])
        self.assertEqual(
            [json.loads(s)["ok"] for s in output.getvalue().splitlines()], [True, True]
        )

    def test_utf8_source_and_explicit_utc(self):
        self.assertEqual(sensor_macros.timestamp("1970-01-01T00:01:00Z"), 60)
        self.assertEqual(sensor_macros.timestamp("1970-01-01T03:01:00+03:00"), 60)
        with self.assertRaises(ValueError):
            sensor_macros.timestamp("1970-01-01T00:01:00")
        self.readings.write_text(
            '{"gate":{"state":"Закрыто"},"weather":{"temp_c":-3}}', encoding="utf-8-sig"
        )
        report = sensor_macros.run_once(self.settings)
        self.assertEqual(report["outputs"]["entrance.txt"], "ok")
        self.assertEqual(
            (self.root / "macros" / "entrance.txt").read_text(encoding="utf-8"),
            "Gate Закрыто | Outside -3 C",
        )
