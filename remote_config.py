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
            raise RuntimeError("Remote config disabled")
        if not rs.url:
            raise RuntimeError("Remote URL пустой")
        if not rs.auth_header:
            raise RuntimeError("Auth header пустой")

        data = self.http.get_json(rs.url, headers={"Auth": rs.auth_header})
        cfg = AppConfig.from_dict(data)

        err = cfg.validate()
        if err:
            raise RuntimeError(f"Remote config invalid: {err}")

        log.info("Remote config fetched, version=%s", cfg.version)
        return cfg
