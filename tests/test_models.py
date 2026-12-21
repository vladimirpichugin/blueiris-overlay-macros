import copy
import unittest

from models import DEFAULT_API_URL, DEFAULT_TEXT, AppConfig, AppSettings, ProviderConfig, RemoteSettings


# This fixture reproduces the default template saved by early releases.
LEGACY_TEMPLATE = (
    "{condition}, {temp}°C ("
    "\u043e\u0449\u0443\u0449\u0430\u0435\u0442\u0441\u044f"
    " {feels_like}°C)"
)


def ready_config():
    config = AppConfig.default_local()
    config.latitude = 55.75
    config.longitude = 37.62
    config.providers["openweathermap"].api_key = "test-key"
    return config


class AppConfigTests(unittest.TestCase):
    def test_default_can_be_loaded_before_setup(self):
        config = AppConfig.default_local()
        self.assertEqual(AppConfig.from_dict(config.to_dict()), config)
        self.assertIsNotNone(config.validate())
        self.assertEqual(AppConfig.from_dict({}).providers, {})
        self.assertEqual(config.text, "{condition}, {temp}°C (feels like {feels_like}°C)")
        self.assertIn("lang=en", config.providers["openweathermap"].api_url)

    def test_legacy_defaults_load_in_english_without_mutating_input(self):
        payload = ready_config().to_dict()
        payload["text"] = LEGACY_TEMPLATE
        provider = payload["providers"]["openweathermap"]
        provider["api_url"] = DEFAULT_API_URL.replace("lang=en", "lang=ru")
        provider["weather_statuses"] = {"clear sky": "Clear skies"}
        original = copy.deepcopy(payload)

        loaded = AppConfig.from_dict(payload)

        self.assertEqual(loaded.text, DEFAULT_TEXT)
        self.assertEqual(loaded.providers["openweathermap"].api_url, DEFAULT_API_URL)
        self.assertEqual(loaded.providers["openweathermap"].api_key, "test-key")
        self.assertEqual(loaded.providers["openweathermap"].weather_statuses, provider["weather_statuses"])
        self.assertEqual(payload, original)
        self.assertEqual(AppConfig.from_dict(loaded.to_dict()), loaded)

    def test_migration_preserves_custom_templates_and_endpoints(self):
        payload = ready_config().to_dict()
        payload["text"] = "Weather: " + LEGACY_TEMPLATE
        legacy_url = DEFAULT_API_URL.replace("lang=en", "lang=ru")
        urls = (
            "https://example.test/weather?lang=ru&lat={lat}&lon={lon}&key={api_key}",
            legacy_url + "&mode=json",
            DEFAULT_API_URL.replace("lang=en", "lang=fr"),
        )
        for url in urls:
            with self.subTest(url=url):
                payload["providers"]["openweathermap"]["api_url"] = url
                self.assertEqual(AppConfig.from_dict(payload).to_dict(), payload)

    def test_migration_does_not_change_other_providers(self):
        payload = {"providers": {"custom": {"api_url": DEFAULT_API_URL.replace("lang=en", "lang=ru")}}}
        config = AppConfig.from_dict(payload)
        self.assertEqual(config.providers["custom"].api_url, payload["providers"]["custom"]["api_url"])

    def test_ready_config_round_trips(self):
        config = ready_config()
        self.assertIsNone(config.validate())
        self.assertEqual(AppConfig.from_dict(config.to_dict()), config)

    def test_malformed_objects_raise_clear_value_errors(self):
        invalid = [None, [], "", {"providers": []}, {"providers": None},
                   {"providers": {"openweathermap": []}}, {"providers": {"": {}}}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                AppConfig.from_dict(value)

    def test_coordinates_reject_non_numeric_non_finite_and_out_of_range_values(self):
        for name, limit in (("latitude", 90), ("longitude", 180)):
            for value in (True, "55", [], float("nan"), float("inf"), -float("inf"),
                          limit + 1, -limit - 1, 10 ** 1000):
                with self.subTest(name=name, value=type(value).__name__), self.assertRaisesRegex(ValueError, name):
                    AppConfig.from_dict({name: value})
            for value in (-limit, 0, limit, None):
                with self.subTest(name=name, value=value):
                    self.assertEqual(getattr(AppConfig.from_dict({name: value}), name), value)

    def test_interval_requires_a_positive_integer(self):
        for value in (0, -1, 1.5, "5", None, True, 10 ** 100):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "update_interval"):
                AppConfig.from_dict({"update_interval": value})
        self.assertEqual(AppConfig.from_dict({"update_interval": 10080}).update_interval, 10080)

    def test_text_template_rejects_invalid_fields_and_formatting(self):
        for template in (None, "", " ", "{", "{}", "{unknown}", "{temp.real}",
                         "{condition[0]}", "{temp:.1f}", "{temp:{condition}}",
                         "{temp!z}", "{temp:999999999999}"):
            with self.subTest(template=template), self.assertRaisesRegex(ValueError, "text"):
                AppConfig.from_dict({"text": template})

    def test_text_template_supports_literals_escaped_braces_and_string_formats(self):
        template = "{{Weather}}: {condition!s} {temp:>3} / {feels_like}"
        self.assertEqual(AppConfig.from_dict({"text": template}).text, template)

    def test_validate_catches_invalid_direct_mutation(self):
        config = ready_config()
        config.latitude = float("nan")
        self.assertIn("latitude", config.validate())
        config = ready_config()
        config.providers["openweathermap"].enabled = "false"
        self.assertIn("enabled", config.validate())
        config = ready_config()
        config.providers = []
        self.assertIn("providers", config.validate())

    def test_readiness_requires_enabled_supported_provider_and_required_key(self):
        config = ready_config()
        provider = config.providers["openweathermap"]
        provider.api_key = "  "
        self.assertIn("API key", config.validate())
        provider.api_url = "https://example.com/weather"
        self.assertIsNone(config.validate())
        provider.enabled = False
        self.assertIn("Enable a weather provider", config.validate())
        provider.enabled = True
        config.providers = {"unsupported": provider}
        self.assertIn("Unsupported weather provider", config.validate())


class ProviderConfigTests(unittest.TestCase):
    def test_rejects_malformed_types_instead_of_coercing(self):
        for value in ({"enabled": "false"}, {"enabled": 0}, {"api_url": 1},
                      {"api_key": None}, {"weather_statuses": []},
                      {"weather_statuses": {"clear": 1}}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ProviderConfig.from_dict(value)

    def test_url_requires_http_and_supported_template_fields(self):
        for url in ("file:///etc/passwd", "example.com", "https://", "https://host:wrong",
                    "https://host:65536", "https://host:0", "https://ho st/", "https://host/\n",
                    "https://user:password@host/", "https://user@host/",
                    "https://host/{latitude}", "https://host/{lat.real}", "https://host/{"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "api_url"):
                ProviderConfig.from_dict({"api_url": url})
        provider = ProviderConfig.from_dict({"api_url": "https://example.com/?lat={lat:.6f}&lon={lon}&key={api_key}"})
        self.assertIn("{lat:.6f}", provider.api_url)

    def test_serialized_statuses_are_detached_from_model(self):
        provider = ProviderConfig(weather_statuses={"clear": "Clear skies"})
        serialized = provider.to_dict()
        serialized["weather_statuses"]["clear"] = "Changed"
        self.assertEqual(provider.weather_statuses["clear"], "Clear skies")


class RemoteSettingsTests(unittest.TestCase):
    def test_disabled_defaults_are_valid_but_enabled_requires_credentials(self):
        self.assertIsNone(RemoteSettings().validate())
        settings = RemoteSettings.from_dict({"enabled": True})
        self.assertIn("address", settings.validate())
        settings.url = "https://example.com/config"
        self.assertIn("access token", settings.validate())
        settings.auth_header = "test-token"
        self.assertIsNone(settings.validate())

    def test_rejects_header_injection_and_bad_json_types(self):
        for value in ({"enabled": "true"}, {"url": []}, {"url": "file:///config"},
                      {"auth_header": "token\r\nOther: injected"}, {"auth_header": "token-\u2603"},
                      {"auth_header": " token"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                RemoteSettings.from_dict(value)


class AppSettingsTests(unittest.TestCase):
    def test_all_legacy_aliases_round_trip_to_canonical_field(self):
        for source in ({"weather_file": "overlay/weather.txt"}, {"weather_txt": "overlay/weather.txt"},
                       {"output_weather_file": "overlay/weather.txt"},
                       {"paths": {"weather_file": "overlay/weather.txt"}},
                       {"output": {"weather_file": "overlay/weather.txt"}}):
            with self.subTest(source=source):
                settings = AppSettings.from_dict(source)
                self.assertEqual(settings.weather_file, "overlay/weather.txt")
                self.assertEqual(AppSettings.from_dict(settings.to_dict()), settings)

    def test_alias_precedence_and_whitespace_fallback(self):
        source = {"weather_file": "  ", "weather_txt": " legacy.txt ",
                  "output_weather_file": "other.txt", "paths": {"weather_file": "nested.txt"}}
        self.assertEqual(AppSettings.from_dict(source).weather_file, "legacy.txt")
        source["weather_file"] = "canonical.txt"
        self.assertEqual(AppSettings.from_dict(source).weather_file, "canonical.txt")

    def test_malformed_settings_are_not_silently_discarded(self):
        for value in ([], None, {"remote": []}, {"weather_file": 123},
                      {"paths": []}, {"weather_file": "bad\0path"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                AppSettings.from_dict(value)


if __name__ == "__main__":
    unittest.main()
