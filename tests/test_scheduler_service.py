import threading
import unittest
from unittest.mock import Mock, patch

from scheduler_service import SchedulerService


class SchedulerServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = SchedulerService(max_workers=2)
        self.addCleanup(self.service.stop)

    def test_start_stop_and_restart_are_idempotent(self):
        self.service.start()
        first_thread = self.service._thread
        self.service.start()
        self.assertIs(self.service._thread, first_thread)
        self.service.stop()
        self.assertFalse(first_thread.is_alive())
        self.service.stop()
        self.service.start()
        self.assertIsNot(self.service._thread, first_thread)
        self.assertTrue(self.service._thread.is_alive())

    def test_scheduled_job_runs_and_clear_removes_it(self):
        ran = threading.Event()
        self.service.every_minutes(0.0001, ran.set)
        self.service.start()
        self.assertTrue(ran.wait(2))
        self.service.clear()
        with self.service._lock:
            self.assertEqual(self.service._sched.jobs, [])

    def test_busy_job_is_not_duplicated_and_work_is_bounded(self):
        release = threading.Event()
        entered = [threading.Event(), threading.Event()]
        calls = [0, 0]

        def make_job(index):
            def job():
                calls[index] += 1
                entered[index].set()
                release.wait(3)
            return job

        jobs = [make_job(0), make_job(1)]
        rejected = Mock()
        self.service.start()
        try:
            for job in jobs:
                self.service._run_threaded(job)
            self.assertTrue(all(event.wait(2) for event in entered))
            for _ in range(25):
                self.service._run_threaded(jobs[0])
                self.service._run_threaded(rejected)
            self.assertEqual(calls, [1, 1])
            rejected.assert_not_called()
            with self.service._lock:
                self.assertEqual(len(self.service._active_jobs), 2)
        finally:
            release.set()

    def test_stop_does_not_wait_for_job_and_restart_respects_active_limit(self):
        self.service = SchedulerService(max_workers=1)
        self.addCleanup(self.service.stop)
        release, entered = threading.Event(), threading.Event()

        def job():
            entered.set()
            release.wait(3)

        rejected = Mock()
        self.service.start()
        try:
            self.service._run_threaded(job)
            self.assertTrue(entered.wait(2))
            self.service.stop()
            self.assertFalse(release.is_set())
            self.service.start()
            self.service._run_threaded(rejected)
            rejected.assert_not_called()
        finally:
            release.set()

    def test_job_failure_is_logged_and_releases_worker_slot(self):
        finished = threading.Event()
        original_finished = self.service._job_finished

        def notify_finished(key, future):
            original_finished(key, future)
            finished.set()

        self.service.start()
        with patch.object(self.service, "_job_finished", side_effect=notify_finished), self.assertLogs("scheduler", level="ERROR"):
            self.service._run_threaded(Mock(side_effect=ValueError("test failure")))
            self.assertTrue(finished.wait(2))
        with self.service._lock:
            self.assertFalse(self.service._active_jobs)
        healthy = threading.Event()
        self.service._run_threaded(healthy.set)
        self.assertTrue(healthy.wait(2))

    def test_concurrent_clear_add_and_dispatch(self):
        errors = []
        barrier = threading.Barrier(3)

        def change_schedule():
            try:
                barrier.wait(2)
                for _ in range(100):
                    self.service.clear()
                    self.service.every_minutes(1, lambda: None)
                    self.service.every_hours(1, lambda: None)
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=change_schedule) for _ in range(2)]
        self.service.start()
        for thread in threads:
            thread.start()
        barrier.wait(2)
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])

    def test_invalid_intervals_fail_without_registering_jobs(self):
        for interval in (0, -1, True, float("nan"), float("inf"), "1", 10**100, 10**1000):
            for method in (self.service.every_minutes, self.service.every_hours):
                with self.subTest(interval=interval, method=method), self.assertRaises(ValueError):
                    method(interval, lambda: None)
        self.assertEqual(self.service._sched.jobs, [])
