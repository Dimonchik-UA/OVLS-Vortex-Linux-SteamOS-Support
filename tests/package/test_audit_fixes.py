import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import package as ovls_package
import steam_shortcuts
import heroic_shortcuts


class TestSteamHeroicSeparation(unittest.TestCase):
    def test_steam_prefix_install_does_not_call_heroic_integration(self):
        heroic_called = []
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/sp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(steam_shortcuts, "wait_until_closed", return_value=True), \
             mock.patch.object(ovls_package, "copy_tree", return_value={"status": "ok", "files": 1}), \
             mock.patch.object(ovls_package.installer, "install", return_value={"status": "ok", "extension": {"status": "ok"}}), \
             mock.patch.object(ovls_package.shortcuts, "install", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "install_handler", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "integrate", return_value={"status": "ok", "appid": 123456}) as steam_int, \
             mock.patch.object(heroic_shortcuts, "integrate", side_effect=lambda *a, **k: heroic_called.append(True)):
            result = ovls_package.install(package_root=Path("/tmp/pkg"), prefix="/tmp/sp", dry_run=True)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["prefix_kind"], "steam")
        self.assertEqual(result["heroic_shortcut"]["reason"], "not_applicable")
        self.assertEqual(heroic_called, [])
        steam_int.assert_called_once()

    def test_heroic_prefix_install_does_not_call_steam_integration(self):
        steam_called = []
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/hp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(steam_shortcuts, "wait_until_closed", return_value=False) as steam_wait, \
             mock.patch.object(ovls_package, "copy_tree", return_value={"status": "ok", "files": 1}), \
             mock.patch.object(ovls_package.installer, "install", return_value={"status": "ok", "extension": {"status": "ok"}}), \
             mock.patch.object(ovls_package.shortcuts, "install", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "install_handler", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "integrate", side_effect=lambda *a, **k: steam_called.append(True)), \
             mock.patch.object(heroic_shortcuts, "integrate", return_value={"status": "ok", "app_name": "x"}) as heroic_int:
            result = ovls_package.install(package_root=Path("/tmp/pkg"), prefix="/tmp/hp", dry_run=True)
        steam_wait.assert_not_called()
        self.assertEqual(result["prefix_kind"], "heroic")
        self.assertEqual(result["steam_shortcut"]["reason"], "not_applicable")
        self.assertEqual(steam_called, [])
        heroic_int.assert_called_once()

    def test_steam_verify_ignores_broken_heroic_config(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/sp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(ovls_package, "load_steam_shortcut_appid", return_value=None), \
             mock.patch.object(ovls_package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(heroic_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(ovls_package.installer, "verify", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(ovls_package, "_read_text", return_value=str(ovls_package.installed_entry_point())), \
             mock.patch.object(ovls_package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = ovls_package.verify(prefix="/tmp/sp")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["prefix_kind"], "steam")
        self.assertEqual(result["heroic_shortcut"]["reason"], "not_applicable")

    def test_steam_uninstall_does_not_run_heroic_restore(self):
        heroic_called = []
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/sp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls_package.extension_installer, "is_installed", return_value=True), \
             mock.patch.object(steam_shortcuts, "restore", return_value={"status": "ok", "restored": [], "unrestored": []}), \
             mock.patch.object(heroic_shortcuts, "restore", side_effect=lambda *a, **k: heroic_called.append(True) or {"status": "ok"}), \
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
            result = ovls_package.uninstall(prefix="/tmp/sp")
        self.assertEqual(heroic_called, [])
        self.assertEqual(result["prefix_kind"], "steam")
        self.assertEqual(result["heroic_restore"]["reason"], "not_applicable")
        self.assertEqual(result["unrestored"], [])

    def test_heroic_verify_and_uninstall_use_heroic_component(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/hp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(ovls_package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(heroic_shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.installer, "verify", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(ovls_package, "_read_text", return_value=str(ovls_package.installed_entry_point())), \
             mock.patch.object(ovls_package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = ovls_package.verify(prefix="/tmp/hp")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["prefix_kind"], "heroic")
        self.assertEqual(result["steam_shortcut"]["reason"], "not_applicable")

    def test_heroic_verify_ignores_broken_steam_shortcut(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/hp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(ovls_package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(heroic_shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.installer, "verify", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(ovls_package, "_read_text", return_value=str(ovls_package.installed_entry_point())), \
             mock.patch.object(ovls_package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = ovls_package.verify(prefix="/tmp/hp")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["steam_shortcut"]["reason"], "not_applicable")

    def test_verify_prefix_not_found_returns_not_applicable_shortcuts(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=None), \
             mock.patch.object(ovls_package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(ovls_package, "_read_text", return_value=""), \
             mock.patch.object(ovls_package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = ovls_package.verify(prefix="/tmp/missing")
        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(result["reason"], "prefix_not_found")
        self.assertEqual(result["prefix_kind"], "unknown")
        self.assertEqual(result["steam_shortcut"]["reason"], "not_applicable")
        self.assertEqual(result["heroic_shortcut"]["reason"], "not_applicable")

    def test_steam_verify_ok_even_if_heroic_config_would_be_attention(self):
        # heroic_shortcuts.status must not be consulted for Steam prefix
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/sp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(ovls_package, "load_steam_shortcut_appid", return_value=None), \
             mock.patch.object(ovls_package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "status", return_value={"status": "ok", "artwork": {"status": "ok"}}), \
             mock.patch.object(heroic_shortcuts, "status", return_value={"status": "attention_required", "reason": "parse_failed"}), \
             mock.patch.object(ovls_package.installer, "verify", return_value={"status": "ok"}), \
             mock.patch.object(ovls_package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(ovls_package, "_read_text", return_value=str(ovls_package.installed_entry_point())), \
             mock.patch.object(ovls_package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = ovls_package.verify(prefix="/tmp/sp")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["heroic_shortcut"]["reason"], "not_applicable")

    def test_heroic_uninstall_uses_heroic_restore_not_steam(self):
        steam_called = []
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/hp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(ovls_package.extension_installer, "is_installed", return_value=True), \
             mock.patch.object(steam_shortcuts, "restore", side_effect=lambda *a, **k: steam_called.append(True)), \
             mock.patch.object(heroic_shortcuts, "restore", return_value={"status": "ok", "restored": [], "unrestored": []}) as h_restore, \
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
            result = ovls_package.uninstall(prefix="/tmp/hp")
        self.assertEqual(steam_called, [])
        h_restore.assert_called_once_with(
            prefix=str(Path("/tmp/hp")),
            wait=True,
            timeout=heroic_shortcuts.HEROIC_WAIT_SECONDS,
        )
        self.assertEqual(result["prefix_kind"], "heroic")
        self.assertEqual(result["steam_restore"]["reason"], "not_applicable")

    def test_heroic_uninstall_blocks_on_restore_attention_required(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/hp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(ovls_package.extension_installer, "is_installed", return_value=True), \
             mock.patch.object(heroic_shortcuts, "restore", return_value={
                 "status": "attention_required",
                 "reason": "heroic_state_unknown",
                 "restored": [],
                 "skipped_user_changed": [],
                 "unrestored": [],
             }) as h_restore, \
             mock.patch.object(ovls_package.installer, "uninstall", return_value={"status": "ok"}) as inst_un, \
             mock.patch.object(ovls_package.shortcuts, "remove", return_value={"status": "ok"}) as sc_rm, \
             mock.patch.object(ovls_package, "remove_copy", return_value={"status": "ok"}) as rm_copy, \
             mock.patch.object(ovls_package, "remove_user_logs", return_value={"status": "ok"}) as rm_logs, \
             mock.patch.object(ovls_package, "remove_config", return_value=None) as rm_cfg, \
             mock.patch.object(ovls_package, "remove_backups", return_value={"path": "/tmp/b", "removed": [], "exists": False}) as rm_backups:
            result = ovls_package.uninstall(prefix="/tmp/hp")
        h_restore.assert_called_once_with(
            prefix=str(Path("/tmp/hp")),
            wait=True,
            timeout=heroic_shortcuts.HEROIC_WAIT_SECONDS,
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "heroic_state_unknown")
        self.assertTrue(result.get("copy_kept"))
        inst_un.assert_not_called()
        sc_rm.assert_not_called()
        rm_copy.assert_not_called()
        rm_logs.assert_not_called()
        rm_cfg.assert_not_called()
        rm_backups.assert_not_called()

    def test_heroic_uninstall_timeout_message(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/hp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(ovls_package.extension_installer, "is_installed", return_value=True), \
             mock.patch.object(heroic_shortcuts, "restore", return_value={
                 "status": "attention_required",
                 "reason": "heroic_running_timeout",
                 "restored": [],
                 "skipped_user_changed": [],
                 "unrestored": [],
             }):
            result = ovls_package.uninstall(prefix="/tmp/hp")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "heroic_running_timeout")
        self.assertEqual(
            result["message"],
            "Uninstallation failed: Heroic is still running. Please close Heroic to complete OVLS removal.",
        )
        self.assertNotIn("Steam", result["message"])

    def test_steam_uninstall_timeout_message(self):
        with mock.patch.object(ovls_package, "detect_prefix", return_value=Path("/tmp/sp")), \
             mock.patch.object(ovls_package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(ovls_package.extension_installer, "is_installed", return_value=True), \
             mock.patch.object(steam_shortcuts, "restore", return_value={
                 "status": "attention_required",
                 "reason": "steam_running",
                 "restored": [],
                 "unrestored": [],
                 "baseline": None,
             }):
            result = ovls_package.uninstall(prefix="/tmp/sp")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "steam_running")
        self.assertEqual(
            result["message"],
            "Uninstallation failed: Steam is still running. Please close Steam to complete OVLS removal.",
        )
        self.assertNotIn("Heroic", result["message"])


if __name__ == "__main__":
    unittest.main()
