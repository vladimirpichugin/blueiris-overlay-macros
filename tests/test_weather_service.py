import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from models import AppConfig, ProviderConfig
from weather_service import WeatherService


class WeatherServiceTests(unittest.TestCase):
    def setUp(self):
        self.http = Mock()
        self.service = WeatherService(self.http)
        self.cfg = AppConfig.default_local()
        self.cfg.latitude, self.cfg.longitude = 55.75, 37.61
        self.cfg.providers["openweathermap"].api_key = "test-key"
        self.forecast = {"weather": [{"description": "clear sky"}], "main": {"temp": 3.7, "feels_like": -1.6}}

    def test_formats_complete_forecast_and_applies_translation(self):
        self.cfg.providers["openweathermap"].weather_statuses = {"clear sky": "partly-cloudy"}
        self.assertEqual(self.service.format_forecast(self.cfg, self.forecast, "openweathermap"), "Partly cloudy, 4°C (feels like -2°C)")
        self.http.get_json.assert_not_called()

    def test_fetch_escapes_api_key_in_url(self):
        self.cfg.providers["openweathermap"].api_key = "key&other=value"
        self.http.get_json.return_value = self.forecast
        self.assertEqual(self.service.fetch_forecast(self.cfg), (self.forecast, "openweathermap"))
        url = self.http.get_json.call_args.args[0]
        self.assertIn("appid=key%26other%3Dvalue", url)
        self.assertIn("lat=55.75", url)
        self.assertIn("lang=en", url)

    def test_invalid_response_preserves_last_good_file(self):
        responses = [
            {}, [], {"weather": {}, "main": {}},
            {"weather": [], "main": {}},
            {"weather": [None], "main": {}},
            {"weather": [{"description": ""}], "main": {"temp": 1, "feels_like": 1}},
        ]
        for value in (None, True, "bad", "NaN", float("inf"), {}):
            response = copy.deepcopy(self.forecast)
            response["main"]["temp"] = value
            responses.append(response)
        missing_feels_like = copy.deepcopy(self.forecast)
        del missing_feels_like["main"]["feels_like"]
        responses.append(missing_feels_like)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "weather.txt"
            good = self.service.format_and_write(self.cfg, self.forecast, "openweathermap", path)
            for response in responses:
                with self.subTest(response=response), self.assertRaises(RuntimeError):
                    self.service.format_and_write(self.cfg, response, "openweathermap", path)
                self.assertEqual(path.read_text(encoding="utf-8"), good)

    def test_unsupported_provider_cannot_fetch_or_overwrite_output(self):
        self.cfg.providers = {"unsupported": ProviderConfig(enabled=True, api_url="https://example.test")}
        with self.assertRaises(RuntimeError):
            self.service.fetch_forecast(self.cfg)
        self.http.get_json.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "weather.txt"
            with self.assertRaisesRegex(RuntimeError, "Unsupported"):
                self.service.format_and_write(self.cfg, self.forecast, "unsupported", path)
            self.assertFalse(path.exists())

    def test_invalid_text_template_does_not_write_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "weather.txt"
            for template in ("{missing}", "{temp:.2f}", "", " "):
                self.cfg.text = template
                with self.subTest(template=template), self.assertRaises(RuntimeError):
                    self.service.format_and_write(self.cfg, self.forecast, "openweathermap", path)
                self.assertFalse(path.exists())

    def test_zero_and_numeric_strings_are_valid_temperatures(self):
        self.forecast["main"] = {"temp": 0, "feels_like": "-0.2"}
        self.assertEqual(self.service.format_forecast(self.cfg, self.forecast, "openweathermap"), "Clear sky, 0°C (feels like 0°C)")
