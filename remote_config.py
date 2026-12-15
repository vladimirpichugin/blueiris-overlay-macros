from __future__ import annotations
import logging
from net_http import HttpClient
from models import AppConfig, RemoteSettings

log = logging.getLogger("remote_config")


class RemoteConfigClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def fetch(self, rs: RemoteSettings) -> AppConfig:
        if not rs.enabled:
            raise RuntimeError("Remote settings are turned off")
        error = rs.validate()
        if error:
            raise RuntimeError(error)

        data = self.http.get_json(rs.url, headers={"Auth": rs.auth_header})
        if not isinstance(data, dict):
            raise RuntimeError("Remote settings response must be a JSON object")
        try:
            cfg = AppConfig.from_dict(data)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            # Parser exceptions can include a credential copied from the payload.
            raise RuntimeError("The server returned invalid remote settings") from None

        err = cfg.validate()
        if err:
            raise RuntimeError(f"Remote settings are incomplete: {err}")

        log.info("Remote settings fetched, version=%s", cfg.version)
        return cfg
