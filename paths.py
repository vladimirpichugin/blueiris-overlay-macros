from __future__ import annotations

import os
import sys
import sysconfig
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping

from models import extract_weather_file


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    return Path(__file__).resolve().parent


def _bundle_dir() -> Path:
    bundled_dir = getattr(sys, "_MEIPASS", None)
    if isinstance(bundled_dir, (str, os.PathLike)) and bundled_dir:
        return Path(bundled_dir).resolve()

    return _app_dir()


def _base_dir(app_dir: Path) -> Path:
    # A wheel lives in site-packages, which is not a writable data directory.
    if getattr(sys, "frozen", False):
        return app_dir
    installed_dirs = {
        Path(path).resolve()
        for key in ("purelib", "platlib")
        if (path := sysconfig.get_path(key))
    }
    if app_dir not in installed_dirs:
        return app_dir
    if sys.platform == "win32":
        data_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        data_dir = Path.home() / "Library" / "Application Support"
    else:
        data_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return data_dir.expanduser().resolve() / "BlueIrisOverlayMacros"


def _resolve_user_path(value: Any, base_dir: Path) -> Path | None:
    if not isinstance(value, str):
        return None

    value = value.strip()
    if not value:
        return None

    path = Path(value).expanduser()

    if not path.is_absolute():
        path = base_dir / path

    return path.resolve()


def _extract_weather_file(settings: Mapping[str, Any], base_dir: Path) -> Path | None:
    return _resolve_user_path(extract_weather_file(settings), base_dir)


@dataclass(frozen=True)
class AppPaths:
    app_dir: Path
    bundle_dir: Path
    base_dir: Path
    config_file: Path
    settings_file: Path
    weather_file: Path
    logs_dir: Path
    resources_dir: Path

    @staticmethod
    def default() -> "AppPaths":
        app_dir = _app_dir()
        bundle_dir = _bundle_dir()
        base_dir = _base_dir(app_dir)

        return AppPaths(
            app_dir=app_dir,
            bundle_dir=bundle_dir,
            base_dir=base_dir,
            config_file=base_dir / "config.json",
            settings_file=base_dir / "settings.json",
            weather_file=base_dir / "weather.txt",
            logs_dir=base_dir / "logs",
            resources_dir=bundle_dir / "resources",
        )

    def with_settings(self, settings: Mapping[str, Any] | None) -> "AppPaths":
        if not settings:
            return self

        weather_file = _extract_weather_file(settings, self.base_dir) or self.weather_file

        return replace(self, weather_file=weather_file)

    def ensure(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.weather_file.parent.mkdir(parents=True, exist_ok=True)
