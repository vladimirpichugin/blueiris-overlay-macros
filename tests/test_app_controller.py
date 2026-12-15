import os
import tempfile
import threading
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, call, patch

from app_controller import AppController
from app_info import APP_INFO
from jsonio import atomic_write_json
from logging_setup import redact
from models import DEFAULT_API_URL, AppConfig, ProviderConfig, RemoteSettings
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
        self.assertEqual(snapshot["app"], APP_INFO)
        self.assertEqual(set(snapshot["app"]), {"version", "author", "email", "repository"})
        snapshot["app"]["repository"] = "https://other.example/"
        self.assertNotEqual(snapshot["app"], controller.api_get_state()["app"])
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
        self.assertIn("HTTP or HTTPS", state["last_error"])
        self.assertFalse(state["remote_enabled"])
        self.assertFalse(self.paths.settings_file.exists())

    def test_invalid_coordinates_show_instructions_without_echoing_input(self):
        controller = self.controller()
        with self.assertLogs("app_controller") as logs:
            lat = controller.api_skip_remote_and_save_owm("key", 91.25, 1, 5)
            lon = controller.api_skip_remote_and_save_owm("key", 10, 181.25, 5)
        self.assertIn("latitude", lat["last_error"])
        self.assertIn("longitude", lon["last_error"])
        messages = lat["last_error"] + lon["last_error"] + "\n".join(logs.output)
        self.assertNotIn("91.25", messages)
        self.assertNotIn("181.25", messages)

    def test_bad_provider_name_is_not_echoed_in_diagnostics(self):
        controller = self.controller()
        controller._save_remote_settings(RemoteSettings(True, "https://config.example/", "token"))
        raw = self.config().to_dict()
        raw["providers"]["private-response-data"] = raw["providers"].pop("openweathermap")
        self.http.get_json.return_value = raw
        with self.assertLogs("app_controller") as logs:
            self.assertFalse(controller.update_config())
        error = controller.api_get_state()["last_error"]
        self.assertIn("Unsupported weather provider", error)
        self.assertNotIn("private-response-data", error + "\n".join(logs.output))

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

    def test_leaving_managed_mode_never_uses_server_url_for_personal_key(self):
        controller = self.controller()
        controller._save_remote_settings(RemoteSettings(True, "https://config.example/", "token"))
        managed = self.config()
        managed.providers["openweathermap"].api_url = "https://managed.example/{api_key}"
        controller._save_config(managed)
        state = controller.api_skip_remote_and_save_owm("personal-key", 1, 2, 5)
        self.assertEqual(state["last_error"], "")
        self.assertFalse(state["remote_enabled"])
        self.assertEqual(state["config"]["providers"]["openweathermap"]["api_url"], DEFAULT_API_URL)
        self.http.get_json.assert_called_once_with(
            DEFAULT_API_URL.format(lat=1.0, lon=2.0, api_key="personal-key")
        )

    def test_saving_local_settings_preserves_manual_url_template(self):
        controller = self.controller()
        local = self.config()
        template = "https://local.example/weather/{api_key}"
        local.providers["openweathermap"].api_url = template
        controller._save_config(local)
        state = controller.api_skip_remote_and_save_owm("new-key", 1, 2, 5)
        self.assertEqual(state["config"]["providers"]["openweathermap"]["api_url"], template)
        self.http.get_json.assert_called_once_with("https://local.example/weather/new-key")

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

    def test_open_accepts_only_known_actions_and_fixed_links(self):
        controller = self.controller()
        controller.api_get_state()["app"]["repository"] = "https://other.example/"
        with patch("app_controller._launch") as launch, patch("app_controller._open_path") as path:
            for value in ("https://other.example/", "mailto:x@example.com", "../file", {}, None):
                with self.subTest(value=value), self.assertLogs("app_controller"):
                    self.assertTrue(controller.api_open(value)["last_error"])
            path.assert_not_called()
            launch.assert_not_called()
            for action in ("log", "logs", "email", "repository"):
                self.assertEqual(controller.api_open(action)["last_error"], "")
        self.assertEqual(path.call_args_list, [
            call(self.paths.logs_dir / "app.log"), call(self.paths.logs_dir)
        ])
        self.assertEqual(launch.call_args_list, [
            call("mailto:vladimir@pichug.in"),
            call("https://github.com/vladimirpichugin/blueiris-overlay-macros"),
        ])

    def test_debug_messages_cover_sync_and_forecast_without_private_values(self):
        controller = self.controller()
        remote = RemoteSettings(True, "https://config.example/private", "remote-secret")
        controller._save_remote_settings(remote)
        controller.remote = Mock()
        controller.remote.fetch.return_value = self.config()
        with self.assertLogs("app_controller", level="DEBUG") as logs:
            self.assertTrue(controller.update_config())
            self.assertTrue(controller.update_weather())
            self.assertFalse(controller.update_config())
            self.assertFalse(controller.update_weather())
        text = "\n".join(logs.output)
        for stage in ("fetching remote settings", "fetching forecast", "saving overlay", "skipped"):
            self.assertIn(stage, text)
        for value in (remote.url, remote.auth_header, "test-key", "55.75", "37.62"):
            self.assertNotIn(value, text)

    def test_redact_tracebacks_and_ui_messages_before_logging(self):
        controller = self.controller()
        controller._save_remote_settings(RemoteSettings(True, "https://config.example/", "auth-123"))

        def fail(_cfg):
            try:
                raise ValueError("sensitive underlying response")
            except ValueError as cause:
                raise RuntimeError(
                    "HTTP 403 test-key 55.75 37.62 auth-123 https://example.test/?appid=other-key"
                ) from cause

        controller.weather.fetch_forecast = fail
        controller.remote.fetch = fail
        with self.assertLogs("app_controller", level="DEBUG") as logs:
            self.assertFalse(controller.update_config())
            self.assertFalse(controller.update_weather())
        records = "\n".join(logs.output)
        error = controller.api_get_state()["last_error"]
        self.assertIn("Traceback", records)
        self.assertIn("in fail", records)
        self.assertNotIn("Traceback", error)
        for message in (records, error):
            self.assertIn("HTTP 403", message)
            for raw in ("sensitive underlying", "test-key", "auth-123", "55.75", "37.62", "other-key"):
                self.assertNotIn(raw, message)

    def test_save_failure_hides_pending_credentials(self):
        controller = self.controller()
        with self.assertLogs("app_controller") as logs:
            with patch.object(
                controller, "_save_remote_settings", side_effect=RuntimeError("Failed new-credential")
            ):
                remote = controller.api_save_remote("https://example.test", "new-credential")
            with patch.object(
                controller, "_save_local_config", side_effect=RuntimeError("Failed new%2Fcredential")
            ):
                local = controller.api_skip_remote_and_save_owm("new/credential", 1, 2, 3)
        self.assertNotIn("credential", remote["last_error"] + local["last_error"])
        self.assertNotIn("credential", "\n".join(logs.output))

    def test_file_permission_error_keeps_sanitized_path_in_log_only(self):
        controller = self.controller()
        error = PermissionError(13, "Permission denied", str(self.paths.config_file))
        with self.assertLogs("app_controller", level="WARNING") as logs:
            with patch("app_controller.atomic_write_json_pair", side_effect=error):
                state = controller.api_skip_remote_and_save_owm("new-key", 0, 0, 2)
        self.assertIn("Access denied", state["last_error"])
        self.assertNotIn(str(self.paths.base_dir), state["last_error"])
        self.assertIn(redact(str(error)), "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
