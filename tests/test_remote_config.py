import unittest
from unittest.mock import Mock

from models import AppConfig, RemoteSettings
from remote_config import RemoteConfigClient


class RemoteConfigClientTests(unittest.TestCase):
    def setUp(self):
        self.http = Mock()
        self.client = RemoteConfigClient(self.http)
        self.settings = RemoteSettings(enabled=True, url="https://example.test/config", auth_header="test-token")
        config = AppConfig.default_local()
        config.latitude, config.longitude = 55, 37
        config.providers["openweathermap"].api_key = "test-key"
        self.payload = config.to_dict()

    def test_valid_config_preserves_auth_contract(self):
        self.http.get_json.return_value = self.payload
        result = self.client.fetch(self.settings)
        self.assertEqual(result.to_dict(), self.payload)
        self.http.get_json.assert_called_once_with(self.settings.url, headers={"Auth": "test-token"})

    def test_invalid_remote_settings_do_not_make_request(self):
        for settings in (
            RemoteSettings(),
            RemoteSettings(enabled=True, url="https://example.test"),
            RemoteSettings(enabled=True, url="file:///config.json", auth_header="test"),
            RemoteSettings(enabled=True, url="https://example.test", auth_header="test\r\nInjected: value"),
        ):
            with self.subTest(settings=settings), self.assertRaises(RuntimeError):
                self.client.fetch(settings)
        self.http.get_json.assert_not_called()

    def test_non_object_and_malformed_config_are_rejected(self):
        for data in ([], "data", None, {"providers": []}, {"update_interval": "synthetic-private-token"}):
            self.http.get_json.return_value = data
            with self.subTest(data=data), self.assertRaises(RuntimeError) as caught:
                self.client.fetch(self.settings)
            self.assertNotIn("synthetic-private-token", str(caught.exception))

    def test_incomplete_config_is_rejected(self):
        self.payload["latitude"] = None
        self.http.get_json.return_value = self.payload
        with self.assertRaisesRegex(RuntimeError, "Remote settings are incomplete"):
            self.client.fetch(self.settings)
