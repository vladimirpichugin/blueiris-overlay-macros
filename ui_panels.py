"""Settings and live diagnostics. Only the Tk thread reads or writes widgets."""

import json
import logging
import re
import tkinter as tk
from tkinter import ttk

from models import RemoteSettings
from ui_theme import BACKGROUND, LOG, MUTED

log = logging.getLogger("ui_tk")


def masked_config(config):
    def mask(value):
        if isinstance(value, dict):
            return {
                name: "[hidden]"
                if data
                and name.casefold()
                in {"api_key", "api_url", "auth_header", "password", "secret", "token"}
                else mask(data)
                for name, data in value.items()
            }
        if isinstance(value, list):
            return [mask(item) for item in value]
        return value

    return json.dumps(mask(config), ensure_ascii=False, indent=2)


def text_panel(parent, row, cols, background="white"):
    box = ttk.Frame(parent, style="Plain.TFrame")
    box.grid(row=row, column=0, columnspan=cols, sticky="nsew", pady=(10, 0))
    box.columnconfigure(0, weight=1)
    box.rowconfigure(0, weight=1)
    scroll = ttk.Scrollbar(box, orient="vertical")
    text = tk.Text(
        box,
        width=1,
        height=1,
        font=LOG,
        state="disabled",
        wrap="word",
        background=background,
        borderwidth=0,
        highlightthickness=0,
        foreground="#40596e",
        exportselection=False,
        yscrollcommand=scroll.set,
    )
    scroll.configure(command=text.yview)
    text.grid(row=0, column=0, sticky="nsew")
    scroll.grid(row=0, column=1, sticky="ns")
    return text


def set_entry(entry, value):
    entry.state(["!readonly"])
    entry.delete(0, "end")
    if value is not None:
        entry.insert(0, value)
    entry.state(["readonly"])


class Settings(ttk.Frame):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.window = window
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.title = ttk.Label(self, style="Title.TLabel")
        self.title.grid(row=0, column=0, sticky="w")
        self.close = ttk.Button(
            self, text="Close", style="Header.TButton", command=window.close_settings
        )
        self.close.grid(row=0, column=1, sticky="e")
        body = ttk.Frame(self, style="Card.TFrame", padding=(18, 12))
        body.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.tabs = ttk.Notebook(body)
        self.tabs.grid(row=0, column=0, sticky="nsew")
        self.tabs.enable_traversal()
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        self.entries = {}
        self.local = self._page("OpenWeatherMap")
        self.remote = self._page("Managed setup")
        self.advanced = self._page("Advanced")
        self._local()
        self._remote()
        self._advanced()
        self._shown_config = None

    def _page(self, name):
        page = ttk.Frame(self.tabs, style="Plain.TFrame", padding=(8, 10, 8, 2))
        self.tabs.add(page, text=name)
        return page

    def _field(self, parent, key, label, row, column=0, span=1, *, secret=False):
        pad = (0, 12) if not column and span == 1 else 0
        ttk.Label(parent, text=label).grid(
            row=row, column=column, columnspan=span, sticky="w", padx=pad
        )
        field = ttk.Entry(parent, show="•" if secret else "", width=1)
        field.grid(row=row + 1, column=column, columnspan=span, sticky="ew", pady=(3, 8), padx=pad)
        self.entries[key] = field
        field.bind("<Return>", lambda _event: self.submit())

    def _local(self):
        page = self.local
        for i in (0, 1):
            page.columnconfigure(i, weight=1, uniform="coordinates")
        self._field(page, "key", "API key", 0, span=2, secret=True)
        self._field(page, "lat", "Latitude", 2)
        self._field(page, "lon", "Longitude", 2, column=1)
        ttk.Label(
            page, style="Hint.TLabel", text="Use decimal degrees for the camera location."
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self._field(page, "interval", "Refresh every (minutes)", 5)
        self.save_local = ttk.Button(
            page, text="Save and get weather", style="Primary.TButton", command=self.submit
        )
        self.save_local.grid(row=6, column=1, sticky="e", pady=(3, 8))
        self.switch = ttk.Label(
            page, style="Hint.TLabel", text="Saving here turns off managed updates."
        )
        self.switch.grid(row=7, column=0, columnspan=2, sticky="w")

    def _remote(self):
        page = self.remote
        page.columnconfigure(0, weight=1)
        ttk.Label(
            page,
            style="Hint.TLabel",
            text="Your administrator provides the server address and token.",
        ).grid(row=0, column=0, sticky="w", pady=(0, 12))
        self._field(page, "url", "Server address", 1, span=2)
        self._field(page, "token", "Access token", 3, span=2, secret=True)
        self.save_remote = ttk.Button(
            page, text="Connect and save", style="Primary.TButton", command=self.submit
        )
        self.save_remote.grid(row=5, column=0, columnspan=2, sticky="e", pady=(6, 0))

    def _advanced(self):
        page = self.advanced
        page.rowconfigure(2, weight=1)
        ttk.Label(page, text="Overlay file").grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.path = ttk.Entry(page, width=1)
        self.path.grid(row=0, column=1, sticky="ew")
        page.columnconfigure(1, weight=1)
        self.version = ttk.Label(page, style="Hint.TLabel", width=1)
        self.version.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.preview = text_panel(page, 2, 2, BACKGROUND)
        actions = ttk.Frame(page, style="Plain.TFrame")
        actions.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        actions.columnconfigure(3, weight=1)
        self.sync = ttk.Button(actions, text="Sync managed settings", command=self.sync_now)
        self.sync.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.open_config = ttk.Button(
            actions, text="Open configuration", command=lambda: self.window.open("config")
        )
        self.open_config.grid(row=0, column=1, sticky="w", padx=(0, 8))
        self.open_logs = ttk.Button(
            actions, text="Open log folder", command=lambda: self.window.open("logs")
        )
        self.open_logs.grid(row=0, column=2, sticky="w")
        footer = ttk.Frame(page, style="Plain.TFrame")
        footer.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        footer.columnconfigure(0, weight=1)
        ttk.Label(
            footer, style="Hint.TLabel", text="Restart the app after editing the settings file."
        ).grid(row=0, column=0, sticky="w")
        self.open_settings = ttk.Button(
            footer, text="Open settings file", command=lambda: self.window.open("settings")
        )
        self.open_settings.grid(row=0, column=1, sticky="e")

    def show(self, state):
        config, remote = state["config"], state["remote"]
        self.title.configure(text="Set up your overlay" if state["first_run"] else "Settings")
        values = {
            "url": remote["url"],
            "token": remote["auth_header"],
            "key": config["providers"].get("openweathermap", {}).get("api_key", ""),
            "lat": config["latitude"],
            "lon": config["longitude"],
            "interval": config["update_interval"],
        }
        for key, entry in self.entries.items():
            entry.delete(0, "end")
            if values[key] is not None:
                entry.insert(0, values[key])
        self.tabs.select(self.remote if state["remote_enabled"] else self.local)

    def update_state(self, state, busy):
        disabled = ["disabled"] if busy else ["!disabled"]
        for widget in (
            *self.entries.values(),
            self.save_local,
            self.save_remote,
            self.open_config,
            self.open_settings,
            self.open_logs,
            self.close,
        ):
            widget.state(disabled)
        self.sync.state(
            ["disabled"]
            if busy or state["config_updating"] or not state["remote_enabled"]
            else ["!disabled"]
        )
        for widget in (self.switch, self.sync):
            if state["remote_enabled"]:
                widget.grid()
            else:
                widget.grid_remove()
        if self.path.get() != state["paths"]["weather_file"]:
            set_entry(self.path, state["paths"]["weather_file"])
        if self._shown_config != state["config"]:
            self._shown_config = state["config"]
            self.version.configure(text=f"Configuration   {state['config_version']}")
            self.preview.configure(state="normal")
            self.preview.delete("1.0", "end")
            self.preview.insert("1.0", masked_config(state["config"]))
            self.preview.configure(state="disabled")

    def _tab_changed(self, _event):
        self.window.validation = ""
        self.window.show_status()

    def sync_now(self):
        self.window.run_action(
            "Syncing managed settings…", self.window.controller.api_update_config
        )

    def _invalid(self, key, hint):
        self.entries[key].focus_set()
        self.window.validation = hint
        self.window.show_status()

    def submit(self):
        if self.window.busy:
            return
        data = {name: widget.get().strip() for name, widget in self.entries.items()}
        if self.tabs.select() == str(self.remote):
            url, token = data["url"], data["token"]
            if not url or RemoteSettings(url=url).validate():
                return self._invalid(
                    "url", "Enter an HTTP or HTTPS address without a username or password."
                )
            if error := RemoteSettings(True, url, token).validate():
                return self._invalid("token", error)
            self.window.run_action(
                "Connecting and saving…",
                self.window.controller.api_save_remote,
                url,
                token,
                saving=True,
            )
            return
        if not data["key"]:
            return self._invalid("key", "Enter your OpenWeatherMap API key.")
        coords = []
        for key, label, limit in (("lat", "latitude", 90), ("lon", "longitude", 180)):
            value = data[key].replace(",", ".")
            if (
                not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value)
                or abs(float(value)) > limit
            ):
                return self._invalid(key, f"Enter a {label} between −{limit} and {limit}.")
            coords.append(float(value))
        if not re.fullmatch(r"[0-9]{1,10}", data["interval"]) or int(data["interval"]) < 1:
            return self._invalid("interval", "Choose a whole number of minutes, starting from 1.")
        self.window.run_action(
            "Saving settings and getting the weather…",
            self.window.controller.api_skip_remote_and_save_owm,
            data["key"],
            *coords,
            int(data["interval"]),
            saving=True,
        )


class Diagnostics(ttk.Frame):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.window = window
        self.journal = window.journal
        self.snapshot = {"revision": -1, "entries": [], "last_error": ""}
        self.shown = []
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.debug = tk.BooleanVar(self)
        self.errors = tk.BooleanVar(self)
        self.search = tk.StringVar(self)
        ttk.Label(self, text="Diagnostics", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            self,
            text="Verbose log (DEBUG)",
            variable=self.debug,
            command=self.set_debug,
            style="Header.TCheckbutton",
        ).grid(row=0, column=1, sticky="e")
        files = ttk.Frame(self, style="Card.TFrame", padding=(16, 12))
        files.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        files.columnconfigure(0, weight=1)
        self.path = ttk.Entry(files, width=1)
        self.path.grid(row=0, column=0, sticky="ew")
        self.open_file = ttk.Button(
            files, text="Open file", command=lambda: self.window.open("log")
        )
        self.open_file.grid(row=0, column=1, padx=10)
        self.open_folder = ttk.Button(
            files, text="Open folder", command=lambda: self.window.open("logs")
        )
        self.open_folder.grid(row=0, column=2)
        panel = ttk.Frame(self, style="Card.TFrame", padding=(16, 14))
        panel.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(1, weight=1)
        ttk.Label(panel, text="Search log").grid(row=0, column=0, padx=(0, 8))
        query = ttk.Entry(panel, width=1, textvariable=self.search)
        query.grid(row=0, column=1, sticky="ew")
        query.bind("<Escape>", lambda event: self.search.set(""))
        ttk.Checkbutton(panel, text="Errors only", variable=self.errors, command=self.filter).grid(
            row=0, column=2, padx=12
        )
        self.copy = ttk.Button(
            panel,
            text="Copy latest error",
            command=lambda: self.window.copy(self.snapshot["last_error"]),
        )
        self.copy.grid(row=0, column=3)
        self.text = text_panel(panel, 1, 4)
        for tag, color in (
            ("DEBUG", MUTED),
            ("WARNING", "#805307"),
            ("ERROR", "#a02c2c"),
            ("CRITICAL", "#a02c2c"),
        ):
            self.text.tag_configure(tag, foreground=color)
        self.text.tag_raise("sel")
        self.search.trace_add("write", self.filter)

    def set_debug(self):
        enabled = self.debug.get()
        self.journal.set_debug(enabled)
        log.info("Verbose logging %s", "enabled" if enabled else "disabled")
        self.refresh()

    def refresh(self):
        data = self.journal.snapshot(self.snapshot["revision"])
        if "entries" not in data:
            return
        self.snapshot = data
        self.debug.set(data["debug"])
        path = data["path"] or "Log available in memory only"
        if self.path.get() != path:
            set_entry(self.path, path)
        for button in (self.open_file, self.open_folder):
            button.state(["!disabled"] if data["path"] else ["disabled"])
        self.copy.state(["!disabled"] if data["last_error"] else ["disabled"])
        self._render(False)

    def filter(self, *_args):
        self._render(True)

    def _render(self, reset):
        query = self.search.get().strip().casefold()
        errors = self.errors.get()
        entries = [
            (e["level"], e["text"])
            for e in self.snapshot["entries"]
            if (not errors or e["level"] in ("ERROR", "CRITICAL")) and query in e["text"].casefold()
        ]
        if not entries:
            entries = [
                (
                    "DEBUG",
                    "No matching entries." if self.snapshot["entries"] else "No log entries yet.",
                )
            ]
        if entries == self.shown:
            return
        text = self.text
        follow = reset or not self.shown or (text.yview()[1] >= 1 and not text.tag_ranges("sel"))
        # Preserve text selection and scroll position when appending entries or rotating the log.
        old = [] if reset else self.shown
        drop = next((i for i, row in enumerate(old) if row == entries[0]), len(old))
        retained = len(old) - drop
        text.configure(state="normal")
        try:
            if not retained or old[drop:] != entries[:retained]:
                text.delete("1.0", "end")
                retained = 0
            elif drop:
                lines = sum(message.count("\n") + 1 for _, message in old[:drop])
                text.delete("1.0", f"{lines + 1}.0")
            for i, (tag, message) in enumerate(entries[retained:], retained):
                text.insert("end-1c", ("\n" if i else "") + message, (tag,))
            if follow:
                text.yview_moveto(1)
            self.shown = entries
        finally:
            text.configure(state="disabled")
