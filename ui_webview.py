from __future__ import annotations
import logging
import os
import platform
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import webview

from paths import AppPaths
from logging_setup import setup_logging
from jsonio import load_json, atomic_write_json
from models import AppConfig, RemoteSettings, AppSettings
from net_http import HttpClient
from remote_config import RemoteConfigClient
from weather_service import WeatherService
from scheduler_service import SchedulerService

log = logging.getLogger("ui")


def _open_path(path: Path) -> None:
    try:
        if platform.system() == "Windows":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        log.exception("Failed to open path: %s", path)


@dataclass
class AppState:
    config_version: str = "local"
    weather_text: str = ""
    remote_enabled: bool = False
    last_error: str = ""
    first_run: bool = False


class AppController:
    # защита от спама
    MIN_REMOTE_INTERVAL_SEC = 30
    MIN_WEATHER_INTERVAL_SEC = 5

    def __init__(self) -> None:
        base_paths = AppPaths.default()
        raw_settings = load_json(base_paths.settings_file)

        self._app_settings = AppSettings.from_dict(raw_settings or {})
        self.paths = base_paths.with_settings(raw_settings if isinstance(raw_settings, dict) else {})
        self.paths.ensure()

        setup_logging(self.paths.logs_dir)

        self.http = HttpClient()
        self.remote = RemoteConfigClient(self.http)
        self.weather = WeatherService(self.http)
        self.scheduler = SchedulerService()

        self._cfg: AppConfig = self._load_or_create_config()
        self._remote_settings: RemoteSettings = self._app_settings.remote

        self._state = AppState(
            config_version=self._cfg.version,
            remote_enabled=self._remote_settings.enabled,
            first_run=self._is_first_run(),
        )

        self._lock = threading.Lock()
        self._sched_lock = threading.Lock()

        self._remote_lock = threading.Lock()
        self._weather_lock = threading.Lock()

        self._last_remote_ts = 0.0
        self._last_weather_ts = 0.0

    # ---- init / load ----

    def _remote_ready(self) -> bool:
        return bool(self._remote_settings.enabled and self._remote_settings.url and self._remote_settings.auth_header)

    def _is_first_run(self) -> bool:
        cfg_invalid = self._cfg.validate() is not None
        remote_invalid = bool(self._remote_settings.enabled and (not self._remote_settings.url or not self._remote_settings.auth_header))
        return cfg_invalid or remote_invalid

    def _load_or_create_config(self) -> AppConfig:
        raw = load_json(self.paths.config_file)
        if raw:
            return AppConfig.from_dict(raw)

        cfg = AppConfig.default_local()
        atomic_write_json(self.paths.config_file, cfg.to_dict())
        return cfg

    def _save_app_settings(self, settings: AppSettings) -> None:
        atomic_write_json(self.paths.settings_file, settings.to_dict())

        self._app_settings = settings
        self._remote_settings = settings.remote
        self.paths = self.paths.with_settings(settings.to_dict())
        self.paths.ensure()

        with self._lock:
            self._state.remote_enabled = settings.remote.enabled
            self._state.first_run = self._is_first_run()

    def _save_remote_settings(self, rs: RemoteSettings) -> None:
        settings = AppSettings(
            remote=rs,
            weather_file=self._app_settings.weather_file or str(self.paths.weather_file),
        )
        self._save_app_settings(settings)

    def _save_config(self, cfg: AppConfig) -> None:
        atomic_write_json(self.paths.config_file, cfg.to_dict())
        self._cfg = cfg
        with self._lock:
            self._state.config_version = cfg.version
            self._state.first_run = self._is_first_run()

    # ---- scheduling ----

    def _configure_jobs(self) -> None:
        # ВАЖНО: здесь НЕТ update_config/update_weather — только расписание
        with self._sched_lock:
            self.scheduler.clear()

            minutes = max(1, int(self._cfg.update_interval or 5))
            self.scheduler.every_minutes(minutes, self.update_weather)

            if self._remote_ready():
                self.scheduler.every_hours(12, self.update_config)

    def start_scheduler(self) -> None:
        self._configure_jobs()
        self.scheduler.start()

    def stop_scheduler(self) -> None:
        self.scheduler.stop()

    # ---- actions ----

    def update_weather(self) -> None:
        if not self._weather_lock.acquire(blocking=False):
            return
        try:
            now = time.time()
            if now - self._last_weather_ts < self.MIN_WEATHER_INTERVAL_SEC:
                return
            self._last_weather_ts = now

            err = self._cfg.validate()
            if err:
                raise RuntimeError(err)

            forecast, provider = self.weather.fetch_forecast(self._cfg)
            text = self.weather.format_and_write(self._cfg, forecast, provider, self.paths.weather_file)

            with self._lock:
                self._state.weather_text = text
                self._state.last_error = ""

            log.info("Weather updated: %s", text)
        except Exception as e:
            log.exception("Weather update failed: %s", e)
            with self._lock:
                self._state.last_error = str(e)
        finally:
            self._weather_lock.release()

    def update_config(self) -> None:
        if not self._remote_lock.acquire(blocking=False):
            return
        try:
            if not self._remote_ready():
                raise RuntimeError("Remote config не настроен (нужны url и auth_header)")

            now = time.time()
            dt = now - self._last_remote_ts
            if dt < self.MIN_REMOTE_INTERVAL_SEC:
                wait = int(self.MIN_REMOTE_INTERVAL_SEC - dt)
                msg = f"Remote config: защита от частых запросов, подожди {wait}с"
                log.warning(msg)
                with self._lock:
                    self._state.last_error = msg
                return

            self._last_remote_ts = now

            cfg = self.remote.fetch(self._remote_settings)
            self._save_config(cfg)

            # просто перестроили расписание под новый interval (без немедленных вызовов!)
            self._configure_jobs()

            with self._lock:
                self._state.last_error = ""

            log.info("Config updated, version=%s", cfg.version)
        except Exception as e:
            log.exception("Config update failed: %s", e)
            with self._lock:
                self._state.last_error = str(e)
        finally:
            self._remote_lock.release()

    # ---- API for UI ----

    def api_get_state(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "config_version": self._state.config_version,
                "weather_text": self._state.weather_text,
                "remote_enabled": self._state.remote_enabled,
                "last_error": self._state.last_error,
                "first_run": self._state.first_run,
                "paths": {
                    "app_dir": str(self.paths.app_dir),
                    "config_file": str(self.paths.config_file),
                    "settings_file": str(self.paths.settings_file),
                    "weather_file": str(self.paths.weather_file),
                    "logs_dir": str(self.paths.logs_dir),
                    "resources_dir": str(self.paths.resources_dir),
                },
                "config": self._cfg.to_dict(),
                "remote": {
                    "enabled": self._remote_settings.enabled,
                    "url": self._remote_settings.url,
                    "auth_header": self._remote_settings.auth_header,
                },
            }

    def api_update_weather(self) -> Dict[str, Any]:
        self.update_weather()
        return self.api_get_state()

    def api_update_config(self) -> Dict[str, Any]:
        # Кнопка в UI может жать “форс” — но антиспам всё равно спасает
        self.update_config()
        return self.api_get_state()

    def api_open(self, what: str) -> None:
        if what == "config":
            _open_path(self.paths.config_file)
        elif what == "settings":
            _open_path(self.paths.settings_file)
        elif what == "logs":
            _open_path(self.paths.logs_dir)
        elif what == "weather":
            _open_path(self.paths.weather_file)

    def api_save_remote(self, url: str, auth_header: str) -> Dict[str, Any]:
        rs = RemoteSettings(enabled=True, url=url.strip(), auth_header=auth_header.strip())
        self._save_remote_settings(rs)

        # один раз подтянуть конфиг + один раз погоду
        if self._remote_ready():
            self.update_config()
        self.update_weather()

        # старт/перестройка расписания
        if not self._state.first_run:
            self.start_scheduler()

        return self.api_get_state()

    def api_skip_remote_and_save_owm(self, api_key: str, lat: float, lon: float, interval_min: int) -> Dict[str, Any]:
        if not api_key.strip():
            with self._lock:
                self._state.last_error = "OpenWeatherMap api_key пустой"
            return self.api_get_state()

        cfg = self._cfg
        if "openweathermap" not in cfg.providers:
            cfg.providers["openweathermap"] = cfg.default_local().providers["openweathermap"]

        cfg.providers["openweathermap"].enabled = True
        cfg.providers["openweathermap"].api_key = api_key.strip()
        cfg.latitude = float(lat)
        cfg.longitude = float(lon)
        cfg.update_interval = max(1, int(interval_min))
        cfg.version = "local"

        self._save_remote_settings(RemoteSettings(enabled=False))
        self._save_config(cfg)

        with self._lock:
            self._state.last_error = ""

        self.update_weather()
        if not self._state.first_run:
            self.start_scheduler()

        return self.api_get_state()


# ---- js_api: плоский объект ----
_CTRL: Optional[AppController] = None


class JSApi:
    __slots__ = ()

    def _c(self) -> AppController:
        assert _CTRL is not None
        return _CTRL

    def get_state(self):
        return self._c().api_get_state()

    def update_weather(self):
        return self._c().api_update_weather()

    def update_config(self):
        return self._c().api_update_config()

    def open(self, what: str):
        return self._c().api_open(what)

    def save_remote(self, url: str, auth_header: str):
        return self._c().api_save_remote(url, auth_header)

    def skip_remote_and_save_owm(self, api_key: str, lat: float, lon: float, interval_min: int):
        return self._c().api_skip_remote_and_save_owm(api_key, lat, lon, interval_min)


def run_web_ui() -> None:
    global _CTRL
    _CTRL = AppController()
    api = JSApi()

    html_path = (_CTRL.paths.resources_dir / "index.html").resolve()
    window = webview.create_window(
        "BlueIris Overlay Macros",
        url=str(html_path),
        js_api=api,
        width=980,
        height=640,
        min_size=(860, 560),
    )

    def on_closing() -> None:
        _CTRL.stop_scheduler()

    window.events.closing += on_closing

    # ВАЖНО: на старте делаем максимум по одному вызову
    st = _CTRL.api_get_state()
    if not st["first_run"]:
        if st["remote"]["enabled"] and st["remote"]["url"] and st["remote"]["auth_header"]:
            _CTRL.update_config()
        _CTRL.update_weather()
        _CTRL.start_scheduler()

    webview.start(debug=False)