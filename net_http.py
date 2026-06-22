from __future__ import annotations
import logging
import time
from typing import Any, Dict, Optional
import requests

log = logging.getLogger("http")


class HttpClient:
    def __init__(self) -> None:
        self._session = requests.Session()

    def get_json(
            self,
            url: str,
            headers: Optional[Dict[str, str]] = None,
            timeout: float = 10.0,
            retries: int = 2,
            backoff_sec: float = 0.6,
    ) -> Dict[str, Any]:
        last_err: Optional[Exception] = None
        for attempt in range(retries + 1):
            try:
                r = self._session.get(url, headers=headers, timeout=timeout)
                if r.status_code >= 400:
                    raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
                return r.json()
            except Exception as e:
                last_err = e
                log.warning("GET failed (%s), attempt=%s url=%s", e, attempt + 1, url)
                if attempt < retries:
                    time.sleep(backoff_sec * (attempt + 1))
        raise RuntimeError(str(last_err) if last_err else "Unknown network error")
