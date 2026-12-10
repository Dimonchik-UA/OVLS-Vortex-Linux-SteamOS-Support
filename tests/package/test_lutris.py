import contextlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import lutris
import ovls
import package
import steam_shortcuts
import heroic_shortcuts


GAMES_SCHEMA = """
CREATE TABLE games (
    id INTEGER PRIMARY KEY,
    name TEXT,
    slug TEXT,
    runner TEXT,
    executable TEXT,
    directory TEXT,
    installed INTEGER,
    configpath TEXT,
    service TEXT,
    service_id TEXT
)
"""


def _write_db(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    try:
        connection.executescript(GAMES_SCHEMA)
        connection.executemany(
            "INSERT INTO games (id, name, slug, runner, executable, directory, installed, configpath, service, service_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        connection.commit()
    finally:
        connection.close()


def _write_game(root, configpath, text):
    games = Path(root) / "games"
    games.mkdir(parents=True, exist_ok=True)
    (games / ("%s.yml" % configpath)).write_text(text, encoding="utf-8")


class LutrisTestCase(unittest.TestCase):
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

    def tearDown(self):
        self.env.stop()
        self._tmp.cleanup()


class TestFindInstalls(LutrisTestCase):
    def test_native_and_flatpak(self):
        native = self.home / ".local" / "share" / "lutris"
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        native.mkdir(parents=True)
        flatpak.mkdir(parents=True)

        installs = lutris.find_all_lutris_installs()
        self.assertEqual([i["type"] for i in installs], ["native", "flatpak"])
        for install in installs:
            self.assertEqual(install["config_dir"], install["data_dir"])

    def test_config_dir_used_when_present(self):
        native_config = self.home / ".config" / "lutris"
        native_data = self.home / ".local" / "share" / "lutris"
        native_config.mkdir(parents=True)
        native_data.mkdir(parents=True)

        installs = lutris.find_all_lutris_installs()
        self.assertEqual(installs[0]["config_dir"], str(native_config))
        self.assertEqual(installs[0]["data_dir"], str(native_data))

    def test_xdg_and_default_data_dirs_both_checked(self):
        xdg_data = self.tmp / "xdg-data"
        (xdg_data / "lutris").mkdir(parents=True)
        native = self.home / ".local" / "share" / "lutris"
        native.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg_data)}):
            installs = lutris.find_all_lutris_installs()
        self.assertEqual(
            [install["data_dir"] for install in installs],
            [str(xdg_data / "lutris"), str(native)],
        )

    def test_explicit_install_dir(self):
        root = self.tmp / "lutris"
        root.mkdir()
        installs = lutris.find_all_lutris_installs(root)
        self.assertEqual(len(installs), 1)
        self.assertEqual(installs[0]["type"], "native")
        self.assertEqual(installs[0]["db_path"], str(root / "pga.db"))

    def test_missing_dir(self):
        self.assertEqual(lutris.find_all_lutris_installs(self.tmp / "nope"), [])

    def test_flatpak_type_from_path(self):
        root = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        root.mkdir(parents=True)
        installs = lutris.find_all_lutris_installs(root)
        self.assertEqual(installs[0]["type"], "flatpak")

    def test_settings_overrides(self):
        root = self.tmp / "lutris"
        root.mkdir()
        (root / "lutris.conf").write_text(
            "[lutris]\n"
            "pga_path = /custom/pga.db\n"
            "runner_dir = /custom/runners\n"
            "runtime_dir = /custom/runtime\n"
            "cache_dir = /custom/cache\n",
            encoding="utf-8",
        )
        install = lutris.find_all_lutris_installs(root)[0]
        self.assertEqual(install["db_path"], "/custom/pga.db")
        self.assertEqual(install["runner_dir"], "/custom/runners")
        self.assertEqual(install["runtime_dir"], "/custom/runtime")
        self.assertEqual(install["cache_dir"], "/custom/cache")

    def test_broken_conf_ignored(self):
        root = self.tmp / "lutris"
        root.mkdir()
        (root / "lutris.conf").write_text("not an ini [[[", encoding="utf-8")
        install = lutris.find_all_lutris_installs(root)[0]
        self.assertEqual(install["db_path"], str(root / "pga.db"))

    def test_conf_with_percent_value_is_read(self):
        # ConfigParser interpolates by default and raises on a bare '%'.
        root = self.tmp / "lutris"
        root.mkdir()
        (root / "lutris.conf").write_text(
            "[lutris]\npga_path = /data/100%/pga.db\n", encoding="utf-8"
        )
        install = lutris.find_all_lutris_installs(root)[0]
        self.assertEqual(install["db_path"], "/data/100%/pga.db")


class TestReadGameConfig(LutrisTestCase):
    def test_fields_and_multiline_scalar(self):
        path = self.tmp / "game.yml"
        path.write_text(
            "game:\n"
            "  args: -opengl -SkipBuildPatchPrereq\n"
            "  exe: drive_c/Program Files/Vortex/Vortex.exe\n"
            "  prefix: /home/deck/Games/vortex\n"
            "game_slug: vortex\n"
            "name: Vortex\n"
            "script:\n"
            "  write_file:\n"
            "    content: \"overlay:\\n  enabled: false\\n  prefix: /fake/path\\n  user: x\"\n"
            "system:\n"
            "  env:\n"
            "    DXVK_HUD: compiler\n"
            "wine:\n"
            "  version: GE-Proton11-6\n",
            encoding="utf-8",
        )
        config = lutris._read_game_config(path)
        self.assertEqual(config["prefix"], "/home/deck/Games/vortex")
        self.assertEqual(config["exe"], "drive_c/Program Files/Vortex/Vortex.exe")
        self.assertEqual(config["args"], "-opengl -SkipBuildPatchPrereq")
        self.assertEqual(config["wine_version"], "GE-Proton11-6")

    def test_quoted_values(self):
        path = self.tmp / "game.yml"
        path.write_text(
            "game:\n"
            "  prefix: '/games/my prefix'\n"
            '  args: "-dx11"\n'
            "wine:\n"
            "  version: 'GE-Proton11-6'\n",
            encoding="utf-8",
        )
        config = lutris._read_game_config(path)
        self.assertEqual(config["prefix"], "/games/my prefix")
        self.assertEqual(config["args"], "-dx11")
        self.assertEqual(config["wine_version"], "GE-Proton11-6")

    def test_block_scalar_skipped(self):
        path = self.tmp / "game.yml"
        path.write_text(
            "game:\n"
            "  prefix: /real/prefix\n"
            "  notes: |\n"
            "    prefix: /fake\n"
            "    exe: fake.exe\n"
            "wine:\n"
            "  version: wine-ge-8-26\n",
            encoding="utf-8",
        )
        config = lutris._read_game_config(path)
        self.assertEqual(config["prefix"], "/real/prefix")
        self.assertEqual(config["wine_version"], "wine-ge-8-26")

    def test_multiline_value_not_truncated(self):
        path = self.tmp / "game.yml"
        path.write_text(
            "game:\n"
            "  prefix: /real/prefix\n"
            "  exe: \"/long/path/with\n"
            "    continuation/Vortex.exe\"\n"
            "wine:\n"
            "  version: GE-Proton11-6\n",
            encoding="utf-8",
        )
        config = lutris._read_game_config(path)
        self.assertEqual(config["prefix"], "/real/prefix")
        self.assertIsNone(config["exe"])
        self.assertEqual(config["wine_version"], "GE-Proton11-6")

    def test_missing_file(self):
        config = lutris._read_game_config(self.tmp / "nope.yml")
        self.assertEqual(config["prefix"], None)


class TestListGames(LutrisTestCase):
    def _make_install(self, root, rows, games):
        _write_db(Path(root) / "pga.db", rows)
        for configpath, text in games.items():
            _write_game(root, configpath, text)

    def test_merges_db_and_yaml(self):
        root = self.home / ".local" / "share" / "lutris"
        self._make_install(
            root,
            [
                (1, "Vortex", "vortex", "wine", None, "/home/deck/Games/vortex", 1, "vortex-1", None, None),
                (2, "Not installed", "nope", "wine", None, None, 0, "nope-1", None, None),
            ],
            {
                "vortex-1": "game:\n  exe: $GAMEDIR/drive_c/Program Files/Vortex/Vortex.exe\n"
                "  prefix: $GAMEDIR/pfx\nwine:\n  version: GE-Proton11-6\n"
            },
        )
        games = lutris.list_lutris_games()
        self.assertEqual(len(games), 1)
        game = games[0]
        self.assertEqual(game["title"], "Vortex")
        self.assertEqual(game["prefix"], "/home/deck/Games/vortex/pfx")
        self.assertEqual(game["executable"], "/home/deck/Games/vortex/drive_c/Program Files/Vortex/Vortex.exe")
        self.assertEqual(game["wine_version"], "GE-Proton11-6")
        self.assertEqual(game["source"], "native")

    def test_runner_default_version(self):
        root = self.home / ".local" / "share" / "lutris"
        self._make_install(
            root,
            [(1, "Game", "game", "wine", None, "/games/g", 1, "game-1", None, None)],
            {"game-1": "game:\n  prefix: /games/g/pfx\n"},
        )
        (root / "runners").mkdir(parents=True, exist_ok=True)
        (root / "runners" / "wine.yml").write_text("wine:\n  version: wine-ge-8-26\n", encoding="utf-8")
        games = lutris.list_lutris_games()
        self.assertEqual(games[0]["wine_version"], "wine-ge-8-26")

    def test_relative_exe_joined_with_game_dir(self):
        root = self.home / ".local" / "share" / "lutris"
        self._make_install(
            root,
            [(1, "Game", "game", "wine", None, "/games/g", 1, "game-1", None, None)],
            {"game-1": "game:\n  prefix: /games/g\n  exe: drive_c/game.exe\n"},
        )
        games = lutris.list_lutris_games()
        self.assertEqual(games[0]["executable"], "/games/g/drive_c/game.exe")

    def test_default_wine_version_is_ge_proton(self):
        root = self.home / ".local" / "share" / "lutris"
        self._make_install(
            root,
            [(1, "Game", "game", "wine", None, "/games/g", 1, "game-1", None, None)],
            {"game-1": "game:\n  prefix: /games/g/pfx\n"},
        )
        games = lutris.list_lutris_games()
        self.assertEqual(games[0]["wine_version"], "ge-proton")

    def test_dedupes_same_prefix_across_installs(self):
        native = self.home / ".local" / "share" / "lutris"
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        for root in (native, flatpak):
            self._make_install(
                root,
                [(1, "Same", "same", "wine", None, "/games/same", 1, "same-1", None, None)],
                {"same-1": "game:\n  prefix: /games/same/pfx\n"},
            )
        games = lutris.list_lutris_games()
        self.assertEqual(len(games), 1)

    def test_store_game_sharing_prefix_with_launcher_is_kept(self):
        # A store launcher and a game installed through it share one Wine
        # prefix; prefix-dedup must not drop the store game.
        native = self.home / ".local" / "share" / "lutris"
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        self._make_install(
            native,
            [(1, "Epic Games Store", "epic", "wine", None, "/games/epic", 1, "epic-1", None, None)],
            {"epic-1": "game:\n  prefix: /games/epic\n"},
        )
        self._make_install(
            flatpak,
            [(2, "Sifu", "sifu", "wine", None, "/games/epic", 1, "sifu-1", "egs", "abc")],
            {"sifu-1": "game:\n  prefix: /games/epic\n"},
        )
        games = lutris.list_lutris_games()
        self.assertEqual(
            {g["service_id"] for g in games if g.get("service") == "egs"}, {"abc"}
        )
        self.assertTrue(any(g.get("title") == "Epic Games Store" for g in games))

    def test_broken_db_reports_error(self):
        root = self.home / ".local" / "share" / "lutris"
        root.mkdir(parents=True)
        (root / "pga.db").write_text("not a database", encoding="utf-8")
        errors = []
        games = lutris.list_lutris_games(errors=errors)
        self.assertEqual(games, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("pga.db", errors[0])

    def test_missing_yaml_is_tolerated(self):
        root = self.home / ".local" / "share" / "lutris"
        self._make_install(
            root,
            [(1, "Game", "game", "wine", None, "/games/g", 1, "game-1", None, None)],
            {},
        )
        games = lutris.list_lutris_games()
        self.assertEqual(len(games), 1)
        self.assertIsNone(games[0]["prefix"])


class TestStatus(LutrisTestCase):
    def test_not_found(self):
        status = lutris.lutris_status()
        self.assertFalse(status["found"])
        self.assertEqual(status["game_count"], 0)
        self.assertEqual(status["errors"], [])

    def test_aggregates_both_installs(self):
        native = self.home / ".local" / "share" / "lutris"
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        _write_db(
            native / "pga.db",
            [(1, "A", "a", "wine", None, "/games/a", 1, "a-1", None, None)],
        )
        _write_game(native, "a-1", "game:\n  prefix: /games/a/pfx\n")
        _write_db(
            flatpak / "pga.db",
            [
                (2, "B", "b", "wine", None, "/games/b", 1, "b-1", None, None),
                (3, "C", "c", "linux", None, None, 1, None, None, None),
            ],
        )
        _write_game(flatpak, "b-1", "game:\n  prefix: /games/b/pfx\n")

        status = lutris.lutris_status()
        self.assertTrue(status["found"])
        self.assertEqual(status["type"], "native")
        self.assertEqual(status["game_count"], 3)
        self.assertEqual(status["by_runner"], {"wine": 2, "linux": 1})
        self.assertEqual(status["wine_prefixes"], 2)
        self.assertEqual(len(status["installations"]), 2)
        self.assertEqual([i["game_count"] for i in status["installations"]], [1, 2])


class TestVortexPrefixes(LutrisTestCase):
    def _make_prefix(self, root, exe=True, pfx_symlink=True):
        (root / "drive_c" / "users").mkdir(parents=True)
        vortex = root / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        if exe:
            (vortex / "Vortex.exe").write_bytes(b"stub")
        if pfx_symlink and not (root / "pfx").exists():
            (root / "pfx").symlink_to(".")
        return root

    def _install_with_game(self, prefix, wine_version=None):
        root = self.home / ".local" / "share" / "lutris"
        _write_db(
            root / "pga.db",
            [(1, "Vortex", "vortex", "wine", None, str(prefix), 1, "vortex-1", None, None)],
        )
        config = "game:\n  prefix: %s\n" % prefix
        if wine_version:
            config += "wine:\n  version: %s\n" % wine_version
        _write_game(root, "vortex-1", config)
        return root

    def test_finds_vortex_prefix(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        self._install_with_game(prefix)
        self.assertEqual(lutris.find_vortex_prefixes(), [str(prefix)])

    def test_ignores_prefix_without_vortex(self):
        prefix = self._make_prefix(self.home / "Games" / "other", exe=False)
        self._install_with_game(prefix)
        self.assertEqual(lutris.find_vortex_prefixes(), [])

    def test_finds_pfx_style_prefix(self):
        root_dir = self.home / "Games" / "compatdata"
        (root_dir / "pfx" / "drive_c" / "users").mkdir(parents=True)
        vortex = root_dir / "pfx" / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        self._install_with_game(root_dir)
        self.assertEqual(lutris.find_vortex_prefixes(), [str(root_dir)])

    def test_vortex_prefix_info(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        self._install_with_game(prefix, wine_version="GE-Proton11-6")
        info = lutris.vortex_prefix_info(prefix)
        self.assertIsNotNone(info)
        self.assertEqual(info["runners"], ["GE-Proton11-6"])
        self.assertEqual(info["sources"], ["native"])
        self.assertIsNone(lutris.vortex_prefix_info(self.home / "Games" / "nope"))

    def test_runner_command_umu(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        root = self._install_with_game(prefix)
        umu = root / "runtime" / "umu" / "umu-run"
        umu.parent.mkdir(parents=True)
        umu.write_text("#!/bin/sh\n", encoding="utf-8")
        umu.chmod(0o755)
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            cmd, env = lutris.runner_command(prefix, "/games/vortex/drive_c/Program Files/Vortex/Vortex.exe", arguments=["--disable-gpu"])
        self.assertEqual(cmd, [str(umu), "/games/vortex/drive_c/Program Files/Vortex/Vortex.exe", "--disable-gpu"])
        self.assertEqual(env["WINEPREFIX"], str(prefix))
        self.assertEqual(env["PROTONPATH"], "GE-Proton")
        self.assertEqual(env["GAMEID"], "umu-default")
        self.assertEqual(env["PROTON_VERB"], "waitforexitandrun")

    def test_runner_command_wine_version(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        self._install_with_game(prefix, wine_version="wine-ge-8-26")
        wine = self.home / ".local" / "share" / "lutris" / "runners" / "wine" / "wine-ge-8-26" / "bin" / "wine"
        wine.parent.mkdir(parents=True)
        wine.write_text("#!/bin/sh\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            cmd, env = lutris.runner_command(prefix, "/games/vortex/Vortex.exe")
        self.assertEqual(cmd[0], str(wine))
        self.assertEqual(env["WINEPREFIX"], str(prefix))

    def test_runner_command_custom_wine(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        root = self.home / ".local" / "share" / "lutris"
        _write_db(root / "pga.db", [(1, "Vortex", "vortex", "wine", None, str(prefix), 1, "vortex-1", None, None)])
        custom = self.home / "custom" / "bin" / "wine"
        custom.parent.mkdir(parents=True)
        custom.write_text("#!/bin/sh\n", encoding="utf-8")
        _write_game(root, "vortex-1", "game:\n  prefix: %s\nwine:\n  version: custom\n  custom_wine_path: %s\n" % (prefix, custom))
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            cmd, _env = lutris.runner_command(prefix, "/games/vortex/Vortex.exe")
        self.assertEqual(cmd[0], str(custom))

    def test_runner_command_missing_runner(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        self._install_with_game(prefix, wine_version="wine-missing-1")
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            with self.assertRaises(ValueError):
                lutris.runner_command(prefix, "/games/vortex/Vortex.exe")

    def test_vortex_wine_prefix_for_pfx_layout(self):
        root_dir = self.home / "Games" / "compatdata"
        (root_dir / "pfx" / "drive_c" / "users").mkdir(parents=True)
        vortex = root_dir / "pfx" / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        self.assertEqual(lutris._vortex_wine_prefix(root_dir), root_dir / "pfx")
        self.assertEqual(lutris._vortex_wine_prefix(root_dir / "pfx"), root_dir / "pfx")

    def test_vortex_wine_prefix_partial_layouts(self):
        only_users = self.home / "partial1"
        (only_users / "drive_c" / "users").mkdir(parents=True)
        self.assertIsNone(lutris._vortex_wine_prefix(only_users))
        only_exe = self.home / "partial2"
        vortex = only_exe / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        self.assertIsNone(lutris._vortex_wine_prefix(only_exe))
        self.assertIsNone(lutris._vortex_wine_prefix(self.home / "missing"))

    def test_runner_command_wineprefix_for_pfx_layout(self):
        root_dir = self.home / "Games" / "compatdata"
        (root_dir / "pfx" / "drive_c" / "users").mkdir(parents=True)
        vortex = root_dir / "pfx" / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        root = self._install_with_game(root_dir)
        umu = root / "runtime" / "umu" / "umu-run"
        umu.parent.mkdir(parents=True)
        umu.write_text("#!/bin/sh\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            _cmd, env = lutris.runner_command(root_dir, str(vortex / "Vortex.exe"))
        self.assertEqual(env["WINEPREFIX"], str(root_dir / "pfx"))

    def test_runner_command_pinned_proton(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        root = self._install_with_game(prefix, wine_version="GE-Proton11-6")
        umu = root / "runtime" / "umu" / "umu-run"
        umu.parent.mkdir(parents=True)
        umu.write_text("#!/bin/sh\n", encoding="utf-8")
        proton = self.home / ".local" / "share" / "Steam" / "compatibilitytools.d" / "GE-Proton11-6"
        proton.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            _cmd, env = lutris.runner_command(prefix, "/games/vortex/Vortex.exe")
        self.assertEqual(env["PROTONPATH"], str(proton))

    def test_runner_display_prefers_pinned_version(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        self._install_with_game(prefix)  # native, no version pinned
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        _write_db(
            flatpak / "pga.db",
            [(2, "Vortex", "vortex", "wine", None, str(prefix), 1, "vortex-2", None, None)],
        )
        _write_game(
            flatpak, "vortex-2",
            "game:\n  prefix: %s\nwine:\n  version: GE-Proton11-6\n" % prefix,
        )
        info = lutris.vortex_prefix_info(prefix)
        self.assertEqual(len(info["games"]), 2)
        self.assertEqual(info["runners"], ["GE-Proton11-6", "ge-proton"])
        self.assertEqual(lutris.runner_display_name(prefix), "GE-Proton11-6")

    def test_runner_command_prefers_pinned_version(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        self._install_with_game(prefix)
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        _write_db(
            flatpak / "pga.db",
            [(2, "Vortex", "vortex", "wine", None, str(prefix), 1, "vortex-2", None, None)],
        )
        _write_game(
            flatpak, "vortex-2",
            "game:\n  prefix: %s\nwine:\n  version: GE-Proton11-6\n" % prefix,
        )
        umu = flatpak / "runtime" / "umu" / "umu-run"
        umu.parent.mkdir(parents=True)
        umu.write_text("#!/bin/sh\n", encoding="utf-8")
        proton = self.home / ".local" / "share" / "Steam" / "compatibilitytools.d" / "GE-Proton11-6"
        proton.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            cmd, env = lutris.runner_command(prefix, "/games/vortex/Vortex.exe")
        self.assertEqual(cmd[0], str(umu))
        self.assertEqual(env["PROTONPATH"], str(proton))

    def test_runner_display_default(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        self._install_with_game(prefix)
        self.assertEqual(lutris.runner_display_name(prefix), "GE-Proton (Latest)")
        self.assertEqual(lutris.runner_display_name(self.home / "nope"), "Wine/Proton")

    def test_runner_command_unknown_prefix(self):
        with self.assertRaises(ValueError):
            lutris.runner_command(self.home / "nope", "/nope/Vortex.exe")


    def test_runner_command_uses_windows_executable(self):
        prefix = self._make_prefix(self.home / "Games" / "vortex")
        (prefix / "dosdevices").mkdir()
        (prefix / "dosdevices" / "c:").symlink_to("../drive_c")
        exe = prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
        self._install_with_game(prefix)
        umu = self.home / ".local" / "share" / "lutris" / "runtime" / "umu" / "umu-run"
        umu.parent.mkdir(parents=True)
        umu.write_text("#!/bin/sh\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            cmd, _env = lutris.runner_command(prefix, str(exe))
        self.assertEqual(cmd[1], "C:\\Program Files\\Vortex\\Vortex.exe")


class TestWindowsPath(LutrisTestCase):
    def _prefix(self):
        prefix = self.home / "Games" / "vortex"
        (prefix / "drive_c").mkdir(parents=True)
        (prefix / "dosdevices").mkdir()
        (prefix / "dosdevices" / "c:").symlink_to("../drive_c")
        (prefix / "dosdevices" / "z:").symlink_to("/")
        return prefix

    def test_drive_c_wins_over_z(self):
        prefix = self._prefix()
        exe = prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"x")
        self.assertEqual(
            lutris.windows_path_in_prefix(prefix, exe),
            "C:\\Program Files\\Vortex\\Vortex.exe",
        )

    def test_z_drive(self):
        prefix = self._prefix()
        path = self.tmp / "Games" / "Demo"
        path.mkdir(parents=True)
        self.assertEqual(
            lutris.windows_path_in_prefix(prefix, path),
            "Z:" + str(path.resolve()).replace("/", "\\"),
        )

    def test_unmapped_path_is_returned_unchanged(self):
        prefix = self.home / "Games" / "nodrives"
        prefix.mkdir(parents=True)
        self.assertEqual(lutris.windows_path_in_prefix(prefix, "/nonexistent/x"), "/nonexistent/x")

class TestLutrisLaunchDispatch(unittest.TestCase):
    def _launch_args(self, prefix="/lutris/prefix"):
        args = mock.Mock()
        args.prefix = prefix
        args.proton = None
        args.vortex = "/lutris/prefix/pfx/drive_c/Program Files/Vortex/Vortex.exe"
        args.steam_client = None
        args.vortex_args = []
        return args

    def test_lutris_cmd_launch_uses_lutris_runner(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_run_lutris_vortex", return_value=0) as run_l, \
             mock.patch.object(ovls.proton, "launch_vortex") as launch_v:
            rc = ovls.cmd_launch(self._launch_args())
        self.assertEqual(rc, 0)
        run_l.assert_called_once()
        launch_v.assert_not_called()

    def test_steam_cmd_launch_is_not_lutris(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_default_proton", return_value="/p/proton"), \
             mock.patch.object(ovls.proton, "launch_vortex", return_value=0) as launch_v, \
             mock.patch.object(ovls, "_run_lutris_vortex") as run_l:
            rc = ovls.cmd_launch(self._launch_args(prefix="/steam/prefix"))
        self.assertEqual(rc, 0)
        launch_v.assert_called_once()
        run_l.assert_not_called()


class TestSpawnLutrisVortex(LutrisTestCase):
    def test_spawn_uses_runner_command(self):
        prefix = self.home / "Games" / "vortex"
        exe = prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"stub")
        proc = mock.Mock(pid=123)
        with mock.patch.object(lutris, "runner_command", return_value=(["/umu/umu-run", str(exe)], {"A": "1"})) as rc, \
             mock.patch("subprocess.Popen", return_value=proc) as popen:
            result = ovls._spawn_lutris_vortex(prefix, vortex_exe=exe)
        rc.assert_called_once()
        popen.assert_called_once()
        self.assertEqual(result["pid"], 123)
        self.assertEqual(result["command"], "/umu/umu-run")

    def test_spawn_passes_uri(self):
        prefix = self.home / "Games" / "vortex"
        exe = prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"stub")
        with mock.patch.object(lutris, "runner_command", return_value=(["/umu", str(exe)], {})) as rc, \
             mock.patch("subprocess.Popen", return_value=mock.Mock(pid=7)):
            ovls._spawn_lutris_vortex(prefix, vortex_exe=exe, uri="nxm://x/mods/1")
        arguments = rc.call_args.kwargs["arguments"]
        self.assertEqual(arguments[:2], ["-d", "nxm://x/mods/1"])

    def test_spawn_uri_stays_next_to_existing_d(self):
        prefix = self.home / "Games" / "vortex"
        exe = prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"stub")
        with mock.patch.object(lutris, "runner_command", return_value=(["/umu", str(exe)], {})) as rc, \
             mock.patch("subprocess.Popen", return_value=mock.Mock(pid=9)):
            ovls._spawn_lutris_vortex(
                prefix, vortex_exe=exe, vortex_args=["-d", "--disable-gpu"], uri="nxm://x/1"
            )
        self.assertEqual(rc.call_args.kwargs["arguments"], ["-d", "nxm://x/1", "--disable-gpu"])


class TestPrefixKind(unittest.TestCase):
    def test_steam_managed_prefix_keeps_steam_kind(self):
        with mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=123):
            self.assertEqual(package._prefix_kind("/prefix"), "steam")

    def test_lutris_prefix_without_steam_entry(self):
        with mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=None):
            self.assertEqual(package._prefix_kind("/prefix"), "lutris")

    def test_heroic_still_wins(self):
        with mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=True), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=123):
            self.assertEqual(package._prefix_kind("/prefix"), "heroic")


class TestDiscoverySnapshot(LutrisTestCase):
    def _make_vortex_prefix(self, z_root=None):
        prefix = self.home / "Games" / "vortex"
        (prefix / "drive_c" / "users").mkdir(parents=True)
        vortex = prefix / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        (prefix / "pfx").symlink_to(".")
        (prefix / "dosdevices").mkdir()
        (prefix / "dosdevices" / "z:").symlink_to(z_root or self.tmp)
        return prefix

    def _install_game(self, prefix, directory, service="gog", service_id="1746915002", title="Rustwater Demo"):
        root = self.home / ".local" / "share" / "lutris"
        directory = str(directory) if directory is not None else None
        _write_db(
            root / "pga.db",
            [(1, title, "game", "wine", None, directory, 1, "game-1", service, service_id)],
        )
        _write_game(root, "game-1", "game:\n  prefix: %s\n" % prefix)
        return root

    def test_snapshot_store_game(self):
        prefix = self._make_vortex_prefix()
        game_dir = self.tmp / "Games" / "Rustwater Demo"
        game_dir.mkdir(parents=True)
        self._install_game(prefix, game_dir)
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["schema_version"], lutris.DISCOVERY_SCHEMA_VERSION)
        self.assertEqual(len(snapshot["games"]), 1)
        entry = snapshot["games"][0]
        self.assertEqual(entry["service"], "gog")
        self.assertEqual(entry["store"], "gog")
        self.assertEqual(entry["lutris_id"], "1746915002")
        self.assertEqual(entry["title"], "Rustwater Demo")
        self.assertEqual(entry["source"], "native")
        self.assertEqual(entry["linux_install_path"], str(game_dir.resolve()))
        self.assertEqual(entry["windows_install_path"], "Z:\\Games\\Rustwater Demo")

    def test_snapshot_epic_service(self):
        prefix = self._make_vortex_prefix()
        game_dir = self.tmp / "Games" / "Epic Game"
        game_dir.mkdir(parents=True)
        self._install_game(prefix, game_dir, service="egs", service_id="ac82db5035584c7f8a2c548d98c86b2c")
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["games"][0]["store"], "epic")

    def _write_epic_manifest(self, prefix, **fields):
        manifests = (
            prefix / "drive_c" / "ProgramData" / "Epic"
            / "EpicGamesLauncher" / "Data" / "Manifests"
        )
        manifests.mkdir(parents=True, exist_ok=True)
        payload = {
            "AppName": "d36336f190094951873ed6138ac208d8",
            "CatalogItemId": "c80a76de890145edbe0d41679dbccc66",
            "DisplayName": "Sifu",
            "InstallLocation": "Z:\\EpicGames\\Sifu",
        }
        payload.update(fields)
        (manifests / "3B89.item").write_text(json.dumps(payload), encoding="utf-8")

    def _make_epic_prefix(self):
        prefix = self.home / "Games" / "epic-games-store"
        (prefix / "drive_c").mkdir(parents=True)
        (prefix / "dosdevices").mkdir()
        (prefix / "dosdevices" / "z:").symlink_to(self.tmp)
        return prefix

    def test_snapshot_resolves_epic_install_path_from_manifest(self):
        prefix = self._make_vortex_prefix()
        epic_prefix = self._make_epic_prefix()
        game_dir = self.tmp / "EpicGames" / "Sifu"
        game_dir.mkdir(parents=True)
        self._write_epic_manifest(epic_prefix)
        self._install_game(
            epic_prefix, epic_prefix, service="egs",
            service_id="d36336f190094951873ed6138ac208d8",
        )
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(len(snapshot["games"]), 1)
        entry = snapshot["games"][0]
        self.assertEqual(entry["linux_install_path"], str(game_dir.resolve()))
        self.assertEqual(entry["windows_install_path"], "Z:\\EpicGames\\Sifu")

    def test_snapshot_resolves_epic_install_path_by_catalog_id(self):
        prefix = self._make_vortex_prefix()
        epic_prefix = self._make_epic_prefix()
        game_dir = self.tmp / "EpicGames" / "Sifu"
        game_dir.mkdir(parents=True)
        self._write_epic_manifest(epic_prefix, AppName="other")
        self._install_game(
            epic_prefix, epic_prefix, service="egs",
            service_id="c80a76de890145edbe0d41679dbccc66",
        )
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["games"][0]["linux_install_path"], str(game_dir.resolve()))

    def test_snapshot_keeps_unresolved_epic_prefix_skipped(self):
        prefix = self._make_vortex_prefix()
        epic_prefix = self._make_epic_prefix()
        self._write_epic_manifest(epic_prefix, AppName="other", CatalogItemId="other")
        self._install_game(
            epic_prefix, epic_prefix, service="egs",
            service_id="d36336f190094951873ed6138ac208d8",
        )
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["games"], [])
        self.assertEqual(snapshot["errors"][0]["reason"], "install_path_is_wine_prefix")

    def test_snapshot_skips_unsupported_service(self):
        prefix = self._make_vortex_prefix()
        game_dir = self.tmp / "game"
        game_dir.mkdir()
        self._install_game(prefix, game_dir, service="steam", service_id="123")
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["games"], [])
        self.assertEqual(snapshot["errors"], [])

    def test_snapshot_missing_install_path(self):
        prefix = self._make_vortex_prefix()
        self._install_game(prefix, None)
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["games"], [])
        self.assertEqual(snapshot["errors"][0]["reason"], "missing_install_path")

    def test_snapshot_accepts_direct_layout_prefix(self):
        # Lutris WINEPREFIXes have drive_c directly (no pfx/).
        prefix = self.home / "Games" / "direct"
        (prefix / "drive_c" / "users").mkdir(parents=True)
        vortex = prefix / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        (prefix / "dosdevices").mkdir()
        (prefix / "dosdevices" / "z:").symlink_to(self.tmp)
        game_dir = self.tmp / "game"
        game_dir.mkdir()
        self._install_game(prefix, game_dir)
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(len(snapshot["games"]), 1)
        self.assertEqual(snapshot["games"][0]["windows_install_path"], "Z:\\game")

    def test_snapshot_missing_z_mapping(self):
        prefix = self.home / "Games" / "noz"
        (prefix / "drive_c" / "users").mkdir(parents=True)
        vortex = prefix / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        (prefix / "pfx").symlink_to(".")
        game_dir = self.tmp / "game"
        game_dir.mkdir()
        self._install_game(prefix, game_dir)
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["games"], [])
        self.assertEqual(snapshot["errors"][0]["reason"], "missing_z_mapping")

    def test_snapshot_unmappable_path(self):
        outside = Path(tempfile.mkdtemp(prefix="ovls-outside-"))
        self.addCleanup(shutil.rmtree, outside, True)
        prefix = self._make_vortex_prefix()
        self._install_game(prefix, outside)
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["games"], [])
        self.assertEqual(snapshot["errors"][0]["reason"], "unmappable_windows_path")

    def test_snapshot_conflict_between_installs(self):
        prefix = self._make_vortex_prefix()
        dir_a = self.tmp / "a"
        dir_b = self.tmp / "b"
        dir_a.mkdir()
        dir_b.mkdir()
        native = self.home / ".local" / "share" / "lutris"
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        _write_db(native / "pga.db", [(1, "Game", "g", "wine", None, str(dir_a), 1, "g1", "gog", "42")])
        _write_game(native, "g1", "game:\n  prefix: %s\n" % prefix)
        _write_db(flatpak / "pga.db", [(2, "Game", "g", "wine", None, str(dir_b), 1, "g2", "gog", "42")])
        _write_game(flatpak, "g2", "game:\n  prefix: %s\n" % prefix)
        conflicts = []
        games = lutris.list_lutris_games(conflicts=conflicts)
        self.assertEqual(games, [])
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["service"], "gog")
        self.assertEqual(conflicts[0]["lutris_id"], "42")
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["errors"][0]["reason"], "conflicting_install_path")

    def test_snapshot_without_lutris(self):
        prefix = self._make_vortex_prefix()
        snapshot = lutris.build_discovery_snapshot(prefix)
        self.assertEqual(snapshot["games"], [])
        self.assertEqual(snapshot["errors"], [])


class TestLutrisSnapshotExtensionIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ovls-ldisc-"))
        self.prefix = self.tmp / "compatdata"
        dosdevices = self.prefix / "pfx" / "dosdevices"
        dosdevices.mkdir(parents=True)
        self.zroot = self.tmp / "zroot"
        self.home = self.zroot / "home" / "deck"
        self.home.mkdir(parents=True)
        (dosdevices / "z:").symlink_to(self.zroot, target_is_directory=True)
        self.vortex = (
            self.prefix / "pfx" / "drive_c" / "users" / "steamuser"
            / "AppData" / "Roaming" / "Vortex"
        )
        (self.vortex / "plugins").mkdir(parents=True)
        self.ext_source = Path(__file__).resolve().parents[2] / "src" / "extension"
        self.target = self.vortex / "plugins" / "ovls-linux-support"
        # Isolate from the real Lutris configuration on the host, but keep an
        # explicitly passed install_dir working (used by refresh tests).
        self._real_find_installs = lutris.find_all_lutris_installs

        def _isolated(install_dir=None):
            if install_dir is not None:
                return self._real_find_installs(install_dir)
            return []

        self._lutris_patch = mock.patch("lutris.find_all_lutris_installs", side_effect=_isolated)
        self._lutris_patch.start()

    def tearDown(self):
        self._lutris_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_install_writes_lutris_discovery_snapshot(self):
        import extension_installer

        result = extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self.assertIn(result["status"], ("installed", "unchanged"))
        snap_path = self.target / "lutris-discovery.json"
        self.assertTrue(snap_path.is_file())
        data = json.loads(snap_path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["games"], [])
        self.assertIn("prefix_path", data)

    def test_remove_extension_removes_lutris_discovery(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        removed = extension_installer.remove_extension(str(self.prefix))
        self.assertIn("lutris-discovery.json", removed["removed_files"])
        self.assertFalse((self.target / "lutris-discovery.json").exists())

    def test_invalid_lutris_snapshot_type_reported(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        snap_path = self.target / "lutris-discovery.json"
        snap_path.unlink()
        snap_path.mkdir()
        result = extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self.assertEqual(result["status"], "invalid_managed_file")

    def test_refresh_lutris_snapshot_writes_file(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        snap_path = self.target / "lutris-discovery.json"
        snap_path.unlink()
        result = extension_installer.refresh_lutris_snapshot(str(self.prefix))
        self.assertEqual(result["status"], "written")
        self.assertTrue(snap_path.is_file())


    def test_refresh_lutris_snapshot_with_install_dir(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        snap_path = self.target / "lutris-discovery.json"
        snap_path.unlink()
        game_dir = self.zroot / "Games" / "Demo"
        game_dir.mkdir(parents=True)
        install = self.tmp / "lutris"
        (install / "games").mkdir(parents=True)
        connection = sqlite3.connect(str(install / "pga.db"))
        connection.executescript(GAMES_SCHEMA)
        connection.execute(
            "INSERT INTO games VALUES (1, 'Demo', 'demo', 'wine', NULL, ?, 1, 'demo-1', 'gog', '777')",
            (str(game_dir),),
        )
        connection.commit()
        connection.close()
        (install / "games" / "demo-1.yml").write_text(
            "game:\n  prefix: %s\n" % self.prefix, encoding="utf-8"
        )
        result = extension_installer.refresh_lutris_snapshot(
            str(self.prefix), install_dir=install
        )
        self.assertEqual(result["status"], "written")
        data = json.loads(snap_path.read_text(encoding="utf-8"))
        self.assertEqual(result["game_count"], len(data["games"]))
        self.assertEqual(len(data["games"]), 1)


class TestLutrisWatcher(LutrisTestCase):
    def test_log_and_lock_namespace(self):
        import heroic_watcher
        import lutris_watcher

        prefix = "/home/deck/Games/vortex"
        self.assertIn("refresh-lutris-discovery-", str(lutris_watcher.log_path(prefix)))
        self.assertIn("refresh-lutris-discovery-", str(lutris_watcher.lock_path(prefix)))
        self.assertNotEqual(lutris_watcher.log_path(prefix), heroic_watcher.log_path(prefix))

    def test_watch_refreshes_lutris_snapshot(self):
        import lutris_watcher

        with mock.patch.object(
            lutris_watcher.extension_installer,
            "refresh_lutris_snapshot",
            return_value={"status": "written"},
        ) as refresh, mock.patch.object(
            lutris_watcher.heroic_watcher, "vortex_running", return_value=True
        ):
            result = lutris_watcher.watch(
                "/home/deck/Games/vortex", max_iterations=1, interval=100
            )
        refresh.assert_called_once()
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["written"], 1)

    def test_status_stopped(self):
        import lutris_watcher

        result = lutris_watcher.status("/home/deck/Games/vortex")
        self.assertEqual(result["status"], "stopped")
        self.assertIn("refresh-lutris-discovery-", result["log"])


class TestLutrisCli(LutrisTestCase):
    def test_launcher_refreshes_lutris_snapshot_for_any_prefix(self):
        # Discovery data belongs to the prefix: a Steam-owned prefix gets the
        # same refresh as the Heroic snapshot, not only Lutris prefixes.
        import launcher

        prefix = Path("/steam/prefix")
        vexe = mock.Mock()
        vexe.is_file.return_value = True
        with mock.patch.object(launcher, "load_config", return_value={}), \
             mock.patch.object(launcher, "find_prefix", return_value=prefix), \
             mock.patch.object(launcher, "is_prefix", return_value=True), \
             mock.patch.object(launcher, "vortex_exe", return_value=vexe), \
             mock.patch.object(launcher.extension_installer, "refresh_heroic_snapshot", return_value={"status": "unchanged"}), \
             mock.patch.object(launcher.extension_installer, "refresh_lutris_snapshot", return_value={"status": "unchanged"}) as refresh_l, \
             mock.patch.object(launcher, "save_config"), \
             mock.patch("ovls._is_heroic_vortex_prefix", return_value=False), \
             mock.patch("ovls._is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(launcher, "_select_proton", return_value="/proton"), \
             mock.patch.object(launcher.proton, "spawn_vortex", return_value={"pid": 1, "command": "/proton"}), \
             mock.patch.object(launcher, "_start_watcher"), \
             mock.patch("builtins.print"):
            rc = launcher.run([])
        self.assertEqual(rc, 0)
        refresh_l.assert_called_once()

    def test_start_watcher_uses_lutris_command(self):
        import launcher

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(launcher.desktop, "state_home", return_value=Path(tmp)), \
             mock.patch.object(launcher.subprocess, "Popen") as popen:
            ok = launcher._start_watcher("/prefix", "refresh-lutris-discovery")
        self.assertTrue(ok)
        cmd = popen.call_args.args[0]
        self.assertIn("refresh-lutris-discovery", cmd)
        self.assertIn("/prefix", cmd)

    def test_cmd_refresh_lutris_discovery(self):
        import ovls

        args = mock.Mock(prefix=str(self.home / "prefix"), watch=False, interval=60)
        with mock.patch.object(
            ovls.extension_installer,
            "refresh_lutris_snapshot",
            return_value={"status": "written"},
        ) as refresh:
            rc = ovls.cmd_refresh_lutris_discovery(args)
        self.assertEqual(rc, 0)
        refresh.assert_called_once()

    def test_cmd_refresh_lutris_discovery_watch(self):
        import ovls

        args = mock.Mock(prefix=str(self.home / "prefix"), watch=True, interval=60)
        with mock.patch.object(
            ovls.lutris_watcher, "watch", return_value={"status": "stopped"}
        ) as watch:
            rc = ovls.cmd_refresh_lutris_discovery(args)
        self.assertEqual(rc, 0)
        watch.assert_called_once()


class TestLutrisNxm(unittest.TestCase):
    def _args(self, prefix="/lutris/prefix"):
        args = mock.Mock()
        args.prefix = prefix
        args.uri = "nxm://skyrimse/mods/1/files/2"
        args.vortex = None
        return args

    def test_running_vortex_handoff(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=True), \
             mock.patch.object(ovls, "_write_pending_nxm", return_value={"path": "/pending.json"}) as handoff, \
             mock.patch.object(ovls, "_spawn_lutris_vortex") as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        handoff.assert_called_once()
        spawn.assert_not_called()

    def test_closed_vortex_spawns_with_uri(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=False), \
             mock.patch.object(ovls, "_spawn_lutris_vortex", return_value={"pid": 1}) as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        self.assertIn("nxm://", str(spawn.call_args))

    def test_handoff_error_falls_back_to_direct(self):
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=True), \
             mock.patch.object(ovls, "_write_pending_nxm", side_effect=OSError("no userData")), \
             mock.patch.object(ovls, "_spawn_lutris_vortex", return_value={"pid": 2}) as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        spawn.assert_called_once()


class TestVortexUserdataDirs(LutrisTestCase):
    def test_direct_layout_fallback(self):
        prefix = self.home / "Games" / "vortex"
        userdata = prefix / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Vortex"
        userdata.mkdir(parents=True)
        dirs = ovls._find_vortex_userdata_dirs(prefix)
        self.assertEqual([Path(d).resolve() for d in dirs], [userdata.resolve()])

    def test_pfx_layout_preferred(self):
        prefix = self.home / "Games" / "vortex"
        (prefix / "pfx" / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Vortex").mkdir(parents=True)
        (prefix / "drive_c" / "users" / "other" / "AppData" / "Roaming" / "Vortex").mkdir(parents=True)
        dirs = ovls._find_vortex_userdata_dirs(prefix)
        self.assertEqual(len(dirs), 2)
        self.assertIn("pfx", dirs[0].parts)
        self.assertIn("steamuser", dirs[0].parts)


class TestPendingNxmCleanup(LutrisTestCase):
    def test_removes_pending_file_from_lutris_prefix(self):
        prefix = self.home / "Games" / "vortex"
        userdata = prefix / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Vortex"
        userdata.mkdir(parents=True)
        vortex_exe = prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
        vortex_exe.parent.mkdir(parents=True)
        vortex_exe.write_bytes(b"stub")
        (prefix / "pfx").symlink_to(".")
        pending = userdata / "ovls-pending-nxm.json"
        pending.write_text("{}", encoding="utf-8")

        removed = package._remove_pending_nxm_files(prefix)
        self.assertEqual([Path(p).resolve() for p in removed], [pending.resolve()])
        self.assertFalse(pending.exists())

    def test_removes_pending_file_with_explicit_prefix(self):
        prefix = self.home / "Games" / "vortex"
        userdata = prefix / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Vortex"
        userdata.mkdir(parents=True)
        pending = userdata / "ovls-pending-nxm.json"
        pending.write_text("{}", encoding="utf-8")
        removed = package._remove_pending_nxm_files(prefix)
        self.assertEqual([Path(p).resolve() for p in removed], [pending.resolve()])

    def test_watcher_files_are_owned(self):
        self.assertTrue(package._is_owned_watcher_file("refresh-lutris-discovery-abc.log"))
        self.assertTrue(package._is_owned_watcher_file("refresh-lutris-discovery-abc.lock"))
        self.assertTrue(package._is_owned_watcher_file("refresh-heroic-discovery-abc.log"))
        self.assertTrue(package._is_owned_watcher_file("refresh-epic-discovery-abc123.log"))
        self.assertTrue(package._is_owned_watcher_file("refresh-minigalaxy-discovery-abc123.lock"))
        self.assertFalse(package._is_owned_watcher_file("user-file.log"))


class TestLutrisSeparation(unittest.TestCase):
    def setUp(self):
        # Never wait for a real Lutris in unit tests; individual tests override.
        patcher = mock.patch("lutris_wait.wait_until_closed", return_value=True)
        self._wait = patcher.start()
        self.addCleanup(patcher.stop)

    def test_install_cancelled_when_lutris_running(self):
        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/lp")), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch("lutris_wait.wait_until_closed", return_value=False):
            result = package.install(package_root=Path("/tmp/pkg"), prefix="/tmp/lp")
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["prefix_kind"], "lutris")
        self.assertIn("Lutris was still open", result["message"])

    def test_uninstall_blocked_when_lutris_running(self):
        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/lp")), \
             mock.patch.object(package.extension_installer, "is_installed", return_value=True), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch("lutris_wait.wait_until_closed", return_value=False):
            result = package.uninstall(prefix="/tmp/lp")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["prefix_kind"], "lutris")
        self.assertIn("Lutris is still running", result["message"])

    def test_lutris_prefix_install_skips_steam_and_heroic(self):
        steam_called, heroic_called = [], []
        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/lp")), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch.object(steam_shortcuts, "wait_until_closed", return_value=False) as steam_wait, \
             mock.patch.object(package, "copy_tree", return_value={"status": "ok", "files": 1}), \
             mock.patch.object(package.installer, "install", return_value={"status": "ok", "extension": {"status": "ok"}}), \
             mock.patch.object(package.shortcuts, "install", return_value={"status": "ok"}), \
             mock.patch.object(package.desktop, "install_handler", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "integrate", side_effect=lambda *a, **k: steam_called.append(True)), \
             mock.patch.object(heroic_shortcuts, "integrate", side_effect=lambda *a, **k: heroic_called.append(True)):
            result = package.install(package_root=Path("/tmp/pkg"), prefix="/tmp/lp", dry_run=True)
        steam_wait.assert_not_called()
        self.assertEqual(result["prefix_kind"], "lutris")
        self.assertEqual(result["steam_shortcut"]["reason"], "managed_by_lutris")
        self.assertEqual(result["heroic_shortcut"]["reason"], "not_applicable")
        self.assertEqual(steam_called, [])
        self.assertEqual(heroic_called, [])

    def test_lutris_verify_skips_steam_and_heroic_shortcuts(self):
        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/lp")), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch.object(package, "load_steam_shortcut_appid", return_value=None), \
             mock.patch.object(package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(heroic_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(package.installer, "verify", return_value={"status": "ok"}), \
             mock.patch.object(package.extension_installer, "refresh_lutris_snapshot", return_value={"status": "unchanged"}) as refresh_l, \
             mock.patch.object(package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(package, "_read_text", return_value=str(package.installed_entry_point())), \
             mock.patch.object(package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = package.verify(prefix="/tmp/lp")
        self.assertEqual(result["prefix_kind"], "lutris")
        self.assertEqual(result["steam_shortcut"]["reason"], "managed_by_lutris")
        self.assertEqual(result["heroic_shortcut"]["reason"], "not_applicable")
        refresh_l.assert_called_once()

    def test_mixed_prefix_verify_keeps_steam_kind(self):
        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/lp")), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=123), \
             mock.patch.object(package, "load_steam_shortcut_appid", return_value=None), \
             mock.patch.object(package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "status", return_value={"status": "ok", "artwork": {"status": "ok"}}) as steam_status, \
             mock.patch.object(heroic_shortcuts, "status") as heroic_status, \
             mock.patch.object(package.installer, "verify", return_value={"status": "ok"}), \
             mock.patch.object(package.extension_installer, "refresh_lutris_snapshot", return_value={"status": "unchanged"}), \
             mock.patch.object(package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(package, "_read_text", return_value=str(package.installed_entry_point())), \
             mock.patch.object(package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = package.verify(prefix="/tmp/lp")
        self.assertEqual(result["prefix_kind"], "steam")
        steam_status.assert_called_once()
        heroic_status.assert_not_called()
        self.assertNotEqual(result["steam_shortcut"].get("reason"), "managed_by_lutris")

    def test_mixed_prefix_uninstall_restores_steam_and_lutris(self):
        with contextlib.ExitStack() as stack:
            enter = stack.enter_context
            enter(mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/lp")))
            enter(mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False))
            enter(mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True))
            enter(mock.patch.object(package.extension_installer, "is_installed", return_value=True))
            enter(mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=123))
            enter(mock.patch.object(package, "load_steam_shortcut_appid", return_value=None))
            steam_restore = enter(mock.patch.object(
                steam_shortcuts, "restore",
                return_value={"status": "ok", "restored": [], "unrestored": []},
            ))
            heroic_restore = enter(mock.patch.object(heroic_shortcuts, "restore"))
            lutris_wait = enter(mock.patch("lutris_wait.wait_until_closed", return_value=True))
            hook_restore = enter(mock.patch("lutris_hooks.restore", return_value={"status": "ok"}))
            shortcut_restore = enter(mock.patch("lutris_shortcuts.restore", return_value={"status": "ok"}))
            enter(mock.patch.object(package.installer, "uninstall", return_value={"status": "ok"}))
            enter(mock.patch.object(package.shortcuts, "remove", return_value={"status": "ok"}))
            enter(mock.patch.object(package, "remove_copy", return_value={"status": "ok"}))
            enter(mock.patch.object(package, "remove_user_logs", return_value={"status": "ok"}))
            enter(mock.patch.object(package, "remove_config", return_value=None))
            enter(mock.patch.object(package.desktop, "remove_mimeapps_backups", return_value=[]))
            enter(mock.patch.object(package, "_remove_update_cache_files", return_value=[]))
            enter(mock.patch.object(package, "_remove_owned_temp_files", return_value=[]))
            enter(mock.patch.object(steam_shortcuts, "cleanup_orphaned_temps", return_value=[]))
            enter(mock.patch.object(package, "_remove_owned_probe_files", return_value=[]))
            enter(mock.patch.object(package, "_remove_registry_backups", return_value=[]))
            enter(mock.patch.object(package, "remove_backups", return_value=[]))
            enter(mock.patch.object(package, "_remove_empty_dir", return_value=False))
            result = package.uninstall(prefix="/tmp/lp")
        lutris_wait.assert_called_once()
        hook_restore.assert_called_once()
        shortcut_restore.assert_called_once()
        steam_restore.assert_called_once()
        heroic_restore.assert_not_called()
        self.assertEqual(result["prefix_kind"], "steam")
        self.assertNotEqual(result["steam_restore"].get("reason"), "managed_by_lutris")

    def test_uninstall_blocked_when_lutris_restore_fails(self):
        with contextlib.ExitStack() as stack:
            enter = stack.enter_context
            enter(mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/lp")))
            enter(mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False))
            enter(mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True))
            enter(mock.patch.object(package.extension_installer, "is_installed", return_value=True))
            enter(mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None))
            enter(mock.patch("lutris_wait.wait_until_closed", return_value=True))
            enter(mock.patch("lutris_hooks.restore", return_value={"status": "ok"}))
            enter(mock.patch(
                "lutris_shortcuts.restore",
                return_value={"status": "attention_required", "reason": "invalid_baseline"},
            ))
            result = package.uninstall(prefix="/tmp/lp")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["prefix_kind"], "lutris")
        self.assertIn("Lutris integration could not be restored safely", result["message"])
        self.assertTrue(result["copy_kept"])

    def test_lutris_uninstall_skips_steam_and_heroic_restore(self):
        heroic_called = []
        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/lp")), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=True), \
             mock.patch.object(package.extension_installer, "is_installed", return_value=True), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch.object(steam_shortcuts, "restore") as steam_restore, \
             mock.patch.object(heroic_shortcuts, "restore", side_effect=lambda *a, **k: heroic_called.append(True) or {"status": "ok"}), \
             mock.patch.object(package.installer, "uninstall", return_value={"status": "ok"}), \
             mock.patch.object(package.shortcuts, "remove", return_value={"status": "ok"}), \
             mock.patch.object(package, "remove_copy", return_value={"status": "ok"}), \
             mock.patch.object(package, "remove_user_logs", return_value={"status": "ok"}), \
             mock.patch.object(package, "remove_config", return_value=None), \
             mock.patch.object(package.desktop, "remove_mimeapps_backups", return_value=[]), \
             mock.patch.object(package, "_remove_update_cache_files", return_value=[]), \
             mock.patch.object(package, "_remove_owned_temp_files", return_value=[]), \
             mock.patch.object(steam_shortcuts, "cleanup_orphaned_temps", return_value=[]), \
             mock.patch.object(package, "_remove_owned_probe_files", return_value=[]), \
             mock.patch.object(package, "_remove_registry_backups", return_value=[]), \
             mock.patch.object(package, "remove_backups", return_value=[]), \
             mock.patch.object(package, "_remove_empty_dir", return_value=False):
            result = package.uninstall(prefix="/tmp/lp")
        steam_restore.assert_not_called()
        self.assertEqual(heroic_called, [])
        self.assertEqual(result["prefix_kind"], "lutris")
        self.assertEqual(result["unrestored"], [])


if __name__ == "__main__":
    unittest.main()
