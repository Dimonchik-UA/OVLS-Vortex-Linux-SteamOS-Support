import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import ovls
import heroic


class TestHeroicNxmUrl(unittest.TestCase):
    def test_builds_heroic_launch_url_with_encoded_args(self):
        url = ovls._heroic_nxm_launch_url(
            "nAtQRqX6FtAih5XQDryTfH",
            "nxm://skyrimse/mods/123/files/456?key=a&expires=1&user_id=2",
        )
        self.assertTrue(url.startswith("heroic://launch?"))
        self.assertIn("appName=nAtQRqX6FtAih5XQDryTfH", url)
        self.assertIn("runner=sideload", url)
        # -d and URL must be separate arg params
        self.assertIn("arg=-d", url)
        self.assertIn("arg=nxm%3A%2F%2Fskyrimse%2Fmods%2F123%2Ffiles%2F456%3Fkey%3Da%26expires%3D1%26user_id%3D2", url)
        # raw NXM special chars should not leak unencoded into query value
        self.assertNotIn("arg=nxm://", url)


class TestHeroicNxmAppResolution(unittest.TestCase):
    def test_finds_app_by_gamesconfig_wine_prefix(self):
        with mock.patch.object(heroic, "find_all_heroic_configs", return_value=[Path("/cfg")]), \
             mock.patch.object(heroic, "_safe_read_json", return_value=({"games": [{"app_name": "A1", "title": "Vortex (OVLS)", "install": {"executable": "/pfx/drive_c/Program Files/Vortex/Vortex.exe"}}]}, None)), \
             mock.patch.object(heroic, "_read_game_config", return_value=("/prefix/pfx", {"name": "Proton"})):
            app, err = heroic.find_heroic_vortex_sideload_app("/prefix/pfx")
        self.assertIsNone(err)
        self.assertEqual(app["app_name"], "A1")
        self.assertEqual(app["runner"], "sideload")

    def test_ambiguous_returns_safe_error(self):
        lib = {"games": [
            {"app_name": "A1", "title": "Vortex (OVLS)", "install": {"executable": "x"}},
            {"app_name": "A2", "title": "Vortex (OVLS)", "install": {"executable": "y"}},
        ]}
        with mock.patch.object(heroic, "find_all_heroic_configs", return_value=[Path("/cfg")]), \
             mock.patch.object(heroic, "_safe_read_json", return_value=(lib, None)), \
             mock.patch.object(heroic, "_read_game_config", return_value=("/prefix/pfx", None)):
            app, err = heroic.find_heroic_vortex_sideload_app("/prefix/pfx")
        self.assertIsNone(app)
        self.assertEqual(err, "ambiguous_sideload_app")

    def test_missing_returns_safe_error(self):
        with mock.patch.object(heroic, "find_all_heroic_configs", return_value=[Path("/cfg")]), \
             mock.patch.object(heroic, "_safe_read_json", return_value=({"games": []}, None)):
            app, err = heroic.find_heroic_vortex_sideload_app("/prefix/pfx")
        self.assertIsNone(app)
        self.assertEqual(err, "sideload_app_not_found")

    def test_unreadable_config_returns_safe_error(self):
        with mock.patch.object(heroic, "find_all_heroic_configs", return_value=[Path("/cfg")]), \
             mock.patch.object(heroic, "_safe_read_json", return_value=(None, "bad json")):
            app, err = heroic.find_heroic_vortex_sideload_app("/prefix/pfx")
        self.assertIsNone(app)
        self.assertEqual(err, "heroic_config_unreadable")


class TestHeroicDirectRunner(unittest.TestCase):
    def test_uses_neutral_compat_client_path_no_steam_discovery(self):
        with mock.patch.object(heroic, "vortex_prefix_info", return_value={
            "games": [{"wine_version": {"bin": "/heroic/proton", "type": "proton", "name": "Proton"}}]
        }), mock.patch.object(heroic, "find_all_heroic_configs", return_value=[]), \
             mock.patch("os.path.isfile", return_value=True), \
             mock.patch.dict(os.environ, {}, clear=True):
            cmd, env = ovls._heroic_runner_command("/prefix", "/prefix/pfx/drive_c/Program Files/Vortex/Vortex.exe", "nxm://g/m/1/f/2")
        # Proton runtime needs this var; fallback must be neutral (prefix), not Steam discovery.
        self.assertEqual(env.get("STEAM_COMPAT_CLIENT_INSTALL_PATH"), "/prefix")
        self.assertEqual(env.get("STEAM_COMPAT_DATA_PATH"), "/prefix")
        self.assertEqual(cmd[0], "/heroic/proton")
        self.assertIn("waitforexitandrun", cmd)
        self.assertIn("-d", cmd)
        self.assertIn("nxm://g/m/1/f/2", cmd)


    def test_uses_direct_runner_no_umu_container(self):
        with mock.patch.object(heroic, "vortex_prefix_info", return_value={
            "games": [{"wine_version": {"bin": "/heroic/proton", "type": "proton", "name": "Proton"}}]
        }), mock.patch.object(heroic, "find_all_heroic_configs", return_value=["/cfg"]), \
             mock.patch("os.path.isfile", side_effect=lambda p: str(p).endswith("umu_run.py") or str(p) == "/heroic/proton"), \
             mock.patch.dict(os.environ, {}, clear=True):
            cmd, env = ovls._heroic_runner_command("/prefix", "/prefix/pfx/drive_c/Program Files/Vortex/Vortex.exe", "nxm://g/m/1/f/2")
        self.assertEqual(cmd[0], "/heroic/proton")
        self.assertIn("waitforexitandrun", cmd)
        self.assertNotIn("umu_run.py", " ".join(cmd))
        self.assertIn("-d", cmd)


class TestHeroicPrefixDetection(unittest.TestCase):
    def test_sideload_app_counts_as_heroic_prefix(self):
        # Same rule as package._is_heroic_vortex_prefix: launch/NXM must agree
        # with install/UI for a prefix known only through its sideload app.
        with mock.patch.object(heroic, "vortex_prefix_info", return_value=None), \
             mock.patch.object(
                 heroic, "find_heroic_vortex_sideload_app",
                 return_value=({"app_name": "vortex"}, None),
             ):
            self.assertTrue(ovls._is_heroic_vortex_prefix("/prefix"))

    def test_no_heroic_config_is_not_a_heroic_prefix(self):
        with mock.patch.object(heroic, "vortex_prefix_info", return_value=None), \
             mock.patch.object(
                 heroic, "find_heroic_vortex_sideload_app", return_value=(None, None)
             ):
            self.assertFalse(ovls._is_heroic_vortex_prefix("/prefix"))


class TestPendingNxmHandoff(unittest.TestCase):
    def test_write_pending_nxm_overwrites_single_file(self):
        import tempfile, json, os
        with tempfile.TemporaryDirectory() as td:
            prefix = Path(td)
            ud = prefix / "pfx/drive_c/users/steamuser/AppData/Roaming/Vortex"
            ud.mkdir(parents=True)
            r1 = ovls._write_pending_nxm(str(prefix), "nxm://game/mods/1/files/2")
            r2 = ovls._write_pending_nxm(str(prefix), "nxm://game/mods/1/files/3")
            p = ud / "ovls-pending-nxm.json"
            self.assertTrue(p.exists())
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(data["url"], "nxm://game/mods/1/files/3")
            self.assertEqual(r2["path"], str(p))
            # only one file, no accumulation
            self.assertEqual([x.name for x in ud.iterdir() if x.name.startswith("ovls-pending-nxm")], ["ovls-pending-nxm.json"])


class TestCmdNxmHeroic(unittest.TestCase):
    def _args(self, prefix="/pfx", uri="nxm://game/mods/1/files/2?key=a&expires=1"):
        return type("A", (), {"uri": uri, "prefix": prefix, "vortex": None, "proton": None, "steam_client": None})()

    def test_heroic_prefix_uses_heroic_protocol_no_spawn(self):
        opened = {}
        def fake_popen(cmd, **kwargs):
            opened["cmd"] = cmd
            return mock.Mock(pid=123)
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(heroic, "find_heroic_vortex_sideload_app", return_value=({"app_name": "A1"}, None)), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=False), \
             mock.patch("shutil.which", return_value="/usr/bin/xdg-open"), \
             mock.patch("subprocess.Popen", side_effect=fake_popen) as popen, \
             mock.patch.object(ovls.proton, "spawn_vortex") as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        spawn.assert_not_called()
        popen.assert_called_once()
        cmd = opened["cmd"]
        self.assertEqual(cmd[0], "/usr/bin/xdg-open")
        self.assertTrue(cmd[1].startswith("heroic://launch?"))
        self.assertIn("appName=A1", cmd[1])
        self.assertIn("runner=sideload", cmd[1])
        self.assertIn("arg=-d", cmd[1])
        self.assertIn("arg=nxm%3A%2F%2Fgame%2Fmods%2F1%2Ffiles%2F2%3Fkey%3Da%26expires%3D1", cmd[1])

    def test_heroic_missing_app_returns_error_no_steam_fallback(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(heroic, "find_heroic_vortex_sideload_app", return_value=(None, "sideload_app_not_found")), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=False), \
             mock.patch.object(ovls.proton, "spawn_vortex") as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 2)
        spawn.assert_not_called()

    def test_heroic_running_vortex_uses_extension_handoff_no_relaunch(self):
        opened = {}
        def fake_popen(cmd, **kwargs):
            opened["cmd"] = cmd
            return mock.Mock(pid=456)
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(heroic, "find_heroic_vortex_sideload_app", return_value=({"app_name": "A1"}, None)), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=True), \
             mock.patch.object(ovls, "_write_pending_nxm", return_value={"path": "/pfx/drive_c/users/steamuser/AppData/Roaming/Vortex/ovls-pending-nxm.json"}) as handoff, \
             mock.patch.object(ovls, "_spawn_heroic_nxm_direct") as direct, \
             mock.patch("shutil.which", return_value="/usr/bin/xdg-open"), \
             mock.patch("subprocess.Popen", side_effect=fake_popen) as popen, \
             mock.patch.object(ovls.proton, "spawn_vortex") as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        handoff.assert_called_once()
        direct.assert_not_called()
        spawn.assert_not_called()
        # heroic://launch should not be opened via xdg-open when running
        for c in popen.call_args_list:
            args0 = c.args[0] if c.args else c[0][0]
            if isinstance(args0, list):
                self.assertFalse(any("heroic://launch" in str(a) for a in args0))

    def test_heroic_running_vortex_handoff_fallback_to_direct(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(heroic, "find_heroic_vortex_sideload_app", return_value=({"app_name": "A1"}, None)), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=True), \
             mock.patch.object(ovls, "_write_pending_nxm", side_effect=OSError("no userData")), \
             mock.patch.object(ovls, "_spawn_heroic_nxm_direct", return_value={"pid": 456, "command": "/runner/proton"}) as direct, \
             mock.patch.object(ovls.proton, "spawn_vortex") as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        direct.assert_called_once()
        spawn.assert_not_called()

    def test_steam_prefix_still_uses_spawn_vortex(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_default_proton", return_value="/p/proton"), \
             mock.patch.object(ovls.proton, "spawn_vortex", return_value={"pid": 1}) as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args(prefix="/steam/pfx"))
        self.assertEqual(rc, 0)
        spawn.assert_called_once()
        kwargs = spawn.call_args
        self.assertIn("/steam/pfx", str(kwargs))


class TestHeroicLaunchAutonomy(unittest.TestCase):
    def _launch_args(self, prefix="/heroic/prefix"):
        args = mock.Mock()
        args.prefix = prefix
        args.proton = None
        args.vortex = "/heroic/prefix/pfx/drive_c/Program Files/Vortex/Vortex.exe"
        args.steam_client = None
        args.vortex_args = []
        return args

    def test_heroic_cmd_launch_does_not_use_steam_proton_launch(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_run_heroic_vortex", return_value=0) as run_h, \
             mock.patch.object(ovls.proton, "launch_vortex") as launch_v, \
             mock.patch.object(ovls.proton, "spawn_vortex") as spawn_v, \
             mock.patch("ovls.steam.find_steam_root") as steam_root:
            rc = ovls.cmd_launch(self._launch_args())
        self.assertEqual(rc, 0)
        run_h.assert_called_once()
        launch_v.assert_not_called()
        spawn_v.assert_not_called()
        steam_root.assert_not_called()

    def test_steam_cmd_launch_still_uses_proton_launch_vortex(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_default_proton", return_value="/p/proton"), \
             mock.patch.object(ovls.proton, "launch_vortex", return_value=0) as launch_v, \
             mock.patch.object(ovls, "_run_heroic_vortex") as run_h:
            rc = ovls.cmd_launch(self._launch_args(prefix="/steam/pfx"))
        self.assertEqual(rc, 0)
        launch_v.assert_called_once()
        run_h.assert_not_called()

    def test_heroic_launcher_spawn_does_not_use_steam_spawn(self):
        import launcher
        prefix = Path("/heroic/prefix")
        vexe = mock.Mock()
        vexe.is_file.return_value = True
        vexe.__str__ = lambda self=None: "/heroic/prefix/pfx/drive_c/Program Files/Vortex/Vortex.exe"
        with mock.patch.object(launcher, "load_config", return_value={}), \
             mock.patch.object(launcher, "find_prefix", return_value=prefix), \
             mock.patch.object(launcher, "is_prefix", return_value=True), \
             mock.patch.object(launcher, "vortex_exe", return_value=vexe), \
             mock.patch.object(launcher.extension_installer, "refresh_heroic_snapshot", return_value={"status": "unchanged"}), \
             mock.patch.object(launcher, "save_config"), \
             mock.patch("ovls._is_heroic_vortex_prefix", return_value=True), \
             mock.patch("ovls._spawn_heroic_vortex", return_value={"pid": 123, "command": "/runner/proton"}) as spawn_h, \
             mock.patch.object(launcher.proton, "spawn_vortex") as spawn_steam, \
             mock.patch.object(launcher.proton, "default_proton") as def_proton, \
             mock.patch.object(launcher, "_start_watcher"), \
             mock.patch("builtins.print"):
            rc = launcher.run([])
        self.assertEqual(rc, 0)
        spawn_h.assert_called_once()
        spawn_steam.assert_not_called()
        def_proton.assert_not_called()


class TestRemovePendingNxmFiles(unittest.TestCase):
    def _make_user_data(self, prefix: Path, user="steamuser"):
        ud = prefix / "pfx" / "drive_c" / "users" / user / "AppData" / "Roaming" / "Vortex"
        ud.mkdir(parents=True, exist_ok=True)
        return ud

    def _write_pending(self, ud: Path, url="nxm://game/mods/1/files/2"):
        p = ud / "ovls-pending-nxm.json"
        p.write_text(json.dumps({"url": url, "ts": 1, "pid": 1}), encoding="utf-8")
        return p

    def test_custom_heroic_wineprefix_outside_standard_roots_when_selected(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "custom" / "HeroicPrefix"
            ud = self._make_user_data(custom)
            pending = self._write_pending(ud)

            with mock.patch("heroic.find_vortex_prefixes", side_effect=RuntimeError("not scanned")) as find_prefixes:
                removed = package._remove_pending_nxm_files(custom)

            self.assertEqual(removed, [str(pending)])
            self.assertFalse(pending.exists())
            find_prefixes.assert_not_called()

    def test_multiple_user_dirs_inside_prefix(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "customprefix"
            ud1 = self._make_user_data(custom, user="steamuser")
            ud2 = self._make_user_data(custom, user="deck")
            p1 = self._write_pending(ud1, url="nxm://game/mods/1/files/1")
            p2 = self._write_pending(ud2, url="nxm://game/mods/1/files/2")

            removed = package._remove_pending_nxm_files(custom)

            self.assertEqual(sorted(removed), sorted([str(p1), str(p2)]))
            self.assertFalse(p1.exists())
            self.assertFalse(p2.exists())

    def test_symlink_guard(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "customprefix"
            ud = self._make_user_data(custom)
            target = ud / "real.json"
            target.write_text("{}", encoding="utf-8")
            link = ud / "ovls-pending-nxm.json"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlink not supported: {exc}")

            removed = package._remove_pending_nxm_files(custom)

            self.assertEqual(removed, [])
            self.assertTrue(link.is_symlink())
            self.assertTrue(target.exists())

    def test_does_not_delete_dirs_or_foreign_files(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "customprefix"
            ud = self._make_user_data(custom)
            foreign = [ud / "settings.json"]
            foreign.extend(ud / name for name in (
                "ovls-pending-nxm.json.bak",
                "ovls-pending-nxm.json.tmp",
                "ovls-pending-nxm-copy.json",
                "ovls-pending-nxm.jsonx",
                "not-ovls-pending-nxm.json",
            ))
            for path in foreign:
                path.write_text("{}", encoding="utf-8")
            as_dir_root = Path(td) / "dir-prefix"
            as_dir_ud = self._make_user_data(as_dir_root)
            as_dir = as_dir_ud / "ovls-pending-nxm.json"
            as_dir.mkdir()
            inside = as_dir / "keep.txt"
            inside.write_text("keep", encoding="utf-8")

            removed = package._remove_pending_nxm_files(custom)

            self.assertEqual(removed, [])
            for path in foreign:
                self.assertTrue(path.exists())
            self.assertTrue(as_dir.is_dir())
            self.assertTrue(inside.exists())

            removed = package._remove_pending_nxm_files(as_dir_root)
            self.assertEqual(removed, [])
            self.assertTrue(as_dir.is_dir())
            self.assertTrue(inside.exists())

    def test_missing_or_broken_heroic_config_does_not_expand_scope(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            home.mkdir()
            current = Path(td) / "current"
            pending = self._write_pending(self._make_user_data(current))
            root = home / ".local" / "share" / "Steam" / "steamapps" / "compatdata" / "12345"
            other_pending = self._write_pending(self._make_user_data(root))

            with mock.patch.object(package.Path, "home", return_value=home), \
                 mock.patch("heroic.find_vortex_prefixes", side_effect=RuntimeError("broken config")) as find_prefixes:
                removed = package._remove_pending_nxm_files(current)

            self.assertEqual(removed, [str(pending)])
            self.assertFalse(pending.exists())
            self.assertTrue(other_pending.exists())
            find_prefixes.assert_not_called()

    def test_other_locations_and_clients_are_preserved(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            home.mkdir()
            current = Path(td) / "current"
            current_pending = self._write_pending(self._make_user_data(current))

            other_locations = [
                home / ".local" / "share" / "Steam" / "steamapps" / "compatdata" / "111",
                home / ".steam" / "steam" / "steamapps" / "compatdata" / "222",
                home / "Games" / "Heroic" / "Prefixes" / "MyGame",
                Path(td) / "HeroicCustom",
                Path(td) / "LutrisCustom",
                Path(td) / "BottlesCustom",
                Path(td) / "OtherPrefix",
            ]
            other_pending = [self._write_pending(self._make_user_data(root)) for root in other_locations]

            with mock.patch.object(package.Path, "home", return_value=home), \
                 mock.patch("heroic.find_vortex_prefixes", return_value=[other_locations[3]]) as heroic_find, \
                 mock.patch("lutris.find_vortex_prefixes", return_value=[other_locations[4]]) as lutris_find, \
                 mock.patch("bottles.find_vortex_prefixes", return_value=[other_locations[5]]) as bottles_find:
                removed = package._remove_pending_nxm_files(current)

            self.assertEqual(removed, [str(current_pending)])
            self.assertFalse(current_pending.exists())
            for pending in other_pending:
                self.assertTrue(pending.exists())
            heroic_find.assert_not_called()
            lutris_find.assert_not_called()
            bottles_find.assert_not_called()

    def test_repeated_cleanup_is_idempotent(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "customprefix"
            ud = self._make_user_data(custom)
            pending = self._write_pending(ud)

            first = package._remove_pending_nxm_files(custom)
            second = package._remove_pending_nxm_files(custom)

            self.assertEqual(first, [str(pending)])
            self.assertEqual(second, [])

    def test_concurrent_replacement_during_remove_is_preserved(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "customprefix"
            ud = self._make_user_data(custom)
            pending = self._write_pending(ud, url="nxm://game/mods/1/files/1")
            replacement = ud / ".concurrent-replacement.tmp"
            concurrent_url = "nxm://game/mods/1/files/2"
            original_unlink = Path.unlink
            injected = False

            def concurrent_unlink(self):
                nonlocal injected
                if (
                    not injected
                    and self.name == "ovls-pending-nxm.json"
                    and self.parent.name.startswith(".ovls-pending-nxm-remove-")
                ):
                    injected = True
                    replacement.write_text(
                        json.dumps({"url": concurrent_url, "ts": 2, "pid": 2}),
                        encoding="utf-8",
                    )
                    os.replace(replacement, pending)
                return original_unlink(self)

            with mock.patch.object(Path, "unlink", concurrent_unlink):
                removed = package._remove_pending_nxm_files(custom)

            self.assertTrue(injected)
            self.assertEqual(removed, [str(pending)])
            self.assertTrue(pending.exists())
            self.assertEqual(json.loads(pending.read_text(encoding="utf-8"))["url"], concurrent_url)

            second = package._remove_pending_nxm_files(custom)
            self.assertEqual(second, [str(pending)])
            self.assertFalse(pending.exists())

    def test_no_prefix_does_not_scan_any_locations(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "customprefix"
            pending = self._write_pending(self._make_user_data(custom))

            with mock.patch("heroic.find_vortex_prefixes", return_value=[custom]) as find_prefixes:
                removed = package._remove_pending_nxm_files()

            self.assertEqual(removed, [])
            self.assertTrue(pending.exists())
            find_prefixes.assert_not_called()

    def test_remove_user_logs_removes_current_pending(self):
        import package
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            custom = root / "customprefix"
            pending = self._write_pending(self._make_user_data(custom))
            other_pending = self._write_pending(self._make_user_data(root / "otherprefix"))

            with mock.patch.object(package, "_remove_log_files", return_value=[]), \
                 mock.patch.object(package.desktop, "data_home", return_value=root / "data"), \
                 mock.patch.object(package.desktop, "state_home", return_value=root / "state"):
                package.remove_user_logs(custom)

            self.assertFalse(pending.exists())
            self.assertTrue(other_pending.exists())

    def test_uninstall_calls_remove_user_logs(self):
        import package
        from contextlib import ExitStack

        patches = [
            mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/pfx")),
            mock.patch.object(package.extension_installer, "is_installed", return_value=True),
            mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False),
            mock.patch.object(package, "load_steam_shortcut_appid", return_value=None),
            mock.patch.object(package.steam_shortcuts, "restore", return_value={"status": "ok", "restored": [], "unrestored": []}),
            mock.patch.object(package.installer, "uninstall", return_value={"status": "ok"}),
            mock.patch.object(package.shortcuts, "remove", return_value={"status": "ok"}),
            mock.patch.object(package, "remove_copy", return_value={"status": "ok"}),
            mock.patch.object(package, "remove_user_logs", return_value={"removed": []}),
            mock.patch.object(package, "remove_config", return_value=None),
            mock.patch.object(package.desktop, "remove_mimeapps_backups", return_value=[]),
            mock.patch.object(package, "_remove_update_cache_files", return_value=[]),
            mock.patch.object(package, "_remove_owned_temp_files", return_value=[]),
            mock.patch.object(package.steam_shortcuts, "cleanup_orphaned_temps", return_value=[]),
            mock.patch.object(package, "_remove_owned_probe_files", return_value=[]),
            mock.patch.object(package, "_remove_registry_backups", return_value=[]),
            mock.patch.object(package, "remove_backups", return_value=[]),
            mock.patch.object(package, "_remove_empty_dir", return_value=False),
        ]
        with ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            remove_logs = mocks[8]
            result = package.uninstall(prefix="/tmp/pfx")

        remove_logs.assert_called_once_with(Path("/tmp/pfx"))
        self.assertEqual(result.get("logs"), {"removed": []})


class TestVortexRunningInPrefix(unittest.TestCase):
    def _fake_proc(self, processes):
        """Patch /proc to expose fake processes.

        processes: dict pid -> {"cmdline": bytes, "environ": bytes}
        Missing keys simulate unreadable/missing files.
        """
        pids = [str(p) for p in processes.keys()]
        real_isdir = os.path.isdir
        real_listdir = os.listdir
        real_open = open

        def fake_isdir(path):
            if path == "/proc":
                return True
            return real_isdir(path)

        def fake_listdir(path):
            if path == "/proc":
                return pids
            return real_listdir(path)

        def fake_open(path, mode="r", *args, **kwargs):
            for pid, data in processes.items():
                base = f"/proc/{pid}"
                if path == base + "/cmdline":
                    if "cmdline" not in data:
                        raise PermissionError("denied")
                    return mock.mock_open(read_data=data["cmdline"])()
                if path == base + "/environ":
                    if "environ" not in data:
                        raise PermissionError("denied")
                    return mock.mock_open(read_data=data["environ"])()
            return real_open(path, mode, *args, **kwargs)

        return (
            mock.patch("os.path.isdir", side_effect=fake_isdir),
            mock.patch("os.listdir", side_effect=fake_listdir),
            mock.patch("builtins.open", side_effect=fake_open),
        )

    def _run_with_proc(self, processes, prefix):
        patches = self._fake_proc(processes)
        with patches[0], patches[1], patches[2]:
            return ovls._vortex_running_in_prefix(prefix)

    def test_detects_vortex_in_target_prefix_by_steam_compat_data_path(self):
        prefix = "/games/pfxA"
        processes = {
            100: {
                "cmdline": b"/proton\0waitforexitandrun\0Z:\\Program Files\\Vortex\\Vortex.exe\0-d\0nxm://x\0",
                "environ": b"STEAM_COMPAT_DATA_PATH=/games/pfxA\0WINEPREFIX=/games/pfxA/pfx\0",
            }
        }
        self.assertTrue(self._run_with_proc(processes, prefix))

    def test_detects_lutris_vortex_by_wineprefix_equal_prefix(self):
        prefix = "/games/lutrisA"
        processes = {
            100: {
                "cmdline": b"python3\0/games/lutrisA/pfx/drive_c/Program Files/Vortex/Vortex.exe\0",
                "environ": b"WINEPREFIX=/games/lutrisA\0",
            }
        }
        self.assertTrue(self._run_with_proc(processes, prefix))

    def test_ignores_vortex_from_other_prefix(self):
        prefix = "/games/pfxA"
        processes = {
            100: {
                "cmdline": b"wine64-preloader\0C:\\Program Files\\Vortex\\Vortex.exe\0",
                "environ": b"STEAM_COMPAT_DATA_PATH=/games/pfxB\0WINEPREFIX=/games/pfxB/pfx\0",
            }
        }
        self.assertFalse(self._run_with_proc(processes, prefix))

    def test_distinguishes_simultaneous_vortex_in_different_prefixes(self):
        processes = {
            100: {
                "cmdline": b"wine64-preloader\0C:\\Program Files\\Vortex\\Vortex.exe\0",
                "environ": b"STEAM_COMPAT_DATA_PATH=/games/pfxA\0WINEPREFIX=/games/pfxA/pfx\0",
            },
            101: {
                "cmdline": b"wine64-preloader\0C:\\Program Files\\Vortex\\Vortex.exe\0",
                "environ": b"STEAM_COMPAT_DATA_PATH=/games/pfxB\0WINEPREFIX=/games/pfxB/pfx\0",
            },
        }
        self.assertTrue(self._run_with_proc(processes, "/games/pfxA"))
        self.assertTrue(self._run_with_proc(processes, "/games/pfxB"))
        self.assertFalse(self._run_with_proc(processes, "/games/pfxC"))

    def test_detects_heroic_wineprefix_match(self):
        prefix = "/home/deck/Games/Heroic/Prefixes/MyGame"
        processes = {
            200: {
                "cmdline": b"/home/deck/.local/share/Steam/compatibilitytools.d/Proton-GE/proton\0waitforexitandrun\0C:\\Program Files\\Vortex\\Vortex.exe\0",
                "environ": (
                    b"WINEPREFIX=/home/deck/Games/Heroic/Prefixes/MyGame/pfx\0"
                    b"STEAM_COMPAT_DATA_PATH=/home/deck/Games/Heroic/Prefixes/MyGame\0"
                    b"UMU_ID=umu-default\0"
                ),
            }
        }
        self.assertTrue(self._run_with_proc(processes, prefix))

    def test_detects_steam_proton_style_compat_data_path(self):
        prefix = "/home/deck/.steam/steam/steamapps/compatdata/123456"
        processes = {
            300: {
                "cmdline": b"C:\\windows\\system32\\start.exe\0/exec\0C:\\Program Files\\Vortex\\Vortex.exe\0",
                "environ": b"STEAM_COMPAT_DATA_PATH=/home/deck/.steam/steam/steamapps/compatdata/123456\0STEAM_COMPAT_CLIENT_INSTALL_PATH=/home/deck/.steam/steam\0",
            }
        }
        self.assertTrue(self._run_with_proc(processes, prefix))

    def test_no_false_positive_when_vortex_exe_present_but_no_env_match(self):
        processes = {
            100: {
                "cmdline": b"python\0viewer.py\0Vortex.exe.log\0",
                "environ": b"HOME=/home/deck\0",
            },
            101: {
                "cmdline": b"wine64-preloader\0C:\\Program Files\\Vortex\\Vortex.exe\0",
                "environ": b"STEAM_COMPAT_DATA_PATH=/other/prefix\0",
            },
        }
        self.assertFalse(self._run_with_proc(processes, "/games/pfxA"))

    def test_unavailable_proc_returns_false(self):
        with mock.patch("os.path.isdir", return_value=False):
            self.assertFalse(ovls._vortex_running_in_prefix("/games/pfxA"))

    def test_read_errors_and_incomplete_data_no_false_positive(self):
        processes = {
            100: {"cmdline": b"C:\\Vortex\\Vortex.exe\0"},  # missing environ
            101: {"environ": b"STEAM_COMPAT_DATA_PATH=/games/pfxA\0"},  # missing cmdline
            102: {"cmdline": b"", "environ": b"STEAM_COMPAT_DATA_PATH=/games/pfxA\0"},
            103: {"cmdline": b"Vortex.exe\0", "environ": b""},
        }
        self.assertFalse(self._run_with_proc(processes, "/games/pfxA"))

    def test_invalid_or_non_numeric_proc_entries_ignored(self):
        real_isdir = os.path.isdir
        real_open = open

        def fake_isdir(path):
            if path == "/proc":
                return True
            return real_isdir(path)

        def fake_listdir(path):
            if path == "/proc":
                return ["self", "cpuinfo", "not-a-pid"]
            return []

        def fake_open(path, mode="r", *args, **kwargs):
            return real_open(path, mode, *args, **kwargs)

        with mock.patch("os.path.isdir", side_effect=fake_isdir), \
             mock.patch("os.listdir", side_effect=fake_listdir), \
             mock.patch("builtins.open", side_effect=fake_open):
            self.assertFalse(ovls._vortex_running_in_prefix("/games/pfxA"))

    def test_steam_proton_regression_same_prefix_detected(self):
        # Steam+Proton launch sets STEAM_COMPAT_DATA_PATH=compatdata/<appid>
        prefix = "/home/deck/.local/share/Steam/steamapps/compatdata/987654"
        processes = {
            555: {
                "cmdline": b"/home/deck/.steam/root/compatibilitytools.d/GE-Proton/proton\0waitforexitandrun\0C:\\Program Files\\Vortex\\Vortex.exe\0--disable-gpu\0",
                "environ": b"STEAM_COMPAT_DATA_PATH=/home/deck/.local/share/Steam/steamapps/compatdata/987654\0STEAM_COMPAT_CLIENT_INSTALL_PATH=/home/deck/.steam/steam\0",
            }
        }
        self.assertTrue(self._run_with_proc(processes, prefix))


if __name__ == "__main__":
    unittest.main()
