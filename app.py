"""Start the desktop application or run an isolated packaged startup check."""

import logging
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

log = logging.getLogger("app")


def _thread_error(args):
    from ui_tk import report_error

    if args.exc_type is not SystemExit:
        report_error(args.exc_type, args.exc_value, args.exc_traceback)


def _check_window(window):
    """Check all pages using temporary files without starting the scheduler or making requests."""
    from ui_tk import APP

    window.root.update_idletasks()
    if window.page != "Settings":
        raise RuntimeError("The first-run settings page did not open.")
    window.close_settings()
    window.root.attributes("-alpha", 0)
    window.root.deiconify()
    window.root.update()
    preview = window.overview.preview
    preview.draw()
    if preview.photo is None:
        raise RuntimeError("The weather preview did not load.")
    window.show("Sensors")
    window.sensors.check_demo()
    window.show("Diagnostics")
    window.root.update_idletasks()
    if (
        APP not in window.diagnostics.text.get("1.0", "end")
        or window.journal.snapshot()["last_error"]
    ):
        raise RuntimeError("Startup diagnostics failed.")


def _run(paths, *, self_test=False):
    import tkinter as tk

    from app_controller import AppController
    from app_info import __version__
    from logging_setup import setup_logging
    from ui_tk import APP, Window, report_error

    with setup_logging(paths.logs_dir, debug=self_test or "--debug" in sys.argv) as journal:
        previous = threading.excepthook
        threading.excepthook = _thread_error
        try:
            log.info(
                "%s %s, Python %s, Tk %s, %s",
                APP,
                __version__,
                sys.version.split()[0],
                tk.TkVersion,
                sys.platform,
            )
            controller = AppController(paths)
            try:
                root = tk.Tk()
                root.withdraw()
                window = Window(root, controller, journal)
                try:
                    if self_test:
                        _check_window(window)
                    else:
                        root.deiconify()
                        controller.start()
                        root.mainloop()
                finally:
                    window.close()
            finally:
                controller.close()
        except Exception:
            report_error(*sys.exc_info())
            raise
        finally:
            threading.excepthook = previous
            log.info("Application closed")


def main():
    if sys.argv[1:2] == ["--sensors"]:
        from sensor_macros import main as sensors_main

        return sensors_main(sys.argv[2:])

    from paths import AppPaths
    from ui_theme import enable_dpi_awareness

    enable_dpi_awareness()
    if "--self-test" in sys.argv:
        with TemporaryDirectory() as temporary:
            _run(AppPaths.from_directory(Path(temporary)), self_test=True)
    else:
        _run(AppPaths.default())


if __name__ == "__main__":
    raise SystemExit(main())
