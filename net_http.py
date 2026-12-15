from __future__ import annotations

import logging
import math
import threading
from typing import Any, Dict, Optional

import requests

log = logging.getLogger("http")

_RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}


class _HttpFailure(RuntimeError):
    """A failure message without request credentials or response bodies."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class HttpClient:
    def __init__(self) -> None:
        self._session = requests.Session()
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._closed = threading.Event()
        self._request_active = False
        self._session_closed = False

    def close(self) -> None:
        """Prevent requests; an active request closes its session when it finishes."""
        with self._state_lock:
            self._closed.set()
            if not self._request_active:
                self._close_session()

    def _close_session(self) -> None:
        # Called only while holding _state_lock and when no request is active.
        if not self._session_closed:
            self._session_closed = True
            self._session.close()

    def _get_json_once(
        self, url: str, headers: Optional[Dict[str, str]], timeout: float
    ) -> Dict[str, Any]:
        # Session has mutable state and is shared by the background jobs.
        with self._lock:
            with self._state_lock:
                if self._closed.is_set():
                    raise RuntimeError("HTTP client is closed")
                self._request_active = True
            response = None
            try:
                # requests strips Authorization on a cross-origin redirect, but
                # would forward the custom Auth header used by remote config.
                response = self._session.get(url, headers=headers, timeout=timeout, allow_redirects=False)
                log.debug("GET response status %d", response.status_code)
                if 300 <= response.status_code < 400:
                    raise _HttpFailure(f"HTTP {response.status_code}: redirects are disabled")
                if not 200 <= response.status_code < 300:
                    raise _HttpFailure(
                        f"HTTP {response.status_code}",
                        retryable=response.status_code in _RETRYABLE_STATUSES,
                    )
                try:
                    data = response.json()
                except ValueError:
                    raise _HttpFailure("Server returned invalid JSON") from None
                if not isinstance(data, dict):
                    raise _HttpFailure("Server JSON must be an object")
                if self._closed.is_set():
                    raise RuntimeError("HTTP client is closed")
                return data
            except requests.exceptions.SSLError:
                raise _HttpFailure("HTTP TLS verification failed") from None
            except (requests.ConnectionError, requests.Timeout):
                raise _HttpFailure("HTTP connection failed or timed out", retryable=True) from None
            except requests.RequestException:
                raise _HttpFailure("HTTP request failed") from None
            finally:
                try:
                    if response is not None:
                        response.close()
                finally:
                    with self._state_lock:
                        self._request_active = False
                        if self._closed.is_set():
                            self._close_session()

    def get_json(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 10.0,
        retries: int = 2,
        backoff_sec: float = 0.6,
    ) -> Dict[str, Any]:
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            raise ValueError("retries must be a non-negative integer")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        if isinstance(backoff_sec, bool) or not isinstance(backoff_sec, (int, float)) or not math.isfinite(backoff_sec) or backoff_sec < 0:
            raise ValueError("backoff_sec must be non-negative and finite")

        for attempt in range(retries + 1):
            try:
                return self._get_json_once(url, headers, timeout)
            except _HttpFailure as error:
                # URLs, requests errors and response bodies may contain secrets.
                log.warning("GET failed: %s (attempt %s/%s)", error, attempt + 1, retries + 1)
                if not error.retryable or attempt == retries:
                    raise RuntimeError(str(error)) from None
                if self._closed.wait(backoff_sec * (attempt + 1)):
                    raise RuntimeError("HTTP client is closed") from None
        raise RuntimeError("HTTP request failed")
