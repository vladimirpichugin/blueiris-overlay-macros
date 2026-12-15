"""A bounded webview journal and a rotating file, both fed only sanitized text."""

from __future__ import annotations

import logging
import re
from collections import deque
from contextlib import contextmanager, suppress
from copy import copy
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Iterator

_LOGGERS = (
    "app",
    "app_controller",
    "frontend",
    "http",
    "jsonio",
    "logging_setup",
    "models",
    "net_http",
    "paths",
    "remote_config",
    "scheduler",
    "scheduler_service",
    "ui_webview",
    "weather_service",
)
_LIMIT = 400
_BYTES = 2_000_000
_BACKUPS = 5
_HEADER = re.compile(
    r"(?m)^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:[,.]\d+)? (DEBUG|INFO|WARNING|ERROR|CRITICAL) "
)
_PROFILE = re.compile(r'(?i)(?<![\\/])([\\/]+(?:Users|home)[\\/]+)[^\\/\r\n"]+')
_URL = re.compile(
    r"(?i)(?:\b(?:https?|wss?|ftp|file)(?::|%3a)(?:\\?/|%2f){2}"
    r"|\b(?:GET|POST|PUT|PATCH|HEAD|DELETE)[ \t]+/|(?<![\w/])//)\S*"
)
_QUERY = re.compile(r"(?i)(?:\?|%3f)[^\s]*")
# Header values and quoted JSON strings can contain spaces and punctuation.
# Discard the rest of the affected line rather than guessing where a secret ends.
_FIELD = re.compile(
    r"""(?i)(?<![a-z0-9])(?:auth(?:orization|[-_ ]?header)?|(?:api[-_ ]?)?key|app[-_ ]?id|"""
    r"""(?:access[-_ ]?|refresh[-_ ]?)?token|secret|password|query|params|"""
    r"""(?:api[-_ ]?)?url|host|lat(?:itude)?|lon(?:gitude)?|lng|coords?|coordinates)"""
    r"""[\\'"]*[ \t]*(?::|=|%3a|%3d)[ \t]*(?:\r?\n[ \t]*)?[^\r\n]*"""
)
_CREDENTIAL = re.compile(
    r"(?i)\b(?:basic|bearer)[ \t]+\S+|\b(?:api[-_ ]?key|token|auth)[ \t]+[\w.+~%/=-]{10,}"
    r"|\b[a-f0-9]{32,}\b|\beyJ[\w-]+\.[\w-]+\.[\w-]+"
)
_COORDINATES = re.compile(r"(?<!\d)[+-]?\d{1,3}\.\d+[ \t]*[,;][ \t]*[+-]?\d{1,3}\.\d+")


def redact(text: str) -> str:
    """Apply to the complete rendered record, including nested exception messages."""
    text = _PROFILE.sub(r"\1<user>", text)
    for pattern in (_URL, _QUERY, _FIELD, _CREDENTIAL, _COORDINATES):
        text = pattern.sub("[redacted]", text)
    return text


class _LogFile(RotatingFileHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        # Surface errors swallowed by StreamHandler and RotatingFileHandler to Journal.
        raise


class Journal(logging.Handler):
    def __init__(self, logs_dir: Path | None = None, *, debug: bool = False) -> None:
        super().__init__()
        self.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s [%(threadName)s] %(name)s:%(lineno)d %(message)s"
            )
        )
        self._entries: deque[tuple[str, str]] = deque(maxlen=_LIMIT)
        self._last_error = ""
        self._revision = 0
        self._debug = debug
        self._path = ""
        self._disk: _LogFile | None = None
        if logs_dir is None:
            return
        path = logs_dir / "app.log"
        try:
            logs_dir.mkdir(parents=True, exist_ok=True)
            self._restore(path)
            self._disk = _LogFile(
                path,
                maxBytes=_BYTES,
                backupCount=_BACKUPS,
                encoding="utf-8",
                errors="backslashreplace",
            )
            self._path = redact(str(path))
        except (OSError, ValueError):
            self._disk_failed()

    def _append(self, level: str, text: str) -> None:
        self._entries.append((level, text))
        self._revision += 1
        if level in ("ERROR", "CRITICAL"):
            self._last_error = text

    def _restore(self, path: Path) -> None:
        # Read newest files first. Older builds used timestamps without milliseconds.
        history: deque[tuple[str, str]] = deque()
        for index in range(_BACKUPS + 1):
            filename = path if not index else path.with_name(f"{path.name}.{index}")
            try:
                with filename.open("rb") as stream:
                    stream.seek(max(0, stream.seek(0, 2) - _BYTES))
                    text = (
                        stream.read(_BYTES).decode("utf-8", errors="replace").replace("\r\n", "\n")
                    )
            except OSError:
                continue
            matches = deque(_HEADER.finditer(text), maxlen=_LIMIT - len(history))
            end = len(text)
            for match in reversed(matches):
                history.appendleft((match[1], redact(text[match.start() : end].rstrip())))
                end = match.start()
            if len(history) == _LIMIT:
                break
        for entry in history:
            self._append(*entry)

    def _close_disk(self) -> None:
        if self._disk is not None:
            with suppress(OSError, ValueError):
                self._disk.close()
            self._disk = None

    def _disk_failed(self) -> None:
        self._close_disk()
        self._path = ""
        self._append("ERROR", "Cannot write app.log. New events are available in memory only.")

    def emit(self, record: logging.LogRecord) -> None:
        # Handler.handle holds our lock. Never retain records, arguments or exception frames.
        try:
            text = redact(self.format(copy(record)))
        except Exception:
            self._append("ERROR", "Could not format a log entry.")
            return
        self._append(record.levelname, text)
        if self._disk is not None:
            clean = logging.LogRecord(record.name, record.levelno, "", 0, text, (), None)
            try:
                self._disk.handle(clean)
            except Exception:
                self._disk_failed()

    def snapshot(self, since: int = -1) -> dict[str, Any]:
        with self.lock:
            if since == self._revision:
                return {"revision": self._revision}
            return {
                "revision": self._revision,
                "debug": self._debug,
                "path": self._path,
                "entries": [{"level": level, "text": text} for level, text in self._entries],
                "last_error": self._last_error,
            }

    def set_debug(self, enabled: bool) -> None:
        with self.lock:
            if self._debug != enabled:
                self._debug = enabled
                self._revision += 1
            for name in _LOGGERS:
                target = logging.getLogger(name)
                if self in target.handlers:
                    target.setLevel(logging.DEBUG if enabled else logging.INFO)

    def close(self) -> None:
        with self.lock:
            self._close_disk()
        super().close()


@contextmanager
def setup_logging(logs_dir: Path, *, debug: bool = False) -> Iterator[Journal]:
    """Limit verbosity to the app. In particular, never enable urllib3 request logs."""
    journal = Journal(logs_dir, debug=debug)
    previous = {}
    try:
        for name in _LOGGERS:
            target = logging.getLogger(name)
            previous[target] = (target.level, target.propagate, target.handlers)
            target.propagate = False
            target.handlers = [journal]
        journal.set_debug(debug)
        yield journal
    finally:
        for target, (level, propagate, handlers) in previous.items():
            target.setLevel(level)
            target.handlers = handlers
            target.propagate = propagate
        journal.close()
