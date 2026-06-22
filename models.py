from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

DEFAULT_TEXT = "{condition}, {temp}°C (ощущается {feels_like}°C)"


@dataclass
class RemoteSettings:
    enabled: bool = False
    url: str = ""
    auth_header: str = ""

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "RemoteSettings":
        return RemoteSettings(
            enabled=bool(d.get("enabled", False)),
            url=str(d.get("url", "")),
            auth_header=str(d.get("auth_header", "")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {"enabled": self.enabled, "url": self.url, "auth_header": self.auth_header}


@dataclass
class ProviderConfig:
    enabled: bool = False
    api_url: str = ""
    api_key: str = ""
    weather_statuses: Dict[str, str] = field(default_factory=dict)

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "ProviderConfig":
        return ProviderConfig(
            enabled=bool(d.get("enabled", False)),
            api_url=str(d.get("api_url", "")),
            api_key=str(d.get("api_key", "")),
            weather_statuses=dict(d.get("weather_statuses", {}) or {}),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "enabled": self.enabled,
            "api_url": self.api_url,
            "api_key": self.api_key,
        }
        if self.weather_statuses:
            out["weather_statuses"] = self.weather_statuses
        return out


@dataclass
class AppConfig:
    providers: Dict[str, ProviderConfig] = field(default_factory=dict)
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    text: str = DEFAULT_TEXT
    version: str = "local"
    update_interval: int = 5  # minutes

    @staticmethod
    def default_local() -> "AppConfig":
        # Скелет под OpenWeatherMap для "Skip remote"
        owm = ProviderConfig(
            enabled=True,
            api_url="https://api.openweathermap.org/data/2.5/weather?lat={lat}&lon={lon}&lang=ru&units=metric&appid={api_key}",
            api_key="",
        )
        return AppConfig(
            providers={"openweathermap": owm},
            latitude=None,
            longitude=None,
            text=DEFAULT_TEXT,
            version="local",
            update_interval=5,
        )

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "AppConfig":
        providers_raw = dict(d.get("providers", {}) or {})
        providers: Dict[str, ProviderConfig] = {}
        for name, pdata in providers_raw.items():
            if isinstance(pdata, dict):
                providers[name] = ProviderConfig.from_dict(pdata)

        return AppConfig(
            providers=providers,
            latitude=d.get("latitude", None),
            longitude=d.get("longitude", None),
            text=str(d.get("text", DEFAULT_TEXT)),
            version=str(d.get("version", "local")),
            update_interval=int(d.get("update_interval", 5) or 5),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "providers": {k: v.to_dict() for k, v in self.providers.items()},
            "latitude": self.latitude,
            "longitude": self.longitude,
            "text": self.text,
            "version": self.version,
            "update_interval": self.update_interval,
        }

    def validate(self) -> Optional[str]:
        if not self.providers:
            return "Нет providers в config.json"
        if self.latitude is None or self.longitude is None:
            return "Не заданы latitude/longitude"
        enabled = [p for p in self.providers.values() if p.enabled]
        if not enabled:
            return "Нет включённых providers (enabled=true)"
        return None


@dataclass
class AppSettings:
    remote: RemoteSettings = field(default_factory=RemoteSettings)
    weather_file: str = ""

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "AppSettings":
        if not isinstance(d, dict):
            return AppSettings()

        remote_raw = d.get("remote")
        remote = RemoteSettings.from_dict(remote_raw) if isinstance(remote_raw, dict) else RemoteSettings()

        weather_file = str(d.get("weather_file", "") or "")

        paths_raw = d.get("paths")
        if not weather_file and isinstance(paths_raw, dict):
            weather_file = str(paths_raw.get("weather_file", "") or "")

        output_raw = d.get("output")
        if not weather_file and isinstance(output_raw, dict):
            weather_file = str(output_raw.get("weather_file", "") or "")

        return AppSettings(
            remote=remote,
            weather_file=weather_file,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "weather_file": self.weather_file,
            "remote": self.remote.to_dict(),
        }
   