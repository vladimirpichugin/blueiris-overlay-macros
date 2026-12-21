from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from string import Formatter
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlsplit

DEFAULT_TEXT = "{condition}, {temp}°C (feels like {feels_like}°C)"
DEFAULT_API_URL = "https://api.openweathermap.org/data/2.5/weather?lat={lat}&lon={lon}&lang=en&units=metric&appid={api_key}"
# Recognize the exact Russian "feels like" label from older config files.
# Only the original built-in template should migrate to English.
_LEGACY_DEFAULT_TEXT = (
    "{condition}, {temp}°C ("
    "\u043e\u0449\u0443\u0449\u0430\u0435\u0442\u0441\u044f"
    " {feels_like}°C)"
)
_LEGACY_DEFAULT_API_URL = DEFAULT_API_URL.replace("lang=en", "lang=ru")
SUPPORTED_PROVIDERS = frozenset({"openweathermap"})
_TEXT_VALUES = {"condition": "Cloudy", "temp": "12", "feels_like": "10"}
_URL_VALUES = {"lat": 55.75, "lon": 37.62, "api_key": "key"}


def _object(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name}: expected a JSON object")
    return value


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name}: expected text")
    return value


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name}: expected true or false")
    return value


def _coordinate(value: Any, name: str, limit: int) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name}: enter a number")
    if not -limit <= value <= limit or not math.isfinite(value):
        raise ValueError(f"{name}: enter a value between {-limit} and {limit}")
    return float(value)


def _interval(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("update_interval: enter a whole number of minutes greater than zero")
    try:
        datetime.now() + timedelta(minutes=value)
    except OverflowError as exc:
        raise ValueError("update_interval: the interval is too large") from exc
    return value


def _format_template(template: str, values: Mapping[str, Any], name: str) -> str:
    _string(template, name)
    try:
        fields = list(Formatter().parse(template))
    except ValueError as exc:
        raise ValueError(f"{name}: check the template's opening and closing braces") from exc
    for _, field_name, spec, conversion in fields:
        if field_name is None:
            continue
        spec = spec or ""
        if field_name not in values:
            raise ValueError(f"{name}: unknown template field")
        if conversion not in (None, "s", "r", "a") or "{" in spec or "}" in spec:
            raise ValueError(f"{name}: unsupported field format")
        # Reject huge widths before formatting untrusted remote templates.
        if any(len(n) > 5 or int(n) > 10000 for n in re.findall(r"\d+", spec)):
            raise ValueError(f"{name}: the format width or precision is too large")
    try:
        return template.format(**values)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"{name}: invalid template") from exc


def _http_url(value: str, name: str) -> None:
    if not value or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError(f"{name}: enter an HTTP or HTTPS address without spaces")
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError
        if parsed.username is not None or parsed.password is not None:
            raise ValueError
        if parsed.port is not None and parsed.port <= 0:
            raise ValueError
    except ValueError as exc:
        raise ValueError(f"{name}: enter a valid HTTP or HTTPS address") from exc


def extract_weather_file(settings: Mapping[str, Any]) -> str:
    """Read current and legacy output paths with a single precedence rule."""
    _object(settings, "settings")
    candidates = [settings.get(key, "") for key in (
        "weather_file", "weather_txt", "output_weather_file"
    )]
    for section in ("paths", "output"):
        if section in settings:
            candidates.append(_object(settings[section], section).get("weather_file", ""))
    for candidate in candidates:
        path = _string(candidate, "weather_file").strip()
        if "\0" in path:
            raise ValueError("weather_file: the file location contains an invalid character")
        if path:
            return path
    return ""


@dataclass
class RemoteSettings:
    enabled: bool = False
    url: str = ""
    auth_header: str = ""

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "RemoteSettings":
        d = _object(d, "remote")
        settings = RemoteSettings(
            enabled=_boolean(d.get("enabled", False), "remote.enabled"),
            url=_string(d.get("url", ""), "remote.url"),
            auth_header=_string(d.get("auth_header", ""), "remote.auth_header"),
        )
        settings._validate_fields()
        return settings

    def _validate_fields(self) -> None:
        _boolean(self.enabled, "remote.enabled")
        _string(self.url, "remote.url")
        _string(self.auth_header, "remote.auth_header")
        if self.url:
            _http_url(self.url, "remote.url")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in self.auth_header):
            raise ValueError("Remote access token contains invalid control characters")
        if self.auth_header and self.auth_header[0].isspace():
            raise ValueError("Remote access token must not start with a space")
        try:
            self.auth_header.encode("latin-1")
        except UnicodeEncodeError as exc:
            raise ValueError("Remote access token contains unsupported characters") from exc

    def validate(self) -> Optional[str]:
        try:
            self._validate_fields()
            if self.enabled:
                if not self.url:
                    raise ValueError("Enter the remote settings address")
                if not self.auth_header.strip():
                    raise ValueError("Enter the remote access token")
        except ValueError as exc:
            return str(exc)
        return None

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
        d = _object(d, "provider")
        provider = ProviderConfig(
            enabled=_boolean(d.get("enabled", False), "provider.enabled"),
            api_url=_string(d.get("api_url", ""), "provider.api_url"),
            api_key=_string(d.get("api_key", ""), "provider.api_key"),
            weather_statuses=dict(_object(d.get("weather_statuses", {}), "weather_statuses")),
        )
        provider._validate_fields()
        return provider

    def _validate_fields(self) -> None:
        _boolean(self.enabled, "provider.enabled")
        _string(self.api_url, "provider.api_url")
        _string(self.api_key, "provider.api_key")
        for key, value in _object(self.weather_statuses, "weather_statuses").items():
            _string(key, "weather_statuses: key")
            _string(value, "weather_statuses: value")
        if self.api_url:
            _http_url(_format_template(self.api_url, _URL_VALUES, "api_url"), "api_url")

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "enabled": self.enabled,
            "api_url": self.api_url,
            "api_key": self.api_key,
        }
        if self.weather_statuses:
            out["weather_statuses"] = dict(self.weather_statuses)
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
        return AppConfig(providers={
            "openweathermap": ProviderConfig(
                enabled=True,
                api_url=DEFAULT_API_URL,
            )
        })

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "AppConfig":
        d = _object(d, "config")
        providers_raw = _object(d.get("providers", {}), "providers")
        providers = {}
        for name, pdata in providers_raw.items():
            _string(name, "providers: name")
            if not name.strip():
                raise ValueError("providers: the name must not be empty")
            try:
                providers[name] = ProviderConfig.from_dict(pdata)
            except ValueError as exc:
                raise ValueError(f"providers.{name}: {exc}") from exc
            if name == "openweathermap" and providers[name].api_url == _LEGACY_DEFAULT_API_URL:
                providers[name].api_url = DEFAULT_API_URL
        text = _string(d.get("text", DEFAULT_TEXT), "text")
        if text == _LEGACY_DEFAULT_TEXT:
            text = DEFAULT_TEXT
        config = AppConfig(
            providers=providers,
            latitude=_coordinate(d.get("latitude"), "latitude", 90),
            longitude=_coordinate(d.get("longitude"), "longitude", 180),
            text=text,
            version=_string(d.get("version", "local"), "version"),
            update_interval=_interval(d.get("update_interval", 5)),
        )
        config._validate_fields()
        return config

    def _validate_fields(self) -> None:
        for name, provider in _object(self.providers, "providers").items():
            if not _string(name, "providers: name").strip():
                raise ValueError("providers: the name must not be empty")
            if not isinstance(provider, ProviderConfig):
                raise ValueError("providers: expected a ProviderConfig")
            provider._validate_fields()
        _coordinate(self.latitude, "latitude", 90)
        _coordinate(self.longitude, "longitude", 180)
        _interval(self.update_interval)
        _string(self.version, "version")
        _format_template(self.text, _TEXT_VALUES, "text")
        if not self.text.strip():
            raise ValueError("text: enter an overlay template")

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
        """Return an actionable error, or None when requests can be made."""
        try:
            self._validate_fields()
            if not self.providers:
                raise ValueError("Add a weather provider in Settings")
            if self.latitude is None or self.longitude is None:
                raise ValueError("Set your latitude and longitude in Settings")
            enabled = [(name, p) for name, p in self.providers.items() if p.enabled]
            if not enabled:
                raise ValueError("Enable a weather provider in Settings")
            for name, provider in enabled:
                if name not in SUPPORTED_PROVIDERS:
                    raise ValueError(f"Unsupported weather provider: {name}")
                if not provider.api_url:
                    raise ValueError("Enter the weather provider's API address in Settings")
                fields = {item[1] for item in Formatter().parse(provider.api_url)}
                if "api_key" in fields and not provider.api_key.strip():
                    raise ValueError("Enter your OpenWeatherMap API key in Settings")
        except ValueError as exc:
            return str(exc)
        return None


@dataclass
class AppSettings:
    remote: RemoteSettings = field(default_factory=RemoteSettings)
    weather_file: str = ""

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "AppSettings":
        d = _object(d, "settings")
        return AppSettings(
            remote=RemoteSettings.from_dict(d.get("remote", {})),
            weather_file=extract_weather_file(d),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "weather_file": self.weather_file,
            "remote": self.remote.to_dict(),
        }
