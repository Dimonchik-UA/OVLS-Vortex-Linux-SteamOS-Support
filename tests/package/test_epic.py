import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import diagnostics
import epic
import heroic_discovery
import registry


class EpicTestCase(unittest.TestCase):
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

    def native_root(self):
        root = self.home / ".local" / "share" / "com.epicgames.eglv2"
        root.mkdir(parents=True, exist_ok=True)
        return root

    def flatpak_root(self, app_id="com.epicgames.launcher"):
        root = self.home / ".var" / "app" / app_id / "data" / "com.epicgames.eglv2"
        root.mkdir(parents=True, exist_ok=True)
        return root

    def write_journal(self, root, lines):
        path = Path(root) / "installations.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        parts = []
        for line in lines:
            text = line if isinstance(line, str) else json.dumps(line)
            if not text.endswith("\n"):
                text += "\n"
            parts.append(text)
        path.write_text("".join(parts), encoding="utf-8")
        return path

    def steam_root(self):
        root = self.home / ".local" / "share" / "Steam"
        (root / "steamapps" / "compatdata").mkdir(parents=True, exist_ok=True)
        return root

    def write_legacy_prefix(self, prefix, layout="pfx"):
        """Wine/Proton prefix with a standalone EGL Sifu manifest (live format)."""
        prefix = Path(prefix)
        wine_root = prefix / "pfx" if layout == "pfx" else prefix
        manifests = (
            wine_root / "drive_c" / "ProgramData" / "Epic"
            / "EpicGamesLauncher" / "Data" / "Manifests"
        )
        manifests.mkdir(parents=True, exist_ok=True)
        item = {
            "FormatVersion": 0,
            "bIsIncompleteInstall": False,
            "LaunchExecutable": "Sifu.exe",
            "DisplayName": "Sifu",
            "InstallLocation": "C:\\Program Files\\Epic Games\\Sifu",
            "CatalogNamespace": "b7b42e2078524ab386a8b2a9856ef557",
            "CatalogItemId": "c80a76de890145edbe0d41679dbccc66",
            "AppName": "d36336f190094951873ed6138ac208d8",
            "MandatoryAppFolderName": "Sifu",
        }
        (manifests / "3B89BC5E253B6043B5ABA882D4571725.item").write_text(
            json.dumps(item), encoding="utf-8"
        )
        game_dir = wine_root / "drive_c" / "Program Files" / "Epic Games" / "Sifu"
        game_dir.mkdir(parents=True, exist_ok=True)
        dosdevices = wine_root / "dosdevices"
        dosdevices.mkdir(parents=True, exist_ok=True)
        (dosdevices / "c:").symlink_to(wine_root / "drive_c", target_is_directory=True)
        return prefix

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

    def game_record(self, installation_id="inst-1", **overrides):
        record = {
            "installationId": installation_id,
            "complete": True,
            "dir": str(self.tmp / "Games" / "GameA"),
            "platform": "Windows",
            "namespace": "ns-a",
            "itemId": "item-a",
            "artifactId": "ArtA",
        }
        record.update(overrides)
        return record


class TestFindInstalls(EpicTestCase):
    def test_native_and_flatpak_roots(self):
        native = self.native_root()
        flatpak = self.flatpak_root()

        installs = epic.find_all_epic_installs()
        self.assertEqual(
            [(i["type"], i["data_dir"]) for i in installs],
            [("native", str(native)), ("flatpak", str(flatpak))],
        )
        self.assertEqual(installs[0]["journal_path"], str(native / "installations.jsonl"))

    def test_absent(self):
        self.assertEqual(epic.find_all_epic_installs(), [])
        status = epic.epic_status()
        self.assertFalse(status["found"])
        self.assertEqual(status["game_count"], 0)
        self.assertEqual(status["errors"], [])

    def test_existing_root_without_journal_is_quiet(self):
        self.native_root()
        status = epic.epic_status()
        self.assertTrue(status["found"])
        self.assertEqual(status["game_count"], 0)
        self.assertEqual(status["errors"], [])

    def test_xdg_native_and_dedupe(self):
        xdg = self.tmp / "xdg"
        (xdg / "com.epicgames.eglv2").mkdir(parents=True)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg)}):
            installs = epic.find_all_epic_installs()
        self.assertEqual([i["type"] for i in installs], ["native"])
        self.assertEqual(installs[0]["data_dir"], str(xdg / "com.epicgames.eglv2"))

        with mock.patch.dict(
            os.environ, {"XDG_DATA_HOME": str(self.home / ".local" / "share")}
        ):
            self.native_root()
            installs = epic.find_all_epic_installs()
        self.assertEqual(len(installs), 1)

    def test_symlinked_xdg_root_deduped(self):
        native = self.native_root()
        xdg = self.tmp / "xdg-link"
        xdg.mkdir()
        (xdg / "com.epicgames.eglv2").symlink_to(native, target_is_directory=True)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg)}):
            installs = epic.find_all_epic_installs()
        self.assertEqual(len(installs), 1)
        self.assertEqual(installs[0]["type"], "native")

    def test_explicit_data_dir(self):
        flatpak = self.flatpak_root("com.epicgames.eglv2")
        installs = epic.find_all_epic_installs(flatpak)
        self.assertEqual([(i["type"], i["data_dir"]) for i in installs], [("flatpak", str(flatpak))])
        self.assertEqual(epic.find_all_epic_installs(flatpak / "missing"), [])


class TestEglv2Journal(EpicTestCase):
    def test_replay_install_update_delete(self):
        root = self.native_root()
        self.write_journal(
            root,
            [
                self.game_record("inst-1"),
                self.game_record("inst-2", dir=str(self.tmp / "Games" / "GameB"), namespace="ns-b", itemId="item-b", artifactId="ArtB"),
                # update of inst-1: new dir wins (last record per installationId)
                self.game_record("inst-1", dir=str(self.tmp / "Games" / "GameA2")),
                {"installationId": "inst-2", "deleted": True},
            ],
        )
        install = epic.find_all_epic_installs()[0]
        games = epic.list_eglv2_games(install)
        self.assertEqual(len(games), 1)
        game = games[0]
        self.assertEqual(game["installation_id"], "inst-1")
        self.assertEqual(game["linux_install_path"], str(self.tmp / "Games" / "GameA2"))
        self.assertEqual(game["catalog_namespace"], "ns-a")
        self.assertEqual(game["catalog_item_id"], "item-a")
        self.assertEqual(game["artifact_id"], "ArtA")
        self.assertEqual(game["source"], "eglv2")

    def test_incomplete_and_dlc_separated(self):
        root = self.native_root()
        self.write_journal(
            root,
            [
                self.game_record("inst-1"),
                self.game_record("inst-2", complete=False, namespace="ns-b", itemId="item-b"),
                self.game_record("inst-dlc", parentInstallationId="inst-1", namespace="ns-a", itemId="dlc-1"),
            ],
        )
        install = epic.find_all_epic_installs()[0]
        games = epic.list_eglv2_games(install)
        dlcs = epic.list_eglv2_dlcs(install)
        self.assertEqual([g["installation_id"] for g in games], ["inst-1"])
        self.assertEqual([d["installation_id"] for d in dlcs], ["inst-dlc"])
        self.assertEqual(dlcs[0]["parent_installation_id"], "inst-1")

        status = epic.epic_status()
        self.assertEqual(status["game_count"], 1)
        self.assertEqual(status["dlc_count"], 1)
        self.assertEqual(status["incomplete_count"], 1)

    def test_corrupt_lines_recorded_others_kept(self):
        root = self.native_root()
        self.write_journal(
            root,
            [
                "{not json\n",
                json.dumps({"complete": True, "dir": "/games/NoId"}) + "\n",
                self.game_record("inst-1"),
            ],
        )
        install = epic.find_all_epic_installs()[0]
        errors = []
        games = epic.list_eglv2_games(install, errors)
        self.assertEqual([g["installation_id"] for g in games], ["inst-1"])
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("invalid journal line" in e for e in errors))
        self.assertTrue(any("without installationId" in e for e in errors))

    def test_header_entries_form_supported(self):
        root = self.native_root()
        header = {"version": 1, "writtenAt": "2026-12-07T00:00:00Z", "entries": []}
        self.write_journal(root, [json.dumps(header) + "\n", self.game_record("inst-1")])
        install = epic.find_all_epic_installs()[0]
        errors = []
        games = epic.list_eglv2_games(install, errors)
        self.assertEqual([g["installation_id"] for g in games], ["inst-1"])
        self.assertEqual(errors, [])

    def test_header_with_int_entries_is_not_an_error(self):
        # Live EGLv2 journals start with {"version":1,"writtenAt":..,"entries":0}.
        root = self.native_root()
        header = {"version": 1, "writtenAt": "2026-12-07T19:09:56Z", "entries": 0}
        self.write_journal(root, [header, self.game_record("inst-1", launchExecutable="LimboLauncher.exe")])
        install = epic.find_all_epic_installs()[0]
        errors = []
        games = epic.list_eglv2_games(install, errors)
        self.assertEqual(errors, [])
        self.assertEqual(games[0]["executable"], "LimboLauncher.exe")

    def test_catalog_cache_title_used_for_eglv2_record(self):
        root = self.native_root()
        cache_dir = root / "cache" / "prod"
        cache_dir.mkdir(parents=True)
        (cache_dir / "catalog-cache.json").write_text(
            json.dumps({"items": {"item-a": {"item": {"title": "Game A By Catalog"}}}}),
            encoding="utf-8",
        )
        self.write_journal(root, [self.game_record("inst-1")])
        install = epic.find_all_epic_installs()[0]
        games = epic.list_eglv2_games(install)
        self.assertEqual(games[0]["title"], "Game A By Catalog")

    def test_header_entries_apply_records(self):
        root = self.native_root()
        header = {
            "version": 1,
            "writtenAt": "2026-12-07T00:00:00Z",
            "entries": [self.game_record("inst-1")],
        }
        self.write_journal(root, [header])
        install = epic.find_all_epic_installs()[0]
        games = epic.list_eglv2_games(install)
        self.assertEqual([g["installation_id"] for g in games], ["inst-1"])

    def test_incomplete_count_is_final_state(self):
        root = self.native_root()
        self.write_journal(
            root,
            [
                # incomplete, incomplete, then complete: not incomplete
                self.game_record("inst-1", complete=False),
                self.game_record("inst-1", complete=False),
                self.game_record("inst-1"),
                # complete, then an incomplete update: previous complete
                # record is retained (update in progress), not incomplete
                self.game_record(
                    "inst-2",
                    dir=str(self.tmp / "Games" / "GameB"),
                    namespace="ns-b",
                    itemId="item-b",
                    artifactId="ArtB",
                ),
                self.game_record(
                    "inst-2",
                    complete=False,
                    dir=str(self.tmp / "Games" / "GameB2"),
                    namespace="ns-b",
                    itemId="item-b",
                    artifactId="ArtB",
                ),
            ],
        )
        status = epic.epic_status()
        self.assertEqual(status["game_count"], 2)
        self.assertEqual(status["incomplete_count"], 0)
        games = epic.list_epic_games()
        by_id = {g["installation_id"]: g for g in games}
        self.assertEqual(by_id["inst-2"]["linux_install_path"], str(self.tmp / "Games" / "GameB"))

    def test_non_string_dir_is_error_not_crash(self):
        root = self.native_root()
        self.write_journal(root, [self.game_record("inst-1", dir=123)])
        install = epic.find_all_epic_installs()[0]
        errors = []
        games = epic.list_eglv2_games(install, errors)
        self.assertEqual(len(games), 1)
        self.assertIsNone(games[0]["linux_install_path"])
        self.assertTrue(any("invalid dir" in e for e in errors))
        # epic_status must not raise either
        self.assertEqual(epic.epic_status()["game_count"], 1)

    def test_artifact_id_traversal_not_used_as_path(self):
        root = self.native_root()
        self.write_journal(root, [self.game_record("inst-1", artifactId="../../evil")])
        install = epic.find_all_epic_installs()[0]
        games = epic.list_eglv2_games(install)
        self.assertIsNone(games[0]["prefix_path"])


class TestLegacyManifests(EpicTestCase):
    def test_legacy_item_from_steam_compatdata_prefix(self):
        steam_root = self.steam_root()
        prefix = self.write_legacy_prefix(
            steam_root / "steamapps" / "compatdata" / "9999"
        )

        games = epic.list_legacy_games()
        self.assertEqual(len(games), 1)
        game = games[0]
        self.assertEqual(game["source"], "legacy")
        self.assertEqual(game["app_name"], "d36336f190094951873ed6138ac208d8")
        self.assertEqual(game["catalog_namespace"], "b7b42e2078524ab386a8b2a9856ef557")
        self.assertEqual(game["catalog_item_id"], "c80a76de890145edbe0d41679dbccc66")
        self.assertEqual(game["title"], "Sifu")
        self.assertEqual(game["executable"], "Sifu.exe")
        self.assertEqual(
            game["linux_install_path"],
            str(prefix / "pfx" / "drive_c" / "Program Files" / "Epic Games" / "Sifu"),
        )

    def test_legacy_incomplete_skipped(self):
        steam_root = self.steam_root()
        prefix = self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")
        item_path = next(prefix.rglob("*.item"))
        data = json.loads(item_path.read_text(encoding="utf-8"))
        data["bIsIncompleteInstall"] = True
        item_path.write_text(json.dumps(data), encoding="utf-8")

        self.assertEqual(epic.list_legacy_games(), [])
        status = epic.epic_status()
        self.assertEqual(status["incomplete_count"], 1)
        # A prefix with manifests was found even though its only game is
        # incomplete, so the legacy source itself counts as found.
        self.assertTrue(status["found"])

    def test_legacy_corrupt_manifest_recorded(self):
        steam_root = self.steam_root()
        prefix = self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")
        item_path = next(prefix.rglob("*.item"))
        item_path.write_text("{not json", encoding="utf-8")

        errors = []
        games = epic.list_legacy_games(errors)
        self.assertEqual(games, [])
        self.assertTrue(any("cannot read manifest" in e for e in errors))

    def test_legacy_non_object_manifest_recorded(self):
        steam_root = self.steam_root()
        prefix = self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")
        item_path = next(prefix.rglob("*.item"))
        item_path.write_text("[1, 2]", encoding="utf-8")

        errors = []
        games = epic.list_legacy_games(errors)
        self.assertEqual(games, [])
        self.assertTrue(any("manifest is not an object" in e for e in errors))

    def test_legacy_direct_layout_prefix(self):
        steam_root = self.steam_root()
        prefix = self.write_legacy_prefix(
            steam_root / "steamapps" / "compatdata" / "9999", layout="direct"
        )

        games = epic.list_legacy_games()
        self.assertEqual(len(games), 1)
        self.assertEqual(
            games[0]["linux_install_path"],
            str(prefix / "drive_c" / "Program Files" / "Epic Games" / "Sifu"),
        )

    def test_legacy_identity_fallback_keeps_distinct_games(self):
        steam_root = self.steam_root()
        prefix = self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")
        manifests_dir = next(prefix.rglob("Manifests"))
        first = manifests_dir / "3B89BC5E253B6043B5ABA882D4571725.item"
        data = json.loads(first.read_text(encoding="utf-8"))
        for key in ("CatalogNamespace", "CatalogItemId", "AppName"):
            data.pop(key, None)
        data["DisplayName"] = "One"
        data["InstallLocation"] = "D:\\Games\\One"
        first.write_text(json.dumps(data), encoding="utf-8")
        second_data = dict(data)
        second_data["DisplayName"] = "Two"
        second_data["InstallLocation"] = "D:\\Games\\Two"
        (manifests_dir / "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA.item").write_text(
            json.dumps(second_data), encoding="utf-8"
        )

        games = epic.list_legacy_games()
        self.assertEqual(len(games), 2)
        self.assertEqual({g["title"] for g in games}, {"One", "Two"})

    def test_legacy_ignores_lutris_candidate_prefix(self):
        # Standalone Epic is a Steam-environment source only: a Lutris
        # prefix must never be enumerated as a legacy Epic source.
        prefix = self.write_legacy_prefix(self.tmp / "lutris-prefix")
        fake_lutris = mock.Mock()
        fake_lutris.list_lutris_games.return_value = [{"prefix": str(prefix)}]
        with mock.patch.dict(sys.modules, {"lutris": fake_lutris}):
            games = epic.list_legacy_games()
        self.assertEqual(games, [])

    def test_legacy_ignores_bottles_candidate_prefix(self):
        prefix = self.write_legacy_prefix(self.tmp / "bottles-prefix")
        fake_bottles = mock.Mock()
        fake_bottles.find_all_bottles_installs.return_value = [{}]
        fake_bottles.list_bottles.return_value = [{"bottle_path": str(prefix)}]
        fake_bottles.list_umu_games.return_value = []
        with mock.patch.dict(sys.modules, {"bottles": fake_bottles}):
            games = epic.list_legacy_games()
        self.assertEqual(games, [])


class TestCombinedAndDiagnostics(EpicTestCase):
    def test_dedupe_across_sources_first_wins(self):
        root = self.native_root()
        self.write_journal(
            root,
            [
                self.game_record(
                    "inst-1",
                    namespace="b7b42e2078524ab386a8b2a9856ef557",
                    itemId="c80a76de890145edbe0d41679dbccc66",
                    dir=str(self.tmp / "Games" / "Sifu"),
                )
            ],
        )
        steam_root = self.steam_root()
        self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")

        errors = []
        games = epic.list_epic_games(errors=errors)
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["source"], "eglv2")
        self.assertTrue(any("duplicate install" in e for e in errors))

    def test_epic_status_reports_duplicates(self):
        root = self.native_root()
        self.write_journal(
            root,
            [
                self.game_record(
                    "inst-1",
                    namespace="b7b42e2078524ab386a8b2a9856ef557",
                    itemId="c80a76de890145edbe0d41679dbccc66",
                    dir=str(self.tmp / "Games" / "Sifu"),
                )
            ],
        )
        steam_root = self.steam_root()
        self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")

        status = epic.epic_status()
        self.assertEqual(status["game_count"], 1)
        self.assertTrue(any("duplicate install" in e for e in status["errors"]))
        self.assertEqual(
            [i["type"] for i in status["installations"]], ["native", "legacy"]
        )

    def test_dedupe_catalog_ids_case_insensitive(self):
        root = self.native_root()
        self.write_journal(
            root,
            [
                self.game_record(
                    "inst-1",
                    namespace="B7B42E2078524AB386A8B2A9856EF557",
                    itemId="C80A76DE890145EDBE0D41679DBCCC66",
                    dir=str(self.tmp / "Games" / "Sifu"),
                )
            ],
        )
        steam_root = self.steam_root()
        self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")

        games = epic.list_epic_games()
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["source"], "eglv2")

    def test_normalized_record_keys_match_across_sources(self):
        root = self.native_root()
        self.write_journal(root, [self.game_record("inst-1")])
        steam_root = self.steam_root()
        self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")

        eglv2_game = epic.list_eglv2_games(epic.find_all_epic_installs()[0])[0]
        legacy_game = epic.list_legacy_games()[0]
        self.assertEqual(set(eglv2_game), set(legacy_game))

    def test_flatpak_journal_game_listed(self):
        root = self.flatpak_root()
        self.write_journal(root, [self.game_record("inst-9")])

        games = epic.list_epic_games()
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["install_type"], "flatpak")

    def test_diagnostics_epic_key(self):
        native = self.native_root()
        self.write_journal(native, [self.game_record("inst-1")])
        flatpak = self.flatpak_root()
        self.write_journal(flatpak, [self.game_record("inst-2", namespace="ns-b", itemId="item-b")])

        result = diagnostics.collect_all(steam_root=False)
        self.assertIn("epic", result)
        epic_status = result["epic"]
        self.assertTrue(epic_status["found"])
        self.assertEqual(epic_status["game_count"], 2)
        self.assertEqual(
            [i["type"] for i in epic_status["installations"]], ["native", "flatpak"]
        )
        self.assertEqual(epic_status["errors"], [])

    def test_diagnostics_epic_skipped_for_non_steam_prefix(self):
        import package

        native = self.native_root()
        self.write_journal(native, [self.game_record("inst-1")])
        prefix = str(self.tmp / "vortex-prefix")
        for kind in ("heroic", "lutris", "bottles"):
            with self.subTest(kind=kind):
                with mock.patch.object(package, "_prefix_kind", return_value=kind):
                    result = diagnostics.collect_all(steam_root=False, prefix_path=prefix)
                epic_status = result["epic"]
                self.assertFalse(epic_status["found"])
                self.assertTrue(epic_status.get("skipped"))
                self.assertEqual(epic_status["reason"], "steam_environment_only")
                self.assertEqual(epic_status["game_count"], 0)
                self.assertEqual(epic_status["installations"], [])
                self.assertEqual(epic_status["errors"], [])

    def test_diagnostics_epic_skipped_when_classification_fails(self):
        import package

        native = self.native_root()
        self.write_journal(native, [self.game_record("inst-1")])
        prefix = str(self.tmp / "vortex-prefix")
        with mock.patch.object(
            package, "_prefix_kind", side_effect=RuntimeError("boom")
        ):
            result = diagnostics.collect_all(steam_root=False, prefix_path=prefix)
        self.assertTrue(result["epic"].get("skipped"))
        self.assertEqual(result["epic"]["game_count"], 0)

    def test_diagnostics_epic_runs_for_steam_prefix(self):
        import package

        native = self.native_root()
        self.write_journal(native, [self.game_record("inst-1")])
        prefix = str(self.tmp / "vortex-prefix")
        with mock.patch.object(package, "_prefix_kind", return_value="steam"):
            result = diagnostics.collect_all(steam_root=False, prefix_path=prefix)
        self.assertTrue(result["epic"]["found"])
        self.assertEqual(result["epic"]["game_count"], 1)


class TestManagedSync(EpicTestCase):
    def _managed(self):
        return self.tmp / "ovls"

    def _legacy_game(self):
        steam_root = self.steam_root()
        self.write_legacy_prefix(steam_root / "steamapps" / "compatdata" / "9999")
        return epic.list_legacy_games()[0]

    def _eglv2_record(self, dirname="GameA", **overrides):
        game_dir = self.tmp / "Games" / dirname
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / (dirname + ".exe")).write_bytes(b"stub")
        record = {
            "source": "eglv2",
            "install_type": "native",
            "installation_id": "inst-1",
            "artifact_id": "ArtA",
            "app_name": None,
            "catalog_namespace": "ns-a",
            "catalog_item_id": "item-a",
            "title": None,
            "linux_install_path": str(game_dir),
            "windows_install_path": None,
            "executable": None,
            "platform": "Windows",
            "prefix_path": None,
            "wine_prefix": None,
            "manifest_path": None,
            "egstore_dir": None,
        }
        record.update(overrides)
        return record

    def test_sync_legacy_writes_owned_manifest_and_appdatapath(self):
        prefix = self.vortex_prefix()
        game = self._legacy_game()
        result = epic.sync_standalone_epic_games(prefix, games=[game], managed_dir=self._managed())
        self.assertEqual(len(result["epic"]), 1)
        self.assertEqual(result["errors"], [])
        manifest_path = Path(result["epic"][0]["manifest"])
        self.assertTrue(manifest_path.name.startswith("ovls-epic-"))
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(
            set(data),
            {"LaunchExecutable", "InstallLocation", "DisplayName", "AppName",
             "CatalogItemId", "CatalogNamespace"},
        )
        self.assertEqual(data["AppName"], "d36336f190094951873ed6138ac208d8")
        self.assertEqual(data["CatalogNamespace"], "b7b42e2078524ab386a8b2a9856ef557")
        self.assertEqual(data["CatalogItemId"], "c80a76de890145edbe0d41679dbccc66")
        self.assertEqual(data["LaunchExecutable"], "Sifu.exe")
        # InstallLocation is recomputed through the Vortex prefix Z:,
        # never copied from the legacy source prefix (C:\...).
        self.assertTrue(data["InstallLocation"].startswith("Z:\\"))
        self.assertIn("Epic Games\\Sifu", data["InstallLocation"])
        values = registry.read_section_values(prefix, epic.EPIC_LAUNCHER_KEY)
        self.assertIn("ovls\\epic", values["AppDataPath"])

    def test_sync_eglv2_fallback_identity_and_executable(self):
        prefix = self.vortex_prefix()
        record = self._eglv2_record()
        result = epic.sync_standalone_epic_games(prefix, games=[record], managed_dir=self._managed())
        self.assertEqual(len(result["epic"]), 1)
        data = json.loads(Path(result["epic"][0]["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(data["AppName"], "ArtA")
        self.assertEqual(data["LaunchExecutable"], "GameA.exe")
        self.assertEqual(data["CatalogNamespace"], "ns-a")

    def test_sync_uses_journal_launch_executable(self):
        prefix = self.vortex_prefix()
        game_dir = self.tmp / "Games" / "Limbo"
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "LimboLauncher.exe").write_bytes(b"stub")
        record = self._eglv2_record(dirname="Limbo", executable="LimboLauncher.exe")
        # _eglv2_record created Limbo.exe via helper; remove it so only the
        # journal launchExecutable path can succeed.
        (game_dir / "Limbo.exe").unlink()
        result = epic.sync_standalone_epic_games(
            prefix, games=[record], managed_dir=self._managed()
        )
        self.assertEqual(len(result["epic"]), 1)
        self.assertEqual(result["errors"], [])
        data = json.loads(Path(result["epic"][0]["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(data["LaunchExecutable"], "LimboLauncher.exe")

    def test_sync_launch_fallback_is_case_insensitive(self):
        prefix = self.vortex_prefix()
        record = self._eglv2_record(dirname="GameA")
        game_dir = Path(record["linux_install_path"])
        (game_dir / "GameA.exe").unlink()
        (game_dir / "gamea.exe").write_bytes(b"stub")
        result = epic.sync_standalone_epic_games(
            prefix, games=[record], managed_dir=self._managed()
        )
        self.assertEqual(len(result["epic"]), 1)
        data = json.loads(Path(result["epic"][0]["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(data["LaunchExecutable"], "gamea.exe")

    def test_sync_display_name_from_catalog_cache(self):
        prefix = self.vortex_prefix()
        root = self.native_root()
        cache_dir = root / "cache" / "prod"
        cache_dir.mkdir(parents=True)
        (cache_dir / "catalog-cache.json").write_text(
            json.dumps({"items": {"item-a": {"item": {"title": "Game A By Catalog"}}}}),
            encoding="utf-8",
        )
        game_dir = self.tmp / "Games" / "GameA"
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "GameA.exe").write_bytes(b"stub")
        self.write_journal(root, [self.game_record("inst-1", dir=str(game_dir))])
        games = epic.list_epic_games()
        result = epic.sync_standalone_epic_games(
            prefix, games=games, managed_dir=self._managed()
        )
        self.assertEqual(len(result["epic"]), 1)
        data = json.loads(Path(result["epic"][0]["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(data["DisplayName"], "Game A By Catalog")
        self.assertEqual(data["AppName"], "ArtA")

    def test_sync_repeat_is_idempotent(self):
        prefix = self.vortex_prefix()
        game = self._legacy_game()
        first = epic.sync_standalone_epic_games(prefix, games=[game], managed_dir=self._managed())
        manifest_path = Path(first["epic"][0]["manifest"])
        before = manifest_path.read_bytes()
        with mock.patch.object(epic, "_write_bytes_atomic") as writer:
            second = epic.sync_standalone_epic_games(prefix, games=[game], managed_dir=self._managed())
        writer.assert_not_called()
        self.assertFalse(second["written"])
        self.assertEqual(manifest_path.read_bytes(), before)

    def test_sync_missing_fields_are_skipped_with_errors(self):
        prefix = self.vortex_prefix()
        no_catalog = self._eglv2_record(catalog_namespace=None)
        no_app = self._eglv2_record(dirname="GameB", artifact_id=None, catalog_item_id="item-b")
        no_exe_dir = self.tmp / "Games" / "NoExe"
        no_exe_dir.mkdir(parents=True)
        no_exe = self._eglv2_record(
            dirname="NoExe", catalog_item_id="item-c", linux_install_path=str(no_exe_dir)
        )
        # remove the exe the helper created for NoExe
        (no_exe_dir / "NoExe.exe").unlink()
        result = epic.sync_standalone_epic_games(
            prefix, games=[no_catalog, no_app, no_exe], managed_dir=self._managed()
        )
        self.assertEqual(result["epic"], [])
        reasons = {e["reason"] for e in result["errors"]}
        self.assertEqual(
            reasons,
            {"missing_epic_catalog_ids", "missing_epic_app_name", "missing_epic_launch_executable"},
        )

    def test_sync_conflicting_catalog_ids_keep_first(self):
        prefix = self.vortex_prefix()
        first = self._eglv2_record(dirname="GameA")
        second = self._eglv2_record(dirname="GameB")
        result = epic.sync_standalone_epic_games(
            prefix, games=[first, second], managed_dir=self._managed()
        )
        self.assertEqual(len(result["epic"]), 1)
        self.assertTrue(
            any(e["reason"] == "conflicting_epic_catalog_ids" for e in result["errors"])
        )
        data = json.loads(Path(result["epic"][0]["manifest"]).read_text(encoding="utf-8"))
        self.assertIn("GameA", data["InstallLocation"])

    def test_cleanup_only_owned_removes_stale_keeps_heroic_and_foreign(self):
        prefix = self.vortex_prefix()
        keep = self._eglv2_record(dirname="GameA")
        stale = self._eglv2_record(
            dirname="GameB", catalog_item_id="item-b", installation_id="inst-2"
        )
        epic.sync_standalone_epic_games(prefix, games=[keep, stale], managed_dir=self._managed())
        manifests = self._managed() / "epic" / "Manifests"
        heroic_item = manifests / "epic1.item"
        heroic_item.write_text("{}", encoding="utf-8")
        foreign = manifests / "other.item"
        foreign.write_text("{}", encoding="utf-8")
        bad_owned = manifests / "ovls-epic-deadbeef.item"
        bad_owned.write_text("{}", encoding="utf-8")

        result = epic.cleanup_epic_games(prefix, games=[keep], managed_dir=self._managed())
        self.assertEqual(len(result["epic_removed"]), 1)
        self.assertTrue(result["epic_removed"][0].endswith(".item"))
        self.assertNotIn("GameA", result["epic_removed"][0])
        self.assertTrue(heroic_item.is_file())
        self.assertTrue(foreign.is_file())
        self.assertTrue(bad_owned.is_file())
        self.assertIn(str(bad_owned), result["epic_skipped_foreign"])
        # Shared AppDataPath stays while any .item remains.
        self.assertEqual(result["shared"], {})

    def test_heroic_cleanup_keeps_standalone_files(self):
        prefix = self.vortex_prefix()
        record = self._eglv2_record()
        epic.sync_standalone_epic_games(prefix, games=[record], managed_dir=self._managed())
        manifests = self._managed() / "epic" / "Manifests"
        standalone = next(manifests.glob("ovls-epic-*.item"))
        heroic_item = manifests / "epic1.item"
        heroic_item.write_text("{}", encoding="utf-8")

        result = heroic_discovery.cleanup_managed_games(
            str(prefix), home=self.tmp, games=[], managed_dir=self._managed()
        )
        self.assertFalse(heroic_item.exists())
        self.assertTrue(standalone.is_file())
        self.assertIn(str(standalone), result["epic_kept"])
        # AppDataPath not removed while the standalone file remains.
        self.assertNotEqual(
            (result.get("shared") or {}).get("epic_appdata_path"), "removed"
        )

    def test_cleanup_removes_shared_appdatapath_when_last_file_removed(self):
        prefix = self.vortex_prefix()
        record = self._eglv2_record()
        epic.sync_standalone_epic_games(prefix, games=[record], managed_dir=self._managed())
        result = epic.cleanup_epic_games(prefix, games=[], managed_dir=self._managed())
        self.assertEqual(len(result["epic_removed"]), 1)
        self.assertEqual(result["shared"]["epic_appdata_path"], "removed")
        values = registry.read_section_values(prefix, epic.EPIC_LAUNCHER_KEY) or {}
        self.assertNotIn("AppDataPath", values)

    def test_cleanup_keeps_foreign_appdatapath(self):
        prefix = self.vortex_prefix()
        registry.ensure_reg_values(
            prefix, epic.EPIC_LAUNCHER_KEY, {"AppDataPath": "C:\\ProgramData\\Epic\\Data"}
        )
        record = self._eglv2_record()
        epic.sync_standalone_epic_games(prefix, games=[record], managed_dir=self._managed())
        result = epic.cleanup_epic_games(prefix, games=[], managed_dir=self._managed())
        self.assertEqual(result["shared"]["epic_appdata_path"], "not_owned")
        values = registry.read_section_values(prefix, epic.EPIC_LAUNCHER_KEY)
        self.assertEqual(values["AppDataPath"], "C:\\ProgramData\\Epic\\Data")

    def test_purge_removes_only_standalone(self):
        prefix = self.vortex_prefix()
        record = self._eglv2_record()
        epic.sync_standalone_epic_games(prefix, games=[record], managed_dir=self._managed())
        manifests = self._managed() / "epic" / "Manifests"
        heroic_item = manifests / "epic1.item"
        heroic_item.write_text("{}", encoding="utf-8")
        result = epic.purge_epic_data(prefix, managed_dir=self._managed())
        self.assertEqual(len(result["epic_removed"]), 1)
        self.assertTrue(heroic_item.is_file())

    def test_wrapper_skips_non_steam_prefix(self):
        import extension_installer
        import package

        prefix = self.vortex_prefix()
        self.native_root()
        with mock.patch.object(package, "_prefix_kind", return_value="bottles"):
            result = extension_installer.refresh_epic_managed_games(str(prefix))
        self.assertEqual(result["status"], "skipped")

    def test_wrapper_syncs_steam_prefix(self):
        import extension_installer
        import package

        prefix = self.vortex_prefix()
        root = self.native_root()
        game_dir = self.tmp / "Games" / "GameA"
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "GameA.exe").write_bytes(b"stub")
        self.write_journal(root, [self.game_record("inst-1", dir=str(game_dir))])
        with mock.patch.object(package, "_prefix_kind", return_value="steam"):
            result = extension_installer.refresh_epic_managed_games(str(prefix))
        self.assertEqual(result["status"], "written")
        self.assertEqual(result["game_count"], 1)
        manifests = self.home / ".local" / "share" / "ovls" / "epic" / "Manifests"
        self.assertEqual(len(list(manifests.glob("ovls-epic-*.item"))), 1)

    def test_wrapper_cleanup_gate_uses_combined_read_errors(self):
        import extension_installer
        import package

        prefix = self.vortex_prefix()
        record = self._eglv2_record()
        cases = [
            # (found, status errors, second-read error, expected cleanup)
            (False, [], None, False),
            (True, [], "second read failed", False),
            (True, ["epic: duplicate install ('catalog', 'ns-a', 'item-a') skipped"], None, True),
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
                    return {"epic": [], "errors": [], "cleanup": None, "written": False}

                with (
                    mock.patch.object(package, "_prefix_kind", return_value="steam"),
                    mock.patch.object(
                        epic, "epic_status", return_value={"found": found, "errors": list(status_errors)}
                    ),
                    mock.patch.object(epic, "list_epic_games", side_effect=fake_list),
                    mock.patch.object(epic, "sync_standalone_epic_games", side_effect=fake_sync),
                ):
                    result = extension_installer.refresh_epic_managed_games(str(prefix))
                self.assertIs(captured["cleanup"], expected)
                self.assertEqual(result["status"], "unchanged")

    def test_wrapper_skips_empty_and_unclassifiable_prefix(self):
        import extension_installer
        import package

        self.assertEqual(
            extension_installer.refresh_epic_managed_games("")["status"], "skipped"
        )
        with mock.patch.object(package, "_prefix_kind", side_effect=RuntimeError("boom")):
            result = extension_installer.refresh_epic_managed_games(str(self.tmp / "vortex"))
        self.assertEqual(result["status"], "skipped")

    def test_cleanup_symlink_blocks_shared_removal(self):
        prefix = self.vortex_prefix()
        record = self._eglv2_record()
        epic.sync_standalone_epic_games(prefix, games=[record], managed_dir=self._managed())
        manifests = self._managed() / "epic" / "Manifests"
        manifest = next(manifests.glob("ovls-epic-*.item"))
        target = self.tmp / "link-target.item"
        target.write_bytes(manifest.read_bytes())
        manifest.unlink()
        manifest.symlink_to(target)

        result = epic.cleanup_epic_games(prefix, games=[], managed_dir=self._managed())
        self.assertTrue(manifest.is_symlink())
        self.assertEqual(result["shared"], {})
        values = registry.read_section_values(prefix, epic.EPIC_LAUNCHER_KEY) or {}
        self.assertIn("AppDataPath", values)

    def test_epic_watcher_watch_delegates_with_epic_namespace(self):
        import epic_watcher
        import extension_installer
        import heroic_watcher

        with (
            mock.patch.object(heroic_watcher, "watch", return_value={"status": "stopped"}) as watch,
            mock.patch.object(
                extension_installer, "refresh_epic_managed_games",
                return_value={"status": "unchanged"},
            ),
        ):
            result = epic_watcher.watch("/some/prefix", interval=7, max_iterations=1)
            self.assertEqual(result, {"status": "stopped"})
            kwargs = watch.call_args.kwargs
            self.assertEqual(kwargs["name"], "epic")
            self.assertEqual(kwargs["refresh_func"]("/some/prefix"), {"status": "unchanged"})

    def test_epic_watcher_refresh_delegates(self):
        import epic_watcher
        import extension_installer

        with mock.patch.object(
            extension_installer, "refresh_epic_managed_games",
            return_value={"status": "unchanged"},
        ) as refresh:
            self.assertEqual(epic_watcher.refresh("/some/prefix"), {"status": "unchanged"})
            refresh.assert_called_once()


if __name__ == "__main__":
    unittest.main()
