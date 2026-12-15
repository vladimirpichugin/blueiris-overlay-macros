import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from models import AppSettings
from paths import AppPaths


class AppPathsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()

    def make_paths(self):
        with patch("paths._app_dir", return_value=self.root), patch("paths._bundle_dir", return_value=self.root):
            return AppPaths.default()

    def test_source_paths_remain_next_to_application(self):
        paths = self.make_paths()
        self.assertEqual(paths.base_dir, self.root)
        self.assertEqual(paths.config_file, self.root / "config.json")
        self.assertEqual(paths.resources_dir, self.root / "resources")

    def test_frozen_paths_use_executable_directory_and_bundle_resources(self):
        executable = self.root / "app" / "Overlay.exe"
        bundle = self.root / "bundle"
        with patch("paths.sys.frozen", True, create=True), patch("paths.sys.executable", str(executable)), \
                patch("paths.sys._MEIPASS", str(bundle), create=True):
            paths = AppPaths.default()
        self.assertEqual(paths.base_dir, executable.parent)
        self.assertEqual(paths.resources_dir, bundle / "resources")

    def test_installed_wheel_uses_user_data_on_windows(self):
        site = self.root / "site-packages"
        local_data = self.root / "LocalAppData"
        with patch("paths._app_dir", return_value=site), patch("paths._bundle_dir", return_value=site), \
                patch("paths.sysconfig.get_path", return_value=str(site)), patch("paths.sys.platform", "win32"), \
                patch.dict("paths.os.environ", {"LOCALAPPDATA": str(local_data)}):
            paths = AppPaths.default()
        self.assertEqual(paths.app_dir, site)
        self.assertEqual(paths.base_dir, local_data / "BlueIrisOverlayMacros")
        self.assertEqual(paths.resources_dir, site / "resources")

    def test_installed_wheel_honors_xdg_config_home(self):
        site = self.root / "site-packages"
        data = self.root / "xdg"
        with patch("paths._app_dir", return_value=site), patch("paths._bundle_dir", return_value=site), \
                patch("paths.sysconfig.get_path", return_value=str(site)), patch("paths.sys.platform", "linux"), \
                patch.dict("paths.os.environ", {"XDG_CONFIG_HOME": str(data)}):
            paths = AppPaths.default()
        self.assertEqual(paths.base_dir, data / "BlueIrisOverlayMacros")

    def test_legacy_aliases_resolve_identically_before_and_after_save(self):
        paths = self.make_paths()
        for raw in ({"weather_txt": "overlay/weather.txt"}, {"output_weather_file": "overlay/weather.txt"},
                    {"paths": {"weather_file": "overlay/weather.txt"}},
                    {"output": {"weather_file": "overlay/weather.txt"}}):
            with self.subTest(raw=raw):
                canonical = AppSettings.from_dict(raw).to_dict()
                self.assertEqual(paths.with_settings(raw), paths.with_settings(canonical))
                self.assertEqual(paths.with_settings(raw).weather_file, self.root / "overlay" / "weather.txt")

    def test_absolute_output_path_is_preserved_and_original_paths_are_immutable(self):
        paths = self.make_paths()
        output = self.root / "custom" / "weather.txt"
        changed = paths.with_settings({"weather_file": str(output)})
        self.assertEqual(changed.weather_file, output)
        self.assertEqual(paths.weather_file, self.root / "weather.txt")
        self.assertEqual(changed.config_file, paths.config_file)

    def test_ensure_creates_output_and_log_directories(self):
        paths = self.make_paths().with_settings({"weather_file": "nested/overlay.txt"})
        paths.ensure()
        self.assertTrue(paths.logs_dir.is_dir())
        self.assertTrue(paths.weather_file.parent.is_dir())
        self.assertFalse(paths.weather_file.exists())


if __name__ == "__main__":
    unittest.main()
