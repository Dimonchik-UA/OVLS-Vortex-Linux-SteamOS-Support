import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import bottles
import diagnostics


class BottlesTestCase(unittest.TestCase):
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

    def native_base(self):
        return self.home / ".local" / "share" / "bottles"

    def flatpak_base(self):
        return self.home / ".var" / "app" / "com.usebottles.bottles" / "data" / "bottles"

    def write_bottle(self, base, folder, text, placeholder_target=None):
        bottle_dir = Path(base) / "bottles" / folder
        bottle_dir.mkdir(parents=True, exist_ok=True)
        if placeholder_target is not None:
            (bottle_dir / "placeholder.yml").write_text(
                "Path: %s\n" % (placeholder_target,), encoding="utf-8"
            )
        config_dir = Path(placeholder_target) if placeholder_target else bottle_dir
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "bottle.yml").write_text(text, encoding="utf-8")
        return bottle_dir

    def write_umu_game(self, base, uuid, text):
        game_dir = Path(base) / "umu" / "games" / uuid
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "game.yml").write_text(text, encoding="utf-8")
        return game_dir


CLASSIC_BOTTLE = """\
Name: TestBottle
Runner: soda-9.0-1
Path: TestBottle
WorkingDir: ''
Parameters:
  dxvk: true
  sync: wine
Environment_Variables:
  FOO: bar
External_Programs:
  prog-uuid-1:
    name: Test Game
    path: C:\\Program Files\\TestGame\\game.exe
    executable: game.exe
    arguments: ''
    folder: C:\\Program Files\\TestGame
  prog-uuid-2:
    name: Host Tool
    path: /opt/hosttool/tool.exe
    executable: tool.exe
"""

UMU_GAME = """\
id: 11111111-2222-3333-4444-555555555555
name: Umu Game
executable: /games/UmuGame/run.exe
prefix:
  path: prefixes/11111111-2222-3333-4444-555555555555
  managed: true
proton: GE-Proton10-1
game_id: umu-default
store: gog
state: ready
arguments: []
working_directory: null
environment:
  FOO: bar
"""


class TestFindInstalls(BottlesTestCase):
    def test_native_and_flatpak(self):
        self.native_base().mkdir(parents=True)
        self.flatpak_base().mkdir(parents=True)

        installs = bottles.find_all_bottles_installs()
        self.assertEqual([i["type"] for i in installs], ["native", "flatpak"])
        native = installs[0]
        self.assertEqual(native["base_dir"], str(self.native_base()))
        self.assertEqual(native["bottles_dir"], str(self.native_base() / "bottles"))
        self.assertEqual(native["library_path"], str(self.native_base() / "library.yml"))
        self.assertEqual(native["umu_games_dir"], str(self.native_base() / "umu" / "games"))
        self.assertEqual(installs[1]["base_dir"], str(self.flatpak_base()))

    def test_absent(self):
        self.assertEqual(bottles.find_all_bottles_installs(), [])
        status = bottles.bottles_status()
        self.assertFalse(status["found"])
        self.assertEqual(status["bottle_count"], 0)
        self.assertEqual(status["game_count"], 0)
        self.assertEqual(status["errors"], [])

    def test_xdg_data_home_native_and_dedupe(self):
        xdg = self.tmp / "xdg"
        (xdg / "bottles").mkdir(parents=True)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg)}):
            installs = bottles.find_all_bottles_installs()
        self.assertEqual([i["type"] for i in installs], ["native"])
        self.assertEqual(installs[0]["base_dir"], str(xdg / "bottles"))

        # XDG pointing at the default location must not duplicate native.
        with mock.patch.dict(
            os.environ, {"XDG_DATA_HOME": str(self.home / ".local" / "share")}
        ):
            self.native_base().mkdir(parents=True)
            installs = bottles.find_all_bottles_installs()
        self.assertEqual([i["type"] for i in installs], ["native"])

    def test_explicit_base_dir(self):
        base = self.flatpak_base()
        base.mkdir(parents=True)
        installs = bottles.find_all_bottles_installs(base)
        self.assertEqual(len(installs), 1)
        self.assertEqual(installs[0]["type"], "flatpak")
        self.assertEqual(bottles.find_all_bottles_installs(base / "missing"), [])


class TestClassicBottles(BottlesTestCase):
    def install(self):
        base = self.native_base()
        base.mkdir(parents=True)
        return bottles.find_all_bottles_installs()[0]

    def test_list_bottles_and_programs(self):
        install = self.install()
        self.write_bottle(self.native_base(), "TestBottle", CLASSIC_BOTTLE)

        errors = []
        found = bottles.list_bottles(install, errors)
        self.assertEqual(errors, [])
        self.assertEqual(len(found), 1)
        bottle = found[0]
        self.assertEqual(bottle["name"], "TestBottle")
        self.assertEqual(bottle["runner"], "soda-9.0-1")
        expected_path = str(self.native_base() / "bottles" / "TestBottle")
        self.assertEqual(bottle["bottle_path"], expected_path)
        self.assertFalse(bottle["custom_path"])

        self.assertEqual(len(bottle["programs"]), 2)
        game = bottle["programs"][0]
        self.assertEqual(game["id"], "prog-uuid-1")
        self.assertEqual(game["name"], "Test Game")
        self.assertEqual(game["path"], "C:\\Program Files\\TestGame\\game.exe")
        self.assertEqual(
            game["executable_path"],
            str(Path(expected_path) / "drive_c" / "Program Files" / "TestGame" / "game.exe"),
        )
        self.assertEqual(game["prefix_path"], expected_path)
        self.assertEqual(game["runner"], "soda-9.0-1")
        self.assertEqual(game["source"], "bottle")

        host_tool = bottle["programs"][1]
        self.assertEqual(host_tool["executable_path"], "/opt/hosttool/tool.exe")

    def test_placeholder_custom_path_bottle(self):
        install = self.install()
        target = self.tmp / "custom" / "MyBottle"
        self.write_bottle(
            self.native_base(), "MyBottle", CLASSIC_BOTTLE, placeholder_target=str(target)
        )

        found = bottles.list_bottles(install)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["bottle_path"], str(target))
        self.assertTrue(found[0]["custom_path"])
        self.assertEqual(
            found[0]["programs"][0]["executable_path"],
            str(target / "drive_c" / "Program Files" / "TestGame" / "game.exe"),
        )

    def test_steam_environment_bottle_path(self):
        install = self.install()
        text = CLASSIC_BOTTLE + "Environment: Steam\nCompatData: '1234'\n"
        # Environment/CompatData are bottle-level keys; append after blank-safe place.
        self.write_bottle(self.native_base(), "SteamBottle", text)

        found = bottles.list_bottles(install)
        self.assertEqual(len(found), 1)
        self.assertEqual(
            found[0]["bottle_path"], str(self.native_base() / "steam" / "1234")
        )

    def test_broken_bottle_skipped_with_error(self):
        install = self.install()
        self.write_bottle(self.native_base(), "Good", CLASSIC_BOTTLE)
        broken_dir = self.write_bottle(self.native_base(), "Broken", CLASSIC_BOTTLE)
        (broken_dir / "bottle.yml").unlink()
        (broken_dir / "bottle.yml").write_text("", encoding="utf-8")

        errors = []
        found = bottles.list_bottles(install, errors)
        self.assertEqual([b["name"] for b in found], ["TestBottle"])


class TestUmuGames(BottlesTestCase):
    def test_list_umu_games(self):
        base = self.native_base()
        base.mkdir(parents=True)
        install = bottles.find_all_bottles_installs()[0]
        self.write_umu_game(base, "11111111-2222-3333-4444-555555555555", UMU_GAME)

        errors = []
        games = bottles.list_umu_games(install, errors)
        self.assertEqual(errors, [])
        self.assertEqual(len(games), 1)
        game = games[0]
        self.assertEqual(game["id"], "11111111-2222-3333-4444-555555555555")
        self.assertEqual(game["name"], "Umu Game")
        self.assertEqual(game["executable"], "/games/UmuGame/run.exe")
        self.assertEqual(game["install_dir"], "/games/UmuGame")
        self.assertEqual(
            game["prefix_path"],
            str(base / "umu" / "prefixes" / "11111111-2222-3333-4444-555555555555"),
        )
        self.assertTrue(game["prefix_managed"])
        self.assertEqual(game["proton"], "GE-Proton10-1")
        self.assertEqual(game["runner"], "GE-Proton10-1")
        self.assertEqual(game["game_id"], "umu-default")
        self.assertEqual(game["store"], "gog")
        self.assertEqual(game["state"], "ready")
        self.assertEqual(game["environment"], {"FOO": "bar"})
        self.assertEqual(game["source"], "umu")

    def test_folded_executable_preserves_prefix_and_fields(self):
        base = self.native_base()
        base.mkdir(parents=True)
        install = bottles.find_all_bottles_installs()[0]
        uuid = "11111111-2222-3333-4444-555555555555"
        exe_dir = self.tmp / "Games" / "UmuGame" / "Program Files"
        exe_dir.mkdir(parents=True)
        text = (
            "id: %s\nname: Umu Game\n"
            "executable: %s/Program\n"
            "  Files/run.exe\n"
            "prefix:\n  path: prefixes/%s\n  managed: true\n"
            "proton: GE-Proton10-1\ngame_id: umu-default\nstore: gog\nstate: ready\n"
            "arguments: []\nworking_directory: null\nenvironment: {}\n"
            % (uuid, self.tmp / "Games" / "UmuGame", uuid)
        )
        self.write_umu_game(base, uuid, text)

        games = bottles.list_umu_games(install)
        self.assertEqual(len(games), 1)
        game = games[0]
        self.assertEqual(game["executable"], str(exe_dir / "run.exe"))
        self.assertEqual(game["install_dir"], str(exe_dir))
        self.assertEqual(
            game["prefix_path"], str(base / "umu" / "prefixes" / uuid)
        )
        self.assertEqual(game["proton"], "GE-Proton10-1")
        self.assertEqual(game["state"], "ready")
        self.assertEqual(game["store"], "gog")

    def test_custom_prefix_absolute(self):
        base = self.native_base()
        base.mkdir(parents=True)
        install = bottles.find_all_bottles_installs()[0]
        text = UMU_GAME.replace(
            "  path: prefixes/11111111-2222-3333-4444-555555555555\n  managed: true",
            "  path: /custom/prefix\n  managed: false",
        )
        self.write_umu_game(base, "11111111-2222-3333-4444-555555555555", text)

        games = bottles.list_umu_games(install)
        self.assertEqual(games[0]["prefix_path"], "/custom/prefix")
        self.assertFalse(games[0]["prefix_managed"])

    def test_broken_game_skipped_other_kept(self):
        base = self.native_base()
        base.mkdir(parents=True)
        install = bottles.find_all_bottles_installs()[0]
        self.write_umu_game(base, "11111111-2222-3333-4444-555555555555", UMU_GAME)
        broken = self.write_umu_game(
            base, "22222222-3333-4444-5555-666666666666", UMU_GAME
        )
        (broken / "game.yml").write_text("- just\n- a\n- list\n", encoding="utf-8")

        errors = []
        games = bottles.list_umu_games(install, errors)
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["name"], "Umu Game")


class TestLibraryAndStatus(BottlesTestCase):
    def test_library_entries(self):
        base = self.native_base()
        base.mkdir(parents=True)
        (base / "library.yml").write_text(
            "lib-uuid-1:\n"
            "  id: prog-uuid-1\n"
            "  name: Test Game\n"
            "  source: bottle\n"
            "  store: none\n"
            "lib-uuid-2:\n"
            "  id: umu:11111111-2222-3333-4444-555555555555\n"
            "  name: Umu Game\n"
            "  source: umu\n"
            "  source_id: 11111111-2222-3333-4444-555555555555\n"
            "  store: gog\n"
            "  thumbnail: umu-grid:abc.png\n",
            encoding="utf-8",
        )
        install = bottles.find_all_bottles_installs()[0]
        entries = bottles.list_library_entries(install)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["id"], "prog-uuid-1")
        self.assertEqual(entries[0]["source"], "bottle")
        self.assertEqual(entries[1]["source"], "umu")
        self.assertEqual(entries[1]["store"], "gog")
        self.assertEqual(
            entries[1]["source_id"], "11111111-2222-3333-4444-555555555555"
        )

    def test_status_aggregates(self):
        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        self.write_umu_game(base, "11111111-2222-3333-4444-555555555555", UMU_GAME)
        (base / "library.yml").write_text(
            "lib-uuid-1:\n  id: prog-uuid-1\n  name: Test Game\n  source: bottle\n",
            encoding="utf-8",
        )

        status = bottles.bottles_status()
        self.assertTrue(status["found"])
        self.assertEqual(status["type"], "native")
        self.assertEqual(status["bottle_count"], 1)
        self.assertEqual(status["game_count"], 3)
        self.assertEqual(status["umu_game_count"], 1)
        self.assertEqual(status["library_count"], 1)
        self.assertEqual(status["errors"], [])
        self.assertEqual(status["installations"][0]["program_count"], 2)

    def test_list_games_combined(self):
        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        self.write_umu_game(base, "11111111-2222-3333-4444-555555555555", UMU_GAME)
        install = bottles.find_all_bottles_installs()[0]

        games = bottles.list_games(install)
        self.assertEqual(len(games), 3)
        self.assertEqual([g["source"] for g in games], ["bottle", "bottle", "umu"])

    def test_diagnostics_includes_bottles(self):
        self.native_base().mkdir(parents=True)
        result = diagnostics.collect_all(steam_root=False)
        self.assertIn("bottles", result)
        self.assertTrue(result["bottles"]["found"])
        self.assertEqual(result["bottles"]["type"], "native")


class TestYamlSubset(unittest.TestCase):
    def test_folded_plain_scalar_preserves_following_fields(self):
        tokens = bottles._yaml_tokens(
            "executable: /home/deck/.var/app/com.usebottles.bottles/data/bottles/"
            "umu/prefixes/abc/drive_c/Program\n"
            "  Files/Vortex/Vortex.exe\n"
            "prefix:\n"
            "  path: prefixes/abc\n"
            "  managed: true\n"
            "proton: GE-Proton10-1\n"
            "state: ready\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertEqual(
            parsed["executable"],
            "/home/deck/.var/app/com.usebottles.bottles/data/bottles/"
            "umu/prefixes/abc/drive_c/Program Files/Vortex/Vortex.exe",
        )
        self.assertEqual(parsed["prefix"], {"path": "prefixes/abc", "managed": True})
        self.assertEqual(parsed["proton"], "GE-Proton10-1")
        self.assertEqual(parsed["state"], "ready")

    def test_folded_plain_scalar_in_list(self):
        tokens = bottles._yaml_tokens(
            "args:\n"
            "  - /very/long/path/Program\n"
            "    Files/game.exe\n"
            "  - --flag\n"
            "next: 1\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertEqual(parsed["args"], ["/very/long/path/Program Files/game.exe", "--flag"])
        self.assertEqual(parsed["next"], 1)

    def test_folded_plain_scalar_multiple_continuations(self):
        tokens = bottles._yaml_tokens(
            "path: /very/long/path/Program\n"
            "  Files/Vortex/Vortex.exe\n"
            "  --flag\n"
            "next: 2\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertEqual(parsed["path"], "/very/long/path/Program Files/Vortex/Vortex.exe --flag")
        self.assertEqual(parsed["next"], 2)

    def test_folded_nested_mapping_scalar(self):
        tokens = bottles._yaml_tokens(
            "prefix:\n"
            "  path: /very/long/prefixes/abc/drive_c/Program\n"
            "    Files/Vortex\n"
            "  managed: true\n"
            "proton: GE-Proton10-1\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertEqual(
            parsed["prefix"]["path"],
            "/very/long/prefixes/abc/drive_c/Program Files/Vortex",
        )
        self.assertEqual(parsed["prefix"]["managed"], True)
        self.assertEqual(parsed["proton"], "GE-Proton10-1")

    def test_folded_quoted_and_flow_preserve_following_fields(self):
        tokens = bottles._yaml_tokens(
            "name: 'a: b word word word word word word word word word\n"
            "  word more'\n"
            "flow: [one,\n"
            "  two]\n"
            "next: 1\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertTrue(parsed["name"].startswith("a: b word"), parsed["name"])
        self.assertTrue(parsed["name"].endswith("word more"), parsed["name"])
        self.assertEqual(parsed["flow"], ["one", "two"])
        self.assertEqual(parsed["next"], 1)

    def test_block_scalar_in_list_preserves_following_fields(self):
        tokens = bottles._yaml_tokens(
            "args:\n"
            "  - |\n"
            "    hello\n"
            "    world\n"
            "  - next\n"
            "nextkey: 1\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertEqual(parsed["args"], [None, "next"])
        self.assertEqual(parsed["nextkey"], 1)

    def test_list_of_dicts_preserves_following_fields(self):
        tokens = bottles._yaml_tokens(
            "Registry_Rules:\n"
            "  - name: My Rule\n"
            "    keys: something\n"
            "Runner: soda-9.0-1\n"
            "WorkingDir: /x\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertEqual(parsed["Runner"], "soda-9.0-1")
        self.assertEqual(parsed["WorkingDir"], "/x")

    def test_double_quoted_escapes_and_inline_comment(self):
        tokens = bottles._yaml_tokens(
            'path: "C:\\\\Program Files\\\\game.exe"\n'
            "nested: # comment only\n"
            "  inner: 1\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertEqual(parsed["path"], "C:\\Program Files\\game.exe")
        self.assertEqual(parsed["nested"], {"inner": 1})

    def test_parse_block_via_tokens(self):
        tokens = bottles._yaml_tokens(
            "a: 1\nb:\n  c: true\n  d:\n    - x\n    - 'y: z'\nlist: [one, two]\nempty: ''\n"
        )
        parsed, _pos = bottles._parse_yaml_block(tokens, 0, 0)
        self.assertEqual(parsed["a"], 1)
        self.assertEqual(parsed["b"]["c"], True)
        self.assertEqual(parsed["b"]["d"], ["x", "y: z"])
        self.assertEqual(parsed["list"], ["one", "two"])
        self.assertEqual(parsed["empty"], "")


def _make_vortex_markers(root, layout="pfx"):
    root = Path(root)
    wine_root = root / "pfx" if layout == "pfx" else root
    (wine_root / "drive_c" / "users" / "steamuser").mkdir(parents=True, exist_ok=True)
    exe = wine_root / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("", encoding="utf-8")
    return exe


class TestVortexPrefixes(BottlesTestCase):
    def test_find_prefixes_classic_direct_and_umu_pfx(self):
        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        bottle_path = base / "bottles" / "TestBottle"
        _make_vortex_markers(bottle_path, layout="direct")
        umu_uuid = "11111111-2222-3333-4444-555555555555"
        self.write_umu_game(base, umu_uuid, UMU_GAME)
        umu_prefix = base / "umu" / "prefixes" / umu_uuid
        _make_vortex_markers(umu_prefix, layout="pfx")

        found = bottles.find_vortex_prefixes()
        self.assertEqual(
            [str(Path(p).resolve()) for p in found],
            [str(bottle_path.resolve()), str(umu_prefix.resolve())],
        )

    def test_find_prefixes_absent_and_no_vortex(self):
        self.assertEqual(bottles.find_vortex_prefixes(), [])
        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        self.assertEqual(bottles.find_vortex_prefixes(), [])

    def test_vortex_prefix_info_classic_and_umu(self):
        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        bottle_path = base / "bottles" / "TestBottle"
        _make_vortex_markers(bottle_path, layout="direct")
        umu_uuid = "11111111-2222-3333-4444-555555555555"
        self.write_umu_game(base, umu_uuid, UMU_GAME)
        umu_prefix = base / "umu" / "prefixes" / umu_uuid
        _make_vortex_markers(umu_prefix, layout="pfx")

        classic = bottles.vortex_prefix_info(str(bottle_path))
        self.assertIsNotNone(classic)
        self.assertEqual(classic["matches"][0]["kind"], "classic")
        self.assertEqual(classic["matches"][0]["bottle_name"], "TestBottle")
        self.assertEqual(classic["runners"], ["soda-9.0-1"])
        self.assertEqual(bottles.runner_display_name(str(bottle_path)), "soda-9.0-1")

        umu = bottles.vortex_prefix_info(str(umu_prefix))
        self.assertIsNotNone(umu)
        self.assertEqual(umu["matches"][0]["kind"], "umu")
        self.assertEqual(umu["matches"][0]["umu_id"], umu_uuid)
        self.assertEqual(umu["matches"][0]["runner"], "GE-Proton10-1")
        self.assertEqual(bottles.runner_display_name(str(umu_prefix)), "GE-Proton10-1")

    def test_umu_unversioned_proton_resolves_installed_version(self):
        base = self.native_base()
        base.mkdir(parents=True)
        umu_uuid = "11111111-2222-3333-4444-555555555555"
        self.write_umu_game(base, umu_uuid, UMU_GAME.replace("GE-Proton10-1", "GE-Proton"))
        umu_prefix = base / "umu" / "prefixes" / umu_uuid
        _make_vortex_markers(umu_prefix, layout="pfx")
        for dirname in ("ge-proton10-1", "ge-proton11-12"):
            (base / "runners" / dirname).mkdir(parents=True)

        info = bottles.vortex_prefix_info(str(umu_prefix))
        self.assertEqual(info["matches"][0]["runner"], "GE-Proton")
        self.assertEqual(info["runners"], ["GE-Proton11-12"])
        self.assertEqual(bottles.runner_display_name(str(umu_prefix)), "GE-Proton11-12")

    def test_runner_command_classic_native(self):
        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        bottle_path = base / "bottles" / "TestBottle"
        exe = _make_vortex_markers(bottle_path, layout="direct")

        cmd, env = bottles.runner_command(str(bottle_path), arguments=["--disable-gpu"])
        self.assertEqual(
            cmd,
            ["bottles-cli", "run", "-b", "TestBottle", "-e", str(exe), "--", "--disable-gpu"],
        )
        self.assertIn("PATH", env)

    def test_runner_command_classic_flatpak(self):
        base = self.flatpak_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        bottle_path = base / "bottles" / "TestBottle"
        exe = _make_vortex_markers(bottle_path, layout="direct")

        cmd, _env = bottles.runner_command(str(bottle_path))
        self.assertEqual(
            cmd[:5],
            ["flatpak", "run", "--command=bottles-cli", "--file-forwarding", "com.usebottles.bottles"],
        )
        self.assertEqual(cmd[5:], ["run", "-b", "TestBottle", "-e", str(exe)])

    def test_runner_command_umu_flatpak_with_args(self):
        base = self.flatpak_base()
        base.mkdir(parents=True)
        umu_uuid = "11111111-2222-3333-4444-555555555555"
        self.write_umu_game(base, umu_uuid, UMU_GAME)
        umu_prefix = base / "umu" / "prefixes" / umu_uuid
        _make_vortex_markers(umu_prefix, layout="pfx")

        cmd, _env = bottles.runner_command(
            str(umu_prefix), arguments=["--disable-gpu", "-d", "nxm://x/1"]
        )
        self.assertEqual(
            cmd,
            [
                "flatpak", "run", "--command=bottles-cli", "com.usebottles.bottles",
                "umu", "run", "--game", umu_uuid,
                "--arg=--disable-gpu", "--arg=-d", "--arg=nxm://x/1",
            ],
        )

    def test_runner_command_unknown_prefix_raises(self):
        with self.assertRaises(ValueError):
            bottles.runner_command(str(self.tmp / "nowhere"))

    def test_detect_candidates_and_kind(self):
        import package

        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        bottle_path = base / "bottles" / "TestBottle"
        _make_vortex_markers(bottle_path, layout="direct")

        candidates = package.detect_prefix_candidates()
        self.assertIn(str(bottle_path.resolve()), [str(c) for c in candidates])
        self.assertEqual(package._prefix_kind(str(bottle_path)), "bottles")
        self.assertTrue(package._is_bottles_vortex_prefix(str(bottle_path)))

    def test_is_vortex_prefix_direct_layout(self):
        # The Proton-layout rule stays pfx-only; a direct Bottles bottle is
        # accepted through package.is_prefix because Bottles owns it.
        import launcher
        import package
        import steam

        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        bottle_path = base / "bottles" / "TestBottle"
        exe = _make_vortex_markers(bottle_path, layout="direct")
        self.assertFalse(steam.is_vortex_prefix(str(bottle_path)))
        self.assertTrue(package.is_prefix(str(bottle_path)))
        self.assertEqual(launcher.vortex_exe(str(bottle_path)), exe)


class TestDiscoverySnapshot(BottlesTestCase):
    def z_prefix(self):
        prefix = self.tmp / "vprefix"
        _make_vortex_markers(prefix, layout="pfx")
        dosdevices = prefix / "pfx" / "dosdevices"
        dosdevices.mkdir(parents=True, exist_ok=True)
        link = dosdevices / "z:"
        if not link.exists():
            link.symlink_to(self.tmp, target_is_directory=True)
        return str(prefix)

    def write_umu(self, base, uuid, *, store, game_id, exe_parent):
        text = (
            "id: %s\nname: Umu Game\nexecutable: %s/run.exe\n"
            "prefix:\n  path: prefixes/%s\n  managed: true\n"
            "proton: GE-Proton10-1\ngame_id: '%s'\nstore: %s\nstate: ready\n"
            "arguments: []\nworking_directory: null\nenvironment: {}\n"
            % (uuid, exe_parent, uuid, game_id, store)
        )
        return self.write_umu_game(base, uuid, text)

    def test_umu_gog_entry(self):
        base = self.native_base()
        base.mkdir(parents=True)
        game_dir = self.tmp / "Games" / "UmuGame"
        game_dir.mkdir(parents=True)
        self.write_umu(
            base,
            "11111111-2222-3333-4444-555555555555",
            store="gog",
            game_id="12345",
            exe_parent=game_dir,
        )

        snapshot = bottles.build_discovery_snapshot(self.z_prefix())
        self.assertEqual(len(snapshot["games"]), 1)
        entry = snapshot["games"][0]
        self.assertEqual(entry["store"], "gog")
        self.assertEqual(entry["bottles_id"], "12345")
        self.assertEqual(entry["bottles_source"], "umu")
        self.assertEqual(entry["linux_install_path"], str(game_dir.resolve()))
        self.assertEqual(entry["windows_install_path"], "Z:\\Games\\UmuGame")

    def test_classic_none_entry(self):
        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        folder = base / "bottles" / "TestBottle" / "drive_c" / "Program Files" / "TestGame"
        folder.mkdir(parents=True)

        snapshot = bottles.build_discovery_snapshot(self.z_prefix())
        entry = [g for g in snapshot["games"] if g["bottles_id"] == "prog-uuid-1"][0]
        self.assertEqual(entry["service"], "none")
        self.assertNotIn("store", entry)
        self.assertEqual(entry["bottles_source"], "bottle")
        self.assertTrue(entry["windows_install_path"].endswith("TestGame"))

    def _write_classic_store_bottle(self, base):
        bottle_dir = self.write_bottle(
            base,
            "StoreBottle",
            "Name: StoreBottle\nRunner: soda-9.0-1\nPath: StoreBottle\n"
            "Environment: Application\nExternal_Programs: {}\n",
        )
        drive_c = bottle_dir / "drive_c"
        # Epic game inside the bottle (legacy .item manifest).
        limbo_dir = drive_c / "Program Files" / "Epic Games" / "Limbo"
        limbo_dir.mkdir(parents=True)
        manifests = (
            drive_c / "ProgramData" / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        )
        manifests.mkdir(parents=True)
        (manifests / "ABCDEF.item").write_text(
            json.dumps({
                "AppName": "Hazelnut", "DisplayName": "Limbo",
                "CatalogNamespace": "92053006068e4aa9b1ad413f72090f5e",
                "CatalogItemId": "9354cd92a21f42a186b73c984290c942",
                "InstallLocation": "C:\\Program Files\\Epic Games\\Limbo",
                "LaunchExecutable": "LimboLauncher.exe",
                "bIsIncompleteInstall": False,
            }),
            encoding="utf-8",
        )
        (manifests / "INCOMPLETE.item").write_text(
            json.dumps({
                "AppName": "IncompleteApp", "DisplayName": "Incomplete",
                "CatalogNamespace": "ns", "CatalogItemId": "item",
                "InstallLocation": "C:\\Program Files\\Epic Games\\Limbo",
                "LaunchExecutable": "LimboLauncher.exe",
                "bIsIncompleteInstall": True,
            }),
            encoding="utf-8",
        )
        # GOG game inside the bottle (Galaxy registry in system.reg).
        rustwater_dir = drive_c / "Games" / "Rustwater"
        rustwater_dir.mkdir(parents=True)
        (bottle_dir / "system.reg").write_text(
            "WINE REGISTRY Version 2\n"
            "[Software\\\\Wow6432Node\\\\GOG.com\\\\Games\\\\rustwater] 123\n"
            '"gameID"="1746915002"\n'
            '"path"="C:\\\\Games\\\\Rustwater"\n'
            '"startMenu"="Rustwater Demo"\n'
            "[Software\\\\Wow6432Node\\\\GOG.com\\\\Games\\\\ovls-1746915002] 124\n"
            '"gameID"="1746915002"\n'
            '"path"="Z:\\\\Managed\\\\Rustwater"\n'
            '"ovlsManaged"="1"\n',
            encoding="utf-8",
        )
        # Steam client inside the bottle (appmanifest).
        steamapps = drive_c / "Program Files (x86)" / "Steam" / "steamapps"
        (steamapps / "common" / "Team Fortress 2").mkdir(parents=True)
        (steamapps / "appmanifest_440.acf").write_text(
            '"AppState"\n{\n"appid" "440"\n"name" "Team Fortress 2"\n'
            '"installdir" "Team Fortress 2"\n}\n',
            encoding="utf-8",
        )
        (steamapps / "appmanifest_999.acf").write_text(
            '"AppState"\n{\n"appid" "999"\n"name" "Escapes Common"\n'
            '"installdir" "../outside"\n}\n',
            encoding="utf-8",
        )
        dosdevices = bottle_dir / "dosdevices"
        dosdevices.mkdir(parents=True, exist_ok=True)
        (dosdevices / "c:").symlink_to("../drive_c", target_is_directory=True)
        return bottle_dir

    def test_classic_bottle_store_games_in_snapshot(self):
        base = self.native_base()
        base.mkdir(parents=True)
        self._write_classic_store_bottle(base)

        snapshot = bottles.build_discovery_snapshot(self.z_prefix())
        by_service = {g["service"]: g for g in snapshot["games"]}
        self.assertEqual(by_service["egs"]["store"], "epic")
        self.assertEqual(by_service["egs"]["bottles_id"], "Hazelnut")
        self.assertEqual(by_service["egs"]["bottles_source"], "bottle_store")
        self.assertTrue(by_service["egs"]["windows_install_path"].endswith("Epic Games\\Limbo"))
        self.assertEqual(by_service["gog"]["bottles_id"], "1746915002")
        self.assertEqual(by_service["gog"]["title"], "Rustwater Demo")
        self.assertEqual(by_service["steam"]["bottles_id"], "440")
        self.assertEqual(by_service["steam"]["title"], "Team Fortress 2")
        self.assertEqual(by_service["steam"]["bottles_source"], "bottle_store")
        # The OVLS-managed duplicate GOG section is not a Galaxy record
        # and the escaping Steam InstallDir is rejected.
        self.assertEqual(
            [g["bottles_id"] for g in snapshot["games"] if g["service"] == "gog"],
            ["1746915002"],
        )
        self.assertEqual(
            [g["bottles_id"] for g in snapshot["games"] if g["service"] == "steam"],
            ["440"],
        )

    def test_epic_bottle_game_without_catalog_ids(self):
        base = self.native_base()
        base.mkdir(parents=True)
        bottle_dir = self._write_classic_store_bottle(base)
        manifests = (
            bottle_dir / "drive_c" / "ProgramData" / "Epic"
            / "EpicGamesLauncher" / "Data" / "Manifests"
        )
        (bottle_dir / "drive_c" / "Games" / "NoCat").mkdir(parents=True)
        (manifests / "NOCAT.item").write_text(
            json.dumps({
                "AppName": "NoCatApp", "DisplayName": "No Catalog Game",
                "InstallLocation": "C:\\Games\\NoCat",
                "LaunchExecutable": "NoCat.exe",
                "bIsIncompleteInstall": False,
            }),
            encoding="utf-8",
        )

        snapshot = bottles.build_discovery_snapshot(self.z_prefix())
        epic_ids = sorted(
            g["bottles_id"] for g in snapshot["games"] if g["service"] == "egs"
        )
        self.assertEqual(epic_ids, ["Hazelnut", "NoCatApp"])

    def test_host_path_c_fallback_without_dosdevices(self):
        bottle = self.tmp / "NoLinks"
        (bottle / "drive_c" / "Games" / "X").mkdir(parents=True)
        self.assertEqual(
            bottles._host_path_in_bottle(bottle, "C:\\Games\\X"),
            str(bottle / "drive_c" / "Games" / "X"),
        )
        self.assertIsNone(bottles._host_path_in_bottle(bottle, "C:\\..\\outside"))
        self.assertIsNone(bottles._host_path_in_bottle(bottle, "D:\\Games\\X"))

    def test_umu_bottle_epic_store_game_in_snapshot(self):
        base = self.native_base()
        base.mkdir(parents=True)
        uuid = "11111111-2222-3333-4444-555555555555"
        game_dir = self.tmp / "Games" / "UmuGame"
        game_dir.mkdir(parents=True)
        self.write_umu(base, uuid, store="none", game_id="umu-default", exe_parent=game_dir)
        prefix_dir = base / "umu" / "prefixes" / uuid
        limbo_dir = prefix_dir / "drive_c" / "Program Files" / "Epic Games" / "Limbo"
        limbo_dir.mkdir(parents=True)
        manifests = (
            prefix_dir / "drive_c" / "ProgramData" / "Epic"
            / "EpicGamesLauncher" / "Data" / "Manifests"
        )
        manifests.mkdir(parents=True)
        (manifests / "ABCDEF.item").write_text(
            json.dumps({
                "AppName": "Hazelnut", "DisplayName": "Limbo",
                "CatalogNamespace": "92053006068e4aa9b1ad413f72090f5e",
                "CatalogItemId": "9354cd92a21f42a186b73c984290c942",
                "InstallLocation": "C:\\Program Files\\Epic Games\\Limbo",
                "LaunchExecutable": "LimboLauncher.exe",
                "bIsIncompleteInstall": False,
            }),
            encoding="utf-8",
        )
        dosdevices = prefix_dir / "dosdevices"
        dosdevices.mkdir(parents=True, exist_ok=True)
        (dosdevices / "c:").symlink_to("../drive_c", target_is_directory=True)

        snapshot = bottles.build_discovery_snapshot(self.z_prefix())
        epic_entries = [g for g in snapshot["games"] if g["service"] == "egs"]
        self.assertEqual(len(epic_entries), 1)
        self.assertEqual(epic_entries[0]["bottles_source"], "bottle_store")
        self.assertEqual(epic_entries[0]["title"], "Limbo")

    def test_conflicting_store_paths_skipped(self):
        native = self.native_base()
        native.mkdir(parents=True)
        flatpak = self.flatpak_base()
        flatpak.mkdir(parents=True)
        dir_a = self.tmp / "Games" / "A"
        dir_b = self.tmp / "Games" / "B"
        dir_a.mkdir(parents=True)
        dir_b.mkdir(parents=True)
        self.write_umu(native, "11111111-2222-3333-4444-555555555555", store="gog", game_id="777", exe_parent=dir_a)
        self.write_umu(flatpak, "22222222-3333-4444-5555-666666666666", store="gog", game_id="777", exe_parent=dir_b)

        snapshot = bottles.build_discovery_snapshot(self.z_prefix())
        self.assertEqual([g for g in snapshot["games"] if g["bottles_id"] == "777"], [])
        conflicts = [e for e in snapshot["errors"] if e["reason"] == "conflicting_install_path"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["bottles_id"], "777")

    def test_invalid_missing_and_unsupported(self):
        base = self.native_base()
        base.mkdir(parents=True)
        game_dir = self.tmp / "Games" / "UmuGame"
        game_dir.mkdir(parents=True)
        self.write_umu(base, "11111111-2222-3333-4444-555555555555", store="gog", game_id="bad/id", exe_parent=game_dir)
        self.write_umu(
            base,
            "22222222-3333-4444-5555-666666666666",
            store="none",
            game_id="umu-default",
            exe_parent=self.tmp / "Games" / "Missing",
        )
        self.write_umu(base, "33333333-4444-5555-6666-777777777777", store="steam", game_id="440", exe_parent=game_dir)

        snapshot = bottles.build_discovery_snapshot(self.z_prefix())
        self.assertEqual(snapshot["games"], [])
        reasons = [e["reason"] for e in snapshot["errors"]]
        self.assertIn("invalid_store_id", reasons)
        self.assertIn("install_path_missing", reasons)

    def test_semantic_snapshot_ignores_generated_at(self):
        base = self.native_base()
        base.mkdir(parents=True)
        prefix = self.z_prefix()
        first = bottles.build_discovery_snapshot(
            prefix, now=datetime(2026, 12, 7, tzinfo=timezone.utc)
        )
        second = bottles.build_discovery_snapshot(
            prefix, now=datetime(2026, 12, 8, tzinfo=timezone.utc)
        )
        self.assertEqual(bottles.semantic_snapshot(first), bottles.semantic_snapshot(second))
        self.assertEqual(bottles.snapshot_bytes(first), bottles.snapshot_bytes(first))


class TestExtensionDelivery(BottlesTestCase):
    def setUp(self):
        super().setUp()
        self.prefix = self.tmp / "prefix"
        _make_vortex_markers(self.prefix, layout="pfx")
        dosdevices = self.prefix / "pfx" / "dosdevices"
        dosdevices.mkdir(parents=True, exist_ok=True)
        (dosdevices / "z:").symlink_to(self.tmp, target_is_directory=True)
        vortex = (
            self.prefix / "pfx" / "drive_c" / "users" / "steamuser"
            / "AppData" / "Roaming" / "Vortex"
        )
        (vortex / "plugins").mkdir(parents=True)
        self.ext_source = Path(__file__).resolve().parents[2] / "src" / "extension"
        self.target = vortex / "plugins" / "ovls-linux-support"

    def test_install_writes_bottles_files(self):
        import extension_installer

        result = extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self.assertIn(result["status"], ("installed", "unchanged"))
        self.assertTrue((self.target / "bottlesDiscovery.js").is_file())
        snap_path = self.target / "bottles-discovery.json"
        self.assertTrue(snap_path.is_file())
        data = json.loads(snap_path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 1)
        self.assertIn("prefix_path", data)

    def test_refresh_bottles_snapshot_writes_file(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        snap_path = self.target / "bottles-discovery.json"
        snap_path.unlink()
        result = extension_installer.refresh_bottles_snapshot(str(self.prefix))
        self.assertEqual(result["status"], "written")
        self.assertTrue(snap_path.is_file())

    def test_remove_extension_removes_bottles_files(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        removed = extension_installer.remove_extension(str(self.prefix))
        self.assertIn("bottles-discovery.json", removed["removed_files"])
        self.assertIn("bottlesDiscovery.js", removed["removed_files"])
        self.assertFalse((self.target / "bottles-discovery.json").exists())

    def test_direct_layout_prefix_install(self):
        import extension_installer

        prefix = self.tmp / "direct-prefix"
        _make_vortex_markers(prefix, layout="direct")
        vortex = (
            prefix / "drive_c" / "users" / "steamuser"
            / "AppData" / "Roaming" / "Vortex"
        )
        (vortex / "plugins").mkdir(parents=True)
        result = extension_installer.install_extension(
            str(self.ext_source), str(prefix), home=self.home
        )
        self.assertIn(result["status"], ("installed", "unchanged"))
        target = vortex / "plugins" / "ovls-linux-support"
        self.assertTrue((target / "bottles-discovery.json").is_file())

    def test_full_cycle_install_verify_refresh_remove(self):
        import hashlib

        import extension_installer

        base = self.native_base()
        base.mkdir(parents=True)
        game_dir = self.tmp / "Games" / "UmuGame"
        game_dir.mkdir(parents=True)
        umu_uuid = "11111111-2222-3333-4444-555555555555"
        game_text = (
            "id: %s\nname: Umu Game\nexecutable: %s/run.exe\n"
            "prefix:\n  path: prefixes/%s\n  managed: true\n"
            "proton: GE-Proton10-1\ngame_id: '12345'\nstore: gog\nstate: ready\n"
            "arguments: []\nworking_directory: null\nenvironment: {}\n"
            % (umu_uuid, game_dir, umu_uuid)
        )
        self.write_umu_game(base, umu_uuid, game_text)
        tracked = base / "umu" / "games" / umu_uuid / "game.yml"
        before = hashlib.sha256(tracked.read_bytes()).hexdigest()

        installed = extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self.assertIn(installed["status"], ("installed", "unchanged"))
        snap_path = self.target / "bottles-discovery.json"
        data = json.loads(snap_path.read_text(encoding="utf-8"))
        self.assertEqual(len(data["games"]), 1)

        # Verify-equivalent: a repeat install with the same home must be a
        # byte-stable no-op (semantic snapshot reuse, no drift).
        again = extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self.assertEqual(again["status"], "unchanged", again)
        refreshed = extension_installer.refresh_bottles_snapshot(str(self.prefix))
        self.assertEqual(refreshed["status"], "unchanged")

        removed = extension_installer.remove_extension(str(self.prefix))
        self.assertIn("bottles-discovery.json", removed["removed_files"])
        self.assertFalse(snap_path.exists())
        self.assertEqual(hashlib.sha256(tracked.read_bytes()).hexdigest(), before)


class TestWatcherAndCli(BottlesTestCase):
    def test_watcher_namespace_and_watch(self):
        import bottles_watcher
        import heroic_watcher

        prefix = "/home/deck/Games/vortex"
        self.assertIn("refresh-bottles-discovery-", str(bottles_watcher.log_path(prefix)))
        self.assertIn("refresh-bottles-discovery-", str(bottles_watcher.lock_path(prefix)))
        self.assertNotEqual(bottles_watcher.log_path(prefix), heroic_watcher.log_path(prefix))

        with mock.patch.object(
            bottles_watcher.extension_installer,
            "refresh_bottles_snapshot",
            return_value={"status": "written"},
        ) as refresh, mock.patch.object(
            bottles_watcher.heroic_watcher, "vortex_running", return_value=True
        ):
            result = bottles_watcher.watch(prefix, max_iterations=1, interval=100)
        refresh.assert_called_once()
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["written"], 1)

    def test_cmd_refresh_bottles_discovery(self):
        import ovls

        args = mock.Mock(prefix=str(self.home / "prefix"), watch=False, interval=60)
        with mock.patch.object(
            ovls.extension_installer,
            "refresh_bottles_snapshot",
            return_value={"status": "written"},
        ) as refresh:
            rc = ovls.cmd_refresh_bottles_discovery(args)
        self.assertEqual(rc, 0)
        refresh.assert_called_once()

    def test_cmd_refresh_bottles_discovery_watch(self):
        import ovls

        args = mock.Mock(prefix=str(self.home / "prefix"), watch=True, interval=60)
        with mock.patch.object(
            ovls.bottles_watcher, "watch", return_value={"status": "stopped"}
        ) as watch:
            rc = ovls.cmd_refresh_bottles_discovery(args)
        self.assertEqual(rc, 0)
        watch.assert_called_once()

    def test_cmd_launch_dispatches_bottles(self):
        import ovls

        args = mock.Mock()
        args.prefix = "/bottles/prefix"
        args.vortex = "/bottles/prefix/Vortex.exe"
        args.vortex_args = None
        args.proton = None
        args.steam_client = None
        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_bottles_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_run_bottles_vortex", return_value=0) as run_bottles:
            rc = ovls.cmd_launch(args)
        self.assertEqual(rc, 0)
        run_bottles.assert_called_once()

    def test_launcher_refreshes_and_dispatches_bottles(self):
        import launcher

        prefix = Path("/bottles/prefix")
        vexe = mock.Mock()
        vexe.is_file.return_value = True
        with mock.patch.object(launcher, "load_config", return_value={}), \
             mock.patch.object(launcher, "find_prefix", return_value=prefix), \
             mock.patch.object(launcher, "is_prefix", return_value=True), \
             mock.patch.object(launcher, "vortex_exe", return_value=vexe), \
             mock.patch.object(launcher.extension_installer, "refresh_heroic_snapshot", return_value={"status": "unchanged"}), \
             mock.patch.object(launcher.extension_installer, "refresh_lutris_snapshot", return_value={"status": "unchanged"}), \
             mock.patch.object(launcher.extension_installer, "refresh_bottles_snapshot", return_value={"status": "unchanged"}) as refresh_b, \
             mock.patch.object(launcher, "save_config"), \
             mock.patch("ovls._is_heroic_vortex_prefix", return_value=False), \
             mock.patch("ovls._is_lutris_vortex_prefix", return_value=False), \
             mock.patch("ovls._is_bottles_vortex_prefix", return_value=True), \
             mock.patch("ovls._spawn_bottles_vortex", return_value={"pid": 1}) as spawn, \
             mock.patch.object(launcher, "_start_watcher") as start_watcher, \
             mock.patch("builtins.print"):
            rc = launcher.run([])
        self.assertEqual(rc, 0)
        refresh_b.assert_called_once()
        spawn.assert_called_once()
        start_watcher.assert_called_once_with(str(prefix), "refresh-bottles-discovery")


class TestNxmBottles(unittest.TestCase):
    def _args(self, prefix="/bottles/prefix"):
        args = mock.Mock()
        args.prefix = prefix
        args.uri = "nxm://skyrimse/mods/1/files/2"
        args.vortex = None
        return args

    def test_running_vortex_handoff(self):
        import ovls

        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_bottles_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=True), \
             mock.patch.object(ovls, "_write_pending_nxm", return_value={"path": "/pending.json"}) as handoff, \
             mock.patch.object(ovls, "_spawn_bottles_vortex") as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        handoff.assert_called_once()
        spawn.assert_not_called()

    def test_closed_vortex_spawns_with_uri(self):
        import ovls

        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_bottles_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=False), \
             mock.patch.object(ovls, "_spawn_bottles_vortex", return_value={"pid": 1}) as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        self.assertIn("nxm://", str(spawn.call_args))

    def test_handoff_error_falls_back_to_direct(self):
        import ovls

        with mock.patch.object(ovls, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(ovls, "_is_bottles_vortex_prefix", return_value=True), \
             mock.patch.object(ovls, "_vortex_running_in_prefix", return_value=True), \
             mock.patch.object(ovls, "_write_pending_nxm", side_effect=OSError("no userData")), \
             mock.patch.object(ovls, "_spawn_bottles_vortex", return_value={"pid": 2}) as spawn, \
             mock.patch("builtins.print"):
            rc = ovls.cmd_nxm(self._args())
        self.assertEqual(rc, 0)
        spawn.assert_called_once()


class TestSettingsPreservationAndStaging(BottlesTestCase):
    def _fixture_base(self):
        base = self.native_base()
        base.mkdir(parents=True)
        self.write_bottle(base, "TestBottle", CLASSIC_BOTTLE)
        folder = base / "bottles" / "TestBottle" / "drive_c" / "Program Files" / "TestGame"
        folder.mkdir(parents=True)
        self.write_umu_game(base, "11111111-2222-3333-4444-555555555555", UMU_GAME)
        (base / "library.yml").write_text(
            "lib-uuid-1:\n  id: prog-uuid-1\n  name: Test Game\n  source: bottle\n",
            encoding="utf-8",
        )
        return base

    def test_discovery_does_not_modify_bottles_files(self):
        import hashlib

        base = self._fixture_base()
        tracked = [
            base / "bottles" / "TestBottle" / "bottle.yml",
            base / "umu" / "games" / "11111111-2222-3333-4444-555555555555" / "game.yml",
            base / "library.yml",
        ]
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in tracked}

        bottles.bottles_status()
        prefix = self.tmp / "vprefix"
        _make_vortex_markers(prefix, layout="pfx")
        dosdevices = prefix / "pfx" / "dosdevices"
        dosdevices.mkdir(parents=True, exist_ok=True)
        (dosdevices / "z:").symlink_to(self.tmp, target_is_directory=True)
        bottles.build_discovery_snapshot(str(prefix))

        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in tracked}
        self.assertEqual(before, after)

    def test_snapshot_and_mods_root_share_z_drive(self):
        import extension_installer

        self._fixture_base()
        prefix = self.tmp / "vprefix"
        _make_vortex_markers(prefix, layout="pfx")
        dosdevices = prefix / "pfx" / "dosdevices"
        dosdevices.mkdir(parents=True, exist_ok=True)
        (dosdevices / "z:").symlink_to(self.tmp, target_is_directory=True)

        snapshot = bottles.build_discovery_snapshot(str(prefix))
        self.assertTrue(snapshot["games"])
        for game in snapshot["games"]:
            self.assertTrue(game["windows_install_path"].startswith("Z:\\"), game)
        payload = json.loads(
            extension_installer._host_payload(str(prefix), home=self.home).decode("utf-8")
        )
        self.assertTrue(payload["modsRoot"].startswith("Z:\\"), payload)


class TestPackageBottlesKind(unittest.TestCase):
    def test_install_dry_run_skips_steam_and_heroic(self):
        import package
        import steam_shortcuts
        import heroic_shortcuts

        steam_called, heroic_called = [], []
        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/bp")), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_bottles_vortex_prefix", return_value=True), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch.object(package, "copy_tree", return_value={"status": "ok", "files": 1}), \
             mock.patch.object(package.installer, "install", return_value={"status": "ok", "extension": {"status": "ok"}}), \
             mock.patch.object(package.shortcuts, "install", return_value={"status": "ok"}), \
             mock.patch.object(package.desktop, "install_handler", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "integrate", side_effect=lambda *a, **k: steam_called.append(True)), \
             mock.patch.object(heroic_shortcuts, "integrate", side_effect=lambda *a, **k: heroic_called.append(True)):
            result = package.install(package_root=Path("/tmp/pkg"), prefix="/tmp/bp", dry_run=True)
        self.assertEqual(result["prefix_kind"], "bottles")
        self.assertEqual(result["steam_shortcut"]["reason"], "managed_by_bottles")
        self.assertEqual(result["heroic_shortcut"]["reason"], "not_applicable")
        self.assertEqual(steam_called, [])
        self.assertEqual(heroic_called, [])

    def test_verify_skips_steam_and_heroic_shortcuts(self):
        import package
        import steam_shortcuts
        import heroic_shortcuts

        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/bp")), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_bottles_vortex_prefix", return_value=True), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch.object(package, "load_steam_shortcut_appid", return_value=None), \
             mock.patch.object(package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(heroic_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(package.installer, "verify", return_value={"status": "ok"}), \
             mock.patch.object(package.extension_installer, "refresh_bottles_snapshot", return_value={"status": "unchanged"}) as refresh_b, \
             mock.patch.object(package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(package, "_read_text", return_value=str(package.installed_entry_point())), \
             mock.patch.object(package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = package.verify(prefix="/tmp/bp")
        self.assertEqual(result["prefix_kind"], "bottles")
        self.assertEqual(result["steam_shortcut"]["reason"], "managed_by_bottles")
        self.assertEqual(result["heroic_shortcut"]["reason"], "not_applicable")
        refresh_b.assert_called_once()

    def test_uninstall_skips_steam_and_heroic_restore(self):
        import contextlib

        import package
        import steam_shortcuts
        import heroic_shortcuts

        heroic_called = []
        with contextlib.ExitStack() as stack:
            enter = stack.enter_context
            enter(mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/bp")))
            enter(mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False))
            enter(mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=False))
            enter(mock.patch.object(package, "_is_bottles_vortex_prefix", return_value=True))
            enter(mock.patch.object(package.extension_installer, "is_installed", return_value=True))
            enter(mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None))
            steam_restore = enter(mock.patch.object(steam_shortcuts, "restore"))
            enter(mock.patch.object(heroic_shortcuts, "restore", side_effect=lambda *a, **k: heroic_called.append(True) or {"status": "ok"}))
            enter(mock.patch("lutris_hooks.restore", return_value={"status": "ok"}))
            enter(mock.patch("lutris_shortcuts.restore", return_value={"status": "ok"}))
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
            result = package.uninstall(prefix="/tmp/bp")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["prefix_kind"], "bottles")
        self.assertEqual(result["steam_restore"]["reason"], "managed_by_bottles")
        steam_restore.assert_not_called()
        self.assertEqual(heroic_called, [])


class TestBottlesArtwork(BottlesTestCase):
    def _closed(self):
        import bottles_artwork

        return mock.patch.object(
            bottles_artwork.bottles_wait, "wait_until_closed", return_value=True
        )

    def _umu_vortex(self, base, uuid="11111111-2222-3333-4444-555555555555"):
        base = Path(base)
        (base / "umu" / "covers").mkdir(parents=True, exist_ok=True)
        (base / "umu" / "covers" / "oldcover.png").write_bytes(b"old-cover")
        prefix_root = base / "umu" / "prefixes" / uuid
        exe = _make_vortex_markers(prefix_root, layout="pfx")
        text = (
            "id: %s\nname: vortex-test\nexecutable: %s\n"
            "prefix:\n  path: prefixes/%s\n  managed: true\n"
            "proton: protosoda-11.0-3\ngame_id: umu-default\nstore: none\nstate: ready\n"
            "arguments: []\nworking_directory: null\nenvironment: {}\n"
            % (uuid, exe, uuid)
        )
        self.write_umu_game(base, uuid, text)
        (base / "library.yml").write_text(
            "lib-uuid-1:\n"
            "  id: umu:%s\n  name: vortex-test\n  source: umu\n"
            "  source_id: %s\n  store: none\n  thumbnail: umu-grid:oldcover.png\n"
            "lib-other:\n"
            "  id: umu:other-uuid\n  name: Other Game\n  source: umu\n"
            "  source_id: other-uuid\n  store: gog\n  thumbnail: umu-grid:other.png\n"
            % (uuid, uuid),
            encoding="utf-8",
        )
        return prefix_root, exe

    def _library_entry(self, base, library_uuid="lib-uuid-1"):
        for entry in bottles.list_library_entries(bottles.find_all_bottles_installs(base)[0]):
            if entry["library_id"] == library_uuid:
                return entry
        return None

    def test_umu_native_sync(self):
        import bottles_artwork
        import hashlib

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        game_yml = base / "umu" / "games" / "11111111-2222-3333-4444-555555555555" / "game.yml"
        game_before = hashlib.sha256(game_yml.read_bytes()).digest()

        with self._closed():
            result = bottles_artwork.sync_vortex_artwork(str(prefix_root))
        self.assertEqual(result["status"], "ok", result)
        entry = self._library_entry(base)
        self.assertEqual(entry["name"], "Vortex (OVLS)")
        self.assertTrue(entry["thumbnail"].startswith("umu-grid:"))
        cover_name = entry["thumbnail"].removeprefix("umu-grid:")
        cover = base / "umu" / "covers" / cover_name
        self.assertTrue(cover.is_file())
        asset = (
            Path(__file__).resolve().parents[2]
            / "src" / "linux-support" / "assets" / "steam-artwork" / "library_grid_600x900.png"
        )
        self.assertEqual(cover.read_bytes(), asset.read_bytes())
        other = self._library_entry(base, "lib-other")
        self.assertEqual(other["name"], "Other Game")
        self.assertEqual(other["thumbnail"], "umu-grid:other.png")
        self.assertEqual(hashlib.sha256(game_yml.read_bytes()).digest(), game_before)
        self.assertTrue(bottles_artwork.baseline_path().is_file())

    def test_umu_flatpak_sync(self):
        import bottles_artwork

        base = self.flatpak_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)

        with self._closed():
            result = bottles_artwork.sync_vortex_artwork(str(prefix_root))
        self.assertEqual(result["status"], "ok", result)
        entry = self._library_entry(base)
        self.assertEqual(entry["name"], "Vortex (OVLS)")
        self.assertTrue((base / "umu" / "covers" / entry["thumbnail"].removeprefix("umu-grid:")).is_file())

    def test_classic_sync(self):
        import bottles_artwork
        import hashlib

        base = self.native_base()
        base.mkdir(parents=True)
        classic_text = (
            "Name: TestBottle\nRunner: soda-9.0-1\nPath: TestBottle\n"
            "External_Programs:\n"
            "  prog-uuid-1:\n"
            "    name: Vortex\n"
            "    path: C:\\Program Files\\Vortex\\Vortex.exe\n"
            "    executable: Vortex.exe\n"
        )
        bottle_dir = self.write_bottle(base, "TestBottle", classic_text)
        exe = _make_vortex_markers(bottle_dir, layout="direct")
        (base / "library.yml").write_text(
            "lib-classic:\n"
            "  bottle:\n"
            "    name: TestBottle\n"
            "    path: TestBottle\n"
            "  name: Vortex\n"
            "  id: prog-uuid-1\n"
            "  icon: /old/icon.png\n",
            encoding="utf-8",
        )
        bottle_yml = bottle_dir / "bottle.yml"
        before = hashlib.sha256(bottle_yml.read_bytes()).digest()

        with self._closed():
            result = bottles_artwork.sync_vortex_artwork(str(bottle_dir))
        self.assertEqual(result["status"], "ok", result)
        entry = self._library_entry(base, "lib-classic")
        self.assertEqual(entry["name"], "Vortex (OVLS)")
        self.assertTrue(entry["thumbnail"].startswith("grid:"))
        cover = bottle_dir / "grids" / entry["thumbnail"].removeprefix("grid:")
        self.assertTrue(cover.is_file())
        self.assertEqual(hashlib.sha256(bottle_yml.read_bytes()).digest(), before)

    def test_no_vortex_entry_noop(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        self.write_umu_game(base, "11111111-2222-3333-4444-555555555555", UMU_GAME)
        (base / "library.yml").write_text(
            "lib-uuid-1:\n  id: umu:11111111-2222-3333-4444-555555555555\n"
            "  name: Umu Game\n  source: umu\n  source_id: 11111111-2222-3333-4444-555555555555\n",
            encoding="utf-8",
        )
        library_path = base / "library.yml"
        before = library_path.read_bytes()

        with self._closed():
            result = bottles_artwork.sync_vortex_artwork()
        self.assertEqual(result["status"], "not_applicable")
        self.assertEqual(library_path.read_bytes(), before)
        self.assertFalse(bottles_artwork.baseline_path().exists())
        self.assertFalse((base / "umu" / "covers").exists())

    def test_rerun_updates_only_own_values(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        with self._closed():
            first = bottles_artwork.sync_vortex_artwork(str(prefix_root))
            second = bottles_artwork.sync_vortex_artwork(str(prefix_root))
        self.assertEqual(first["status"], "ok")
        self.assertEqual(second["status"], "ok")
        self.assertEqual(second["entries"][0]["name"], "unchanged")
        self.assertEqual(second["entries"][0]["thumbnail"], "unchanged")
        covers = sorted(p.name for p in (base / "umu" / "covers").iterdir())
        self.assertEqual(len(covers), 2)  # oldcover.png + one OVLS cover

        # User replaces the thumbnail afterwards: sync must keep it.
        entry = self._library_entry(base)
        library_path = base / "library.yml"
        text = library_path.read_text(encoding="utf-8").replace(
            entry["thumbnail"], "umu-grid:user.png"
        )
        library_path.write_text(text, encoding="utf-8")
        with self._closed():
            third = bottles_artwork.sync_vortex_artwork(str(prefix_root))
        self.assertEqual(third["entries"][0]["thumbnail"], "skipped:user_modified")
        self.assertEqual(self._library_entry(base)["thumbnail"], "umu-grid:user.png")

    def test_user_name_change_preserved_on_resync(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        with self._closed():
            bottles_artwork.sync_vortex_artwork(str(prefix_root))
        library_path = base / "library.yml"
        library_path.write_text(
            library_path.read_text(encoding="utf-8").replace(
                "Vortex (OVLS)", "My Vortex"
            ),
            encoding="utf-8",
        )
        with self._closed():
            result = bottles_artwork.sync_vortex_artwork(str(prefix_root))
        self.assertEqual(result["entries"][0]["name"], "skipped:user_modified")
        self.assertEqual(self._library_entry(base)["name"], "My Vortex")

    def test_restore_originals_and_deletes_own_cover(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        with self._closed():
            bottles_artwork.sync_vortex_artwork(str(prefix_root))
        managed = self._library_entry(base)["thumbnail"]
        managed_file = base / "umu" / "covers" / managed.removeprefix("umu-grid:")
        self.assertTrue(managed_file.is_file())

        with self._closed():
            result = bottles_artwork.restore_vortex_artwork(str(prefix_root))
        self.assertEqual(result["status"], "ok", result)
        entry = self._library_entry(base)
        self.assertEqual(entry["name"], "vortex-test")
        self.assertEqual(entry["thumbnail"], "umu-grid:oldcover.png")
        self.assertFalse(managed_file.exists())
        self.assertTrue((base / "umu" / "covers" / "oldcover.png").is_file())
        self.assertFalse(bottles_artwork.baseline_path().exists())

    def test_restore_does_not_overwrite_user_name(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        with self._closed():
            bottles_artwork.sync_vortex_artwork(str(prefix_root))
        library_path = base / "library.yml"
        library_path.write_text(
            library_path.read_text(encoding="utf-8").replace(
                "Vortex (OVLS)", "My Vortex"
            ),
            encoding="utf-8",
        )
        with self._closed():
            result = bottles_artwork.restore_vortex_artwork(str(prefix_root))
        self.assertEqual(result["status"], "ok", result)
        entry = self._library_entry(base)
        self.assertEqual(entry["name"], "My Vortex")
        self.assertEqual(entry["thumbnail"], "umu-grid:oldcover.png")

    def test_shared_cover_not_deleted_on_restore(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        with self._closed():
            bottles_artwork.sync_vortex_artwork(str(prefix_root))
        managed = self._library_entry(base)["thumbnail"]
        library_path = base / "library.yml"
        library_path.write_text(
            library_path.read_text(encoding="utf-8").replace(
                "umu-grid:other.png", managed
            ),
            encoding="utf-8",
        )
        with self._closed():
            bottles_artwork.restore_vortex_artwork(str(prefix_root))
        managed_file = base / "umu" / "covers" / managed.removeprefix("umu-grid:")
        self.assertTrue(managed_file.is_file())

    def test_timeout_writes_nothing(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        library_path = base / "library.yml"
        before = library_path.read_bytes()
        covers_before = sorted(p.name for p in (base / "umu" / "covers").iterdir())

        with mock.patch.object(
            bottles_artwork.bottles_wait, "_bottles_running", return_value=True
        ):
            result = bottles_artwork.sync_vortex_artwork(str(prefix_root), timeout=0)
        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(result["reason"], "bottles_running_timeout")
        self.assertEqual(library_path.read_bytes(), before)
        self.assertEqual(
            sorted(p.name for p in (base / "umu" / "covers").iterdir()), covers_before
        )
        self.assertFalse(bottles_artwork.baseline_path().exists())

    def test_status_readonly_and_user_modified_detection(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        with self._closed():
            bottles_artwork.sync_vortex_artwork(str(prefix_root))
        library_path = base / "library.yml"
        before = library_path.read_bytes()
        state = bottles_artwork.status(str(prefix_root))
        self.assertEqual(state["status"], "ok", state)
        self.assertEqual(library_path.read_bytes(), before)

        entry = self._library_entry(base)
        cover = base / "umu" / "covers" / entry["thumbnail"].removeprefix("umu-grid:")
        cover.write_bytes(b"tampered")
        state = bottles_artwork.status(str(prefix_root))
        self.assertEqual(state["entries"][0]["thumbnail"], "user_modified")


class TestBottlesArtworkAuditFixes(BottlesTestCase):
    def _closed(self):
        import bottles_artwork

        return mock.patch.object(
            bottles_artwork.bottles_wait, "wait_until_closed", return_value=True
        )

    def _umu_vortex(self, base, uuid="11111111-2222-3333-4444-555555555555"):
        base = Path(base)
        (base / "umu" / "covers").mkdir(parents=True, exist_ok=True)
        (base / "umu" / "covers" / "oldcover.png").write_bytes(b"old-cover")
        prefix_root = base / "umu" / "prefixes" / uuid
        exe = _make_vortex_markers(prefix_root, layout="pfx")
        text = (
            "id: %s\nname: vortex-test\nexecutable: %s\n"
            "prefix:\n  path: prefixes/%s\n  managed: true\n"
            "proton: protosoda-11.0-3\ngame_id: umu-default\nstore: none\nstate: ready\n"
            "arguments: []\nworking_directory: null\nenvironment: {}\n"
            % (uuid, exe, uuid)
        )
        self.write_umu_game(base, uuid, text)
        (base / "library.yml").write_text(
            "lib-uuid-1:\n"
            "  id: umu:%s\n  name: vortex-test\n  source: umu\n"
            "  source_id: %s\n  store: none\n  thumbnail: umu-grid:oldcover.png\n"
            "lib-other:\n"
            "  id: umu:other-uuid\n  name: Other Game\n  source: umu\n"
            "  source_id: other-uuid\n  store: gog\n  thumbnail: umu-grid:other.png\n"
            % (uuid, uuid),
            encoding="utf-8",
        )
        return prefix_root, exe

    def _entry(self, base, library_uuid="lib-uuid-1"):
        for entry in bottles.list_library_entries(bottles.find_all_bottles_installs(base)[0]):
            if entry["library_id"] == library_uuid:
                return entry
        return None

    def test_folded_library_name_edit_preserves_following(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        long_name = (
            "A Very Long Game Title That Bottles Wrapped Onto A Second Line"
        )
        (base / "library.yml").write_text(
            "lib-uuid-1:\n"
            "  id: umu:11111111-2222-3333-4444-555555555555\n"
            "  name: A Very Long Game Title That Bottles Wrapped Onto\n"
            "    A Second Line For Testing\n"
            "  source: umu\n"
            "  source_id: 11111111-2222-3333-4444-555555555555\n"
            "  thumbnail: umu-grid:oldcover.png\n"
            "lib-other:\n"
            "  id: umu:other-uuid\n"
            "  name: Other Game\n"
            "  source: umu\n"
            "  source_id: other-uuid\n",
            encoding="utf-8",
        )
        with self._closed():
            result = bottles_artwork.sync_vortex_artwork(str(prefix_root))
        self.assertEqual(result["status"], "ok", result)
        entry = self._entry(base)
        self.assertEqual(entry["name"], "Vortex (OVLS)")
        self.assertEqual(self._entry(base, "lib-other")["name"], "Other Game")

        with self._closed():
            bottles_artwork.restore_vortex_artwork(str(prefix_root))
        restored = self._entry(base)
        self.assertEqual(restored["name"], long_name + " For Testing")
        self.assertEqual(self._entry(base, "lib-other")["name"], "Other Game")

    def test_restore_reused_identical_cover_not_deleted(self):
        import bottles_artwork
        import shutil

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        asset = (
            Path(__file__).resolve().parents[2]
            / "src" / "linux-support" / "assets" / "steam-artwork" / "library_grid_600x900.png"
        )
        shutil.copy2(asset, base / "umu" / "covers" / "assetcopy.png")
        library_path = base / "library.yml"
        library_path.write_text(
            library_path.read_text(encoding="utf-8").replace(
                "umu-grid:oldcover.png", "umu-grid:assetcopy.png"
            ),
            encoding="utf-8",
        )
        with self._closed():
            bottles_artwork.sync_vortex_artwork(str(prefix_root))
        with self._closed():
            bottles_artwork.restore_vortex_artwork(str(prefix_root))
        self.assertTrue((base / "umu" / "covers" / "assetcopy.png").is_file())
        self.assertEqual(self._entry(base)["thumbnail"], "umu-grid:assetcopy.png")

    def test_restore_tampered_cover_not_deleted(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        with self._closed():
            bottles_artwork.sync_vortex_artwork(str(prefix_root))
        managed = self._entry(base)["thumbnail"]
        cover = base / "umu" / "covers" / managed.removeprefix("umu-grid:")
        cover.write_bytes(b"user-bytes")
        with self._closed():
            bottles_artwork.restore_vortex_artwork(str(prefix_root))
        self.assertTrue(cover.is_file())
        self.assertEqual(cover.read_bytes(), b"user-bytes")
        self.assertEqual(self._entry(base)["thumbnail"], "umu-grid:oldcover.png")

    def test_shared_prefix_other_game_not_synced(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        shared = self.tmp / "shared-prefix"
        vortex_exe = _make_vortex_markers(shared, layout="direct")
        other_exe = shared / "drive_c" / "Program Files" / "OtherGame" / "OtherGame.exe"
        other_exe.parent.mkdir(parents=True, exist_ok=True)
        other_exe.write_text("", encoding="utf-8")
        for uuid, exe, name in (
            ("11111111-2222-3333-4444-555555555555", vortex_exe, "vortex-test"),
            ("22222222-3333-4444-5555-666666666666", other_exe, "Other Game"),
        ):
            text = (
                "id: %s\nname: %s\nexecutable: %s\n"
                "prefix:\n  path: %s\n  managed: false\n"
                "proton: GE-Proton10-1\ngame_id: umu-default\nstore: none\nstate: ready\n"
                "arguments: []\n" % (uuid, name, exe, shared)
            )
            self.write_umu_game(base, uuid, text)
        (base / "library.yml").write_text(
            "lib-1:\n  id: umu:11111111-2222-3333-4444-555555555555\n  name: vortex-test\n"
            "  source: umu\n  source_id: 11111111-2222-3333-4444-555555555555\n"
            "lib-2:\n  id: umu:22222222-3333-4444-5555-666666666666\n  name: Other Game\n"
            "  source: umu\n  source_id: 22222222-3333-4444-5555-666666666666\n",
            encoding="utf-8",
        )
        with self._closed():
            result = bottles_artwork.sync_vortex_artwork(str(shared))
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(self._entry(base, "lib-1")["name"], "Vortex (OVLS)")
        self.assertEqual(self._entry(base, "lib-2")["name"], "Other Game")

    def test_classic_other_vortex_exe_not_synced(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        classic_text = (
            "Name: TestBottle\nRunner: soda-9.0-1\nPath: TestBottle\n"
            "External_Programs:\n"
            "  prog-uuid-1:\n"
            "    name: Portable Clone\n"
            "    path: C:\\Other\\Vortex.exe\n"
            "    executable: Vortex.exe\n"
        )
        bottle_dir = self.write_bottle(base, "TestBottle", classic_text)
        _make_vortex_markers(bottle_dir, layout="direct")
        (base / "library.yml").write_text(
            "lib-classic:\n"
            "  bottle:\n    name: TestBottle\n    path: TestBottle\n"
            "  name: Portable Clone\n  id: prog-uuid-1\n",
            encoding="utf-8",
        )
        before = (base / "library.yml").read_bytes()
        with self._closed():
            result = bottles_artwork.sync_vortex_artwork(str(bottle_dir))
        self.assertEqual(result["status"], "not_applicable")
        self.assertEqual((base / "library.yml").read_bytes(), before)

    def test_pretitled_name_then_user_rename_detected(self):
        import bottles_artwork

        base = self.native_base()
        base.mkdir(parents=True)
        prefix_root, _exe = self._umu_vortex(base)
        library_path = base / "library.yml"
        library_path.write_text(
            library_path.read_text(encoding="utf-8").replace(
                "name: vortex-test", "name: Vortex (OVLS)"
            ),
            encoding="utf-8",
        )
        with self._closed():
            bottles_artwork.sync_vortex_artwork(str(prefix_root))
        library_path.write_text(
            library_path.read_text(encoding="utf-8").replace(
                "Vortex (OVLS)", "My Vortex"
            ),
            encoding="utf-8",
        )
        with self._closed():
            result = bottles_artwork.sync_vortex_artwork(str(prefix_root))
        self.assertEqual(result["entries"][0]["name"], "skipped:user_modified")
        self.assertEqual(self._entry(base)["name"], "My Vortex")

    def test_wait_detection_matrix(self):
        import bottles_wait

        def running_with(stdout, returncode=0):
            proc = mock.Mock(returncode=returncode, stdout=stdout)
            with mock.patch.object(bottles_wait.subprocess, "run", return_value=proc):
                return bottles_wait._bottles_running()

        # The Flatpak sandbox wrapper outlives the closed GUI window
        # while games/wineserver linger inside it: not "open" by itself.
        self.assertFalse(running_with("bwrap --args 81 -- bottles\n"))
        self.assertTrue(running_with("/usr/bin/python3 /app/bin/bottles\n"))
        self.assertTrue(running_with("bottles\n"))
        self.assertTrue(
            running_with("/usr/bin/python3 /app/share/bottles/bottles/frontend/main.py\n")
        )
        self.assertFalse(
            running_with(
                "/home/deck/.var/app/com.usebottles.bottles/data/bottles/"
                "runners/soda-11.0-10/bin/wineserver\n"
            )
        )
        self.assertFalse(
            running_with("flatpak run --command=bottles-cli com.usebottles.bottles run -b X -e Y\n")
        )
        self.assertFalse(
            running_with("python3 /usr/bin/bottles-cli run -b X -e Y\n")
        )
        self.assertFalse(
            running_with("python3 /home/deck/.local/share/ovls/ovls/ovls.py refresh-bottles-discovery --watch\n")
        )
        self.assertIsNone(running_with("", returncode=1))

    def test_yaml_scalar_special_values_roundtrip(self):
        import bottles_artwork

        for value in ("@foo", "-", "=", "0x10", "1_000", "2026-12-07"):
            rendered = bottles_artwork._yaml_scalar(value)
            self.assertEqual(bottles._parse_scalar(rendered), value, value)


class TestPackageArtworkWiring(unittest.TestCase):
    def test_verify_reports_bottles_artwork_status(self):
        import package
        import steam_shortcuts
        import heroic_shortcuts

        with mock.patch.object(package, "detect_prefix", return_value=Path("/tmp/bp")), \
             mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_lutris_vortex_prefix", return_value=False), \
             mock.patch.object(package, "_is_bottles_vortex_prefix", return_value=True), \
             mock.patch.object(steam_shortcuts, "appid_from_prefix", return_value=None), \
             mock.patch.object(package, "load_steam_shortcut_appid", return_value=None), \
             mock.patch.object(package, "manifest_status", return_value={"status": "ok"}), \
             mock.patch.object(package.shortcuts, "status", return_value={"status": "ok"}), \
             mock.patch.object(steam_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(heroic_shortcuts, "status", side_effect=AssertionError("should not be called")), \
             mock.patch.object(package.installer, "verify", return_value={"status": "ok"}), \
             mock.patch.object(package.extension_installer, "refresh_bottles_snapshot", return_value={"status": "unchanged"}), \
             mock.patch("bottles_artwork.status", return_value={"status": "ok", "entries": []}) as artwork_status, \
             mock.patch.object(package.desktop, "_wrapper_path", return_value=Path("/tmp/w")), \
             mock.patch.object(package, "_read_text", return_value=str(package.installed_entry_point())), \
             mock.patch.object(package, "_find_extension_dir", return_value=Path("/tmp/ext")):
            result = package.verify(prefix="/tmp/bp")
        self.assertEqual(result["prefix_kind"], "bottles")
        self.assertEqual(result["bottles_artwork"]["status"], "ok")
        artwork_status.assert_called_once()


if __name__ == "__main__":
    unittest.main()
