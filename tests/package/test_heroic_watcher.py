"""Tests for OVLS Heroic discovery watcher (§11.3)."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
sys.path.insert(0, str(PROJECT / "src" / "linux-support"))

import desktop  # noqa: E402
import heroic_watcher as hw  # noqa: E402


class HeroicWatcherTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ovls-hwatch-", dir=str(HERE)))
        self.state = self.root / "state"
        self.prefix = self.root / "prefix"
        self.prefix.mkdir(parents=True)
        self.env = mock.patch.dict(
            os.environ,
            {"XDG_STATE_HOME": str(self.state), "HOME": str(self.root / "home")},
            clear=False,
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.root, ignore_errors=True)

    def test_lock_prevents_second_instance(self):
        lock = hw.acquire_lock(self.prefix)
        self.assertIsNotNone(lock)
        self.addCleanup(lambda: hw.release_lock(lock))
        lock2 = hw.acquire_lock(self.prefix)
        self.assertIsNone(lock2)

    def test_lock_records_process_start_time(self):
        lock = hw.acquire_lock(self.prefix)
        self.assertIsNotNone(lock)
        self.addCleanup(lambda: hw.release_lock(lock))
        fields = lock.read_text(encoding="utf-8").strip().split()
        self.assertEqual(len(fields), 2)
        self.assertEqual(int(fields[0]), os.getpid())
        self.assertEqual(int(fields[1]), hw._proc_start_time(os.getpid()))
        self.assertEqual(hw._read_pid(lock), os.getpid())

    def test_stale_lock_is_reclaimed(self):
        path = hw.lock_path(self.prefix)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("999999999\n", encoding="utf-8")  # unlikely live pid
        with mock.patch.object(hw, "_pid_alive", return_value=False):
            lock = hw.acquire_lock(self.prefix)
        self.assertIsNotNone(lock)
        hw.release_lock(lock)

    def test_log_rotation_bounds_size(self):
        p = hw.log_path(self.prefix)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * (hw.LOG_MAX_BYTES + 1024))
        hw.log(self.prefix, "hello")
        self.assertLessEqual(p.stat().st_size, hw.LOG_KEEP_BYTES + 4096)
        self.assertIn(b"hello", p.read_bytes())

    def test_watch_exits_after_missing_vortex_checks(self):
        calls = []

        def fake_refresh(prefix, home=None):
            calls.append(str(prefix))
            return {"status": "unchanged"}

        with mock.patch.object(hw, "refresh", side_effect=fake_refresh), \
             mock.patch.object(hw, "vortex_running", return_value=False), \
             mock.patch.object(hw.time, "sleep", return_value=None), \
             mock.patch.object(hw.time, "monotonic", side_effect=iter(range(0, 100000, 2))):
            res = hw.watch(self.prefix, interval=1, max_missing_checks=3, startup_grace_missing_checks=3)

        self.assertEqual(res["status"], "stopped")
        self.assertEqual(res["iterations"], 3)
        self.assertEqual(res["missing_checks"], 3)
        self.assertEqual(calls, [str(self.prefix)] * 3)

    def test_watch_refreshes_only_target_prefix(self):
        seen = []

        def fake_refresh(prefix, home=None):
            seen.append(Path(prefix))
            return {"status": "written"}

        seq = iter([True, False, False, False])

        def fake_running(prefix):
            return next(seq, False)

        with mock.patch.object(hw, "refresh", side_effect=fake_refresh), \
             mock.patch.object(hw, "vortex_running", side_effect=fake_running), \
             mock.patch.object(hw.time, "sleep", return_value=None), \
             mock.patch.object(hw.time, "monotonic", side_effect=iter(range(0, 100000, 2))):
            res = hw.watch(self.prefix, interval=1, max_missing_checks=2)

        self.assertEqual(res["status"], "stopped")
        self.assertTrue(seen)
        self.assertTrue(all(p == self.prefix for p in seen))

    def test_watch_counts_written_and_unchanged(self):
        statuses = iter([
            {"status": "written"},
            {"status": "unchanged"},
            {"status": "unchanged"},
        ])

        def fake_refresh(prefix, home=None):
            return next(statuses, {"status": "unchanged"})

        running = iter([True, True, False, False, False])

        with mock.patch.object(hw, "refresh", side_effect=fake_refresh), \
             mock.patch.object(hw, "vortex_running", side_effect=lambda p: next(running, False)), \
             mock.patch.object(hw.time, "sleep", return_value=None), \
             mock.patch.object(hw.time, "monotonic", side_effect=iter(range(0, 100000, 2))):
            res = hw.watch(self.prefix, interval=1, max_missing_checks=2)

        self.assertEqual(res["written"], 1)
        self.assertGreaterEqual(res["unchanged"], 2)

    def test_status_reports_running_lock_owner(self):
        lock = hw.acquire_lock(self.prefix)
        self.addCleanup(lambda: hw.release_lock(lock))
        st = hw.status(self.prefix)
        self.assertEqual(st["status"], "running")
        self.assertEqual(st["pid"], os.getpid())

    def test_watch_returns_already_running_when_locked(self):
        lock = hw.acquire_lock(self.prefix)
        self.addCleanup(lambda: hw.release_lock(lock))
        res = hw.watch(self.prefix, interval=1, max_missing_checks=1)
        self.assertEqual(res["status"], "already_running")

    def test_lock_path_normalizes_prefix(self):
        """Different string representations of the same path produce one lock."""
        # Create a symlink to test normalization
        link = self.root / "prefix_link"
        link.symlink_to(self.prefix)

        # Acquire lock via the canonical path
        lock1 = hw.acquire_lock(self.prefix)
        self.assertIsNotNone(lock1)
        self.addCleanup(lambda: hw.release_lock(lock1))

        # Attempt to acquire via symlink should fail (same lock)
        lock2 = hw.acquire_lock(link)
        self.assertIsNone(lock2)

        # log_path should also be identical for both representations
        self.assertEqual(hw.log_path(self.prefix), hw.log_path(link))

    def test_watch_handles_unexpected_refresh_exception(self):
        def boom(prefix, home=None):
            raise RuntimeError("boom")

        with mock.patch.object(hw, "refresh", side_effect=boom), \
             mock.patch.object(hw, "vortex_running", return_value=True), \
             mock.patch.object(hw.time, "sleep", return_value=None), \
             mock.patch.object(hw.time, "monotonic", side_effect=iter(range(0, 100000, 2))):
            res = hw.watch(self.prefix, interval=1, max_missing_checks=2, startup_grace_missing_checks=2, max_iterations=2)

        self.assertEqual(res["status"], "stopped")
        self.assertEqual(res["errors"], 2)

    def test_watch_startup_grace_allows_late_vortex(self):
        seen = []

        def fake_refresh(prefix, home=None):
            seen.append(1)
            return {"status": "unchanged"}

        running = iter([False, False, True, False, False, False])

        with mock.patch.object(hw, "refresh", side_effect=fake_refresh), \
             mock.patch.object(hw, "vortex_running", side_effect=lambda p: next(running, False)), \
             mock.patch.object(hw.time, "sleep", return_value=None), \
             mock.patch.object(hw.time, "monotonic", side_effect=iter(range(0, 100000, 2))):
            res = hw.watch(self.prefix, interval=1, max_missing_checks=2, startup_grace_missing_checks=5)

        self.assertEqual(res["status"], "stopped")
        self.assertGreaterEqual(res["iterations"], 4)
        self.assertEqual(res["missing_checks"], 2)


if __name__ == "__main__":
    unittest.main()
