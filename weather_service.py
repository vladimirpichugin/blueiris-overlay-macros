from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

from jsonio import atomic_write_text
from models import AppConfig, ProviderConfig
from net_http import HttpClient


class WeatherService:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    @staticmethod
    def _pick_provider(cfg: AppConfig) -> Optional[Tuple[str, ProviderConfig]]:
        for name, provider in cfg.providers.items():
            if provider.enabled:
                return name, provider
        return None

    def fetch_forecast(self, cfg: AppConfig) -> Tuple[Dict[str, Any], str]:
        error = cfg.validate()
        if error:
            raise RuntimeError(error)
        picked = self._pick_provider(cfg)
        if not picked:
            raise RuntimeError("Enable a weather provider in Settings")
        name, provider = picked

        if name != "openweathermap":
            raise RuntimeError("Unsupported weather provider")
        if "{api_key}" in provider.api_url and not provider.api_key:
            raise RuntimeError("Enter your OpenWeatherMap API key in Settings")

        try:
            url = provider.api_url.format(
                lat=cfg.latitude,
                lon=cfg.longitude,
                api_key=quote(provider.api_key, safe=""),
            )
        except (KeyError, ValueError, IndexError, AttributeError, TypeError):
            raise RuntimeError("Check the weather provider's API address template") from None
        return self.http.get_json(url), name

    @staticmethod
    def _temperature(value: Any) -> str:
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise RuntimeError("The weather service returned an invalid temperature")
        try:
            temperature = float(value)
        except (ValueError, OverflowError):
            raise RuntimeError("The weather service returned an invalid temperature") from None
        if not math.isfinite(temperature):
            raise RuntimeError("The weather service returned an invalid temperature")
        return str(round(temperature))

    def format_forecast(self, cfg: AppConfig, forecast: Dict[str, Any], provider_name: str) -> str:
        """Validate and format a complete response without touching the output file."""
        provider = cfg.providers.get(provider_name)
        if not provider:
            raise RuntimeError("The selected weather provider is missing from Settings")

        if provider_name != "openweathermap":
            raise RuntimeError("Unsupported weather provider")
        if not isinstance(forecast, dict):
            raise RuntimeError("The weather service returned an unreadable response")
        weather = forecast.get("weather")
        main = forecast.get("main")
        if not isinstance(weather, list) or not weather or not isinstance(weather[0], dict) or not isinstance(main, dict):
            raise RuntimeError("The weather service returned incomplete weather data")
        condition = weather[0].get("description")
        if not isinstance(condition, str) or not condition.strip():
            raise RuntimeError("The weather service did not include a condition description")
        temp = self._temperature(main.get("temp"))
        feels_like = self._temperature(main.get("feels_like"))

        condition = condition.strip()
        condition = provider.weather_statuses.get(condition, condition)
        if not isinstance(condition, str) or not condition.strip():
            raise RuntimeError("Check the custom weather descriptions in Settings")
        condition = condition.replace("-", " ").strip()
        if not condition:
            raise RuntimeError("The weather description is empty")
        condition = condition[0].upper() + condition[1:]
        try:
            text = cfg.text.format(condition=condition, temp=temp, feels_like=feels_like)
        except (KeyError, ValueError, IndexError, AttributeError, TypeError):
            raise RuntimeError("Check the overlay text template in Settings") from None
        if not text.strip():
            raise RuntimeError("The overlay text is empty")
        return text

    def format_and_write(
        self, cfg: AppConfig, forecast: Dict[str, Any], provider_name: str, out_file: Path
    ) -> str:
        text = self.format_forecast(cfg, forecast, provider_name)
        atomic_write_text(out_file, text, encoding="utf-8")
        return text
