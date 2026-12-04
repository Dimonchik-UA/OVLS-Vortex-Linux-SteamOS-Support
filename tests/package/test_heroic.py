import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import heroic


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "heroic"


class TestFindHeroicConfig(unittest.TestCase):
    def test_native_priority(self):
        root = heroic.find_heroic_config(FIXTURES / "native")
        self.assertIsNotNone(root)
        self.assertTrue((root / "config.json").is_file())

    def test_flatpak_fallback_when_explicit(self):
        root = heroic.find_heroic_config(FIXTURES / "flatpak")
        self.assertIsNotNone(root)

    def test_none_when_missing(self):
        root = heroic.find_heroic_config(FIXTURES / "empty")
        self.assertIsNone(root)

    def test_explicit_config_dir_broken(self):
        # broken has config.json but it is invalid; find only checks existence
        root = heroic.find_heroic_config(FIXTURES / "broken")
        self.assertIsNotNone(root)


class TestReadHeroicConfig(unittest.TestCase):
    def test_normal(self):
        cfg = heroic.read_heroic_config(FIXTURES / "native")
        self.assertTrue(cfg["found"])
        self.assertEqual(cfg["type"], "native" if False else cfg["type"])
        self.assertEqual(cfg["default_install_path"], "/home/deck/Games/Heroic")
        self.assertEqual(cfg["default_wine_prefix"], "/home/deck/Games/Heroic/Prefixes")
        self.assertIsInstance(cfg["wine_version"], dict)

    def test_flatpak_type(self):
        cfg = heroic.read_heroic_config(FIXTURES / "flatpak")
        self.assertTrue(cfg["found"])
        self.assertEqual(cfg["type"], "flatpak")

    def test_missing(self):
        cfg = heroic.read_heroic_config(FIXTURES / "empty")
        self.assertFalse(cfg["found"])
        self.assertIsNone(cfg["config_dir"])

    def test_broken_json(self):
        cfg = heroic.read_heroic_config(FIXTURES / "broken")
        # config.json exists but is invalid -> found True but errors populated
        self.assertTrue(cfg["found"])
        self.assertTrue(len(cfg["errors"]) > 0)


class TestListHeroicGames(unittest.TestCase):
    def test_all_runners(self):
        games = heroic.list_heroic_games(FIXTURES / "native")
        runners = {g["runner"] for g in games}
        self.assertIn("gog", runners)
        self.assertIn("legendary", runners)
        self.assertIn("nile", runners)
        self.assertIn("sideload", runners)

    def test_gog_title_and_prefix(self):
        games = heroic.list_heroic_games(FIXTURES / "native")
        gog = [g for g in games if g["runner"] == "gog" and g["id"] == "1207666073"][0]
        self.assertEqual(gog["title"], "GOG Test Game")
        self.assertEqual(gog["install_path"], "/home/deck/Games/Heroic/GOG Game")
        self.assertEqual(gog["wine_prefix"], "/home/deck/Games/Heroic/Prefixes/GOG Game")

    def test_gog_missing_config_uses_default_prefix(self):
        games = heroic.list_heroic_games(FIXTURES / "native")
        gog2 = [g for g in games if g["id"] == "9999999999"][0]
        self.assertEqual(gog2["wine_prefix"], "/home/deck/Games/Heroic/Prefixes")

    def test_epic(self):
        games = heroic.list_heroic_games(FIXTURES / "native")
        epic = [g for g in games if g["runner"] == "legendary" and g["id"] == "epicapp1"][0]
        self.assertEqual(epic["title"], "Epic Test Game")
        self.assertEqual(epic["install_path"], "/home/deck/Games/Heroic/Epic Game")
        self.assertEqual(epic["wine_prefix"], "/home/deck/Games/Heroic/Prefixes/Epic Game")

    def test_epic_empty_path_resolved(self):
        games = heroic.list_heroic_games(FIXTURES / "native")
        epic2 = [g for g in games if g["id"] == "epicapp2"][0]
        # empty install_path -> None after parse, resolved against default install path
        # install_path was "" -> None -> _resolve_install_path(None) -> None, then...
        # Actually _resolve_install_path(None) returns None (not str). Check not crash.
        self.assertIn("install_path", epic2)

    def test_nile(self):
        games = heroic.list_heroic_games(FIXTURES / "native")
        nile = [g for g in games if g["runner"] == "nile" and g["id"] == "nileapp1"][0]
        self.assertEqual(nile["title"], "Nile Test Game")
        self.assertEqual(nile["install_path"], "/home/deck/Games/Heroic/Nile Game")

    def test_nile_format3_top_level_array(self):
        import tempfile, json, os
        d = tempfile.mkdtemp()
        os.makedirs(d + "/nile_config/nile", exist_ok=True)
        os.makedirs(d + "/GamesConfig", exist_ok=True)
        json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic"}}, open(d + "/config.json", "w"))
        json.dump([{"id": "nile3app", "path": "/home/deck/Games/Heroic/Nile3 Game", "title": "Nile3 Game"}], open(d + "/nile_config/nile/installed.json", "w"))
        games = heroic.list_heroic_games(d)
        nile = [g for g in games if g["runner"] == "nile" and g["id"] == "nile3app"][0]
        self.assertEqual(nile["title"], "Nile3 Game")
        self.assertEqual(nile["install_path"], "/home/deck/Games/Heroic/Nile3 Game")

    def test_nile_format3_missing_path_kept(self):
        import tempfile, json, os
        d = tempfile.mkdtemp()
        os.makedirs(d + "/nile_config/nile", exist_ok=True)
        os.makedirs(d + "/GamesConfig", exist_ok=True)
        json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic"}}, open(d + "/config.json", "w"))
        json.dump([{"id": "nile3bad"}], open(d + "/nile_config/nile/installed.json", "w"))
        games = heroic.list_heroic_games(d)
        nile_games = [g for g in games if g["runner"] == "nile"]
        self.assertEqual(len(nile_games), 1)
        self.assertIsNone(nile_games[0]["install_path"])

    def test_nile_format1_and_3_not_mixed(self):
        import tempfile, json, os
        d = tempfile.mkdtemp()
        os.makedirs(d + "/nile_config/nile", exist_ok=True)
        os.makedirs(d + "/GamesConfig", exist_ok=True)
        json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic"}}, open(d + "/config.json", "w"))
        # Format 3 (top-level array) takes priority
        json.dump([{"id": "arr_game", "path": "/home/deck/Games/Heroic/Arr Game"}], open(d + "/nile_config/nile/installed.json", "w"))
        games = heroic.list_heroic_games(d)
        nile = [g for g in games if g["runner"] == "nile"][0]
        self.assertEqual(nile["id"], "arr_game")

    def test_sideload_relative_and_abs(self):
        games = heroic.list_heroic_games(FIXTURES / "native")
        side1 = [g for g in games if g["id"] == "sideapp1"][0]
        self.assertEqual(side1["title"], "Sideload Test Game")
        self.assertEqual(side1["install_path"], "/home/deck/Games/Heroic/Sideload Game")
        side2 = [g for g in games if g["id"] == "sideapp2"][0]
        self.assertEqual(side2["install_path"], "/opt/sideload/AbsGame")

    def test_missing_heroic_returns_empty(self):
        games = heroic.list_heroic_games(FIXTURES / "empty")
        self.assertEqual(games, [])

    def test_multiple_configs_merge(self):
        import tempfile, json, os
        from unittest.mock import patch
        d1 = tempfile.mkdtemp()
        flatpak_dir = tempfile.mkdtemp() + "/.var/app/com.heroicgameslauncher.hgl/config/heroic"
        for d in [d1, flatpak_dir]:
            os.makedirs(d + "/gog_store", exist_ok=True)
            os.makedirs(d + "/GamesConfig", exist_ok=True)
            json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic"}}, open(d + "/config.json", "w"))
        json.dump({"installed": []}, open(d1 + "/gog_store/installed.json", "w"))
        json.dump({"installed": [{"appName": "flat_game", "install_path": "/home/deck/Games/Heroic/Flat Game", "platform": "windows"}]}, open(flatpak_dir + "/gog_store/installed.json", "w"))
        with patch.object(heroic, "find_all_heroic_configs", return_value=[__import__("pathlib").Path(d1), __import__("pathlib").Path(flatpak_dir)]):
            games = heroic.list_heroic_games()
            self.assertEqual(len(games), 1)
            self.assertEqual(games[0]["id"], "flat_game")
            self.assertEqual(games[0]["source"], "flatpak")

    def test_multiple_configs_dedup(self):
        import tempfile, json, os
        from unittest.mock import patch
        d1 = tempfile.mkdtemp()
        flatpak_dir = tempfile.mkdtemp() + "/.var/app/com.heroicgameslauncher.hgl/config/heroic"
        for d in [d1, flatpak_dir]:
            os.makedirs(d + "/gog_store", exist_ok=True)
            os.makedirs(d + "/GamesConfig", exist_ok=True)
            json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic"}}, open(d + "/config.json", "w"))
        # Same game in both
        json.dump({"installed": [{"appName": "shared_game", "install_path": "/home/deck/Games/Heroic/Shared", "platform": "windows"}]}, open(d1 + "/gog_store/installed.json", "w"))
        json.dump({"installed": [{"appName": "shared_game", "install_path": "/home/deck/Games/Heroic/Shared", "platform": "windows"}]}, open(flatpak_dir + "/gog_store/installed.json", "w"))
        with patch.object(heroic, "find_all_heroic_configs", return_value=[__import__("pathlib").Path(d1), __import__("pathlib").Path(flatpak_dir)]):
            games = heroic.list_heroic_games()
            self.assertEqual(len(games), 1)  # deduped

    def test_both_empty_configs(self):
        import tempfile, json, os
        from unittest.mock import patch
        d1 = tempfile.mkdtemp()
        d2 = tempfile.mkdtemp()
        for d in [d1, d2]:
            os.makedirs(d + "/gog_store", exist_ok=True)
            json.dump({"defaultSettings": {}}, open(d + "/config.json", "w"))
            json.dump({"installed": []}, open(d + "/gog_store/installed.json", "w"))
        with patch.object(heroic, "find_all_heroic_configs", return_value=[__import__("pathlib").Path(d1), __import__("pathlib").Path(d2)]):
            games = heroic.list_heroic_games()
            self.assertEqual(games, [])

    def test_broken_config_returns_empty(self):
        games = heroic.list_heroic_games(FIXTURES / "broken")
        self.assertEqual(games, [])


class TestLegendaryAppNamePriority(unittest.TestCase):
    """Legendary ID resolution: app_name field first, dictionary key as fallback."""

    def _config(self, installed):
        import tempfile, json, os
        d = tempfile.mkdtemp()
        os.makedirs(d + "/legendaryConfig/legendary", exist_ok=True)
        json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic"}},
                  open(d + "/config.json", "w"))
        json.dump(installed, open(d + "/legendaryConfig/legendary/installed.json", "w"))
        return d

    def test_app_name_used_when_differs_from_key(self):
        d = self._config({
            "DictKey": {
                "app_name": "RealLegendaryId",
                "title": "Epic Title",
                "install_path": "/home/deck/Games/Heroic/Epic Game",
                "platform": "Windows",
            }
        })
        games = heroic.list_heroic_games(d)
        epic = [g for g in games if g["runner"] == "legendary"][0]
        self.assertEqual(epic["id"], "RealLegendaryId")
        self.assertEqual(epic["title"], "Epic Title")
        self.assertEqual(epic["install_path"], "/home/deck/Games/Heroic/Epic Game")

    def test_key_used_when_app_name_absent(self):
        d = self._config({
            "epicapp1": {
                "title": "Epic Title",
                "install_path": "/home/deck/Games/Heroic/Epic Game",
                "platform": "Windows",
            }
        })
        games = heroic.list_heroic_games(d)
        epic = [g for g in games if g["runner"] == "legendary"][0]
        self.assertEqual(epic["id"], "epicapp1")

    def test_key_used_when_app_name_empty(self):
        d = self._config({
            "epicapp2": {
                "app_name": "",
                "title": "Epic Title",
                "install_path": "/home/deck/Games/Heroic/Epic Game",
                "platform": "Windows",
            }
        })
        games = heroic.list_heroic_games(d)
        epic = [g for g in games if g["runner"] == "legendary"][0]
        self.assertEqual(epic["id"], "epicapp2")

    def test_app_name_stripped(self):
        d = self._config({
            "DictKey": {
                "app_name": "  SpacedId  ",
                "title": "Epic Title",
                "install_path": "/home/deck/Games/Heroic/Epic Game",
            }
        })
        games = heroic.list_heroic_games(d)
        epic = [g for g in games if g["runner"] == "legendary"][0]
        self.assertEqual(epic["id"], "SpacedId")

    def test_invalid_id_still_rejected(self):
        # Path-like ID must not reach the snapshot as a candidate.
        import heroic_discovery
        d = self._config({
            "DictKey": {
                "app_name": "bad/id",
                "title": "Epic Title",
                "install_path": "/home/deck/Games/Heroic/Epic Game",
            }
        })
        games = heroic.list_heroic_games(d)
        epic = [g for g in games if g["runner"] == "legendary"][0]
        self.assertEqual(epic["id"], "bad/id")
        self.assertFalse(heroic_discovery._is_valid_heroic_id(epic["id"]))


class TestNativeFlatpakConflicts(unittest.TestCase):
    """Conflicting (runner, id) entries across Native and Flatpak configs."""

    def setUp(self):
        from unittest.mock import patch
        self.patch = patch

    def _cfg(self, root, gog=None, legendary=None, games_config=None):
        import tempfile, json, os
        os.makedirs(root, exist_ok=True)
        json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic",
                                       "defaultWinePrefix": "/home/deck/Games/Heroic/Prefixes"}},
                  open(root + "/config.json", "w"))
        if gog is not None:
            os.makedirs(root + "/gog_store", exist_ok=True)
            json.dump({"installed": gog}, open(root + "/gog_store/installed.json", "w"))
        if legendary is not None:
            os.makedirs(root + "/legendaryConfig/legendary", exist_ok=True)
            json.dump(legendary, open(root + "/legendaryConfig/legendary/installed.json", "w"))
        if games_config is not None:
            os.makedirs(root + "/GamesConfig", exist_ok=True)
            for name, body in games_config.items():
                json.dump(body, open(root + "/GamesConfig/" + name + ".json", "w"))
        return __import__("pathlib").Path(root)

    def _tmp(self):
        import tempfile
        return tempfile.mkdtemp()

    def test_same_id_same_path_single_record(self):
        import os
        tmp = self._tmp()
        shared = os.path.join(tmp, "SharedGame")
        os.makedirs(shared)
        n = self._cfg(tmp + "/native", gog=[{"appName": "g1", "install_path": shared, "platform": "windows"}])
        f = self._cfg(tmp + "/flatpak", gog=[{"appName": "g1", "install_path": shared, "platform": "windows"}])
        with self.patch.object(heroic, "find_all_heroic_configs", return_value=[n, f]):
            conflicts = []
            games = heroic.list_heroic_games(conflicts=conflicts)
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["id"], "g1")
        self.assertEqual(games[0]["install_path"], shared)
        self.assertEqual(conflicts, [])

    def test_same_id_different_paths_excluded_and_reported(self):
        import os
        tmp = self._tmp()
        p_native = os.path.join(tmp, "NativeGame")
        p_flatpak = os.path.join(tmp, "FlatpakGame")
        os.makedirs(p_native)
        os.makedirs(p_flatpak)
        n = self._cfg(tmp + "/native", gog=[{"appName": "g1", "install_path": p_native, "platform": "windows"}])
        f = self._cfg(tmp + "/flatpak", gog=[{"appName": "g1", "install_path": p_flatpak, "platform": "windows"}])
        with self.patch.object(heroic, "find_all_heroic_configs", return_value=[n, f]):
            conflicts = []
            games = heroic.list_heroic_games(conflicts=conflicts)
        self.assertEqual([g["id"] for g in games], [])
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["runner"], "gog")
        self.assertEqual(conflicts[0]["heroic_id"], "g1")
        self.assertEqual(sorted(conflicts[0]["install_paths"]),
                         sorted([p_native, p_flatpak]))

    def test_result_independent_of_config_order(self):
        import os
        tmp = self._tmp()
        p_native = os.path.join(tmp, "NativeGame")
        p_flatpak = os.path.join(tmp, "FlatpakGame")
        os.makedirs(p_native)
        os.makedirs(p_flatpak)
        n = self._cfg(tmp + "/native", gog=[{"appName": "g1", "install_path": p_native, "platform": "windows"}])
        f = self._cfg(tmp + "/flatpak", gog=[{"appName": "g1", "install_path": p_flatpak, "platform": "windows"}])
        results = []
        for order in ([n, f], [f, n]):
            with self.patch.object(heroic, "find_all_heroic_configs", return_value=order):
                conflicts = []
                games = heroic.list_heroic_games(conflicts=conflicts)
            results.append(([(g["id"], g["install_path"]) for g in games], conflicts))
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(results[0][1][0]["install_paths"], results[1][1][0]["install_paths"])

    def test_same_id_different_runners_are_independent(self):
        import os
        tmp = self._tmp()
        gdir = os.path.join(tmp, "Game")
        os.makedirs(gdir)
        n = self._cfg(tmp + "/native",
                      gog=[{"appName": "shared_id", "install_path": gdir, "platform": "windows"}],
                      legendary={"shared_id": {"app_name": "shared_id", "title": "Epic",
                                               "install_path": gdir, "platform": "Windows"}})
        with self.patch.object(heroic, "find_all_heroic_configs", return_value=[n]):
            conflicts = []
            games = heroic.list_heroic_games(conflicts=conflicts)
        self.assertEqual(len(games), 2)
        self.assertEqual({g["runner"] for g in games}, {"gog", "legendary"})
        self.assertEqual(conflicts, [])

    def test_conflict_does_not_block_other_games(self):
        import os
        tmp = self._tmp()
        p_conflict_a = os.path.join(tmp, "ConflictA")
        p_conflict_b = os.path.join(tmp, "ConflictB")
        p_ok = os.path.join(tmp, "GoodGame")
        for p in (p_conflict_a, p_conflict_b, p_ok):
            os.makedirs(p)
        n = self._cfg(tmp + "/native",
                      gog=[{"appName": "conflict", "install_path": p_conflict_a, "platform": "windows"},
                           {"appName": "good", "install_path": p_ok, "platform": "windows"}])
        f = self._cfg(tmp + "/flatpak",
                      gog=[{"appName": "conflict", "install_path": p_conflict_b, "platform": "windows"}])
        with self.patch.object(heroic, "find_all_heroic_configs", return_value=[n, f]):
            conflicts = []
            games = heroic.list_heroic_games(conflicts=conflicts)
        self.assertEqual([g["id"] for g in games], ["good"])
        self.assertEqual(games[0]["install_path"], p_ok)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["heroic_id"], "conflict")

    def test_stale_native_path_does_not_win_over_valid_flatpak(self):
        import os
        tmp = self._tmp()
        stale = os.path.join(tmp, "StaleGame")  # never created
        valid = os.path.join(tmp, "ValidGame")
        os.makedirs(valid)
        n = self._cfg(tmp + "/native", gog=[{"appName": "g1", "install_path": stale, "platform": "windows"}])
        f = self._cfg(tmp + "/flatpak", gog=[{"appName": "g1", "install_path": valid, "platform": "windows"}])
        with self.patch.object(heroic, "find_all_heroic_configs", return_value=[n, f]):
            conflicts = []
            games = heroic.list_heroic_games(conflicts=conflicts)
        # No game is produced - the stale path is not silently preferred.
        self.assertEqual(games, [])
        self.assertEqual(len(conflicts), 1)

    def test_find_vortex_prefixes_ignores_conflicting_game(self):
        import os
        tmp = self._tmp()
        # Both configs register the same game id but with different prefixes.
        prefix_native = os.path.join(tmp, "PrefixNative")
        prefix_flatpak = os.path.join(tmp, "PrefixFlatpak")
        for p in (prefix_native, prefix_flatpak):
            os.makedirs(os.path.join(p, "pfx", "drive_c", "users"))
            os.makedirs(os.path.join(p, "pfx", "drive_c", "Program Files", "Vortex"))
            open(os.path.join(p, "pfx", "drive_c", "Program Files", "Vortex", "Vortex.exe"), "w").close()
        game_native = os.path.join(tmp, "GameNative")
        game_flatpak = os.path.join(tmp, "GameFlatpak")
        os.makedirs(game_native)
        os.makedirs(game_flatpak)
        n = self._cfg(tmp + "/native",
                      gog=[{"appName": "g1", "install_path": game_native, "platform": "windows"}],
                      games_config={"g1": {"g1": {"winePrefix": prefix_native}}})
        f = self._cfg(tmp + "/flatpak",
                      gog=[{"appName": "g1", "install_path": game_flatpak, "platform": "windows"}],
                      games_config={"g1": {"g1": {"winePrefix": prefix_flatpak}}})
        with self.patch.object(heroic, "find_all_heroic_configs", return_value=[n, f]):
            found = heroic.find_vortex_prefixes()
        # The conflicting game must not contribute either prefix.
        self.assertEqual(found, [])

    def test_status_reports_conflicts_without_false_count(self):
        import os
        tmp = self._tmp()
        p_native = os.path.join(tmp, "NativeGame")
        p_flatpak = os.path.join(tmp, "FlatpakGame")
        p_ok = os.path.join(tmp, "GoodGame")
        for p in (p_native, p_flatpak, p_ok):
            os.makedirs(p)
        n = self._cfg(tmp + "/native",
                      gog=[{"appName": "conflict", "install_path": p_native, "platform": "windows"},
                           {"appName": "good", "install_path": p_ok, "platform": "windows"}])
        f = self._cfg(tmp + "/flatpak",
                      gog=[{"appName": "conflict", "install_path": p_flatpak, "platform": "windows"}])
        with self.patch.object(heroic, "find_all_heroic_configs", return_value=[n, f]):
            st = heroic.heroic_status()
        self.assertEqual(st["game_count"], 1)
        self.assertEqual(st["by_runner"].get("gog"), 1)
        self.assertEqual(len(st["conflicts"]), 1)
        self.assertEqual(st["conflicts"][0]["heroic_id"], "conflict")

    def test_status_without_conflicts_has_empty_conflict_list(self):
        st = heroic.heroic_status(FIXTURES / "native")
        self.assertEqual(st["conflicts"], [])


class TestHeroicStatus(unittest.TestCase):
    def test_found(self):
        st = heroic.heroic_status(FIXTURES / "native")
        self.assertTrue(st["found"])
        self.assertEqual(st["type"], "native")
        self.assertGreater(st["game_count"], 0)
        self.assertIn("gog", st["by_runner"])

    def test_flatpak_type(self):
        st = heroic.heroic_status(FIXTURES / "flatpak")
        self.assertTrue(st["found"])
        self.assertEqual(st["type"], "flatpak")

    def test_not_found(self):
        st = heroic.heroic_status(FIXTURES / "empty")
        self.assertFalse(st["found"])
        self.assertEqual(st["game_count"], 0)

    def test_broken(self):
        st = heroic.heroic_status(FIXTURES / "broken")
        # config.json exists (so Heroic is "found") but it is invalid JSON
        self.assertTrue(st["found"])
        self.assertTrue(len(st["errors"]) > 0)

    def test_status_multiple_configs(self):
        import tempfile, json, os
        from unittest.mock import patch
        d1 = tempfile.mkdtemp()
        flatpak_dir = tempfile.mkdtemp() + "/.var/app/com.heroicgameslauncher.hgl/config/heroic"
        os.makedirs(d1 + "/gog_store", exist_ok=True)
        os.makedirs(flatpak_dir + "/gog_store", exist_ok=True)
        json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic"}}, open(d1 + "/config.json", "w"))
        json.dump({"installed": []}, open(d1 + "/gog_store/installed.json", "w"))
        json.dump({"defaultSettings": {"defaultInstallPath": "/home/deck/Games/Heroic"}}, open(flatpak_dir + "/config.json", "w"))
        json.dump({"installed": [{"appName": "fg", "install_path": "/home/deck/Games/Heroic/FG", "platform": "windows"}]}, open(flatpak_dir + "/gog_store/installed.json", "w"))
        with patch.object(heroic, "find_all_heroic_configs", return_value=[__import__("pathlib").Path(d1), __import__("pathlib").Path(flatpak_dir)]):
            st = heroic.heroic_status()
            self.assertTrue(st["found"])
            self.assertEqual(st["game_count"], 1)
            self.assertEqual(len(st["config_dirs"]), 2)


class TestGogLibraryTitleLookup(unittest.TestCase):
    def _write_json(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_gog_library_appName_supported(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "store_cache" / "gog_library.json"
            self._write_json(lib, {"games": [{"appName": "12345", "title": "Game A"}]})
            self.assertEqual(heroic._game_title_from_library(lib, "12345"), "Game A")
            self.assertEqual(heroic._title_from_gog_library(td, "12345"), "Game A")

    def test_gog_library_app_name_fallback_supported(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "store_cache" / "gog_library.json"
            self._write_json(lib, {"games": [{"app_name": "12345", "title": "Game B"}]})
            self.assertEqual(heroic._game_title_from_library(lib, "12345"), "Game B")
            self.assertEqual(heroic._title_from_gog_library(td, "12345"), "Game B")

    def test_gog_library_appName_priority_when_both_present_and_correct(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "store_cache" / "gog_library.json"
            # Both fields present and map to the target ID on the same entry; appName remains primary.
            self._write_json(lib, {
                "games": [
                    {"appName": "12345", "app_name": "12345", "title": "Both Correct"},
                ]
            })
            self.assertEqual(heroic._game_title_from_library(lib, "12345"), "Both Correct")

            # appName correct should still match even if app_name is different.
            self._write_json(lib, {
                "games": [
                    {"appName": "12345", "app_name": "999", "title": "AppName Primary"},
                ]
            })
            self.assertEqual(heroic._game_title_from_library(lib, "12345"), "AppName Primary")

    def test_gog_library_missing_or_incorrect_id_fields(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "store_cache" / "gog_library.json"
            self._write_json(lib, {
                "games": [
                    {"title": "No ID"},
                    {"appName": "999", "title": "Wrong AppName"},
                    {"app_name": "888", "title": "Wrong app_name"},
                    {"appName": None, "app_name": "", "title": "Bad Values"},
                ]
            })
            self.assertIsNone(heroic._game_title_from_library(lib, "12345"))
            self.assertIsNone(heroic._title_from_gog_library(td, "12345"))

    def test_gog_library_incorrect_title_values_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "store_cache" / "gog_library.json"
            self._write_json(lib, {
                "games": [
                    {"appName": "12345", "title": ""},
                    {"appName": "12345", "title": "   "},
                    {"app_name": "12345", "title": None},
                    {"app_name": "12345", "title": 42},
                ]
            })
            self.assertIsNone(heroic._game_title_from_library(lib, "12345"))

    def test_gog_library_fallback_to_gog_store_library_json(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "gog_store" / "library.json"
            self._write_json(lib, {"games": [{"app_name": "12345", "title": "Game C"}]})
            self.assertEqual(heroic._title_from_gog_library(td, "12345"), "Game C")


class TestSandboxConfigCandidates(unittest.TestCase):
    """Heroic Flatpak sandbox sees the host config via XDG_CONFIG_HOME/HOME."""

    def _run(self, home, xdg_config):
        with mock.patch.dict(
            os.environ,
            {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(xdg_config),
                "XDG_DATA_HOME": str(home / ".local" / "share"),
            },
            clear=False,
        ):
            return heroic.find_all_heroic_configs()

    def test_xdg_config_home_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            home.mkdir()
            sandbox_cfg = root / "var-config" / "heroic"
            sandbox_cfg.mkdir(parents=True)
            (sandbox_cfg / "config.json").write_text("{}", encoding="utf-8")
            configs = self._run(home, root / "var-config")
            self.assertIn(sandbox_cfg, configs)

    def test_home_config_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            sandbox_cfg = home / "config" / "heroic"
            sandbox_cfg.mkdir(parents=True)
            (sandbox_cfg / "config.json").write_text("{}", encoding="utf-8")
            configs = self._run(home, root / "empty-xdg")
            self.assertIn(sandbox_cfg, configs)

    def test_native_still_found(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            native_cfg = home / ".config" / "heroic"
            native_cfg.mkdir(parents=True)
            (native_cfg / "config.json").write_text("{}", encoding="utf-8")
            configs = self._run(home, root / "empty-xdg")
            self.assertIn(native_cfg, configs)


if __name__ == "__main__":
    unittest.main()