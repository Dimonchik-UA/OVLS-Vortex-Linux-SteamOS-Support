import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import lutris_wait


def _ps(lines):
    return SimpleNamespace(stdout="\n".join(lines) + "\n", returncode=0)


class TestLutrisRunning(unittest.TestCase):
    def _running(self, lines):
        with mock.patch.object(lutris_wait.subprocess, "run", return_value=_ps(lines)):
            return lutris_wait._lutris_running()

    def test_native_client(self):
        self.assertTrue(self._running(["/usr/bin/python3 /usr/bin/lutris"]))

    def test_flatpak_client(self):
        self.assertTrue(
            self._running(["/usr/bin/bwrap --args 38 -- /app/bin/lutris net.lutris.Lutris"])
        )

    def test_game_runtime_is_not_the_client(self):
        self.assertFalse(
            self._running(
                [
                    "python3 /home/deck/.local/share/lutris/runtime/umu/umu-run /home/deck/Games/vortex/drive_c/Vortex.exe",
                    "/usr/bin/wine64-preloader C:\\Games\\Game.exe",
                ]
            )
        )

    def test_ovls_processes_are_ignored(self):
        self.assertFalse(
            self._running(
                [
                    "python3 /home/deck/.local/share/ovls/ovls/ovls.py refresh-lutris-discovery --prefix /p --watch",
                    "/bin/sh /home/deck/.local/share/ovls/bin/refresh-lutris-discovery.sh /p",
                ]
            )
        )

    def test_no_lutris(self):
        self.assertFalse(self._running(["/usr/bin/kwin_wayland", "/usr/bin/python3 /usr/bin/vortex"]))

    def test_unknown_when_ps_fails(self):
        with mock.patch.object(lutris_wait.subprocess, "run", side_effect=OSError("no ps")):
            self.assertIsNone(lutris_wait._lutris_running())
            self.assertTrue(lutris_wait.lutris_running())
            with self.assertRaises(RuntimeError):
                lutris_wait.wait_until_closed()


class TestWaitUntilClosed(unittest.TestCase):
    def test_closed_immediately(self):
        with mock.patch.object(lutris_wait, "_lutris_running", return_value=False):
            self.assertTrue(lutris_wait.wait_until_closed(timeout=1))

    def test_timeout(self):
        with mock.patch.object(lutris_wait, "_lutris_running", return_value=True), \
             mock.patch.object(lutris_wait.time, "sleep"):
            self.assertFalse(lutris_wait.wait_until_closed(timeout=0.01))

    def test_closes_after_waiting(self):
        states = [True, True, False]
        with mock.patch.object(lutris_wait, "_lutris_running", side_effect=states), \
             mock.patch.object(lutris_wait.time, "sleep"):
            self.assertTrue(lutris_wait.wait_until_closed(timeout=60))

    def test_unknown_during_wait_raises(self):
        with mock.patch.object(lutris_wait, "_lutris_running", side_effect=[True, None]), \
             mock.patch.object(lutris_wait.time, "sleep"):
            with self.assertRaises(RuntimeError):
                lutris_wait.wait_until_closed(timeout=60)


if __name__ == "__main__":
    unittest.main()
