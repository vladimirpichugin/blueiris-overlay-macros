"""Application lifecycle and UI actions, independent of the webview runtime."""

from __future__ import annotations

import logging
import os
import platform
import subprocess
import threading
import time
import traceback
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app_info import APP_INFO
from jsonio import atomic_write_json, atomic_write_json_pair, atomic_write_text, load_json
from logging_setup import redact
from models import AppConfig, AppSettings, RemoteSettings
from net_http import HttpClient
from paths import AppPaths
from remote_config import RemoteConfigClient
from scheduler_service import SchedulerService
from weather_service import WeatherService

log = logging.getLogger(__name__)

# These validation messages contain field names that also introduce sensitive
# values in HTTP diagnostics. Give the user a fixed hint instead of masking it.
_FIELD_HINTS = {
    "latitude": "Enter a latitude between -90 and 90.",
    "longitude": "Enter a longitude between -180 and 180.",
    "remote.url": "Enter a valid HTTP or HTTPS address without spaces.",
    "remote.auth_header": "Enter the remote access token as text.",
}


def _launch(target: str) -> None:
    if platform.system() == "Windows":
        os.startfile(target)
    else:
        command = "open" if platform.system() == "Darwin" else "xdg-open"
        subprocess.Popen([command, target])


def _open_path(path: Path) -> None:
    if not path.exists():
        raise ValueError(f"{path.name} has not been created yet.")
    _launch(str(path))


def _user_error(error: Exception | str, detail: str) -> str:
    """Keep file-system details in logs instead of showing full paths in the UI."""
    if isinstance(error, PermissionError):
        return "Access denied. Check the file permissions and try again."
    if isinstance(error, FileNotFoundError):
        return "The file could not be found. Check your settings and try again."
    if isinstance(error, OSError):
        return "The file could not be accessed. Check that its folder is available and writable."
    return detail


def _trace(error: Exception, detail: str) -> str:
    # Keep frame locations, never source literals, locals, or nested HTTP errors.
    frames = [
        f'  File "{Path(frame.f_code.co_filename).name}", line {line}, in {frame.f_code.co_name}'
        for frame, line in traceback.walk_tb(error.__traceback__)
    ]
    return "\n".join(
        ["Traceback (most recent call last):", *frames, f"{type(error).__name__}: {detail}"]
    )


@dataclass
class AppState:
    weather_text: str = ""
    last_updated: str = ""
    weather_updating: bool = False
    config_updating: bool = False


class AppController:
    MIN_REMOTE_INTERVAL_SEC = 30
    MIN_WEATHER_INTERVAL_SEC = 5

    def __init__(
        self,
        paths: AppPaths | None = None,
        http: HttpClient | None = None,
        scheduler: SchedulerService | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._edit_lock = threading.Lock()
        self._remote_lock = threading.RLock()
        self._weather_lock = threading.Lock()
        self._closed = False
        self._started = False
        self._errors: dict[str, str] = {}
        self._last_remote_ts: float | None = None
        self._last_weather_ts: float | None = None
        self._state = AppState()
        self._base_paths = paths or AppPaths.default()

        raw_settings = self._load_document(self._base_paths.settings_file, "settings")
        try:
            self._app_settings = AppSettings.from_dict(raw_settings or {})
            self.paths = self._base_paths.with_settings(self._app_settings.to_dict())
        except (TypeError, ValueError, OSError) as exc:
            self._set_error("settings", exc, context="Could not load settings.json")
            self._app_settings = AppSettings()
            self.paths = self._base_paths
        self._remote_settings = self._app_settings.remote
        self.paths.base_dir.mkdir(parents=True, exist_ok=True)

        raw_config = self._load_document(self.paths.config_file, "config")
        try:
            self._cfg = AppConfig.from_dict(raw_config) if raw_config is not None else AppConfig.default_local()
        except (TypeError, ValueError) as exc:
            self._set_error("config", exc, context="Could not load config.json")
            self._cfg = AppConfig.default_local()
        if raw_config is None and "config" not in self._errors:
            try:
                atomic_write_json(self.paths.config_file, self._cfg.to_dict())
            except OSError as exc:
                self._set_error("config", exc, context="Could not create config.json")

        try:
            self._state.weather_text = self.paths.weather_file.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError) as exc:
            self._set_error("weather", exc, context="Could not read the saved overlay")

        self.http = http if http is not None else HttpClient()
        self.remote = RemoteConfigClient(self.http)
        self.weather = WeatherService(self.http)
        self.scheduler = scheduler if scheduler is not None else SchedulerService()

    def _load_document(self, path: Path, kind: str) -> dict[str, Any] | None:
        try:
            return load_json(path)
        except (OSError, ValueError) as exc:
            self._set_error(kind, exc, context=f"Could not load {path.name}")
            return None

    def _remote_ready(self) -> bool:
        return self._remote_settings.enabled and self._remote_settings.validate() is None

    def _is_first_run(self) -> bool:
        return self._cfg.validate() is not None or (
            self._remote_settings.enabled and not self._remote_ready()
        )

    def _error_detail(self, error: Exception | str, pending: tuple[str, ...]) -> str:
        text = str(error)
        if isinstance(error, ValueError):
            hint = _FIELD_HINTS.get(text.partition(":")[0])
            if hint:
                return hint
            if text.startswith("providers."):
                return "Check the weather provider fields in config.json."
        if "Unsupported weather provider:" in text:
            return "Unsupported weather provider. Select OpenWeatherMap."
        # Also remove bare values without a key label. An error may happen before
        # settings load or while saving credentials that haven't been committed.
        values = set(pending)
        if remote := getattr(self, "_remote_settings", None):
            values.update((remote.url, remote.auth_header))
        if cfg := getattr(self, "_cfg", None):
            values.update(p.api_key for p in cfg.providers.values())
            values.update(str(n) for n in (cfg.latitude, cfg.longitude) if n is not None)
        for value in sorted(filter(None, values), key=len, reverse=True):
            text = text.replace(value, "[redacted]").replace(
                quote(value, safe="", errors="replace"), "[redacted]"
            )
        return redact(text)

    def _set_error(
        self, kind: str, error: Exception | str, *, context: str = "", pending: tuple[str, ...] = ()
    ) -> None:
        with self._lock:
            detail = self._error_detail(error, pending)
            message = _user_error(error, detail)
            self._errors[kind] = f"{context}: {message}" if context else message
        # Do not hand raw exceptions to logging handlers, including third-party ones.
        if isinstance(error, Exception) and error.__traceback__ is not None:
            detail = _trace(error, detail)
        log.error("%s: %s", context or kind, detail)

    def _save_remote_settings(self, remote: RemoteSettings) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("The app is closing.")
            settings = AppSettings(remote=remote, weather_file=self._app_settings.weather_file)
            paths = self._base_paths.with_settings(settings.to_dict())
            atomic_write_json(self.paths.settings_file, settings.to_dict())
            self._app_settings = settings
            self._remote_settings = remote
            self.paths = paths
            self._last_remote_ts = None
            self._errors.pop("settings", None)
            self._errors.pop("remote", None)

    def _save_config(self, cfg: AppConfig) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("The app is closing.")
            atomic_write_json(self.paths.config_file, cfg.to_dict())
            self._cfg = cfg
            self._last_weather_ts = None
            self._errors.pop("config", None)

    def _save_local_config(self, cfg: AppConfig) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("The app is closing.")
            settings = AppSettings(remote=RemoteSettings(), weather_file=self._app_settings.weather_file)
            paths = self._base_paths.with_settings(settings.to_dict())
            atomic_write_json_pair(
                self.paths.config_file, cfg.to_dict(),
                self.paths.settings_file, settings.to_dict(),
            )
            self._cfg = cfg
            self._app_settings = settings
            self._remote_settings = settings.remote
            self.paths = paths
            self._last_remote_ts = self._last_weather_ts = None
            for kind in ("settings", "config", "remote"):
                self._errors.pop(kind, None)

    def _configure_jobs(self) -> None:
        with self._lock:
            if self._closed:
                return
            self.scheduler.clear()
            if self._cfg.validate() is None:
                self.scheduler.every_minutes(self._cfg.update_interval, self.update_weather)
            if self._remote_ready():
                self.scheduler.every_hours(12, self._refresh_remote)

    def start_scheduler(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._configure_jobs()
            self.scheduler.start()

    def stop_scheduler(self) -> None:
        self.scheduler.stop()

    def start(self) -> None:
        """Run initial network work in the background so the window opens promptly."""
        with self._lock:
            if self._started or self._closed:
                return
            self._started = True
            threading.Thread(target=self._bootstrap, name="AppStartup", daemon=True).start()

    def _bootstrap(self) -> None:
        try:
            with self._lock:
                remote_ready = self._remote_ready()
            if remote_ready:
                self.update_config()
            with self._lock:
                config_ready = self._cfg.validate() is None
            if config_ready:
                self.update_weather()
            self.start_scheduler()
        except Exception as exc:
            self._set_error("startup", exc)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.scheduler.stop()
        self.http.close()

    def update_weather(self, *, force: bool = False, wait: bool = False) -> bool:
        if not self._weather_lock.acquire(blocking=wait):
            log.debug("Weather update skipped: another request is active")
            return False
        with self._lock:
            cfg, output = self._cfg, self.paths.weather_file
        try:
            with self._lock:
                if self._closed:
                    return False
                now = time.monotonic()
                if not force and self._last_weather_ts is not None and now - self._last_weather_ts < self.MIN_WEATHER_INTERVAL_SEC:
                    log.debug("Weather update skipped: minimum interval has not elapsed")
                    return False
                self._last_weather_ts = now
                cfg, output = self._cfg, self.paths.weather_file
                self._state.weather_updating = True
            log.debug("Weather update: validating configuration")
            error = cfg.validate()
            if error:
                raise ValueError(error)
            log.debug("Weather update: fetching forecast")
            forecast, provider = self.weather.fetch_forecast(cfg)
            log.debug("Weather update: formatting forecast")
            text = self.weather.format_forecast(cfg, forecast, provider)
            with self._lock:
                if self._closed or cfg is not self._cfg or output != self.paths.weather_file:
                    log.debug("Weather update: discarded obsolete response")
                    return False
                log.debug("Weather update: saving overlay")
                atomic_write_text(output, text)
                self._state.weather_text = text
                self._state.last_updated = datetime.now().astimezone().isoformat(timespec="seconds")
                self._errors.pop("weather", None)
            log.info("Weather updated")
            return True
        except Exception as exc:
            with self._lock:
                if not self._closed and cfg is self._cfg and output == self.paths.weather_file:
                    self._set_error("weather", exc, context="Weather update failed")
            return False
        finally:
            with self._lock:
                self._state.weather_updating = False
            self._weather_lock.release()

    def update_config(self) -> bool:
        if not self._remote_lock.acquire(blocking=False):
            log.debug("Configuration sync skipped: another request is active")
            return False
        with self._lock:
            remote = self._remote_settings
        try:
            with self._lock:
                if self._closed:
                    return False
                remote = self._remote_settings
                if not self._remote_ready():
                    raise ValueError("Add a server address and access token in Settings first.")
                now = time.monotonic()
                if self._last_remote_ts is not None and now - self._last_remote_ts < self.MIN_REMOTE_INTERVAL_SEC:
                    log.debug("Configuration sync skipped: minimum interval has not elapsed")
                    return False
                self._last_remote_ts = now
                self._state.config_updating = True
            log.debug("Configuration sync: fetching remote settings")
            cfg = self.remote.fetch(remote)
            with self._lock:
                if self._closed or remote is not self._remote_settings:
                    log.debug("Configuration sync: discarded obsolete response")
                    return False
                log.debug("Configuration sync: saving configuration")
                self._save_config(cfg)
                self._errors.pop("remote", None)
                log.debug("Configuration sync: rescheduling updates")
                self._configure_jobs()
            log.info("Configuration updated")
            return True
        except Exception as exc:
            with self._lock:
                if not self._closed and remote is self._remote_settings:
                    self._set_error("remote", exc, context="Configuration sync failed")
            return False
        finally:
            with self._lock:
                self._state.config_updating = False
            self._remote_lock.release()

    def _refresh_remote(self) -> None:
        if self.update_config():
            self.update_weather(force=True, wait=True)

    def api_get_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "app": dict(APP_INFO),
                "config_version": self._cfg.version,
                "weather_text": self._state.weather_text,
                "remote_enabled": self._remote_settings.enabled,
                "last_error": "\n".join(self._errors.values()),
                "first_run": self._is_first_run(),
                "weather_updating": self._state.weather_updating,
                "config_updating": self._state.config_updating,
                "last_updated": self._state.last_updated,
                "paths": {
                    name: str(getattr(self.paths, name))
                    for name in ("app_dir", "config_file", "settings_file", "weather_file", "logs_dir", "resources_dir")
                },
                "config": deepcopy(self._cfg.to_dict()),
                "remote": self._remote_settings.to_dict(),
            }

    def api_update_weather(self) -> dict[str, Any]:
        self.update_weather()
        return self.api_get_state()

    def api_update_config(self) -> dict[str, Any]:
        self._refresh_remote()
        return self.api_get_state()

    def api_open(self, what: str) -> dict[str, Any]:
        try:
            with self._lock:
                targets: dict[str, Path | str] = {
                    "config": self.paths.config_file,
                    "settings": self.paths.settings_file,
                    "logs": self.paths.logs_dir,
                    "log": self.paths.logs_dir / "app.log",
                    "weather": self.paths.weather_file,
                    "email": "mailto:" + APP_INFO["email"],
                    "repository": APP_INFO["repository"],
                }
                if not isinstance(what, str) or what not in targets:
                    raise ValueError("This file is not available in the app.")
                target = targets[what]
            if isinstance(target, Path):
                if what == "weather" and not target.exists():
                    raise ValueError("Refresh the weather to create your overlay file first.")
                _open_path(target)
            else:
                _launch(target)
            with self._lock:
                self._errors.pop("open", None)
        except (ValueError, OSError) as exc:
            self._set_error("open", exc)
        return self.api_get_state()

    def api_save_remote(self, url: str, auth_header: str) -> dict[str, Any]:
        try:
            if isinstance(url, str):
                url = url.strip()
            if isinstance(auth_header, str):
                auth_header = auth_header.strip()
            remote = RemoteSettings.from_dict({"enabled": True, "url": url, "auth_header": auth_header})
            error = remote.validate()
            if error:
                raise ValueError(error)
            with self._edit_lock, self._remote_lock:
                self._save_remote_settings(remote)
                self.update_config()
                with self._lock:
                    config_ready = self._cfg.validate() is None
                if config_ready:
                    self.update_weather(force=True, wait=True)
                self.start_scheduler()
        except (ValueError, TypeError, OSError, RuntimeError) as exc:
            pending = tuple(v for v in (url, auth_header) if isinstance(v, str))
            self._set_error("settings", exc, pending=pending)
        return self.api_get_state()

    def api_skip_remote_and_save_owm(
        self, api_key: str, lat: float, lon: float, interval_min: int
    ) -> dict[str, Any]:
        try:
            if not isinstance(api_key, str) or not api_key.strip():
                raise ValueError("Enter your OpenWeatherMap API key.")
            with self._edit_lock:
                with self._lock:
                    raw = deepcopy(self._cfg.to_dict())
                    managed = self._remote_settings.enabled
                provider = AppConfig.default_local().providers["openweathermap"]
                existing = raw["providers"].get("openweathermap", {})
                # Never send a personal key to a URL supplied by the management server.
                if not managed:
                    provider.api_url = existing.get("api_url") or provider.api_url
                provider.api_key = api_key.strip()
                provider.weather_statuses = existing.get("weather_statuses", {})
                for saved_provider in raw["providers"].values():
                    saved_provider["enabled"] = False
                raw["providers"]["openweathermap"] = provider.to_dict()
                raw.update(
                    latitude=lat, longitude=lon, update_interval=interval_min, version="local",
                )
                cfg = AppConfig.from_dict(raw)
                error = cfg.validate()
                if error:
                    raise ValueError(error)
                self._save_local_config(cfg)
                self.update_weather(force=True, wait=True)
                self.start_scheduler()
        except (ValueError, TypeError, OSError, RuntimeError) as exc:
            pending = (api_key.strip(),) if isinstance(api_key, str) else ()
            pending += tuple(str(v) for v in (lat, lon) if isinstance(v, float))
            self._set_error("settings", exc, pending=pending)
        return self.api_get_state()
