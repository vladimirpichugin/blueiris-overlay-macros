from __future__ import annotations
import logging
import threading
import time
from typing import Callable, Optional

import schedule as schedule_lib

log = logging.getLogger("scheduler")


class SchedulerService:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._sched = schedule_lib.Scheduler()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name="SchedulerThread", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def clear(self) -> None:
        self._sched.clear()

    def every_minutes(self, minutes: int, job: Callable[[], None]) -> None:
        self._sched.every(minutes).minutes.do(self._run_threaded, job)

    def every_hours(self, hours: int, job: Callable[[], None]) -> None:
        self._sched.every(hours).hours.do(self._run_threaded, job)

    @staticmethod
    def _run_threaded(job: Callable[[], None]) -> None:
        t = threading.Thread(target=job, daemon=True)
        t.start()

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._sched.run_pending()
            except Exception as e:
                log.exception("Scheduler error: %s", e)
            time.sleep(0.5)