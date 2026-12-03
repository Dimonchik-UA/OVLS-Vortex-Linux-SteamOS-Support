import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import package as ovls_package
import steam_shortcuts


class TestHeroicSteamGate(unittest.TestCase):
    def test_install_skips_steam_wait_for_heroic_prefix(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/hp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(steam_shortcuts, "wait_until_closed", return_value=False) as wait, \
             mock.patch.object(ovls_package, "copy_tree", return_value={"status": "ok", "files": 1}), \
             mock.patch.object(ovls_package.installer, "install", return_value={"status": "ok", "extension": {"status": "ok"}}), \
             mock.patch.object(ovls_package.shortcuts, "install", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "install_handler", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "integrate", return_value={"status": "ok", "appid": None}):
            result = ovls_package.install(package_root=Path("/tmp/pkg"), prefix="/tmp/hp", dry_run=True)
        wait.assert_not_called()
        self.assertEqual(result["status"], "ok")

    def test_install_waits_for_steam_for_non_heroic_prefix(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/sp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(steam_shortcuts, "wait_until_closed", return_value=False):
            result = ovls_package.install(package_root=Path("/tmp/pkg"), prefix="/tmp/sp", dry_run=False)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["reason"], "steam_running")


if __name__ == "__main__":
    unittest.main()
