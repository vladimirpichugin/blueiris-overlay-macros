from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import logging
import math
import threading
from typing import Callable, Optional

import schedule as schedule_lib

log = logging.getLogger("scheduler")


class SchedulerService:
    def __init__(self, max_workers: int = 2) -> None:
        if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1:
            raise ValueError("max_workers must be a positive integer")
        self._max_workers = max_workers
        self._stop = threading.Event()
        self._stop.set()
        self._thread: Optional[threading.Thread] = None
        self._sched = schedule_lib.Scheduler()
        self._lock = threading.RLock()
        self._lifecycle_lock = threading.Lock()
        self._executor: Optional[ThreadPoolExecutor] = None
        self._active_jobs: set[int] = set()

    def start(self) -> None:
        with self._lifecycle_lock, self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._executor = ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="ScheduledJob")
            self._thread = threading.Thread(target=self._run_loop, name="SchedulerThread", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stop dispatching promptly; already running jobs finish cooperatively."""
        with self._lifecycle_lock:
            with self._lock:
                self._stop.set()
                thread = self._thread
                executor = self._executor
                self._executor = None
            if executor is not None:
                executor.shutdown(wait=False, cancel_futures=True)
            if thread is not None and thread is not threading.current_thread():
                thread.join()
            with self._lock:
                self._thread = None

    def clear(self) -> None:
        with self._lock:
            self._sched.clear()

    @staticmethod
    def _validate_interval(interval: float) -> None:
        try:
            valid = not isinstance(interval, bool) and isinstance(interval, (int, float)) and math.isfinite(interval) and interval > 0
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError("Schedule interval must be positive and finite")

    def every_minutes(self, minutes: int, job: Callable[[], object]) -> None:
        self._validate_interval(minutes)
        with self._lock:
            try:
                self._sched.every(minutes).minutes.do(self._run_threaded, job)
            except OverflowError:
                raise ValueError("Schedule interval exceeds the supported date range") from None

    def every_hours(self, hours: int, job: Callable[[], object]) -> None:
        self._validate_interval(hours)
        with self._lock:
            try:
                self._sched.every(hours).hours.do(self._run_threaded, job)
            except OverflowError:
                raise ValueError("Schedule interval exceeds the supported date range") from None

    def _run_threaded(self, job: Callable[[], object]) -> None:
        with self._lock:
            key = id(job)
            if self._stop.is_set() or self._executor is None:
                return
            # Skip a tick while the job is running, or all worker slots are busy.
            # This also bounds work across a stop/start with old jobs still running.
            if key in self._active_jobs or len(self._active_jobs) >= self._max_workers:
                return
            self._active_jobs.add(key)
            try:
                future = self._executor.submit(self._invoke_job, job)
            except RuntimeError:
                self._active_jobs.discard(key)
                raise
            future.add_done_callback(lambda result: self._job_finished(key, result))

    @staticmethod
    def _invoke_job(job: Callable[[], object]) -> None:
        try:
            job()
        except Exception:
            log.exception("Scheduled job failed")

    def _job_finished(self, key: int, _future: Future) -> None:
        with self._lock:
            self._active_jobs.discard(key)

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                with self._lock:
                    if not self._stop.is_set():
                        self._sched.run_pending()
            except Exception:
                log.exception("Scheduler error")
            self._stop.wait(0.5)
