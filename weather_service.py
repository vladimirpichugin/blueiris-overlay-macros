from __future__ import annotations
import logging
from typing import Any, Dict, Optional, Tuple

from net_http import HttpClient
from models import AppConfig, ProviderConfig
from jsonio import atomic_write_text

log = logging.getLogger("weather")


class WeatherService:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def _pick_provider(self, cfg: AppConfig) -> Optional[Tuple[str, ProviderConfig]]:
        for name, p in cfg.providers.items():
            if p.enabled:
                return name, p
        return None

    def fetch_forecast(self, cfg: AppConfig) -> Tuple[Dict[str, Any], str]:
        picked = self._pick_provider(cfg)
        if not picked:
            raise RuntimeError("Нет включённого провайдера")
        name, provider = picked

        if cfg.latitude is None or cfg.longitude is None:
            raise RuntimeError("Не заданы latitude/longitude")

        if "{api_key}" in provider.api_url and not provider.api_key:
            raise RuntimeError("Не задан api_key (OpenWeatherMap)")

        url = provider.api_url.format(
            lat=cfg.latitude,
            lon=cfg.longitude,
            api_key=provider.api_key,
        )
        data = self.http.get_json(url)
        return data, name

    def format_and_write(self, cfg: AppConfig, forecast: Dict[str, Any], provider_name: str, out_file) -> str:
        provider = cfg.providers.get(provider_name)
        if not provider:
            raise RuntimeError("Провайдер не найден в конфиге")

        condition = ""
        temp = ""
        feels_like = ""

        if provider_name == "openweathermap":
            w = (forecast.get("weather") or [{}])[0] or {}
            main = forecast.get("main") or {}
            condition = str(w.get("description") or "").strip()
            temp = str(round(float(main.get("temp")))) if main.get("temp") is not None else ""
            feels_like = str(round(float(main.get("feels_like")))) if main.get("feels_like") is not None else ""

        if provider.weather_statuses and condition:
            condition = provider.weather_statuses.get(condition, condition)

        condition = condition.replace("-", " ").strip()
        if condition:
            condition = condition[0].upper() + condition[1:]

        text = cfg.text.format(condition=condition, temp=temp, feels_like=feels_like)
        atomic_write_text(out_file, text, encoding="utf-8")
        return text
