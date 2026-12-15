"""Optional real WebView smoke test, isolated from normal unittest discovery.

Run python tests/smoke_webview.py on a desktop with pywebview installed.
The window stays hidden; application files and browser storage are temporary.
Weather requests and scheduling are mocked. A subprocess timeout also bounds
renderer startup failures that cannot be interrupted from Python's GUI thread.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_WEATHER = "Clear, 12°C (feels like 10°C)"


def run_child() -> int:
    sys.path.insert(0, str(ROOT))
    import webview

    from app_controller import AppController
    from app_info import __version__
    from logging_setup import setup_logging
    from net_http import HttpClient
    from paths import AppPaths
    from scheduler_service import SchedulerService
    from ui_webview import create_app_window

    with TemporaryDirectory(prefix="blueiris-webview-smoke-") as directory, setup_logging(
        Path(directory) / "logs"
    ) as journal:
        temporary = Path(directory)
        paths = AppPaths(
            app_dir=temporary,
            bundle_dir=ROOT,
            base_dir=temporary,
            config_file=temporary / "config.json",
            settings_file=temporary / "settings.json",
            weather_file=temporary / "weather.txt",
            logs_dir=temporary / "logs",
            resources_dir=ROOT / "resources",
        )
        http = Mock(spec=HttpClient)
        http.get_json.return_value = {
            "weather": [{"description": "clear"}],
            "main": {"temp": 12, "feels_like": 10},
        }
        controller = AppController(paths=paths, http=http, scheduler=Mock(spec=SchedulerService))
        window = create_app_window(controller, journal=journal, width=640, height=480, hidden=True)
        results: list[Exception | None] = []

        def verify() -> None:
            deadline = time.monotonic() + 15

            def wait_for(expression: str, description: str) -> None:
                while time.monotonic() < deadline:
                    if window.evaluate_js(expression):
                        return
                    time.sleep(0.05)
                raise AssertionError(f"Timed out waiting for {description}")

            def check(expression: str, description: str) -> None:
                if not window.evaluate_js(expression):
                    details = window.evaluate_js("""
                        (() => {
                          const advanced = document.getElementById('advancedSettings');
                          const preview = document.getElementById('configPreview');
                          return {
                            advancedOpen: advanced.open,
                            previewVisible: preview.checkVisibility(),
                            previewHeight: preview.offsetHeight
                          };
                        })()
                    """)
                    raise AssertionError(f"{description}: {details}")

            def check_layout() -> None:
                layout = window.evaluate_js("""
                    (() => {
                      const card = document.querySelector('.modalCard');
                      const rect = card.getBoundingClientRect();
                      return {
                        viewportWidth: document.documentElement.clientWidth,
                        viewportHeight: window.innerHeight,
                        pageWidth: document.documentElement.scrollWidth,
                        cardWidth: card.clientWidth,
                        cardScrollWidth: card.scrollWidth,
                        cardHeight: card.clientHeight,
                        cardScrollHeight: card.scrollHeight,
                        top: rect.top,
                        bottom: rect.bottom,
                        overflowY: getComputedStyle(card).overflowY
                      };
                    })()
                """)
                assert 0 < layout["viewportWidth"] <= 640, layout
                assert layout["pageWidth"] <= layout["viewportWidth"], layout
                assert layout["cardScrollWidth"] <= layout["cardWidth"], layout
                assert layout["top"] >= 0, layout
                assert layout["bottom"] <= layout["viewportHeight"] + 1, layout
                assert layout["overflowY"] == "auto", layout
                if layout["cardScrollHeight"] > layout["cardHeight"]:
                    check(
                        "(() => { const card = document.querySelector('.modalCard'); "
                        "card.scrollTop = card.scrollHeight; return card.scrollTop > 0; })()",
                        "The settings card must scroll in a short window",
                    )

            try:
                if not window.events.loaded.wait(15):
                    raise AssertionError("The hidden WebView did not load within 15 seconds")
                wait_for(
                    "typeof window.pywebview?.api?.get_state === 'function' && "
                    "!document.getElementById('btnSettings').disabled",
                    "the Python bridge and initial state",
                )
                check(
                    "getComputedStyle(document.documentElement).getPropertyValue('--bg').trim() === '#f2f5f8' && "
                    "getComputedStyle(document.querySelector('.grid')).display === 'grid' && "
                    "getComputedStyle(document.body).backgroundColor === 'rgb(242, 245, 248)'",
                    "The production page must apply its bundled stylesheet",
                )
                check("!document.getElementById('modal').hidden", "First-run settings must open")
                check(
                    "document.documentElement.lang === 'en' && "
                    "document.getElementById('settingsTitle').textContent === \"Set up your overlay\" && "
                    "document.getElementById('btnSettings').textContent === 'Settings'",
                    "The app and first-run guidance must be in English",
                )
                check(
                    "!document.getElementById('tabSkip').hidden && "
                    "!document.getElementById('advancedSettings').open",
                    "First run must show OpenWeatherMap with advanced settings collapsed",
                )
                check_layout()
                window.evaluate_js("document.getElementById('remoteTab').click()")
                check("!document.getElementById('tabRemote').hidden", "The managed setup tab must open")
                check_layout()
                window.evaluate_js("document.getElementById('localTab').click()")
                check("!document.getElementById('tabSkip').hidden", "The OpenWeatherMap tab must open")
                check_layout()
                window.evaluate_js("""
                    document.getElementById('owmKey').value = 'smoke-test-key';
                    document.getElementById('owmLat').value = '0';
                    document.getElementById('owmLon').value = '37,6173';
                    document.getElementById('owmInterval').value = '7';
                    document.getElementById('localForm').requestSubmit();
                """)
                wait_for(
                    "document.getElementById('modal').hidden && "
                    f"document.getElementById('weatherText').textContent === {json.dumps(EXPECTED_WEATHER)}",
                    "saved settings and the resulting weather text",
                )
                assert paths.weather_file.read_text(encoding="utf-8") == EXPECTED_WEATHER
                assert http.get_json.call_count == 1, "Only one mocked weather request is expected"
                check(
                    "!document.getElementById('configPreview').textContent.includes('smoke-test-key')",
                    "The configuration preview must hide the API key",
                )
                check(
                    "document.documentElement.scrollWidth <= document.documentElement.clientWidth",
                    "The main page must not overflow horizontally",
                )
                check(
                    "document.getElementById('sourceSummary').textContent === 'OpenWeatherMap' && "
                    "document.getElementById('updateSchedule').textContent === 'Every 7 minutes' && "
                    "/\\d/.test(document.getElementById('lastUpdated').textContent)",
                    "The dashboard must show a readable source, schedule, and update time",
                )
                check(
                    "!document.getElementById('appContent').contains(document.getElementById('configPreview')) && "
                    "!document.getElementById('appContent').innerText.includes('api_key') && "
                    f"!document.getElementById('appContent').innerText.includes({json.dumps(str(temporary))})",
                    "The dashboard must keep file paths and raw configuration out of view",
                )
                window.evaluate_js("document.getElementById('btnSettings').click()")
                check("!document.getElementById('modal').hidden", "Settings must reopen after first run")
                check(
                    "document.getElementById('owmKey').value === 'smoke-test-key' && "
                    "document.getElementById('owmLat').value === '0' && "
                    "document.getElementById('owmLon').value === '37.6173' && "
                    "document.getElementById('owmInterval').value === '7'",
                    "Reopened settings must retain all saved values, including zero latitude",
                )
                check_layout()
                check(
                    "!document.getElementById('configPreview').checkVisibility()",
                    "Advanced configuration must stay hidden when settings open",
                )
                window.evaluate_js("""
                    document.getElementById('advancedSummary').focus();
                    document.getElementById('modal').dispatchEvent(new KeyboardEvent('keydown', {key: 'Tab', cancelable: true}));
                """)
                check(
                    "document.activeElement === document.getElementById('btnCloseSettings')",
                    "Keyboard focus must wrap past collapsed advanced settings",
                )
                window.evaluate_js("document.getElementById('advancedSettings').open = true")
                check(
                    "document.getElementById('configPreview').checkVisibility() && "
                    "!document.getElementById('configPreview').textContent.includes('smoke-test-key')",
                    "Expanded advanced settings must show the configuration with its API key hidden",
                )
                check_layout()
                window.evaluate_js("document.getElementById('btnCloseSettings').click(); document.getElementById('btnAbout').click()")
                check(
                    "!document.getElementById('aboutPanel').hidden && "
                    f"document.getElementById('appVersion').textContent === 'Version {__version__}' && "
                    "document.getElementById('btnEmail').textContent.includes('vladimir@pichug.in') && "
                    "document.getElementById('btnRepository').textContent.includes('vladimirpichugin/blueiris-overlay-macros')",
                    "About must identify the installed application, author contact, and repository",
                )
                window.evaluate_js("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))")
                check("document.getElementById('aboutPanel').hidden", "Escape must dismiss About")
                logging.getLogger("app").info("Example startup")
                try:
                    raise RuntimeError("Failure in smoke test, api_key=synthetic-secret")
                except RuntimeError:
                    logging.getLogger("app").exception("Example failure")
                window.evaluate_js("document.getElementById('btnDiagnostics').click()")
                wait_for("document.getElementById('logEntries').textContent.includes('Traceback')", "diagnostics")
                check(
                    "document.getElementById('logEntries').textContent.includes('Example startup') && "
                    "!document.getElementById('logEntries').textContent.includes('synthetic-secret') && "
                    "!document.getElementById('btnLogFile').disabled && "
                    "!document.getElementById('btnCopyError').disabled && "
                    "document.documentElement.scrollWidth <= document.documentElement.clientWidth",
                    "Complete redacted logs must fit a small window",
                )
                window.evaluate_js("""
                    document.getElementById('errorsOnly').click();
                    document.getElementById('logSearch').value = 'SMOKE TEST';
                    document.getElementById('logSearch').dispatchEvent(new Event('input'));
                    document.getElementById('debugMode').click();
                """)
                wait_for("document.getElementById('logFeedback').textContent.includes('until exit')", "debug toggle")
                check(
                    "!document.getElementById('logEntries').textContent.includes('Example startup') && "
                    "document.getElementById('logEntries').textContent.includes('Example failure')",
                    "Log search must retain the matching traceback",
                )
                assert journal.snapshot()["debug"]
                results.append(None)
            except Exception as exc:
                results.append(exc)
            finally:
                window.destroy()

        try:
            webview.start(
                verify,
                gui="edgechromium" if sys.platform == "win32" else None,
                debug=False,
                private_mode=True,
                storage_path=str(temporary / "browser"),
            )
        except webview.WebViewException as exc:
            print(f"WebView runtime unavailable: {exc}", file=sys.stderr)
            return 2
        finally:
            controller.close()
            if window.events.loaded.is_set() and not window.events.closed.is_set():
                window.destroy()

        if not results:
            print("WebView closed before the smoke test completed", file=sys.stderr)
            return 1
        if results[0] is not None:
            print(f"WebView smoke failed: {results[0]}", file=sys.stderr)
            return 1
        print(
            f"WebView smoke passed ({webview.renderer}): bridge, first run, save, "
            "English UI, weather output, settings reopen, hidden advanced details, keyboard focus, "
            "About, diagnostic filters, DEBUG, hidden API key, and 640x480 layout"
        )
        return 0


def main() -> int:
    if "--child" in sys.argv:
        return run_child()
    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--child"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=40,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            check=False,
        )
    except subprocess.TimeoutExpired:
        print("WebView smoke failed: renderer exceeded the 40-second process timeout", file=sys.stderr)
        return 1
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
