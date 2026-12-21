"""Exercise sensor actions in a real Tk session with disposable local data."""

import json
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from ui_sensors import Sensors


class SensorPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()
        cls.addClassCleanup(cls.root.destroy)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "sensor settings.json"
        self.path.write_text(
            json.dumps({"source": "readings.json", "outputs": {"door.txt": "Door {state}"}})
        )
        self.readings = self.folder / "readings.json"
        self.readings.write_text('{"state":"Open"}')
        self.output = self.folder / "macros" / "door.txt"
        self.panel = Sensors(self.root)
        self.addCleanup(self.panel.destroy)
        self.addCleanup(self.panel.close)
        self.panel.file.insert(0, str(self.path))
        prompt = patch("ui_sensors.messagebox.askyesno", return_value=True)
        self.confirm = prompt.start()
        self.addCleanup(prompt.stop)

    def wait(self):
        deadline = time.monotonic() + 4
        while self.panel.pending and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.005)
        self.assertFalse(self.panel.pending)

    def test_isolated_demo_and_cancel(self):
        panel = self.panel
        panel.demo.invoke()
        self.wait()
        self.assertIn("Gate Closed", panel.text.get("1.0", "end"))
        self.confirm.return_value = False
        panel.once.invoke()
        self.confirm.assert_called_once()
        self.assertFalse(self.output.parent.exists())

    def test_single_refresh_without_weather(self):
        panel = self.panel
        panel.once.invoke()
        self.assertTrue(panel.file.instate(["disabled"]))
        self.wait()
        self.assertEqual(self.output.read_text(), "Door Open")
        self.assertNotIn("Door Open", panel.text.get("1.0", "end"))
        self.assertTrue(panel.demo.instate(["!disabled"]))
        self.assertFalse((self.folder / "weather.txt").exists())

    def test_timer_reuses_approved_config_and_stops(self):
        panel = self.panel
        panel.interval.delete(0, "end")
        panel.interval.insert(0, "0")
        panel.auto.invoke()
        self.assertFalse(panel.pending)
        self.confirm.assert_not_called()
        panel.interval.delete(0, "end")
        panel.interval.insert(0, "1")
        panel.auto.invoke()
        self.wait()
        self.assertIsNotNone(panel.timer)
        self.path.write_text("changed")
        self.readings.write_text('{"state":"Closed"}')
        deadline = time.monotonic() + 4
        while self.output.read_text() != "Door Closed" and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.wait()
        self.assertEqual(self.output.read_text(), "Door Closed")
        panel.auto.invoke()
        self.assertIsNone(panel.timer)
        self.assertIsNone(panel.sensor_config)
        self.assertTrue(panel.file.instate(["!disabled"]))

    def test_error_stops_polling_and_hides_input(self):
        panel = self.panel
        self.path.write_text("sensitive-example")
        panel.auto.invoke()
        self.wait()
        self.assertIsNone(panel.timer)
        self.assertEqual(panel.delay, 0)
        self.assertIn("Update failed", panel.status.cget("text"))
        self.assertNotIn("sensitive-example", panel.text.get("1.0", "end"))
