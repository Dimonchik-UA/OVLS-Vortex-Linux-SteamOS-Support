"""Tests for Heroic sideload Vortex shortcut/artwork integration."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
sys.path.insert(0, str(PROJECT / "src" / "linux-support"))

import heroic_shortcuts as hs  # noqa: E402


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class HeroicShortcutsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ovls-heroic-shortcuts-", dir=str(HERE)))
        self.home = self.root / "home"
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.heroic_cfg = self.home / ".config" / "heroic"
        self.prefix = self.home / "Games" / "Heroic" / "Prefixes" / "Title"
        self.vortex_exe = self.prefix / "pfx" / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
        self.vortex_exe.parent.mkdir(parents=True, exist_ok=True)
        self.vortex_exe.write_text("vortex", encoding="utf-8")
        # Mark as a Vortex prefix
        (self.prefix / "pfx" / "drive_c" / "users").mkdir(parents=True, exist_ok=True)

        self.art_dir = self.root / "assets"
        self.art_dir.mkdir()
        (self.art_dir / "steam-artwork").mkdir()
        for name in [
            "ovls.png",
            "steam-artwork/library_grid_600x900.png",
            "steam-artwork/library_header_920x430.png",
            "steam-artwork/library_hero_3840x1240.png",
            "steam-artwork/shortcut_icon_original_256x256.png",
        ]:
            p = self.art_dir / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"png:" + name.encode())

        self.env = mock.patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "XDG_DATA_HOME": str(self.data),
                "XDG_CONFIG_HOME": str(self.config),
            },
            clear=False,
        )
        self.env.start()
        self.addCleanup(self.env.stop)

        self.patches = [
            mock.patch.object(hs, "_heroic_running", return_value=False),
            mock.patch.object(hs, "_artwork_source_dir", return_value=self.art_dir),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _game(self, app_name="vtx1", exe=None, extra=None):
        g = {
            "runner": "sideload",
            "app_name": app_name,
            "title": "Vortex Installer",
            "install": {
                "executable": exe or str(self.home / "Downloads" / "Vortex-Setup.exe"),
                "platform": "Windows",
                "is_dlc": False,
            },
            "folder_name": str(self.home / "Downloads"),
            "art_cover": "old-cover",
            "art_square": "old-square",
            "is_installed": True,
            "canRunOffline": True,
        }
        if extra:
            g.update(extra)
        return g

    def _write_heroic(self, games=None, wine_prefix=None, app_name="vtx1"):
        games = games if games is not None else [self._game(app_name=app_name)]
        lib = {"games": games}
        _write_json(self.heroic_cfg / "sideload_apps" / "library.json", lib)
        _write_json(
            self.heroic_cfg / "GamesConfig" / f"{app_name}.json",
            {
                app_name: {
                    "winePrefix": str(wine_prefix or self.prefix),
                    "wineVersion": {
                        "bin": "/usr/bin/proton",
                        "name": "Proton-Test",
                        "type": "proton",
                    },
                },
                "version": "v0",
                "explicit": True,
            },
        )
        _write_json(self.heroic_cfg / "config.json", {"defaultSettings": {}, "version": "v0"})
        return self.heroic_cfg / "sideload_apps" / "library.json"

    def _read_lib(self, path=None):
        p = Path(path) if path else (self.heroic_cfg / "sideload_apps" / "library.json")
        return json.loads(p.read_text(encoding="utf-8"))

    def _find_game(self, lib, app_name="vtx1"):
        for g in lib.get("games", []):
            if isinstance(g, dict) and g.get("app_name") == app_name:
                return g
        raise AssertionError("game not found")

    def test_installer_found_and_path_replaced(self):
        lib_path = self._write_heroic()
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["changed"])
        game = self._find_game(self._read_lib(lib_path))
        self.assertEqual(game["install"]["executable"], str(self.vortex_exe))
        self.assertEqual(game["install"]["platform"], "Windows")
        self.assertEqual(game["title"], hs.SHORTCUT_TITLE)

    def test_proton_and_prefix_unchanged(self):
        self._write_heroic()
        before = json.loads((self.heroic_cfg / "GamesConfig" / "vtx1.json").read_text(encoding="utf-8"))
        hs.integrate(config_dir=self.heroic_cfg)
        after = json.loads((self.heroic_cfg / "GamesConfig" / "vtx1.json").read_text(encoding="utf-8"))
        self.assertEqual(after, before)

    def test_branding_installed(self):
        lib_path = self._write_heroic()
        hs.integrate(config_dir=self.heroic_cfg)
        game = self._find_game(self._read_lib(lib_path))
        self.assertTrue(str(game.get("art_cover", "")).endswith("library_grid_600x900.png"))
        self.assertTrue(str(game.get("art_square", "")).endswith("shortcut_icon_original_256x256.png"))
        self.assertTrue(str(game.get("art_background", "")).endswith("library_hero_3840x1240.png"))
        self.assertTrue(str(game.get("art_icon", "")).endswith("ovls.png"))

    def test_unknown_json_fields_preserved(self):
        game = self._game(extra={"customUserAgent": "ua", "browserUrl": "https://x", "extra_unknown": {"a": 1}})
        lib_path = self._write_heroic(games=[game])
        hs.integrate(config_dir=self.heroic_cfg)
        got = self._find_game(self._read_lib(lib_path))
        self.assertEqual(got["customUserAgent"], "ua")
        self.assertEqual(got["browserUrl"], "https://x")
        self.assertEqual(got["extra_unknown"], {"a": 1})
        self.assertEqual(got["runner"], "sideload")
        self.assertEqual(got["app_name"], "vtx1")

    def test_repeat_run_no_duplicates_no_baseline_corruption(self):
        lib_path = self._write_heroic()
        r1 = hs.integrate(config_dir=self.heroic_cfg)
        baseline1 = json.loads(hs.baseline_path().read_text(encoding="utf-8"))
        r2 = hs.integrate(config_dir=self.heroic_cfg)
        baseline2 = json.loads(hs.baseline_path().read_text(encoding="utf-8"))
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r2["status"], "ok")
        self.assertEqual(r2["reason"], "already_integrated")
        self.assertEqual(baseline1, baseline2)
        lib = self._read_lib(lib_path)
        self.assertEqual(len(lib["games"]), 1)

    def test_vortex_exe_missing_no_changes(self):
        self.vortex_exe.unlink()
        lib_path = self._write_heroic()
        before = self._read_lib(lib_path)
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertNotEqual(res["status"], "ok")
        self.assertFalse(res.get("changed"))
        self.assertEqual(self._read_lib(lib_path), before)
        self.assertFalse(hs.baseline_path().exists())

    def test_multiple_candidates_no_changes(self):
        # Two installer entries pointing to same prefix/app_name? Different app_names.
        g1 = self._game(app_name="vtx1")
        g2 = self._game(app_name="vtx2", exe=str(self.home / "Downloads" / "Vortex-Setup-2.exe"))
        lib_path = self._write_heroic(games=[g1, g2])
        # second gamesconfig
        _write_json(
            self.heroic_cfg / "GamesConfig" / "vtx2.json",
            {"vtx2": {"winePrefix": str(self.prefix), "wineVersion": {"bin": "/usr/bin/proton", "name": "Proton", "type": "proton"}}, "version": "v0"},
        )
        before = self._read_lib(lib_path)
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "ambiguous")
        self.assertEqual(self._read_lib(lib_path), before)

    def test_heroic_running_waits_and_continues_after_close(self):
        lib_path = self._write_heroic()
        calls = {"n": 0}

        def running():
            calls["n"] += 1
            return calls["n"] < 3  # running first two checks, then closed

        sleeps = []
        with mock.patch.object(hs, "_heroic_running", side_effect=running), \
             mock.patch.object(hs.time, "sleep", side_effect=lambda s: sleeps.append(s)):
            res = hs.integrate(config_dir=self.heroic_cfg, wait=True, timeout=5)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res.get("changed"))
        self.assertGreaterEqual(calls["n"], 3)
        game = self._find_game(self._read_lib(lib_path))
        self.assertEqual(game["install"]["executable"], str(self.vortex_exe))

    def test_heroic_running_timeout_install_no_changes(self):
        lib_path = self._write_heroic()
        before = self._read_lib(lib_path)
        monotonic = {"t": 0.0}

        def fake_monotonic():
            monotonic["t"] += 2.0
            return monotonic["t"]

        with mock.patch.object(hs, "_heroic_running", return_value=True), \
             mock.patch.object(hs.time, "monotonic", side_effect=fake_monotonic), \
             mock.patch.object(hs.time, "sleep", return_value=None):
            res = hs.integrate(config_dir=self.heroic_cfg, wait=True, timeout=hs.HEROIC_WAIT_SECONDS)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "heroic_running_timeout")
        self.assertFalse(res.get("changed"))
        self.assertEqual(self._read_lib(lib_path), before)

    def test_heroic_state_unknown_install_no_changes(self):
        lib_path = self._write_heroic()
        before = self._read_lib(lib_path)
        with mock.patch.object(hs, "_heroic_running", return_value=None):
            res = hs.integrate(config_dir=self.heroic_cfg, wait=True, timeout=None)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "heroic_state_unknown")
        self.assertFalse(res.get("changed"))
        self.assertEqual(self._read_lib(lib_path), before)

    def test_heroic_running_notification_path_waits(self):
        # Manager/setup_ui show notification before calling install; package/integrate waits.
        lib_path = self._write_heroic()
        seen = []
        with mock.patch.object(hs, "_heroic_running", side_effect=[True, False, False]):
            with mock.patch.object(hs, "wait_until_closed", wraps=hs.wait_until_closed) as w:
                res = hs.integrate(config_dir=self.heroic_cfg, wait=True, timeout=5)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(w.called)

    def test_damaged_json_no_changes(self):
        lib_path = self.heroic_cfg / "sideload_apps" / "library.json"
        lib_path.parent.mkdir(parents=True, exist_ok=True)
        lib_path.write_text("{broken", encoding="utf-8")
        _write_json(self.heroic_cfg / "config.json", {"defaultSettings": {}, "version": "v0"})
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "attention_required")
        self.assertIn("parse_failed", res["reason"])
        self.assertEqual(lib_path.read_text(encoding="utf-8"), "{broken")

    def test_uninstall_restore_original_path_and_branding(self):
        lib_path = self._write_heroic()
        before_game = self._game()
        hs.integrate(config_dir=self.heroic_cfg)
        res = hs.restore(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        game = self._find_game(self._read_lib(lib_path))
        self.assertEqual(game["install"]["executable"], before_game["install"]["executable"])
        self.assertEqual(game.get("title"), before_game.get("title"))
        self.assertEqual(game.get("art_cover"), before_game.get("art_cover"))
        self.assertEqual(game.get("art_square"), before_game.get("art_square"))
        # art_background/icon were absent before - should be removed
        self.assertNotIn("art_background", game)
        self.assertNotIn("art_icon", game)

    def test_restore_does_not_overwrite_user_changes_after_install(self):
        lib_path = self._write_heroic()
        hs.integrate(config_dir=self.heroic_cfg)
        # User changes executable and one art field after OVLS integration
        lib = self._read_lib(lib_path)
        game = self._find_game(lib)
        custom_exe = str(self.home / "custom" / "Vortex.exe")
        game["install"]["executable"] = custom_exe
        game["art_cover"] = "file:///home/deck/custom-cover.png"
        _write_json(lib_path, lib)

        res = hs.restore(config_dir=self.heroic_cfg)
        got = self._find_game(self._read_lib(lib_path))
        # User-changed fields must not be overwritten
        self.assertEqual(got["install"]["executable"], custom_exe)
        self.assertEqual(got["art_cover"], "file:///home/deck/custom-cover.png")
        # Fields user didn't change should be restored
        self.assertEqual(got.get("art_square"), "old-square")
        self.assertNotIn("art_background", got)
        self.assertNotIn("art_icon", got)
        skipped = res.get("skipped_user_changed") or []
        fields = {s.get("field") for s in skipped}
        self.assertIn("install.executable", fields)
        self.assertIn("art_cover", fields)

    def test_case_b_installed_vortex_exe_only_images_change(self):
        game = self._game(exe=str(self.vortex_exe), extra={"art_cover": "old-cover", "art_square": "old-square"})
        lib_path = self._write_heroic(games=[game])
        before = self._read_lib(lib_path)
        before_game = self._find_game(before)
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res.get("changed"))
        got = self._find_game(self._read_lib(lib_path))
        # exe unchanged
        self.assertEqual(got["install"]["executable"], str(self.vortex_exe))
        self.assertEqual(got["install"]["platform"], "Windows")
        # title updated like Steam
        self.assertEqual(got.get("title"), hs.SHORTCUT_TITLE)
        # art updated
        self.assertTrue(str(got.get("art_cover", "")).endswith("library_grid_600x900.png"))
        self.assertTrue(str(got.get("art_square", "")).endswith("shortcut_icon_original_256x256.png"))
        self.assertTrue(str(got.get("art_background", "")).endswith("library_hero_3840x1240.png"))
        self.assertTrue(str(got.get("art_icon", "")).endswith("ovls.png"))
        # unrelated fields preserved
        self.assertEqual(got["app_name"], before_game["app_name"])
        self.assertEqual(got["runner"], before_game["runner"])

    def test_case_b_wrong_vortex_exe_no_changes(self):
        wrong = self.home / "OtherPrefix" / "pfx/drive_c/Program Files/Vortex/Vortex.exe"
        wrong.parent.mkdir(parents=True, exist_ok=True)
        wrong.write_text("vortex", encoding="utf-8")
        game = self._game(exe=str(wrong))
        lib_path = self._write_heroic(games=[game])
        before = self._read_lib(lib_path)
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertNotEqual(res["status"], "ok")
        self.assertFalse(res.get("changed"))
        self.assertEqual(self._read_lib(lib_path), before)

    def test_restore_case_b_installed_vortex_exe(self):
        game = self._game(exe=str(self.vortex_exe), extra={"art_cover": "old-cover", "art_square": "old-square"})
        lib_path = self._write_heroic(games=[game])
        hs.integrate(config_dir=self.heroic_cfg)
        res = hs.restore(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        got = self._find_game(self._read_lib(lib_path))
        self.assertEqual(got["install"]["executable"], str(self.vortex_exe))
        self.assertEqual(got.get("art_cover"), "old-cover")
        self.assertEqual(got.get("art_square"), "old-square")
        self.assertNotIn("art_background", got)
        self.assertNotIn("art_icon", got)

    def test_repeat_integration_case_b_does_not_corrupt_baseline(self):
        game = self._game(exe=str(self.vortex_exe), extra={"art_cover": "old-cover", "art_square": "old-square"})
        lib_path = self._write_heroic(games=[game])
        r1 = hs.integrate(config_dir=self.heroic_cfg)
        b1 = json.loads(hs.baseline_path().read_text(encoding="utf-8"))
        r2 = hs.integrate(config_dir=self.heroic_cfg)
        b2 = json.loads(hs.baseline_path().read_text(encoding="utf-8"))
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r2["status"], "ok")
        self.assertEqual(r2["reason"], "already_integrated")
        self.assertEqual(b1, b2)
        self.assertEqual(len(self._read_lib(lib_path)["games"]), 1)

    def test_restore_heroic_closed_restores(self):
        lib_path = self._write_heroic()
        before_game = self._game()
        hs.integrate(config_dir=self.heroic_cfg)
        with mock.patch.object(hs, "_heroic_running", return_value=False):
            res = hs.restore(config_dir=self.heroic_cfg, wait=True, timeout=5)
        self.assertEqual(res["status"], "ok")
        game = self._find_game(self._read_lib(lib_path))
        self.assertEqual(game["install"]["executable"], before_game["install"]["executable"])

    def test_restore_heroic_running_waits_then_restores(self):
        lib_path = self._write_heroic()
        before_game = self._game()
        hs.integrate(config_dir=self.heroic_cfg)
        calls = {"n": 0}

        def running():
            calls["n"] += 1
            return calls["n"] < 3

        sleeps = []
        with mock.patch.object(hs, "_heroic_running", side_effect=running), \
             mock.patch.object(hs.time, "sleep", side_effect=lambda s: sleeps.append(s)):
            res = hs.restore(config_dir=self.heroic_cfg, wait=True, timeout=10)
        self.assertEqual(res["status"], "ok")
        self.assertGreaterEqual(calls["n"], 3)
        game = self._find_game(self._read_lib(lib_path))
        self.assertEqual(game["install"]["executable"], before_game["install"]["executable"])

    def test_restore_heroic_running_timeout_no_changes_baseline_kept(self):
        lib_path = self._write_heroic()
        hs.integrate(config_dir=self.heroic_cfg)
        after_integrate = self._read_lib(lib_path)
        monotonic = {"t": 0.0}

        def fake_monotonic():
            monotonic["t"] += 2.0
            return monotonic["t"]

        with mock.patch.object(hs, "_heroic_running", return_value=True), \
             mock.patch.object(hs.time, "monotonic", side_effect=fake_monotonic), \
             mock.patch.object(hs.time, "sleep", return_value=None):
            res = hs.restore(config_dir=self.heroic_cfg, wait=True, timeout=hs.HEROIC_WAIT_SECONDS)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "heroic_running_timeout")
        self.assertEqual(self._read_lib(lib_path), after_integrate)
        self.assertTrue(hs.baseline_path().exists())

    def test_restore_heroic_state_unknown_no_changes_baseline_kept(self):
        lib_path = self._write_heroic()
        hs.integrate(config_dir=self.heroic_cfg)
        after_integrate = self._read_lib(lib_path)
        with mock.patch.object(hs, "_heroic_running", return_value=None):
            res = hs.restore(config_dir=self.heroic_cfg, wait=True, timeout=None)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "heroic_state_unknown")
        self.assertEqual(self._read_lib(lib_path), after_integrate)
        self.assertTrue(hs.baseline_path().exists())

    def test_restore_removes_fields_absent_before_ovls_if_still_owned(self):
        lib_path = self._write_heroic()  # no art_background/art_icon
        hs.integrate(config_dir=self.heroic_cfg)
        game = self._find_game(self._read_lib(lib_path))
        self.assertIn("art_background", game)
        self.assertIn("art_icon", game)
        res = hs.restore(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        game = self._find_game(self._read_lib(lib_path))
        self.assertNotIn("art_background", game)
        self.assertNotIn("art_icon", game)

    def test_restore_corrupted_baseline_no_config_change(self):
        lib_path = self._write_heroic()
        hs.integrate(config_dir=self.heroic_cfg)
        after = self._read_lib(lib_path)
        hs.baseline_path().write_text("{broken", encoding="utf-8")
        res = hs.restore(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "invalid_baseline")
        self.assertEqual(self._read_lib(lib_path), after)

    def test_restore_corrupted_config_no_partial_unsafe_restore(self):
        lib_path = self._write_heroic()
        hs.integrate(config_dir=self.heroic_cfg)
        lib_path.write_text("{broken", encoding="utf-8")
        res = hs.restore(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "attention_required")
        self.assertTrue(res.get("unrestored"))
        self.assertEqual(lib_path.read_text(encoding="utf-8"), "{broken")

    def test_restore_repeat_uninstall_safe(self):
        lib_path = self._write_heroic()
        before_game = self._game()
        hs.integrate(config_dir=self.heroic_cfg)
        r1 = hs.restore(config_dir=self.heroic_cfg)
        self.assertEqual(r1["status"], "ok")
        r2 = hs.restore(config_dir=self.heroic_cfg)
        self.assertIn(r2["status"], ("ok", "skipped"))
        game = self._find_game(self._read_lib(lib_path))
        self.assertEqual(game["install"]["executable"], before_game["install"]["executable"])


    def test_dry_run_does_not_create_baseline_or_copy_art_or_change_files(self):
        lib_path = self._write_heroic()
        before = self._read_lib(lib_path)
        res = hs.integrate(config_dir=self.heroic_cfg, dry_run=True)
        self.assertEqual(res["status"], "would_change")
        self.assertTrue(res.get("changed"))
        self.assertFalse(hs.baseline_path().exists())
        self.assertEqual(self._read_lib(lib_path), before)
        # ovls-assets should not be installed by dry-run
        ovls_assets = self.heroic_cfg / "ovls-assets"
        self.assertFalse(ovls_assets.exists())

if __name__ == "__main__":
    unittest.main()
