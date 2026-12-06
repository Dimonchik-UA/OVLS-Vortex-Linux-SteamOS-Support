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
        steam_prefix = Path("/home/deck/.steam/steam/steamapps/compatdata/123456/pfx/..").resolve()
        with mock.patch.object(ovls_package, "detect_prefix", return_value=steam_prefix), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(steam_shortcuts, "wait_until_closed", return_value=False):
            result = ovls_package.install(package_root=Path("/tmp/pkg"), prefix=str(steam_prefix), dry_run=False)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["reason"], "steam_running")

    def test_install_skips_steam_wait_for_non_steam_manual_prefix(self):
        manual_prefix = Path("/tmp/heroic-like-vortex-prefix")
        with mock.patch.object(ovls_package, "detect_prefix", return_value=manual_prefix), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch.object(steam_shortcuts, "wait_until_closed", return_value=False) as wait, \
             mock.patch.object(ovls_package, "_cleanup_orphaned_staging_dirs"), \
             mock.patch.object(ovls_package, "_find_extension_dir", return_value=Path("/tmp/pkg/src/extension")), \
             mock.patch.object(ovls_package, "copy_tree", return_value={"status": "ok", "files": 1}), \
             mock.patch.object(ovls_package.installer, "install", return_value={"status": "ok", "extension": {"status": "ok"}}), \
             mock.patch.object(ovls_package.shortcuts, "install", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "install_handler", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package, "save_prefix"), \
             mock.patch.object(ovls_package.extension_installer, "refresh_heroic_snapshot", return_value={"status": "skipped"}), \
             mock.patch.object(steam_shortcuts, "integrate", return_value={"status": "skipped", "reason": "no_prefix_appid", "appid": None}):
            result = ovls_package.install(package_root=Path("/tmp/pkg"), prefix=str(manual_prefix), dry_run=False)
        wait.assert_not_called()
        self.assertEqual(result["status"], "ok")

    def test_uninstall_skips_steam_restore_for_non_steam_manual_prefix(self):
        manual_prefix = Path("/tmp/heroic-like-vortex-prefix")
        with mock.patch.object(ovls_package, "detect_prefix", return_value=manual_prefix), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch.object(ovls_package.extension_installer, "is_installed", return_value=True), \
             mock.patch.object(steam_shortcuts, "restore", side_effect=AssertionError("should not be called")) as restore, \
             mock.patch.object(ovls_package.installer, "uninstall", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.shortcuts, "remove", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package, "remove_copy", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package, "remove_user_logs", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package, "remove_config", return_value=None), \
             mock.patch.object(ovls_package.desktop, "remove_mimeapps_backups", return_value=[]), \
             mock.patch.object(ovls_package, "_remove_update_cache_files", return_value=[]), \
             mock.patch.object(ovls_package, "_remove_owned_temp_files", return_value=[]), \
             mock.patch.object(steam_shortcuts, "cleanup_orphaned_temps", return_value=[]), \
             mock.patch.object(ovls_package, "_remove_owned_probe_files", return_value=[]), \
             mock.patch.object(ovls_package, "_remove_registry_backups", return_value=[]), \
             mock.patch.object(ovls_package, "remove_backups", return_value=[]), \
             mock.patch.object(ovls_package, "_remove_empty_dir", return_value=False):
            result = ovls_package.uninstall(prefix=str(manual_prefix))
        restore.assert_not_called()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["steam_restore"]["reason"], "not_applicable")


if __name__ == "__main__":
    unittest.main()
