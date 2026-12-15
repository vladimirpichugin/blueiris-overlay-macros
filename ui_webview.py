"""Small pywebview adapter; application logic lives in app_controller."""

from __future__ import annotations

import logging
import sys
import threading
import time
import traceback
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import webview

from app_controller import AppController
from app_info import __version__
from logging_setup import Journal, setup_logging
from paths import AppPaths

log = logging.getLogger(__name__)


class JSApi:
    # Slots prevent the bridge from recursively exposing controller internals.
    __slots__ = ("_controller", "_journal")

    def __init__(self, controller: AppController, journal: Journal) -> None:
        self._controller = controller
        self._journal = journal

    def get_log(self, since: int = -1) -> dict[str, Any]:
        return self._journal.snapshot(since)

    def set_debug(self, enabled: bool) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            raise TypeError("Expected a boolean.")
        self._journal.set_debug(enabled)
        log.info("Verbose logging %s", "enabled" if enabled else "disabled")
        return self._journal.snapshot()

    def report_error(self, kind: str, line: int, column: int) -> None:
        # Never pass field values, snippets, request addresses or rejected objects to the log.
        if kind not in (
            "TypeError",
            "RangeError",
            "ReferenceError",
            "SyntaxError",
            "Promise",
            "Bridge",
        ):
            kind = "Error"
        if line == 0:
            logging.getLogger("frontend").error("WebView %s failure", kind)
        elif type(line) is int and type(column) is int:
            logging.getLogger("frontend").error(
                "%s in the bundled page at line %d, column %d", kind, line, column
            )

    def _invoke(self, action, *args) -> dict[str, Any]:
        try:
            return action(*args)
        except Exception as exc:
            # pywebview normally forwards exception messages directly to JavaScript.
            # For unexpected failures, keep only the exception type and frame locations.
            frames = [
                f"  {Path(frame.f_code.co_filename).name}:{line} in {frame.f_code.co_name}"
                for frame, line in traceback.walk_tb(exc.__traceback__)
            ]
            log.error("WebView action failed (%s)\n%s", type(exc).__name__, "\n".join(frames))
            raise RuntimeError("The action failed. Check Diagnostics.") from None

    def get_state(self) -> dict[str, Any]:
        return self._invoke(self._controller.api_get_state)

    def update_weather(self) -> dict[str, Any]:
        return self._invoke(self._controller.api_update_weather)

    def update_config(self) -> dict[str, Any]:
        return self._invoke(self._controller.api_update_config)

    def open(self, what: str) -> dict[str, Any]:
        return self._invoke(self._controller.api_open, what)

    def save_remote(self, url: str, auth_header: str) -> dict[str, Any]:
        return self._invoke(self._controller.api_save_remote, url, auth_header)

    def skip_remote_and_save_owm(
        self, api_key: str, lat: float, lon: float, interval_min: int
    ) -> dict[str, Any]:
        return self._invoke(
            self._controller.api_skip_remote_and_save_owm, api_key, lat, lon, interval_min
        )


def load_ui_html(resources_dir: Path) -> str:
    """Load the bundled page without relative URLs or a local asset server."""
    html = (resources_dir / "index.html").read_text(encoding="utf-8-sig")
    assets = (
        ('<link rel="stylesheet" href="app.css"/>', "app.css", "style"),
        ('<script src="app.js"></script>', "app.js", "script"),
    )
    for reference, filename, tag in assets:
        if html.count(reference) != 1:
            raise ValueError(f"Invalid index.html: expected exactly one reference to {filename}")
        content = (resources_dir / filename).read_text(encoding="utf-8-sig")
        html = html.replace(reference, f"<{tag}>\n{content}\n</{tag}>")
    return html


def create_app_window(
    controller: AppController,
    *,
    journal: Journal | None = None,
    hidden: bool = False,
    width: int = 1040,
    height: int = 720,
) -> webview.Window:
    """Use one resource-loading path for desktop startup and the WebView test."""
    window = webview.create_window(
        f"BlueIris Overlay Macros {__version__}",
        html=load_ui_html(controller.paths.resources_dir),
        js_api=JSApi(controller, journal or Journal()),
        width=width,
        height=height,
        min_size=(640, 480),
        text_select=True,
        hidden=hidden,
    )
    if window is None:
        raise RuntimeError("Could not open the app window.")
    window.events.closed += controller.close
    return window


def _thread_error(args: threading.ExceptHookArgs) -> None:
    if args.exc_type is not SystemExit:
        log.error(
            "Background task failed", exc_info=(args.exc_type, args.exc_value, args.exc_traceback)
        )


def _check_window(window: webview.Window, directory: Path) -> None:
    """Run the packaged bridge with temporary data and no scheduler or network."""
    passed = threading.Event()

    def check() -> None:
        try:
            if not window.events.loaded.wait(15):
                return
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if window.evaluate_js("!document.getElementById('btnSettings').disabled"):
                    break
                time.sleep(0.1)
            window.evaluate_js("""
                document.getElementById('btnCloseSettings').click();
                document.getElementById('btnDiagnostics').click();
            """)
            while time.monotonic() < deadline:
                if window.evaluate_js("""
                    !document.getElementById('diagnostics').hidden &&
                    document.getElementById('logEntries').textContent.includes('BlueIris Overlay Macros') &&
                    getComputedStyle(document.getElementById('appContent')).display === 'grid'
                """):
                    passed.set()
                    break
                time.sleep(0.1)
        finally:
            window.destroy()

    webview.start(check, private_mode=True, storage_path=str(directory / "browser"))
    if not passed.is_set():
        raise RuntimeError("The packaged WebView failed its startup check.")


def _run(paths: AppPaths, *, self_test: bool = False) -> None:
    with setup_logging(paths.logs_dir, debug=self_test or "--debug" in sys.argv) as journal:
        previous_hook = threading.excepthook
        threading.excepthook = _thread_error
        try:
            log.info(
                "BlueIris Overlay Macros %s, Python %s, %s",
                __version__,
                sys.version.split()[0],
                sys.platform,
            )
            controller = AppController(paths=paths)
            try:
                window = create_app_window(controller, journal=journal, hidden=self_test)
                if self_test:
                    _check_window(window, paths.base_dir)
                else:
                    webview.start(controller.start, debug=False)
            finally:
                controller.close()
        except Exception:
            log.exception("Application failed")
            raise
        finally:
            threading.excepthook = previous_hook
            log.info("Application closed")


def run_web_ui() -> None:
    paths = AppPaths.default()
    if "--self-test" in sys.argv:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            isolated = replace(
                paths,
                base_dir=root,
                config_file=root / "config.json",
                settings_file=root / "settings.json",
                weather_file=root / "weather.txt",
                logs_dir=root / "logs",
            )
            _run(isolated, self_test=True)
    else:
        _run(paths)
