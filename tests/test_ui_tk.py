"""Exercise the actual Tk widgets without network, shell actions or user data."""

import logging
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from app import _check_window
from app_controller import AppController
from app_info import APP_INFO, __version__
from logging_setup import setup_logging
from models import AppConfig
from paths import AppPaths
from ui_panels import masked_config
from ui_tk import APP, ERROR, Window

WEATHER = {"weather": [{"description": "clear sky"}], "main": {"temp": 18.1, "feels_like": 17.4}}


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tk = tk.Tk()
        cls.tk.withdraw()
        cls.addClassCleanup(cls.tk.destroy)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.paths = AppPaths.from_directory(Path(temporary.name))
        context = setup_logging(self.paths.logs_dir)
        self.journal = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.http = Mock()
        self.http.get_json.return_value = WEATHER
        self.controller = AppController(self.paths, self.http, Mock())
        self.addCleanup(self.controller.close)
        self.root = tk.Toplevel(self.tk)
        self.root.withdraw()
        self.window = Window(self.root, self.controller, self.journal)
        self.addCleanup(self.window.close)
        self.form = self.window.settings
        self.root.update()

    def fill(self, **values):
        for name, value in values.items():
            entry = self.form.entries[name]
            entry.delete(0, "end")
            entry.insert(0, value)

    def wait(self):
        deadline = time.monotonic() + 3
        while self.window.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.005)
        self.assertFalse(self.window.busy, "The worker did not report back.")

    def save_local(self):
        self.fill(key=" sample-key ", lat="0", lon="-42,5", interval="1")
        self.form.save_local.invoke()
        self.wait()

    def test_isolated_packaged_startup(self):
        logging.getLogger("app").info(APP)
        _check_window(self.window)
        self.assertEqual(self.window.page, "Diagnostics")
        self.http.get_json.assert_not_called()
        self.controller.scheduler.start.assert_not_called()

    def test_first_run_prompts_once_and_polling_preserves_edits(self):
        self.assertEqual(self.window.page, "Settings")
        self.assertEqual(self.form.title.cget("text"), "Set up your overlay")
        self.assertEqual(self.form.tabs.select(), str(self.form.local))
        self.fill(lat="42,7")
        self.controller._state.weather_text = "Background change"
        self.root.after_cancel(self.window.timer)
        self.window._tick()
        self.assertEqual(self.form.entries["lat"].get(), "42,7")
        self.form.close.invoke()
        self.assertTrue(self.window.overview.refresh.instate(["disabled"]))
        self.root.after_cancel(self.window.timer)
        self.window._tick()
        self.assertEqual(self.window.page, "Overview")
        self.window.nav["Settings"].invoke()
        self.assertEqual(self.form.entries["lat"].get(), "")

    def test_inputs_reject_invalid_values_before_writing(self):
        original = self.paths.config_file.read_bytes()
        for key, bad in (
            ("key", " "),
            ("lat", "91"),
            ("lat", "3abc"),
            ("lat", ""),
            ("lat", "NaN"),
            ("lon", "-181"),
            ("lon", "Infinity"),
            ("interval", "1.5"),
            ("interval", "0"),
            ("interval", ""),
        ):
            with self.subTest(key=key, bad=bad):
                self.fill(key="sample", lat="24", lon="43", interval="5")
                self.fill(**{key: bad})
                self.form.save_local.invoke()
                self.assertTrue(self.window.validation)
                self.assertFalse(self.window.busy)
        self.assertEqual(self.paths.config_file.read_bytes(), original)
        self.assertFalse(self.paths.settings_file.exists())
        self.http.get_json.assert_not_called()

    def test_local_save_updates_preview_and_hides_credentials(self):
        self.save_local()
        self.assertEqual(self.window.page, "Overview")
        self.assertEqual(self.window.overview.values[1].cget("text"), "Every 1 minute")
        self.assertEqual(self.window.state["config"]["longitude"], -42.5)
        self.assertEqual(self.window.state["config"]["latitude"], 0)
        self.assertEqual(
            self.paths.weather_file.read_text(encoding="utf-8"), "Clear sky, 18°C (feels like 17°C)"
        )
        self.assertEqual(
            self.window.overview.preview.caption.get("1.0", "end-1c"),
            self.paths.weather_file.read_text(encoding="utf-8"),
        )
        self.window.show("Settings")
        self.assertEqual(self.form.entries["key"].get(), "sample-key")
        self.assertTrue(self.form.entries["key"].cget("show"))
        self.assertTrue(self.form.entries["token"].cget("show"))
        preview = self.form.preview.get("1.0", "end")
        self.assertIn("[hidden]", preview)
        self.assertNotIn("sample-key", preview)
        self.assertNotIn("https:", preview)
        self.assertNotIn(
            "sensitive-example", masked_config({"nested": [{"TOKEN": "sensitive-example"}]})
        )

    def test_remote_input_and_manual_sync(self):
        self.form.tabs.select(self.form.remote)
        for url, token in (
            ("", "token"),
            ("example.com", "token"),
            ("file:///example", "token"),
            ("https://user:pass@example.com", "token"),
            ("https://example.com", ""),
            ("https://example.com", "one\ntwo"),
        ):
            self.fill(url=url, token=token)
            self.form.save_remote.invoke()
            self.assertTrue(self.window.validation)
            self.assertFalse(self.window.busy)
        self.http.get_json.assert_not_called()
        remote = AppConfig.default_local()
        remote.providers["openweathermap"].api_key = "test-key"
        remote.latitude = 35
        remote.longitude = -15
        self.http.get_json.side_effect = [remote.to_dict(), WEATHER, remote.to_dict(), WEATHER]
        self.fill(url="https://example.test/config", token=" sample-token ")
        self.form.save_remote.invoke()
        self.wait()
        self.assertEqual(self.window.page, "Overview")
        self.window.show("Settings")
        self.assertEqual(self.form.tabs.select(), str(self.form.remote))
        self.assertEqual(self.form.entries["token"].get(), "sample-token")
        self.form.tabs.select(self.form.advanced)
        self.assertFalse(self.form.sync.instate(["disabled"]))
        self.controller._last_remote_ts = None
        self.form.sync.invoke()
        self.wait()
        self.assertEqual(self.http.get_json.call_count, 4)
        self.assertFalse(self.window.state["last_error"])

    def test_delayed_action_is_serial_and_interface_stays_responsive(self):
        release = threading.Event()
        self.addCleanup(release.set)
        worker_ids = []

        def delayed():
            worker_ids.append(threading.get_ident())
            release.wait(2)
            return self.controller.api_get_state()

        self.window.run_action("Updating…", delayed)
        self.window.run_action("Updating…", delayed)
        self.assertTrue(self.form.save_local.instate(["disabled"]))
        self.assertFalse(self.form.close.invoke())
        self.window.show("Diagnostics")
        self.root.update()
        self.assertEqual(self.window.page, "Diagnostics")
        release.set()
        self.wait()
        self.assertEqual(len(worker_ids), 1)
        self.assertNotEqual(worker_ids[0], threading.get_ident())
        self.assertFalse(self.form.save_local.instate(["disabled"]))

    def test_unexpected_error_is_visible_but_no_input_is_logged(self):
        broken = Mock(side_effect=IndexError("sensitive-example"))
        self.window.run_action("Opening…", broken, "sensitive-example")
        self.wait()
        self.assertEqual(self.window.status.cget("text"), ERROR)
        error = self.journal.snapshot()["last_error"]
        self.assertIn("IndexError", error)
        self.assertIn("ui_tk.py", error)
        self.assertNotIn("sensitive-example", error)
        self.window.view_log.invoke()
        self.assertEqual(self.window.page, "Diagnostics")

    def test_about_menu_uses_fixed_targets(self):
        self.assertEqual(self.window.version.cget("text"), "Version " + __version__)
        self.assertIn(APP_INFO["author"], self.window.menu.entrycget(2, "label"))
        with (
            patch("app_controller._launch") as launch,
            patch.object(self.root, "clipboard_clear"),
            patch.object(self.root, "clipboard_append") as copy,
        ):
            for i in (4, 5, 6):
                self.window.menu.invoke(i)
                self.wait()
        copy.assert_called_once_with(APP_INFO["email"])
        self.assertEqual(
            launch.call_args_list,
            [call("mailto:" + APP_INFO["email"]), call(APP_INFO["repository"])],
        )

    def test_open_files_use_controller_targets(self):
        self.save_local()
        self.window.show("Settings")
        diagnostics = self.window.diagnostics
        with patch("app_controller._launch") as launch:
            for button in (
                self.window.overview.open_file,
                self.form.open_config,
                self.form.open_settings,
                self.form.open_logs,
            ):
                button.invoke()
                self.wait()
            self.window.show("Diagnostics")
            diagnostics.open_file.invoke()
            self.wait()
            diagnostics.open_folder.invoke()
            self.wait()
        self.assertEqual(
            launch.call_args_list,
            [
                call(str(p))
                for p in (
                    self.paths.weather_file,
                    self.paths.config_file,
                    self.paths.settings_file,
                    self.paths.logs_dir,
                    self.paths.logs_dir / "app.log",
                    self.paths.logs_dir,
                )
            ],
        )

    def test_debug_filters_preserve_whole_error_and_copy_when_hidden(self):
        logger = logging.getLogger("app")
        logger.error("Test failure\nTraceback\nAuth: hidden")
        logger.info("Started")
        self.window.show("Diagnostics")
        panel = self.window.diagnostics
        panel.debug.set(True)
        panel.set_debug()
        self.assertTrue(self.journal.snapshot()["debug"])
        panel.errors.set(True)
        panel.filter()
        panel.search.set("traceback")
        message = panel.text.get("1.0", "end-1c")
        self.assertIn("Test failure", message)
        self.assertNotIn("hidden", message)
        self.assertNotIn("Started", message)
        panel.search.set("irrelevant")
        self.assertEqual(panel.text.get("1.0", "end-1c"), "No matching entries.")
        with patch.object(self.window, "copy") as copy:
            panel.copy.invoke()
        copy.assert_called_once_with(message)

    def test_dpi_changes_keep_unsubmitted_fields_and_scale_fonts(self):
        self.fill(lat="42,7")
        for dpi in (96, 120, 125, 144, 192, 96):
            with (
                patch("ui_theme.window_dpi", return_value=dpi),
                patch("ui_theme.available_size", return_value=(3840, 2160)),
            ):
                self.window._check_display()
                self.root.update_idletasks()
                self.assertEqual(
                    self.root.minsize(), (round(640 * dpi / 96), round(480 * dpi / 96))
                )
                self.assertEqual(self.form.entries["lat"].get(), "42,7")
                self.assertEqual(
                    self.root.tk.call("font", "configure", "OverlayBody", "-size"),
                    -round(14 * dpi / 96),
                )

    def test_close_cancels_pending_callbacks(self):
        self.window.close()
        self.window.close()
        self.tk.update()
        self.http.close.assert_called_once()
