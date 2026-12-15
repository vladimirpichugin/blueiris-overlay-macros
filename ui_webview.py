"""Small pywebview adapter; application logic lives in app_controller."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import webview

from app_controller import AppController
from logging_setup import setup_logging
from paths import AppPaths


class JSApi:
    # Slots prevent the bridge from recursively exposing controller internals.
    __slots__ = ("_controller",)

    def __init__(self, controller: AppController) -> None:
        self._controller = controller

    def get_state(self) -> dict[str, Any]:
        return self._controller.api_get_state()

    def update_weather(self) -> dict[str, Any]:
        return self._controller.api_update_weather()

    def update_config(self) -> dict[str, Any]:
        return self._controller.api_update_config()

    def open(self, what: str) -> dict[str, Any]:
        return self._controller.api_open(what)

    def save_remote(self, url: str, auth_header: str) -> dict[str, Any]:
        return self._controller.api_save_remote(url, auth_header)

    def skip_remote_and_save_owm(
        self, api_key: str, lat: float, lon: float, interval_min: int
    ) -> dict[str, Any]:
        return self._controller.api_skip_remote_and_save_owm(api_key, lat, lon, interval_min)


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
    controller: AppController, *, hidden: bool = False, width: int = 980, height: int = 720
) -> webview.Window:
    """Use one resource-loading path for desktop startup and the WebView test."""
    window = webview.create_window(
        "BlueIris Overlay Macros",
        html=load_ui_html(controller.paths.resources_dir),
        js_api=JSApi(controller),
        width=width,
        height=height,
        min_size=(640, 480),
        hidden=hidden,
    )
    if window is None:
        raise RuntimeError("Could not open the app window.")
    window.events.closed += controller.close
    return window


def run_web_ui() -> None:
    paths = AppPaths.default()
    setup_logging(paths.logs_dir)
    controller = AppController(paths=paths)
    try:
        create_app_window(controller)
        webview.start(controller.start, debug=False)
    finally:
        controller.close()
