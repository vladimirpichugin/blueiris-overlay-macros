"""Session-only sensor polling. File access and requests run off the Tk thread."""

import queue
import threading
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import sensor_macros
from ui_panels import text_panel
from ui_theme import ACCENT, BACKGROUND, MUTED

OUTPUT_STATES = {
    "ok": "Updated",
    "stale": "STALE (expired reading)",
    "unavailable": "NO DATA (source unavailable)",
    "missing": "NO DATA (missing field)",
    "write_error": "Write failed. The previous text may still be visible.",
}


def _update(results, path, config):
    """Reuse the approved configuration until polling stops."""
    try:
        if path is None:
            report = sensor_macros.demo()
        else:
            if config is None:
                config = sensor_macros.load_config(path)
            report = sensor_macros.publish(config, path.parent)
    except Exception:
        # Keep raw paths, credentials and response bodies out of the UI and logs.
        results.put((None, None))
    else:
        results.put((report, config))


class Sensors(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.results = queue.SimpleQueue()
        self.pending = False
        self.timer = self.poll = self.sensor_config = self.path = None
        self.delay = 0
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        ttk.Label(self, text="Sensor macros", style="Title.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.demo = ttk.Button(self, text="Run demo", style="Header.TButton", command=self.run_demo)
        self.demo.grid(row=0, column=1, sticky="e")
        body = ttk.Frame(self, style="Card.TFrame", padding=(18, 12))
        body.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(4, weight=1)
        ttk.Label(body, text="Sensor configuration (JSON)").grid(row=0, column=0, sticky="w")
        self.file = ttk.Entry(body, width=1)
        self.file.grid(row=1, column=0, sticky="ew", pady=(4, 12))
        self.browse = ttk.Button(body, text="Browse…", command=self.choose)
        self.browse.grid(row=1, column=1, padx=(8, 0), pady=(4, 12))
        controls = ttk.Frame(body, style="Plain.TFrame")
        controls.grid(row=2, column=0, columnspan=2, sticky="ew")
        controls.columnconfigure(2, weight=1)
        ttk.Label(controls, text="Interval (seconds)").grid(row=0, column=0)
        self.interval = ttk.Entry(controls, width=7)
        self.interval.insert(0, "30")
        self.interval.grid(row=0, column=1, padx=8)
        self.auto = ttk.Button(controls, text="Start polling", command=self.toggle)
        self.auto.grid(row=0, column=3, padx=(0, 8))
        self.once = ttk.Button(
            controls, text="Update once", style="Primary.TButton", command=self.start
        )
        self.once.grid(row=0, column=4)
        self.status = ttk.Label(body, style="Hint.TLabel", width=1)
        self.status.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.text = text_panel(body, 4, 2, BACKGROUND)
        self.status.configure(text="Weather settings are optional. The demo uses temporary files.")
        self._show_text("No sensor updates yet.")

    def _show_text(self, text):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.configure(state="disabled")

    def choose(self):
        path = filedialog.askopenfilename(
            parent=self, filetypes=[("Sensor configuration", "*.json")]
        )
        if path:
            self.file.delete(0, "end")
            self.file.insert(0, path)

    def toggle(self):
        if self.delay:
            self.stop()
            self.status.configure(
                text="Stopping after this update." if self.pending else "Polling stopped.",
                foreground=MUTED,
            )
            return
        try:
            delay = int(self.interval.get())
            if not 1 <= delay <= 86400:
                raise ValueError
        except ValueError:
            self.status.configure(
                text="Use an interval of 1 to 86400 seconds.", foreground="#a02c2c"
            )
            return
        self.start(delay)

    def start(self, delay=0):
        value = self.file.get().strip()
        if not value:
            self.status.configure(text="Choose a sensor configuration file.", foreground="#a02c2c")
            return
        path = Path(value).absolute()
        action = "Start polling" if delay else "Update once"
        if not messagebox.askyesno(
            action,
            f"Read the configured sources and replace matching text files in\n{path.parent / 'macros'}?",
            parent=self,
            default="no",
        ):
            return
        self.path = path
        self.delay = delay
        self._submit()

    def run_demo(self):
        self.path = None
        self._submit()

    def _controls(self):
        locked = self.pending or self.delay
        for widget in (self.browse, self.file, self.interval, self.once, self.demo):
            widget.state(["disabled"] if locked else ["!disabled"])
        self.auto.configure(text="Stop polling" if self.delay else "Start polling")
        self.auto.state(["disabled"] if self.pending and not self.delay else ["!disabled"])

    def _submit(self):
        self.timer = None
        self.pending = True
        self.status.configure(text="Reading sensors…", foreground=MUTED)
        self._controls()
        threading.Thread(
            target=_update,
            args=(self.results, self.path, self.sensor_config),
            name="SensorUpdate",
            daemon=False,
        ).start()
        self.poll = self.after(50, self._collect)

    def _collect(self):
        try:
            report, config = self.results.get_nowait()
        except queue.Empty:
            self.poll = self.after(50, self._collect)
            return
        self.poll = None
        self.pending = False
        if report is None:
            self.stop()
            self.status.configure(
                text="Update failed. Check the configuration and folder permissions.",
                foreground="#a02c2c",
            )
            self._show_text("Existing files may still contain the last readings.")
            return
        if self.delay:
            self.sensor_config = config
            self.timer = self.after(self.delay * 1000, self._submit)
        self._controls()
        self._render(report)

    def _render(self, report):
        demo = "preview" in report
        summary = "Demo" if demo else "Last update " + datetime.now().strftime("%H:%M:%S")
        if not report["ok"]:
            summary += ". Check the affected files."
        self.status.configure(text=summary, foreground=ACCENT if report["ok"] else "#a02c2c")
        lines = [] if demo else [str(self.path.parent / "macros"), ""]
        for name, state in report["outputs"].items():
            value = report["preview"][name] if demo else OUTPUT_STATES[state]
            lines.append(f"{name}    {value}")
        if sources := report.get("sources"):
            lines.extend(["", "Sources"])
            lines.extend(f"{key}    {state}" for key, state in sources.items())
        self._show_text("\n".join(lines))

    def stop(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
        self.timer = self.sensor_config = None
        self.delay = 0
        self._controls()

    def close(self):
        self.stop()
        if self.poll is not None:
            self.after_cancel(self.poll)
            self.poll = None

    def check_demo(self):
        report = sensor_macros.demo()
        self._render(report)
        if not report["ok"] or "Gate Closed" not in self.text.get("1.0", "end"):
            raise RuntimeError("Sensor preview unavailable.")
