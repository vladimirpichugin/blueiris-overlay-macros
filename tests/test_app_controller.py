import tempfile
import threading
import unittest
import os
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from app_controller import AppController
from jsonio import atomic_write_json
from models import AppConfig, ProviderConfig, RemoteSettings
from paths import AppPaths


FORECAST = {
    "weather": [{"description": "clear"}],
    "main": {"temp": 12.4, "feels_like": 10.6},
}


class ControllerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.paths = AppPaths(
            app_dir=root, bundle_dir=root, base_dir=root,
            config_file=root / "config.json", settings_file=root / "settings.json",
            weather_file=root / "weather.txt", logs_dir=root / "logs",
            resources_dir=root / "resources",
        )
        self.http = Mock()
        self.http.get_json.return_value = deepcopy(FORECAST)
        self.scheduler = Mock()

    def config(self):
        cfg = AppConfig.default_local()
        cfg.latitude = 55.75
        cfg.longitude = 37.62
        cfg.providers["openweathermap"].api_key = "test-key"
        return cfg

    def controller(self, *, ready=True):
        if ready:
            atomic_write_json(self.paths.config_file, self.config().to_dict())
        controller = AppController(self.paths, self.http, self.scheduler)
        self.addCleanup(controller.close)
        return controller

    def test_corrupt_config_is_preserved_and_reported(self):
        original = '{"providers": broken}'
        self.paths.config_file.write_text(original, encoding="utf-8")
        controller = self.controller(ready=False)
        self.assertEqual(self.paths.config_file.read_text(encoding="utf-8"), original)
        self.assertTrue(controller.api_get_state()["first_run"])
        self.assertIn("config.json", controller.api_get_state()["last_error"])

    def test_empty_config_object_is_not_replaced(self):
        self.paths.config_file.write_text("{}", encoding="utf-8")
        controller = self.controller(ready=False)
        self.assertEqual(self.paths.config_file.read_text(encoding="utf-8"), "{}")
        self.assertTrue(controller.api_get_state()["first_run"])

    def test_bad_settings_do_not_crash_or_get_replaced(self):
        self.paths.settings_file.write_text("[]", encoding="utf-8")
        controller = self.controller()
        self.assertIn("settings.json", controller.api_get_state()["last_error"])
        self.assertEqual(self.paths.settings_file.read_text(encoding="utf-8"), "[]")

    def test_missing_api_key_requires_setup(self):
        controller = self.controller(ready=False)
        self.assertTrue(controller.api_get_state()["first_run"])

    def test_existing_weather_text_is_shown_before_network_request(self):
        self.paths.weather_file.write_text("Last known weather", encoding="utf-8")
        controller = self.controller()
        self.assertEqual(controller.api_get_state()["weather_text"], "Last known weather")
        self.http.get_json.assert_not_called()

    def test_weather_failure_preserves_last_success(self):
        controller = self.controller()
        self.assertTrue(controller.update_weather())
        original = self.paths.weather_file.read_bytes()
        self.http.get_json.return_value = {"main": {"temp": 20}}
        self.assertFalse(controller.update_weather(force=True))
        self.assertEqual(self.paths.weather_file.read_bytes(), original)
        self.assertTrue(controller.api_get_state()["last_error"])

    def test_successful_weather_does_not_hide_remote_failure(self):
        controller = self.controller()
        controller._save_remote_settings(RemoteSettings(True, "https://example.test/config", "token"))
        controller.remote = Mock()
        controller.remote.fetch.side_effect = RuntimeError("HTTP 401")
        self.assertFalse(controller.update_config())
        self.assertTrue(controller.update_weather())
        self.assertIn("HTTP 401", controller.api_get_state()["last_error"])

    def test_state_is_a_detached_snapshot(self):
        controller = self.controller()
        snapshot = controller.api_get_state()
        snapshot["config"]["providers"]["openweathermap"]["api_key"] = "changed"
        self.assertEqual(controller.api_get_state()["config"]["providers"]["openweathermap"]["api_key"], "test-key")

    def test_invalid_save_does_not_change_config_or_mode(self):
        controller = self.controller()
        before = self.paths.config_file.read_bytes()
        for lat, lon, interval in [(None, 0, 5), (91, 0, 5), (0, float("nan"), 5), (0, 0, 1.5), (0, 0, 0)]:
            with self.subTest(lat=lat, lon=lon, interval=interval):
                state = controller.api_skip_remote_and_save_owm("key", lat, lon, interval)
                self.assertTrue(state["last_error"])
                self.assertEqual(self.paths.config_file.read_bytes(), before)
                self.assertFalse(self.paths.settings_file.exists())
        self.http.get_json.assert_not_called()

    def test_invalid_remote_save_does_not_disable_working_mode(self):
        controller = self.controller()
        state = controller.api_save_remote("file:///etc/config", "token")
        self.assertTrue(state["last_error"])
        self.assertFalse(state["remote_enabled"])
        self.assertFalse(self.paths.settings_file.exists())

    def test_local_save_selects_owm_and_preserves_output_path(self):
        atomic_write_json(self.paths.settings_file, {"weather_txt": "custom/overlay.txt"})
        controller = self.controller()
        controller._cfg.providers = {
            "other": ProviderConfig(enabled=True, api_url="https://example.test/weather"),
            **controller._cfg.providers,
        }
        state = controller.api_skip_remote_and_save_owm("new-key", 0, 0, 2)
        self.assertFalse(state["first_run"])
        self.assertFalse(state["remote_enabled"])
        self.assertFalse(state["config"]["providers"]["other"]["enabled"])
        self.assertTrue(state["config"]["providers"]["openweathermap"]["enabled"])
        self.assertEqual(state["last_error"], "")
        self.assertTrue((self.paths.base_dir / "custom/overlay.txt").is_file())

    def test_write_failure_does_not_mutate_active_config(self):
        controller = self.controller()
        original = controller.api_get_state()["config"]
        with patch("app_controller.atomic_write_json_pair", side_effect=PermissionError("read only")):
            state = controller.api_skip_remote_and_save_owm("new-key", 0, 0, 2)
        self.assertEqual(state["config"], original)
        self.assertIn("Access denied", state["last_error"])

    def test_second_file_failure_rolls_back_disk_and_memory(self):
        controller = self.controller()
        controller._save_remote_settings(RemoteSettings(True, "https://example.test/config", "token"))
        before_config = self.paths.config_file.read_bytes()
        before_settings = self.paths.settings_file.read_bytes()
        replace = os.replace

        def fail_settings(source, destination):
            if Path(destination) == self.paths.settings_file:
                raise PermissionError("settings locked")
            return replace(source, destination)

        with patch("jsonio.os.replace", side_effect=fail_settings):
            state = controller.api_skip_remote_and_save_owm("new-key", 0, 0, 2)
        self.assertIn("Access denied", state["last_error"])
        self.assertTrue(state["remote_enabled"])
        self.assertEqual(state["config"]["latitude"], 55.75)
        self.assertEqual(self.paths.config_file.read_bytes(), before_config)
        self.assertEqual(self.paths.settings_file.read_bytes(), before_settings)
        self.http.get_json.assert_not_called()

    def blocked_request(self, controller):
        entered, release = threading.Event(), threading.Event()

        def fetch(_cfg):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("Test timed out")
            return deepcopy(FORECAST), "openweathermap"

        controller.weather.fetch_forecast = fetch
        worker = threading.Thread(target=controller.update_weather)
        worker.start()
        self.addCleanup(lambda: worker.join(3))
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(2))
        return worker, release

    def test_response_from_previous_config_cannot_overwrite_weather(self):
        controller = self.controller()
        worker, release = self.blocked_request(controller)
        new_config = self.config()
        new_config.text = "Updated: {temp}"
        controller._save_config(new_config)
        release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.paths.weather_file.exists())
        self.assertEqual(controller.api_get_state()["weather_text"], "")

    def test_shutdown_prevents_in_flight_response_from_writing(self):
        controller = self.controller()
        worker, release = self.blocked_request(controller)
        controller.close()
        release.set()
        worker.join(2)
        self.assertFalse(self.paths.weather_file.exists())
        self.http.close.assert_called_once()
        self.scheduler.stop.assert_called_once()

    def test_old_remote_response_cannot_reenable_remote_after_local_save(self):
        controller = self.controller()
        controller._save_remote_settings(RemoteSettings(True, "https://example.test/config", "token"))
        fetched = self.config()
        fetched.version = "remote"

        def switch_mode(_remote):
            controller._save_remote_settings(RemoteSettings())
            return fetched

        controller.remote = Mock()
        controller.remote.fetch.side_effect = switch_mode
        self.assertFalse(controller.update_config())
        self.assertEqual(controller.api_get_state()["config_version"], "local")

    def test_weather_cooldown_uses_monotonic_time_and_accepts_initial_zero(self):
        controller = self.controller()
        with patch("app_controller.time.monotonic", side_effect=[0.0, 1.0, 6.0]):
            self.assertTrue(controller.update_weather())
            self.assertFalse(controller.update_weather())
            self.assertTrue(controller.update_weather())
        self.assertEqual(self.http.get_json.call_count, 2)

    def test_start_returns_while_initial_request_is_in_flight(self):
        controller = self.controller()
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()

        def bootstrap():
            entered.set()
            release.wait(3)
            finished.set()

        controller._bootstrap = bootstrap
        self.addCleanup(release.set)
        controller.start()
        self.assertTrue(entered.wait(2))
        self.assertFalse(finished.is_set())
        controller.start()
        release.set()
        self.assertTrue(finished.wait(2))

    def test_bootstrap_fetches_remote_even_without_valid_cached_config(self):
        controller = self.controller(ready=False)
        controller._save_remote_settings(RemoteSettings(True, "https://example.test/config", "token"))
        controller.remote = Mock()
        controller.remote.fetch.return_value = self.config()
        controller._bootstrap()
        controller.remote.fetch.assert_called_once()
        self.assertTrue(self.paths.weather_file.exists())
        self.assertFalse(controller.api_get_state()["first_run"])

    def test_missing_file_open_reports_error(self):
        state = self.controller().api_open("weather")
        self.assertIn("Refresh the weather", state["last_error"])
        self.assertNotIn(str(self.paths.weather_file), state["last_error"])

    def test_file_permission_error_keeps_full_path_in_log_only(self):
        controller = self.controller()
        error = PermissionError(13, "Permission denied", str(self.paths.config_file))
        with self.assertLogs("app_controller", level="WARNING") as logs:
            with patch("app_controller.atomic_write_json_pair", side_effect=error):
                state = controller.api_skip_remote_and_save_owm("new-key", 0, 0, 2)
        self.assertIn("Access denied", state["last_error"])
        self.assertNotIn(str(self.paths.base_dir), state["last_error"])
        self.assertIn(repr(str(self.paths.config_file)), "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
