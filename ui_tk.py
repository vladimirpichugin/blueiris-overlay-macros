"""Tk application window. Worker threads put results in a queue and never touch Tk."""

import logging
import queue
import threading
import tkinter as tk
import traceback
from datetime import datetime
from functools import partial
from pathlib import Path
from tkinter import ttk

from PIL import ImageTk

import ui_theme as theme
from app_info import APP_INFO, __version__
from ui_panels import Diagnostics, Settings
from ui_preview import Preview, camera_mark
from ui_sensors import Sensors

APP = "BlueIris Overlay Macros"
log = logging.getLogger(__name__)
ERROR = "The action failed. Check Diagnostics."


def report_error(kind, _exception, tb):
    # Exception messages, source snippets and local variables can contain credentials.
    frames = [
        f"  {Path(frame.f_code.co_filename).name}:{line} in {frame.f_code.co_name}"
        for frame, line in traceback.walk_tb(tb)
    ]
    log.error("Application error (%s)\n%s", kind.__name__, "\n".join(frames))


def _worker(results, action, args):
    try:
        results.put(action(*args))
    # Keep every worker failure off Tk's thread and never print raw credentials.
    except Exception as exc:  # noqa: BLE001
        report_error(type(exc), exc, exc.__traceback__)
        results.put(None)


class Overview(ttk.Frame):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.window = window
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        ttk.Label(self, text="Overlay preview", style="Title.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.refresh = ttk.Button(
            self,
            text="Refresh weather",
            style="Primary.TButton",
            command=lambda: window.run_action(
                "Getting the latest weather…", window.controller.api_update_weather
            ),
        )
        self.refresh.grid(row=0, column=1, sticky="e")
        self.preview = Preview(self)
        self.preview.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(14, 0))
        summary = ttk.Frame(self, style="Card.TFrame", padding=(18, 12))
        summary.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.values = []
        for i, label in enumerate(("Weather source", "Refresh interval", "Last update")):
            summary.columnconfigure(i, weight=1, uniform="values")
            ttk.Label(summary, text=label, style="Hint.TLabel").grid(row=0, column=i, sticky="w")
            value = ttk.Label(summary, style="Heading.TLabel", width=1)
            value.grid(row=1, column=i, sticky="ew", pady=(2, 0))
            self.values.append(value)
        files = ttk.Frame(self, style="Card.TFrame", padding=(18, 12))
        files.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        files.columnconfigure(0, weight=1)
        ttk.Label(files, text="Overlay file", style="Hint.TLabel").grid(row=0, column=0, sticky="w")
        self.file = ttk.Label(files, style="Heading.TLabel", width=1)
        self.file.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self.open_file = ttk.Button(
            files, text="Open overlay file", command=lambda: window.open("weather")
        )
        self.open_file.grid(row=0, column=1, rowspan=2, sticky="e", padx=(10, 0))

    def render(self, state):
        source = "Managed setup" if state["remote_enabled"] else "OpenWeatherMap"
        interval = state["config"]["update_interval"]
        schedule = f"Every {interval} minute" + ("s" if interval != 1 else "")
        if state["first_run"]:
            source = "Not configured"
            schedule = "Not scheduled"
        updated = "No update yet"
        if state["last_updated"]:
            time = datetime.fromisoformat(state["last_updated"])
            updated = time.strftime("%Y-%m-%d  %H:%M")
        for widget, value in zip(self.values, (source, schedule, updated)):
            widget.configure(text=value)
        self.file.configure(text=Path(state["paths"]["weather_file"]).name)
        self.preview.update_overlay(state["weather_text"], self.window.scale)


class Window:
    def __init__(self, root, controller, journal):
        self.root = root
        self.controller = controller
        self.journal = journal
        self.page = ""
        self.return_page = "Overview"
        self.operation_error = self.validation = self.progress = self.feedback = ""
        self.busy = False
        self.saving = False
        self.closed = False
        self.results = queue.SimpleQueue()
        self.timer = self.feedback_job = None
        self.compact = None
        self.state = controller.api_get_state()
        root.report_callback_exception = self._callback_error
        root.title(f"{APP} {__version__}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda event: self.close_settings())
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)
        self.icon = ImageTk.PhotoImage(camera_mark(64), master=root)
        root.iconphoto(True, self.icon)
        self.dpi = theme.window_dpi(root)
        self.scale = self._dimensions((1040, 720))
        theme.configure(root, self.scale)
        self._sidebar()
        self.body = ttk.Frame(root)
        self.body.grid(row=1, column=1, sticky="nsew")
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)
        self.overview = Overview(self.body, self)
        self.sensors = Sensors(self.body)
        self.settings = Settings(self.body, self)
        self.diagnostics = Diagnostics(self.body, self)
        self.pages = {
            "Overview": self.overview,
            "Sensors": self.sensors,
            "Settings": self.settings,
            "Diagnostics": self.diagnostics,
        }
        self.footer = ttk.Frame(self.body)
        self.footer.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.footer.columnconfigure(0, weight=1)
        self.status = ttk.Label(self.footer, style="Status.TLabel", width=1)
        self.status.grid(row=0, column=0, sticky="ew")
        self.view_log = ttk.Button(
            self.footer,
            text="View log",
            style="Header.TButton",
            command=lambda: self.show("Diagnostics"),
        )
        self.view_log.grid(row=0, column=1, sticky="e")
        self.metrics = list(theme.layout_metrics(self.body))
        self._layout()
        self.overview.render(self.state)
        self.show("Settings" if self.state["first_run"] else "Overview")
        root.bind("<Configure>", self._resize)
        self.timer = root.after(500, self._tick)

    def _dimensions(self, logical):
        available = theme.available_size(self.root, self.dpi)
        factor = min(self.dpi / 96, available[0] / 640, available[1] / 480)
        minimum = round(640 * factor), round(480 * factor)
        self.root.minsize(*minimum)
        width, height = (
            min(limit, max(low, round(value * factor)))
            for value, limit, low in zip(logical, available, minimum)
        )
        self.root.geometry(f"{width}x{height}")
        self.initial_width = width
        return factor

    def _check_display(self):
        dpi = theme.window_dpi(self.root)
        if dpi != self.dpi:
            self.dpi = dpi
            self.scale = self._dimensions(
                (self.root.winfo_width() / self.scale, self.root.winfo_height() / self.scale)
            )
            theme.configure(self.root, self.scale)
            self._layout()
            self.overview.render(self.state)

    def _sidebar(self):
        rail = self.rail = ttk.Frame(self.root, style="Rail.TFrame")
        self.brand = ttk.Label(
            rail, text="  BlueIris\n  Overlay Macros", compound="left", style="Brand.TLabel"
        )
        self.nav = {}
        for page in ("Overview", "Sensors", "Settings", "Diagnostics"):
            self.nav[page] = ttk.Button(
                rail, text=page, style="Nav.TButton", command=partial(self.show, page)
            )
        self.about = ttk.Menubutton(
            rail, text="About", style="About.TMenubutton", direction="above"
        )
        menu = self.menu = tk.Menu(self.about, tearoff=False, font=theme.FONT)
        self.about.configure(menu=menu)
        for label in (APP, f"Version {__version__}", f"Author: {APP_INFO['author']}"):
            menu.add_command(label=label, state="disabled")
        menu.add_separator()
        menu.add_command(label=f"Contact: {APP_INFO['email']}", command=lambda: self.open("email"))
        menu.add_command(label="Copy email address", command=lambda: self.copy(APP_INFO["email"]))
        menu.add_command(
            label="GitHub: " + APP_INFO["repository"].removeprefix("https://github.com/"),
            command=lambda: self.open("repository"),
        )
        self.version = ttk.Label(rail, text=f"Version {__version__}", style="Version.TLabel")

    def _layout(self):
        self.compact = None
        theme.scale_layout(self.metrics, self.scale)
        self._arrange(self.initial_width)

    def _resize(self, event):
        if event.widget is self.root:
            self._arrange(event.width)

    def _arrange(self, width):
        compact = width < 870 * self.scale
        if compact == self.compact:
            return
        self.compact = compact

        def px(n):
            return round(n * self.scale)

        rail = self.rail
        size = px(28 if compact else 36)
        self.mark = ImageTk.PhotoImage(camera_mark(size), master=self.root)
        self.brand.configure(image=self.mark)
        self.body.configure(padding=(px(16), px(10)) if compact else (px(24), px(20)))
        self.about.configure(direction="below" if compact else "above")
        rail.columnconfigure(0, weight=1)
        rail.rowconfigure(5, weight=0 if compact else 1)
        if compact:
            rail.grid(row=0, column=0, columnspan=2, sticky="ew")
            rail.configure(width=0, padding=(px(12), px(6)))
            rail.grid_propagate(True)
            self.brand.configure(text="")
            self.brand.grid(row=0, column=0, sticky="w", pady=0)
            for i, widget in enumerate((*self.nav.values(), self.about), 1):
                widget.grid(row=0, column=i, sticky="ew", pady=0)
                rail.columnconfigure(i, minsize=px((94, 84, 88, 108, 76)[i - 1]))
            self.version.grid_remove()
        else:
            for i in range(1, 6):
                rail.columnconfigure(i, minsize=0)
            rail.grid(row=1, column=0, columnspan=1, sticky="ns")
            rail.configure(width=px(212), padding=(px(14), px(24), px(14), px(20)))
            rail.grid_propagate(False)
            self.brand.configure(text="  BlueIris\n  Overlay Macros")
            self.brand.grid(row=0, column=0, sticky="w", pady=(0, px(30)))
            for i, widget in enumerate(self.nav.values(), 1):
                widget.grid(row=i, column=0, sticky="ew", pady=(0, px(5)))
            self.about.grid(row=6, column=0, sticky="ew")
            self.version.grid(row=7, column=0, sticky="w", padx=px(12), pady=(px(6), 0))

    def show(self, page):
        if page == self.page or (self.busy and page == "Settings"):
            return
        if page == "Settings":
            self.return_page = self.page or "Overview"
            self.settings.show(self.state)
        self.validation = ""
        self.page = page
        for key, panel in self.pages.items():
            if page == key:
                panel.grid(row=0, column=0, sticky="nsew")
                self.nav[key].state(["selected"])
            else:
                panel.grid_remove()
                self.nav[key].state(["!selected"])
        if page == "Diagnostics":
            self.diagnostics.refresh()
        self._controls()

    def close_settings(self):
        if self.page == "Settings" and not self.busy:
            self.show(self.return_page)
            self.nav["Settings"].focus_set()

    def _controls(self):
        state = self.state
        blocked = self.busy or state["first_run"] or state["weather_updating"]
        self.overview.refresh.state(["disabled"] if blocked else ["!disabled"])
        self.nav["Settings"].state(
            ["disabled"] if self.busy and self.page != "Settings" else ["!disabled"]
        )
        self.overview.open_file.state(["disabled"] if self.busy else ["!disabled"])
        self.settings.update_state(state, self.busy)
        self.show_status()

    def show_status(self):
        state = self.state
        error = self.validation or self.operation_error
        if self.page != "Sensors":
            error = error or state["last_error"]
        status = self.progress or self.feedback
        if not status and self.page != "Sensors":
            if state["weather_updating"]:
                status = "Getting the latest weather…"
            elif state["config_updating"]:
                status = "Syncing managed settings…"
            elif state["first_run"] and self.page == "Overview":
                status = "Open Settings to connect your weather source."
        if error and not self.busy and not self.feedback:
            self.status.configure(text=error.splitlines()[0], foreground="#a02c2c")
            if self.page != "Diagnostics" and not self.validation:
                self.view_log.grid()
            else:
                self.view_log.grid_remove()
        else:
            self.status.configure(text=status, foreground=theme.MUTED)
            self.view_log.grid_remove()
        if self.status.cget("text"):
            self.footer.grid()
        else:
            self.footer.grid_remove()

    def copy(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.feedback = "Copied to clipboard."
        except tk.TclError:
            self.feedback = "Copy failed. Select the text and press Ctrl+C."
        self.show_status()
        if self.feedback_job:
            self.root.after_cancel(self.feedback_job)
        self.feedback_job = self.root.after(2000, self._clear_feedback)

    def _clear_feedback(self):
        self.feedback_job = None
        self.feedback = ""
        self.show_status()

    def open(self, what):
        self.run_action("Opening…", self.controller.api_open, what)

    def run_action(self, progress, action, *args, saving=False):
        if self.closed or self.busy:
            return
        self.progress = progress
        self.operation_error = self.validation = self.feedback = ""
        self.busy = True
        self.saving = saving
        self._controls()
        threading.Thread(
            target=_worker, args=(self.results, action, args), name="DesktopAction", daemon=True
        ).start()
        self.root.after_cancel(self.timer)
        self.timer = self.root.after(40, self._tick)

    def _tick(self):
        try:
            self._check_display()
            if self.page == "Diagnostics":
                self.diagnostics.refresh()
            if self.busy:
                try:
                    state = self.results.get_nowait()
                except queue.Empty:
                    return
                self.busy = False
                self.progress = ""
                if state is None:
                    self.operation_error = ERROR
                    self._controls()
                    return
            else:
                state = self.controller.api_get_state()
                if state == self.state:
                    return
            self.state = state
            self.overview.render(state)
            self._controls()
            if self.saving and not state["last_error"] and not state["first_run"]:
                self.close_settings()
        finally:
            if not self.busy:
                self.saving = False
            if not self.closed:
                self.timer = self.root.after(60 if self.busy else 750, self._tick)

    def _callback_error(self, kind, exc, tb):
        report_error(kind, exc, tb)
        self.operation_error = ERROR
        self.show_status()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.sensors.close()
        for job in (self.timer, self.feedback_job):
            if job:
                self.root.after_cancel(job)
        self.controller.close()
        self.root.destroy()
