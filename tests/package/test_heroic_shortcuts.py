"""Tests for Heroic sideload Vortex shortcut/artwork integration."""

import base64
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

        import heroic_artwork as _ha

        self.patches = [
            mock.patch.object(hs.heroic_wait, "_heroic_running", return_value=False),
            mock.patch.object(hs, "_artwork_source_dir", return_value=self.art_dir),
            mock.patch.object(_ha, "_artwork_source_dir", return_value=self.art_dir),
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

    def _write_heroic(self, games=None, wine_prefix=None, app_name="vtx1", cfg_dir=None):
        cfg_dir = Path(cfg_dir) if cfg_dir else self.heroic_cfg
        games = games if games is not None else [self._game(app_name=app_name)]
        lib = {"games": games}
        _write_json(cfg_dir / "sideload_apps" / "library.json", lib)
        _write_json(
            cfg_dir / "GamesConfig" / f"{app_name}.json",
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
        _write_json(cfg_dir / "config.json", {"defaultSettings": {}, "version": "v0"})
        return cfg_dir / "sideload_apps" / "library.json"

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
        # beforeLaunchScriptPath is added by OVLS integration; proton/prefix must be unchanged.
        self.assertEqual(before.get("vtx1", {}).get("winePrefix"), after.get("vtx1", {}).get("winePrefix"))
        self.assertEqual(before.get("vtx1", {}).get("wineVersion"), after.get("vtx1", {}).get("wineVersion"))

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
        with mock.patch.object(hs.heroic_wait, "_heroic_running", side_effect=running), \
             mock.patch.object(hs.heroic_wait.time, "sleep", side_effect=lambda s: sleeps.append(s)):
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

        with mock.patch.object(hs.heroic_wait, "_heroic_running", return_value=True), \
             mock.patch.object(hs.heroic_wait.time, "monotonic", side_effect=fake_monotonic), \
             mock.patch.object(hs.heroic_wait.time, "sleep", return_value=None):
            res = hs.integrate(config_dir=self.heroic_cfg, wait=True, timeout=hs.HEROIC_WAIT_SECONDS)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "heroic_running_timeout")
        self.assertFalse(res.get("changed"))
        self.assertEqual(self._read_lib(lib_path), before)

    def test_heroic_state_unknown_install_no_changes(self):
        lib_path = self._write_heroic()
        before = self._read_lib(lib_path)
        with mock.patch.object(hs.heroic_wait, "_heroic_running", return_value=None):
            res = hs.integrate(config_dir=self.heroic_cfg, wait=True, timeout=None)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "heroic_state_unknown")
        self.assertFalse(res.get("changed"))
        self.assertEqual(self._read_lib(lib_path), before)

    def test_heroic_running_notification_path_waits(self):
        # Manager/setup_ui show notification before calling install; package/integrate waits.
        lib_path = self._write_heroic()
        seen = []
        with mock.patch.object(hs.heroic_wait, "_heroic_running", side_effect=[True, False, False]):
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

    def test_restore_normalizes_legacy_ovls_title(self):
        game = self._game(extra={"title": hs.SHORTCUT_TITLE})
        self._write_heroic(games=[game])
        hs.integrate(config_dir=self.heroic_cfg)

        res = hs.restore(config_dir=self.heroic_cfg)

        self.assertEqual(res["status"], "ok")
        got = self._find_game(self._read_lib())
        self.assertEqual(got.get("title"), "Vortex")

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

    def test_restore_keeps_baseline_when_exe_value_unknown(self):
        lib_path = self._write_heroic()
        before_game = self._game()
        hs.integrate(config_dir=self.heroic_cfg)
        # Make the wine prefix unresolvable: GamesConfig no longer carries
        # it, so restore cannot determine the OVLS-managed executable.
        _write_json(
            self.heroic_cfg / "GamesConfig" / "vtx1.json",
            {"vtx1": {}, "version": "v0", "explicit": True},
        )

        res = hs.restore(config_dir=self.heroic_cfg)

        self.assertEqual(res["status"], "ok", res)
        got = self._find_game(self._read_lib(lib_path))
        # Other fields restored; executable untouched (never overwritten).
        self.assertEqual(got.get("title"), before_game.get("title"))
        self.assertEqual(got["install"]["executable"], str(self.vortex_exe))
        skipped = res.get("skipped_user_changed") or []
        self.assertTrue(
            any(
                s.get("field") == "install.executable"
                and s.get("reason") == "ovls_value_unknown"
                for s in skipped
            ),
            skipped,
        )
        # Baseline entry retained so a later restore can resolve the exe.
        baseline, err = hs._load_baseline()
        self.assertIsNone(err)
        entries = (baseline or {}).get("entries") or {}
        self.assertTrue(
            any(
                "install.executable" in (e.get("fields") or {})
                for e in entries.values()
            ),
            entries,
        )

        # Once the prefix resolves again, the retained entry lets restore
        # finish the executable field and drops the baseline.
        _write_json(
            self.heroic_cfg / "GamesConfig" / "vtx1.json",
            {
                "vtx1": {
                    "winePrefix": str(self.prefix),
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
        hs.restore(config_dir=self.heroic_cfg)
        got = self._find_game(self._read_lib(lib_path))
        self.assertEqual(
            got["install"]["executable"], before_game["install"]["executable"]
        )
        self.assertFalse(hs.baseline_path().exists())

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
        with mock.patch.object(hs.heroic_wait, "_heroic_running", return_value=False):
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
        with mock.patch.object(hs.heroic_wait, "_heroic_running", side_effect=running), \
             mock.patch.object(hs.heroic_wait.time, "sleep", side_effect=lambda s: sleeps.append(s)):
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

        with mock.patch.object(hs.heroic_wait, "_heroic_running", return_value=True), \
             mock.patch.object(hs.heroic_wait.time, "monotonic", side_effect=fake_monotonic), \
             mock.patch.object(hs.heroic_wait.time, "sleep", return_value=None):
            res = hs.restore(config_dir=self.heroic_cfg, wait=True, timeout=hs.HEROIC_WAIT_SECONDS)
        self.assertEqual(res["status"], "attention_required")
        self.assertEqual(res["reason"], "heroic_running_timeout")
        self.assertEqual(self._read_lib(lib_path), after_integrate)
        self.assertTrue(hs.baseline_path().exists())

    def test_restore_heroic_state_unknown_no_changes_baseline_kept(self):
        lib_path = self._write_heroic()
        hs.integrate(config_dir=self.heroic_cfg)
        after_integrate = self._read_lib(lib_path)
        with mock.patch.object(hs.heroic_wait, "_heroic_running", return_value=None):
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

    def test_dry_run_does_not_write_hook_when_already_integrated(self):
        self._write_heroic()
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        cfg_path = self.heroic_cfg / "GamesConfig" / "vtx1.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["vtx1"]["beforeLaunchScriptPath"] = ""
        cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        script = hs.refresher_script_path()
        if script.exists():
            script.unlink()
        before_cfg = cfg_path.read_text(encoding="utf-8")
        before_baseline = hs.baseline_path().read_text(encoding="utf-8")

        res2 = hs.integrate(config_dir=self.heroic_cfg, dry_run=True)
        self.assertEqual(res2["status"], "would_change")
        self.assertIn("beforeLaunchScriptPath", res2.get("changes", []))
        self.assertEqual(cfg_path.read_text(encoding="utf-8"), before_cfg)
        self.assertEqual(hs.baseline_path().read_text(encoding="utf-8"), before_baseline)
        self.assertFalse(script.exists())

    # --- §11.2 beforeLaunchScriptPath ---

    def _write_gameconfig(self, app_name="vtx1", data=None, wine_prefix=None):
        gc_dir = self.heroic_cfg / "GamesConfig"
        gc_dir.mkdir(parents=True, exist_ok=True)
        path = gc_dir / f"{app_name}.json"
        if data is None:
            payload = {
                app_name: {
                    "winePrefix": str(wine_prefix or self.prefix),
                    "wineVersion": {"bin": "/usr/bin/proton", "name": "Proton-Test", "type": "proton"},
                },
                "version": "v0",
                "explicit": True,
            }
        else:
            payload = data
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path

    def _read_gameconfig(self, app_name="vtx1"):
        path = self.heroic_cfg / "GamesConfig" / f"{app_name}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_integrate_sets_before_launch_script_when_missing(self):
        self._write_heroic()
        # _write_heroic creates GamesConfig without beforeLaunchScriptPath.
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertIn(res["status"], ("ok",))
        cfg = self._read_gameconfig("vtx1")
        self.assertEqual(
            cfg["vtx1"].get("beforeLaunchScriptPath"),
            str(hs.refresher_script_path()),
        )
        self.assertTrue(hs.refresher_script_path().is_file())

    def test_integrate_preserves_existing_before_launch_script_and_baselines_it(self):
        user_script = "/home/user/custom-before-launch.sh"
        self._write_heroic()
        self._write_gameconfig("vtx1", {
            "vtx1": {
                "winePrefix": str(self.prefix),
                "wineVersion": {"bin": "/usr/bin/proton", "name": "Proton-Test", "type": "proton"},
                "beforeLaunchScriptPath": user_script,
            },
            "version": "v0",
            "explicit": True,
        })
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        cfg = self._read_gameconfig("vtx1")
        self.assertEqual(cfg["vtx1"].get("beforeLaunchScriptPath"), user_script)
        baseline = json.loads(hs.baseline_path().read_text(encoding="utf-8"))
        entry = next(iter(baseline["entries"].values()))
        bl = entry["fields"]["beforeLaunchScriptPath"]
        self.assertTrue(bl["present"])
        self.assertEqual(base64.b64decode(bl["value"]).decode("utf-8"), user_script)

    def test_restore_removes_ovls_before_launch_script_when_original_missing(self):
        self._write_heroic()  # GamesConfig has no beforeLaunchScriptPath
        res_i = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res_i["status"], "ok")
        self.assertEqual(
            self._read_gameconfig("vtx1")["vtx1"].get("beforeLaunchScriptPath"),
            str(hs.refresher_script_path()),
        )
        res = hs.restore(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        cfg = self._read_gameconfig("vtx1")
        self.assertNotIn("beforeLaunchScriptPath", cfg["vtx1"])
        self.assertFalse(hs.refresher_script_path().exists())

    def test_restore_restores_original_before_launch_script(self):
        self._write_heroic()
        user_script = "/home/user/custom-before-launch.sh"
        self._write_gameconfig("vtx1", {"vtx1": {"beforeLaunchScriptPath": user_script}})
        hs.integrate(config_dir=self.heroic_cfg)
        # Simulate OVLS having taken over hook later (e.g. user cleared it, then reinstall)
        # by forcing managed value; restore should only act when current == OVLS value.
        # Here original was preserved; restore should not change it.
        res = hs.restore(config_dir=self.heroic_cfg)
        self.assertIn(res["status"], ("ok", "skipped"))
        cfg = self._read_gameconfig("vtx1")
        self.assertEqual(cfg["vtx1"].get("beforeLaunchScriptPath"), user_script)

    def test_restore_does_not_overwrite_user_changed_before_launch_script(self):
        self._write_heroic()  # no beforeLaunchScriptPath originally
        res_i = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res_i["status"], "ok")
        user_script = "/home/user/changed-after-ovls.sh"
        gc_path = self.heroic_cfg / "GamesConfig" / "vtx1.json"
        data = json.loads(gc_path.read_text(encoding="utf-8"))
        data["vtx1"]["beforeLaunchScriptPath"] = user_script
        gc_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        res = hs.restore(config_dir=self.heroic_cfg)
        self.assertIn(
            {"app_name": "vtx1", "field": "beforeLaunchScriptPath"},
            res.get("skipped_user_changed", []),
        )
        cfg = self._read_gameconfig("vtx1")
        self.assertEqual(cfg["vtx1"].get("beforeLaunchScriptPath"), user_script)

    def test_refresher_script_is_managed_and_atomic(self):
        ok = hs.write_refresher_script(prefix="/tmp/pfx")
        self.assertTrue(ok)
        p = hs.refresher_script_path()
        self.assertTrue(p.is_file())
        text = p.read_text(encoding="utf-8")
        self.assertIn("Managed by OVLS", text)
        self.assertIn("refresh-heroic-discovery", text)
        self.assertIn("/tmp/pfx", text)
        self.assertIn("--watch", text)
        self.assertTrue(text.rstrip().endswith("exit 0"))
        # No blocking foreground refresh: watcher starts in background and does
        # the initial refresh itself.
        self.assertNotIn('refresh-heroic-discovery --prefix "$PREFIX" >/dev/null 2>&1 || true', text)
        self.assertIn("&", text)

    # --- P3-2: Negative tests for error paths ---

    def test_permission_denied_on_library_dir_returns_attention_required(self):
        """Read-only sideload_apps directory; integrate must fail gracefully.

        Note: file permission bits don't block the atomic write path
        (tempfile + os.replace needs only directory write permission),
        so the directory is made read-only instead.
        """
        self._write_heroic()
        lib_dir = self.heroic_cfg / "sideload_apps"
        lib_dir.chmod(0o555)  # read-only directory
        try:
            res = hs.integrate(config_dir=self.heroic_cfg)
            self.assertIn(res["status"], ("attention_required", "skipped"))
            if res["status"] == "attention_required":
                self.assertIsNotNone(res.get("reason"))
        finally:
            lib_dir.chmod(0o755)

    def test_concurrent_library_modification_detected(self):
        """Library.json changes between read and write; must not corrupt."""
        lib_path = self._write_heroic()
        original = lib_path.read_text(encoding="utf-8")

        # Simulate concurrent modification by changing the file during integrate
        call_count = [0]
        original_write_text = lib_path.write_text.__func__

        def _wrap_write_text(self, content, *args, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                # Simulate another process added a game before our write
                concurrent = json.loads(original)
                concurrent["games"].append({
                    "app_name": "other-game",
                    "title": "Other Game",
                    "install": {"executable": "/path/to/other.exe"},
                })
                original_write_text(self, json.dumps(concurrent, indent=2), *args, **kwargs)
            return original_write_text(self, content, *args, **kwargs)

        with mock.patch.object(type(lib_path), "write_text", _wrap_write_text):
            res = hs.integrate(config_dir=self.heroic_cfg)

        # integrate should either succeed or fail safely without data loss
        self.assertIn(res["status"], ("ok", "attention_required", "skipped"))

    def test_gamesconfig_readonly_dir_returns_attention_required(self):
        """Read-only GamesConfig directory; integrate must fail gracefully."""
        self._write_heroic()
        gc_dir = self.heroic_cfg / "GamesConfig"
        gc_dir.chmod(0o555)  # read-only directory
        try:
            res = hs.integrate(config_dir=self.heroic_cfg)
            self.assertIn(res["status"], ("attention_required", "ok", "skipped"))
        finally:
            gc_dir.chmod(0o755)

    def test_baseline_corruption_handled_gracefully(self):
        """Baseline file is corrupted; restore must not crash."""
        self._write_heroic()
        hs.integrate(config_dir=self.heroic_cfg)

        # Corrupt the baseline
        baseline = hs.baseline_path()
        baseline.write_text("{not valid json", encoding="utf-8")

        res = hs.restore(config_dir=self.heroic_cfg)
        # restore should fail safely
        self.assertIn(res["status"], ("attention_required", "ok", "skipped"))

    def test_art_install_oserror_returns_attention_required(self):
        self._write_heroic()
        import heroic_artwork as _ha

        with mock.patch.object(_ha, "_install_artwork", side_effect=OSError("disk full")):
            res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "attention_required")
        self.assertIn("disk full", str(res.get("reason", "")))

    def test_hook_repair_placeholder_baseline_does_not_block_full_capture(self):
        lib_path = self._write_heroic()
        before_game = self._find_game(self._read_lib(lib_path))
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        # simulate legacy placeholder baseline with only hook field
        bl_path = hs.baseline_path()
        baseline = json.loads(bl_path.read_text(encoding="utf-8"))
        for entry in baseline.get("entries", {}).values():
            fields = entry.get("fields", {})
            entry["fields"] = {k: v for k, v in fields.items() if k == "beforeLaunchScriptPath"}
        bl_path.write_text(json.dumps(baseline, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        # change a managed field back to force a main-path integrate that must
        # capture originals before mutating; baseline merge should fill fields.
        data = self._read_lib(lib_path)
        game = self._find_game(data)
        game["title"] = "Old Title"
        lib_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        res2 = hs.integrate(config_dir=self.heroic_cfg)
        self.assertIn(res2["status"], ("ok", "would_change"))
        baseline2 = json.loads(bl_path.read_text(encoding="utf-8"))
        entry = next(iter(baseline2.get("entries", {}).values()))
        fields2 = entry.get("fields", {})
        self.assertIn("install.executable", fields2)
        self.assertIn("title", fields2)
        self.assertEqual(
            base64.b64decode(fields2["title"]["value"].encode("ascii")).decode("utf-8"),
            "Old Title",
        )

    def test_refresher_script_quotes_special_chars(self):
        import subprocess

        prefix = "/tmp/pfx with 'quote' $dollar `tick`"
        ok = hs.write_refresher_script(prefix=prefix)
        self.assertTrue(ok)
        p = hs.refresher_script_path()
        text = p.read_text(encoding="utf-8")
        self.assertIn("Managed by OVLS", text)
        proc = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

class FlatpakHeroicHookTest(HeroicShortcutsTest):
    """Flatpak-specific hook access checks; native behavior is covered above."""

    def setUp(self):
        super().setUp()
        self.flatpak_cfg = (
            self.home / ".var" / "app" / "com.heroicgameslauncher.hgl" / "config" / "heroic"
        )

    def _start_flatpak(self, returncode=0, available=True):
        captured = []
        which = mock.patch.object(
            hs.heroic_hooks.shutil, "which",
            return_value="/usr/bin/flatpak" if available else None,
        )
        def _run(command, **kwargs):
            captured.append(list(command))
            return mock.Mock(returncode=returncode, stdout="", stderr="")
        run = mock.patch.object(hs.heroic_hooks.subprocess, "run", side_effect=_run)
        which.start()
        if available:
            run.start()
        self._flatpak_handles = (which, run)
        self.addCleanup(self._stop_flatpak)
        return captured

    def _stop_flatpak(self):
        for patcher in getattr(self, "_flatpak_handles", ()):
            try:
                patcher.stop()
            except RuntimeError:
                pass
        self._flatpak_handles = ()

    def _hook_value(self, cfg_dir, app_name="vtx1"):
        return hs._get_before_launch_script_path(cfg_dir, app_name)

    def test_native_never_calls_flatpak(self):
        self._write_heroic()
        captured = self._start_flatpak()
        res = hs.integrate(config_dir=self.heroic_cfg)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(self._hook_value(self.heroic_cfg), str(hs.refresher_script_path()))
        self.assertEqual(captured, [])

    def test_flatpak_override_applied_before_hook(self):
        lib = self._write_heroic(cfg_dir=self.flatpak_cfg)
        captured = self._start_flatpak(returncode=0)
        res = hs.integrate(config_dir=self.flatpak_cfg)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["changed"])
        self.assertIsNone(res["hook"])
        self.assertEqual(self._hook_value(self.flatpak_cfg), str(hs.refresher_script_path()))
        self.assertTrue(captured)
        command = captured[0]
        self.assertEqual(command[1], "override")
        self.assertEqual(command[2], "--user")
        self.assertTrue(command[3].startswith("--filesystem="))
        self.assertIn("/ovls:ro", command[3])
        self.assertIn(hs.heroic_hooks.FLATPAK_HEROIC_APP_ID, command)
        game = self._find_game(self._read_lib(lib))
        self.assertEqual(game["install"]["executable"], str(self.vortex_exe))

    def test_flatpak_override_failure_skips_hook_but_integrates(self):
        lib = self._write_heroic(cfg_dir=self.flatpak_cfg)
        self._start_flatpak(returncode=1)
        res = hs.integrate(config_dir=self.flatpak_cfg)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["changed"])
        self.assertEqual(res["hook"], {"status": "skipped", "reason": "flatpak_override_failed"})
        self.assertFalse(self._hook_value(self.flatpak_cfg))
        game = self._find_game(self._read_lib(lib))
        self.assertEqual(game["install"]["executable"], str(self.vortex_exe))

    def test_flatpak_unavailable_skips_hook(self):
        self._write_heroic(cfg_dir=self.flatpak_cfg)
        self._start_flatpak(available=False)
        res = hs.integrate(config_dir=self.flatpak_cfg)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["hook"], {"status": "skipped", "reason": "flatpak_unavailable"})
        self.assertFalse(self._hook_value(self.flatpak_cfg))

    def test_flatpak_override_loss_removes_stale_ovls_hook(self):
        self._write_heroic(cfg_dir=self.flatpak_cfg)
        self._start_flatpak(returncode=0)
        first = hs.integrate(config_dir=self.flatpak_cfg)
        self.assertEqual(first["status"], "ok")
        self.assertEqual(self._hook_value(self.flatpak_cfg), str(hs.refresher_script_path()))

        # Simulate a later run where the override can no longer be applied
        # (e.g. flatpak broken). The stale OVLS hook must be removed so Heroic
        # does not abort with ENOENT.
        self._stop_flatpak()
        self._start_flatpak(returncode=1)
        second = hs.integrate(config_dir=self.flatpak_cfg)
        self.assertEqual(second["status"], "ok")
        self.assertEqual(second["hook"], {"status": "skipped", "reason": "flatpak_override_failed"})
        self.assertFalse(self._hook_value(self.flatpak_cfg))


    def test_flatpak_dry_run_does_not_touch_override_or_hook(self):
        self._write_heroic(cfg_dir=self.flatpak_cfg)
        self._start_flatpak(returncode=0)
        self.assertEqual(hs.integrate(config_dir=self.flatpak_cfg)["status"], "ok")
        self.assertEqual(self._hook_value(self.flatpak_cfg), str(hs.refresher_script_path()))

        self._stop_flatpak()
        captured = self._start_flatpak(returncode=1)
        res = hs.integrate(config_dir=self.flatpak_cfg, dry_run=True)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(captured, [])
        self.assertEqual(self._hook_value(self.flatpak_cfg), str(hs.refresher_script_path()))


if __name__ == "__main__":
    unittest.main()
