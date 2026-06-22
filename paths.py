from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    return Path(__file__).resolve().parent


def _bundle_dir() -> Path:
    bundled_dir = getattr(sys, "_MEIPASS", None)
    if bundled_dir:
        return Path(bundled_dir).resolve()

    return _app_dir()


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
    candidates: list[Any] = [
        settings.get("weather_file"),
        settings.get("weather_txt"),
        settings.get("output_weather_file"),
    ]

    paths = settings.get("paths")
    if isinstance(paths, Mapping):
        candidates.append(paths.get("weather_file"))

    output = settings.get("output")
    if isinstance(output, Mapping):
        candidates.append(output.get("weather_file"))

    for candidate in candidates:
        resolved = _resolve_user_path(candidate, base_dir)
        if resolved:
            return resolved

    return None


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
        base_dir = app_dir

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

        return AppPaths(
            app_dir=self.app_dir,
            bundle_dir=self.bundle_dir,
            base_dir=self.base_dir,
            config_file=self.config_file,
            settings_file=self.settings_file,
            weather_file=weather_file,
            logs_dir=self.logs_dir,
            resources_dir=self.resources_dir,
        )

    def ensure(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.weather_file.parent.mkdir(parents=True, exist_ok=True)