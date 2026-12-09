import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import diagnostics
import heroic_discovery
import minigalaxy
import registry


class MinigalaxyTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.env = mock.patch.dict(
            os.environ,
            {"HOME": str(self.home), "XDG_CONFIG_HOME": "", "XDG_DATA_HOME": "", "XDG_CACHE_HOME": ""},
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self._tmp.cleanup)

    def native_root(self, install_dir=None):
        root = self.home / ".config" / "minigalaxy"
        root.mkdir(parents=True, exist_ok=True)
        config = {}
        if install_dir is not None:
            config["install_dir"] = str(install_dir)
        (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
        return root

    def flatpak_root(self):
        root = (
            self.home / ".var" / "app" / "io.github.sharkwouter.Minigalaxy"
            / "config" / "minigalaxy"
        )
        root.mkdir(parents=True, exist_ok=True)
        (root / "config.json").write_text("{}", encoding="utf-8")
        return root

    def write_linux_game(self, install_dir, dirname, name, game_id, with_start=True):
        game_dir = Path(install_dir) / dirname
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "gameinfo").write_text(
            "%s\n1.0\ndev\nen\n%s\n" % (name, game_id), encoding="utf-8"
        )
        if with_start:
            (game_dir / "start.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        return game_dir

    def write_windows_game(self, install_dir, dirname, game_id, name, root_game_id=None,
                           play_path="Game.exe"):
        game_dir = Path(install_dir) / dirname
        game_dir.mkdir(parents=True, exist_ok=True)
        info = {
            "gameId": game_id,
            "rootGameId": root_game_id if root_game_id is not None else game_id,
            "dependencyGameId": "",
            "language": "english",
            "name": name,
            "playTasks": [
                {"isPrimary": True, "type": "FileTask", "path": play_path, "workingDir": ""}
            ],
        }
        (game_dir / ("goggame-%s.info" % game_id)).write_text(
            json.dumps(info), encoding="utf-8"
        )
        return game_dir

    def vortex_prefix(self):
        prefix = self.tmp / "vortex"
        (prefix / "pfx" / "drive_c" / "users").mkdir(parents=True, exist_ok=True)
        (prefix / "pfx" / "system.reg").write_text(
            "WINE REGISTRY Version 2\n", encoding="utf-8"
        )
        dosdevices = prefix / "pfx" / "dosdevices"
        dosdevices.mkdir(parents=True, exist_ok=True)
        (dosdevices / "z:").symlink_to("/")
        return prefix

    def _record(self, game_id="12345", dirname="Game A", **overrides):
        game_dir = self.tmp / "Games" / dirname
        game_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "source": "minigalaxy",
            "install_type": "native",
            "game_id": game_id,
            "title": dirname,
            "linux_install_path": str(game_dir),
            "platform": "Linux",
            "executable": "start.sh",
            "marker_path": str(game_dir / "gameinfo"),
            "config_path": str(self.home / ".config/minigalaxy/config.json"),
            "install_dir_root": str(self.tmp / "Games"),
            "raw": {},
        }
        record.update(overrides)
        return record


class TestDiscovery(MinigalaxyTestCase):
    def test_native_gameinfo_discovery(self):
        games_dir = self.tmp / "Games"
        self.native_root(install_dir=games_dir)
        game_dir = self.write_linux_game(games_dir, "Game A", "Game A", 12345)

        installs = minigalaxy.find_all_minigalaxy_installs()
        self.assertEqual([(i["type"], i["install_dir"]) for i in installs],
                         [("native", str(games_dir))])
        games = minigalaxy.list_all_minigalaxy_games()
        self.assertEqual(len(games), 1)
        game = games[0]
        self.assertEqual(game["game_id"], "12345")
        self.assertEqual(game["title"], "Game A")
        self.assertEqual(game["platform"], "Linux")
        self.assertEqual(game["executable"], "start.sh")
        self.assertEqual(game["linux_install_path"], str(game_dir))

    def test_windows_goggame_and_dlc_separated(self):
        games_dir = self.tmp / "Games"
        self.native_root(install_dir=games_dir)
        self.write_windows_game(games_dir, "Win Game", 555, "Win Game")
        self.write_windows_game(
            games_dir, "Win Game", 556, "Win Game DLC", root_game_id=555,
            play_path="dlc.exe",
        )

        install = minigalaxy.find_all_minigalaxy_installs()[0]
        games = minigalaxy.list_minigalaxy_games(install)
        dlcs = minigalaxy.list_minigalaxy_dlcs(install)
        self.assertEqual([g["game_id"] for g in games], ["555"])
        self.assertEqual(games[0]["platform"], "Windows")
        self.assertEqual(games[0]["executable"], "Game.exe")
        self.assertEqual([d["game_id"] for d in dlcs], ["556"])
        self.assertEqual(dlcs[0]["root_game_id"], "555")

    def test_flatpak_default_install_dir(self):
        self.flatpak_root()
        game_dir = self.write_linux_game(self.home / "GOG Games", "Flat Game", "Flat Game", 777)

        installs = minigalaxy.find_all_minigalaxy_installs()
        self.assertEqual(len(installs), 1)
        self.assertEqual(installs[0]["type"], "flatpak")
        self.assertEqual(installs[0]["install_dir"], str(self.home / "GOG Games"))
        games = minigalaxy.list_all_minigalaxy_games()
        self.assertEqual([g["game_id"] for g in games], ["777"])
        self.assertEqual(games[0]["linux_install_path"], str(game_dir))

    def test_absent_client(self):
        self.assertEqual(minigalaxy.find_all_minigalaxy_installs(), [])
        status = minigalaxy.minigalaxy_status()
        self.assertFalse(status["found"])
        self.assertEqual(status["game_count"], 0)
        self.assertEqual(status["errors"], [])

    def test_corrupt_config_falls_back_with_error(self):
        root = self.native_root()
        (root / "config.json").write_text("{not json", encoding="utf-8")
        self.write_linux_game(self.home / "GOG Games", "Game A", "Game A", 42)

        errors = []
        games = minigalaxy.list_all_minigalaxy_games(errors=errors)
        self.assertEqual([g["game_id"] for g in games], ["42"])
        self.assertTrue(any("cannot read config" in e for e in errors))

    def test_invalid_markers_are_skipped_and_counted(self):
        games_dir = self.tmp / "Games"
        self.native_root(install_dir=games_dir)
        bad_linux = games_dir / "Bad Linux"
        bad_linux.mkdir(parents=True)
        (bad_linux / "gameinfo").write_text("Bad\n1\ndev\nen\nnotanumber\n", encoding="utf-8")
        bad_win = games_dir / "Bad Win"
        bad_win.mkdir(parents=True)
        (bad_win / "goggame-999.info").write_text("{broken", encoding="utf-8")
        self.write_linux_game(games_dir, "Good", "Good", 7)

        errors = []
        games = minigalaxy.list_all_minigalaxy_games(errors=errors)
        self.assertEqual([g["game_id"] for g in games], ["7"])
        status = minigalaxy.minigalaxy_status()
        self.assertEqual(status["incomplete_count"], 2)

    def test_gameinfo_priority_over_goggame_in_same_dir(self):
        games_dir = self.tmp / "Games"
        self.native_root(install_dir=games_dir)
        game_dir = self.write_linux_game(games_dir, "Dual Game", "Dual Game", 111)
        (game_dir / "goggame-222.info").write_text(
            json.dumps({
                "gameId": 222, "rootGameId": 222, "name": "Dual Game",
                "playTasks": [{"isPrimary": True, "path": "dual.exe"}],
            }),
            encoding="utf-8",
        )

        games = minigalaxy.list_all_minigalaxy_games()
        self.assertEqual([g["game_id"] for g in games], ["111"])
        self.assertEqual(games[0]["platform"], "Linux")

    def test_dedupe_across_native_and_flatpak_same_install_dir(self):
        shared = self.home / "GOG Games"
        self.native_root(install_dir=shared)
        self.flatpak_root()
        self.write_linux_game(shared, "Game A", "Game A", 42)

        errors = []
        games = minigalaxy.list_all_minigalaxy_games(errors=errors)
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["install_type"], "native")

    def test_dedupe_conflicting_paths_first_wins(self):
        native_games = self.tmp / "GamesA"
        self.native_root(install_dir=native_games)
        self.flatpak_root()
        self.write_linux_game(native_games, "Game A", "Game A", 42)
        self.write_linux_game(self.home / "GOG Games", "Game A", "Game A", 42)

        errors = []
        games = minigalaxy.list_all_minigalaxy_games(errors=errors)
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["linux_install_path"], str(native_games / "Game A"))
        self.assertTrue(any("duplicate install" in e for e in errors))


class TestManagedSync(MinigalaxyTestCase):
    def _section(self, game_id):
        return "%s\\ovls-minigalaxy-%s" % (minigalaxy.GOG_GAMES_KEY, game_id)

    def test_sync_writes_owned_sections_and_client(self):
        prefix = self.vortex_prefix()
        managed = self.tmp / "ovls"
        record = self._record()
        result = minigalaxy.sync_minigalaxy_games(
            prefix, games=[record], managed_dir=managed
        )
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["written"])
        values = registry.read_section_values(prefix, self._section("12345"))
        self.assertEqual(values["gameID"], "12345")
        self.assertEqual(values["startMenu"], "Game A")
        self.assertEqual(values["ovlsManaged"], "minigalaxy")
        self.assertTrue(values["path"].startswith("Z:\\"))
        client = registry.read_section_values(prefix, minigalaxy.GOG_CLIENT_KEY)
        self.assertIn("ovls\\gog", client["client"])

    def test_sync_repeat_is_idempotent(self):
        prefix = self.vortex_prefix()
        record = self._record()
        minigalaxy.sync_minigalaxy_games(prefix, games=[record], managed_dir=self.tmp / "ovls")
        reg_before = (prefix / "pfx" / "system.reg").read_bytes()
        second = minigalaxy.sync_minigalaxy_games(
            prefix, games=[record], managed_dir=self.tmp / "ovls"
        )
        self.assertFalse(second["written"])
        self.assertEqual((prefix / "pfx" / "system.reg").read_bytes(), reg_before)

    def test_sync_missing_fields_skipped(self):
        prefix = self.vortex_prefix()
        no_id = self._record(game_id=None)
        missing_dir = self._record(
            game_id="999", linux_install_path=str(self.tmp / "nope")
        )
        result = minigalaxy.sync_minigalaxy_games(
            prefix, games=[no_id, missing_dir], managed_dir=self.tmp / "ovls"
        )
        self.assertEqual(result["gog"], [])
        reasons = {e["reason"] for e in result["errors"]}
        self.assertEqual(reasons, {"missing_gog_game_id", "missing_gog_install_location"})

    def test_sync_duplicate_foreign_section_skipped(self):
        prefix = self.vortex_prefix()
        registry.ensure_reg_values(
            prefix,
            minigalaxy.GOG_GAMES_KEY + "\\custom-12345",
            {"gameID": "12345", "path": "C:\\Games\\Game A", "startMenu": "Game A"},
        )
        record = self._record()
        result = minigalaxy.sync_minigalaxy_games(
            prefix, games=[record], managed_dir=self.tmp / "ovls"
        )
        self.assertEqual(result["gog"][0]["status"], "skipped_duplicate_game_id")
        self.assertIsNone(
            registry.read_section_values(prefix, self._section("12345"))
        )

    def test_cleanup_only_owned_and_heroic_survives(self):
        prefix = self.vortex_prefix()
        managed = self.tmp / "ovls"
        keep = self._record(game_id="111", dirname="Game A")
        stale = self._record(game_id="222", dirname="Game B")
        minigalaxy.sync_minigalaxy_games(prefix, games=[keep, stale], managed_dir=managed)
        # Heroic-owned section for a third game.
        heroic_dir = self.tmp / "Games" / "Heroic Game"
        heroic_dir.mkdir(parents=True, exist_ok=True)
        heroic_discovery.sync_gog_games(
            str(prefix),
            games=[{
                "runner": "gog", "heroic_id": "999", "title": "Heroic Game",
                "linux_install_path": str(heroic_dir),
                "windows_install_path": "Z:\\Games\\Heroic Game",
            }],
            managed_dir=managed,
        )

        result = minigalaxy.cleanup_minigalaxy_games(
            prefix, games=[keep], managed_dir=managed
        )
        self.assertEqual(result["gog_removed"], [self._section("222")])
        self.assertIsNone(registry.read_section_values(prefix, self._section("222")))
        self.assertIsNotNone(registry.read_section_values(prefix, self._section("111")))
        self.assertIsNotNone(
            registry.read_section_values(
                prefix, heroic_discovery.GOG_GAMES_KEY + "\\ovls-999"
            )
        )
        # Shared client stays while Heroic sections remain.
        self.assertEqual(result["shared"], {})

    def test_heroic_cleanup_keeps_standalone_and_client(self):
        prefix = self.vortex_prefix()
        managed = self.tmp / "ovls"
        record = self._record()
        minigalaxy.sync_minigalaxy_games(prefix, games=[record], managed_dir=managed)
        heroic_dir = self.tmp / "Games" / "Heroic Game"
        heroic_dir.mkdir(parents=True, exist_ok=True)
        heroic_discovery.sync_gog_games(
            str(prefix),
            games=[{
                "runner": "gog", "heroic_id": "999", "title": "Heroic Game",
                "linux_install_path": str(heroic_dir),
                "windows_install_path": "Z:\\Games\\Heroic Game",
            }],
            managed_dir=managed,
        )

        result = heroic_discovery.cleanup_managed_games(
            str(prefix), home=self.tmp, games=[], managed_dir=managed
        )
        self.assertIsNone(
            registry.read_section_values(
                prefix, heroic_discovery.GOG_GAMES_KEY + "\\ovls-999"
            )
        )
        self.assertIsNotNone(registry.read_section_values(prefix, self._section("12345")))
        self.assertNotEqual((result.get("shared") or {}).get("gog_client"), "removed")
        client = registry.read_section_values(prefix, minigalaxy.GOG_CLIENT_KEY)
        self.assertIn("client", client)

    def test_purge_removes_only_standalone(self):
        prefix = self.vortex_prefix()
        managed = self.tmp / "ovls"
        record = self._record()
        minigalaxy.sync_minigalaxy_games(prefix, games=[record], managed_dir=managed)
        heroic_discovery.sync_gog_games(
            str(prefix),
            games=[{
                "runner": "gog", "heroic_id": "999", "title": "Heroic Game",
                "linux_install_path": str(self.tmp / "Games" / "Game A"),
                "windows_install_path": "Z:\\Games\\Heroic Game",
            }],
            managed_dir=managed,
        )
        result = minigalaxy.purge_minigalaxy_data(prefix, managed_dir=managed)
        self.assertEqual(result["gog_removed"], [self._section("12345")])
        self.assertIsNone(registry.read_section_values(prefix, self._section("12345")))
        self.assertIsNotNone(
            registry.read_section_values(
                prefix, heroic_discovery.GOG_GAMES_KEY + "\\ovls-999"
            )
        )

    def test_wrapper_steam_gating(self):
        import extension_installer
        import package

        prefix = self.vortex_prefix()
        games_dir = self.tmp / "Games"
        self.native_root(install_dir=games_dir)
        self.write_linux_game(games_dir, "Game A", "Game A", 12345)

        with mock.patch.object(package, "_prefix_kind", return_value="lutris"):
            skipped = extension_installer.refresh_minigalaxy_managed_games(str(prefix))
        self.assertEqual(skipped["status"], "skipped")
        self.assertIsNone(registry.read_section_values(prefix, self._section("12345")))

        with mock.patch.object(package, "_prefix_kind", return_value="steam"):
            ran = extension_installer.refresh_minigalaxy_managed_games(str(prefix))
        self.assertEqual(ran["status"], "written")
        self.assertIsNotNone(registry.read_section_values(prefix, self._section("12345")))

    def test_diagnostics_minigalaxy_steam_gate(self):
        import package

        self.native_root(install_dir=self.tmp / "Games")
        self.write_linux_game(self.tmp / "Games", "Game A", "Game A", 12345)
        fake_prefix = str(self.tmp / "vortex-prefix")

        with mock.patch.object(package, "_prefix_kind", return_value="bottles"):
            skipped = diagnostics.collect_all(steam_root=False, prefix_path=fake_prefix)
        self.assertTrue(skipped["minigalaxy"].get("skipped"))

        with mock.patch.object(package, "_prefix_kind", return_value="steam"):
            ran = diagnostics.collect_all(steam_root=False, prefix_path=fake_prefix)
        self.assertTrue(ran["minigalaxy"]["found"])
        self.assertEqual(ran["minigalaxy"]["game_count"], 1)

    def test_sync_skips_dlc_records(self):
        prefix = self.vortex_prefix()
        dlc = self._record(game_id="556", dirname="Game A", root_game_id="555")
        result = minigalaxy.sync_minigalaxy_games(
            prefix, games=[dlc], managed_dir=self.tmp / "ovls"
        )
        self.assertEqual(result["gog"], [])
        self.assertIsNone(registry.read_section_values(prefix, self._section("556")))

    def test_sync_duplicate_against_heroic_section_skipped(self):
        prefix = self.vortex_prefix()
        registry.ensure_reg_values(
            prefix,
            minigalaxy.GOG_GAMES_KEY + "\\ovls-12345",
            {
                "gameID": "12345", "path": "Z:\\Games\\Game A",
                "startMenu": "Game A", "ovlsManaged": "1",
            },
        )
        record = self._record()
        result = minigalaxy.sync_minigalaxy_games(
            prefix, games=[record], managed_dir=self.tmp / "ovls"
        )
        self.assertEqual(result["gog"][0]["status"], "skipped_duplicate_game_id")
        self.assertIsNone(registry.read_section_values(prefix, self._section("12345")))

    def test_cleanup_keeps_foreign_section_with_standalone_marker_wrong_name(self):
        prefix = self.vortex_prefix()
        section = minigalaxy.GOG_GAMES_KEY + "\\custom-x"
        registry.ensure_reg_values(
            prefix,
            section,
            {
                "gameID": "999", "path": "Z:\\Games\\Game A",
                "startMenu": "Game A", "ovlsManaged": "minigalaxy",
            },
        )
        result = minigalaxy.cleanup_minigalaxy_games(
            prefix, games=[], managed_dir=self.tmp / "ovls"
        )
        self.assertEqual(result["gog_removed"], [])
        self.assertIn(section, result["gog_kept"])
        self.assertIsNotNone(registry.read_section_values(prefix, section))

    def test_wrapper_cleanup_gate_uses_combined_read_errors(self):
        import extension_installer
        import package

        prefix = self.vortex_prefix()
        record = self._record()
        cases = [
            (False, [], None, False),
            (True, [], "second read failed", False),
            (True, ["minigalaxy: duplicate install 12345 from native skipped"], None, True),
            (True, [], None, True),
        ]
        for found, status_errors, second_error, expected in cases:
            with self.subTest(found=found, errors=status_errors, second=second_error):
                captured = {}

                def fake_list(errors=None):
                    if second_error and errors is not None:
                        errors.append(second_error)
                    return [record]

                def fake_sync(path, games=None, cleanup=False, **kwargs):
                    captured["cleanup"] = cleanup
                    return {"gog": [], "client": None, "errors": [], "cleanup": None, "written": False}

                with (
                    mock.patch.object(package, "_prefix_kind", return_value="steam"),
                    mock.patch.object(
                        minigalaxy, "minigalaxy_status",
                        return_value={"found": found, "errors": list(status_errors)},
                    ),
                    mock.patch.object(minigalaxy, "list_all_minigalaxy_games", side_effect=fake_list),
                    mock.patch.object(minigalaxy, "sync_minigalaxy_games", side_effect=fake_sync),
                ):
                    result = extension_installer.refresh_minigalaxy_managed_games(str(prefix))
                self.assertIs(captured["cleanup"], expected)
                self.assertEqual(result["status"], "unchanged")

    def test_wrapper_skips_empty_and_unclassifiable_prefix(self):
        import extension_installer
        import package

        self.assertEqual(
            extension_installer.refresh_minigalaxy_managed_games("")["status"], "skipped"
        )
        with mock.patch.object(package, "_prefix_kind", side_effect=RuntimeError("boom")):
            result = extension_installer.refresh_minigalaxy_managed_games(str(self.tmp / "vortex"))
        self.assertEqual(result["status"], "skipped")

    def test_minigalaxy_watcher_delegation(self):
        import extension_installer
        import heroic_watcher
        import minigalaxy_watcher

        with mock.patch.object(
            extension_installer, "refresh_minigalaxy_managed_games",
            return_value={"status": "unchanged"},
        ) as refresh:
            self.assertEqual(minigalaxy_watcher.refresh("/p"), {"status": "unchanged"})
            refresh.assert_called_once_with("/p")
        with mock.patch.object(
            heroic_watcher, "watch", return_value={"status": "stopped"}
        ) as watch:
            self.assertEqual(
                minigalaxy_watcher.watch("/p", interval=7, max_iterations=1),
                {"status": "stopped"},
            )
            self.assertEqual(watch.call_args.kwargs["name"], "minigalaxy")
            self.assertEqual(
                watch.call_args.kwargs["refresh_func"]("/some/prefix")["status"],
                "unchanged",
            )


if __name__ == "__main__":
    unittest.main()
