import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import heroic
import heroic_discovery
import registry


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _make_prefix(tmp: Path) -> Path:
    prefix = tmp / "prefix"
    (prefix / "pfx" / "drive_c" / "users").mkdir(parents=True)
    dosdevices = prefix / "pfx" / "dosdevices"
    dosdevices.mkdir(parents=True, exist_ok=True)
    z = dosdevices / "z:"
    if not z.exists():
        z.symlink_to("/")
    return prefix


def _make_heroic_config(tmp: Path, games_layout: dict) -> Path:
    cfg = tmp / "heroic-config"
    cfg.mkdir(parents=True, exist_ok=True)
    _write_json(
        cfg / "config.json",
        {
            "defaultSettings": {
                "defaultInstallPath": str(tmp / "Games" / "Heroic"),
                "defaultWinePrefix": str(tmp / "Games" / "Heroic" / "Prefixes"),
                "wineVersion": {"bin": "/usr/bin/wine", "name": "Wine-Default", "type": "wine"},
            }
        },
    )
    # GOG
    gog_installed = games_layout.get("gog_installed")
    if gog_installed is not None:
        _write_json(cfg / "gog_store" / "installed.json", gog_installed)
    gog_library = games_layout.get("gog_library")
    if gog_library is not None:
        _write_json(cfg / "store_cache" / "gog_library.json", gog_library)
    # Epic/Legendary
    legendary_installed = games_layout.get("legendary_installed")
    if legendary_installed is not None:
        _write_json(cfg / "legendaryConfig" / "legendary" / "installed.json", legendary_installed)
    legendary_metadata = games_layout.get("legendary_metadata")
    if legendary_metadata is not None:
        _write_json(cfg / "legendaryConfig" / "legendary" / "metadata" / "epic1.json", legendary_metadata)
    legendary_library = games_layout.get("legendary_library")
    if legendary_library is not None:
        _write_json(cfg / "store_cache" / "legendary_library.json", legendary_library)
    # Nile
    nile_installed = games_layout.get("nile_installed")
    if nile_installed is not None:
        _write_json(cfg / "nile_config" / "nile" / "installed.json", nile_installed)
    # Sideload
    sideload = games_layout.get("sideload_library")
    if sideload is not None:
        _write_json(cfg / "sideload_apps" / "library.json", sideload)
    # GamesConfig
    for app_name, gc in (games_layout.get("games_config") or {}).items():
        _write_json(cfg / "GamesConfig" / f"{app_name}.json", {app_name: gc})
    return cfg


def _make_game_dir(tmp: Path, rel: str) -> Path:
    p = tmp / "Games" / "Heroic" / rel
    p.mkdir(parents=True, exist_ok=True)
    return p


class HeroicDiscoverySnapshotTest(unittest.TestCase):
    def test_gog_and_epic_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            gog_dir = _make_game_dir(tmp, "GOG Game")
            epic_dir = _make_game_dir(tmp, "Epic Game")
            cfg = _make_heroic_config(
                tmp,
                {
                    "gog_installed": {
                        "installed": [
                            {"appName": "12345", "install_path": str(gog_dir), "platform": "windows"}
                        ]
                    },
                    "gog_library": {"games": [{"appName": "12345", "title": "GOG Test"}]},
                    "legendary_installed": {
                        "epic1": {
                            "app_name": "epic1",
                            "title": "Epic Test",
                            "install_path": str(epic_dir),
                            "platform": "Windows",
                        }
                    },
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            self.assertEqual(snap["schema_version"], 1)
            self.assertEqual(snap["prefix_path"], str(prefix.resolve()))
            self.assertEqual(len(snap["games"]), 2)
            runners = {g["runner"] for g in snap["games"]}
            self.assertEqual(runners, {"gog", "legendary"})
            gog = [g for g in snap["games"] if g["runner"] == "gog"][0]
            self.assertEqual(gog["heroic_id"], "12345")
            self.assertEqual(gog["title"], "GOG Test")
            self.assertEqual(gog["linux_install_path"], str(gog_dir.resolve()))
            self.assertTrue(gog["windows_install_path"].startswith("Z:\\"))
            self.assertIn("GOG Game", gog["windows_install_path"])
            self.assertEqual(gog["source"], "native")

    def test_empty_or_invalid_id_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            gog_dir = _make_game_dir(tmp, "GOG Game")
            cfg = _make_heroic_config(
                tmp,
                {
                    "gog_installed": {
                        "installed": [
                            {"appName": "", "install_path": str(gog_dir)},
                            {"appName": "  ", "install_path": str(gog_dir)},
                            {"appName": "bad/id", "install_path": str(gog_dir)},
                            {"appName": "ok1", "install_path": str(gog_dir)},
                        ]
                    }
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            self.assertEqual([g["heroic_id"] for g in snap["games"]], ["ok1"])
            reasons = [e["reason"] for e in snap["errors"]]
            self.assertIn("invalid_heroic_id", reasons)

    def test_missing_install_path_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            missing = tmp / "Games" / "Heroic" / "Missing"
            cfg = _make_heroic_config(
                tmp,
                {
                    "gog_installed": {
                        "installed": [
                            {"appName": "1", "install_path": str(missing)},
                        ]
                    }
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            self.assertEqual(snap["games"], [])
            self.assertTrue(any(e["reason"] == "install_path_missing" for e in snap["errors"]))

    def test_missing_z_mapping_skipped_with_diagnostic(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = tmp / "prefix-no-z"
            (prefix / "pfx" / "drive_c" / "users").mkdir(parents=True)
            gog_dir = _make_game_dir(tmp, "GOG Game")
            cfg = _make_heroic_config(
                tmp,
                {
                    "gog_installed": {
                        "installed": [{"appName": "1", "install_path": str(gog_dir)}]
                    }
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            self.assertEqual(snap["games"], [])
            self.assertTrue(any(e["reason"] == "missing_z_mapping" for e in snap["errors"]))

    def test_linux_to_windows_path_conversion(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            gog_dir = _make_game_dir(tmp, "My GOG Game")
            cfg = _make_heroic_config(
                tmp,
                {
                    "gog_installed": {
                        "installed": [{"appName": "1", "install_path": str(gog_dir)}]
                    }
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            game = snap["games"][0]
            self.assertEqual(
                game["windows_install_path"],
                "Z:" + str(gog_dir.resolve()).replace("/", "\\"),
            )

    def test_wineprefix_not_used_as_install_path(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            wp = tmp / "Games" / "Heroic" / "Prefixes" / "Bad"
            (wp / "pfx").mkdir(parents=True)
            # install path wrongly equals winePrefix
            cfg = _make_heroic_config(
                tmp,
                {
                    "gog_installed": {
                        "installed": [{"appName": "1", "install_path": str(wp)}]
                    },
                    "games_config": {"1": {"winePrefix": str(wp)}},
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            self.assertEqual(snap["games"], [])
            self.assertTrue(any(e["reason"] == "install_path_is_wine_prefix" for e in snap["errors"]))

    def test_nile_and_sideload_excluded(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            nile_dir = _make_game_dir(tmp, "Nile Game")
            sideload_dir = _make_game_dir(tmp, "Sideload Game")
            cfg = _make_heroic_config(
                tmp,
                {
                    "nile_installed": [{"id": "n1", "path": str(nile_dir)}],
                    "sideload_library": {
                        "games": [
                            {
                                "app_name": "s1",
                                "title": "Sideload",
                                "folder_name": "Sideload Game",
                                "install": {"platform": "windows"},
                            }
                        ]
                    },
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            self.assertEqual(snap["games"], [])
            # excluded silently, not as errors
            self.assertFalse(any(e.get("runner") in ("nile", "sideload") for e in snap["errors"]))

    def test_empty_snapshot_when_no_heroic(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            missing = tmp / "no-heroic"
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(missing))
            self.assertEqual(snap["schema_version"], 1)
            self.assertEqual(snap["games"], [])
            self.assertEqual(snap["errors"], [])

    def test_damaged_snapshot_load(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "heroic-discovery.json"
            p.write_text("{broken", encoding="utf-8")
            data, err = heroic_discovery.load_snapshot(p)
            self.assertIsNone(data)
            self.assertTrue(err.startswith("invalid:"))

    def test_missing_snapshot_load(self):
        with tempfile.TemporaryDirectory() as td:
            data, err = heroic_discovery.load_snapshot(Path(td) / "missing.json")
            self.assertIsNone(data)
            self.assertEqual(err, "missing")

    def test_atomic_write_and_temp_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "sub" / "heroic-discovery.json"
            snap = {
                "schema_version": 1,
                "generated_at": "2026-01-01T00:00:00+00:00",
                "prefix_path": "/tmp/pfx",
                "games": [],
                "errors": [],
            }
            heroic_discovery._write_bytes_atomic(target, heroic_discovery.snapshot_bytes(snap))
            self.assertTrue(target.is_file())
            loaded = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(loaded["schema_version"], 1)
            # no temp files left
            leftovers = list(target.parent.glob(".tmp-heroic-discovery-*"))
            self.assertEqual(leftovers, [])

    def test_semantic_unchanged_ignores_generated_at(self):
        a = {"schema_version": 1, "generated_at": "a", "prefix_path": "/p", "games": [], "errors": []}
        b = {"schema_version": 1, "generated_at": "b", "prefix_path": "/p", "games": [], "errors": []}
        self.assertEqual(heroic_discovery.semantic_snapshot(a), heroic_discovery.semantic_snapshot(b))

    def test_unmappable_path_outside_z_root(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            # Create a dir outside /? z: maps to / so everything under / is mappable.
            # To test unmappable, make z: point to a subdir.
            dosdevices = prefix / "pfx" / "dosdevices"
            z = dosdevices / "z:"
            z.unlink()
            allowed = tmp / "allowed"
            allowed.mkdir()
            z.symlink_to(allowed)
            outside = tmp / "outside" / "GOG"
            outside.mkdir(parents=True)
            cfg = _make_heroic_config(
                tmp,
                {
                    "gog_installed": {
                        "installed": [{"appName": "1", "install_path": str(outside)}]
                    }
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            self.assertEqual(snap["games"], [])
            self.assertTrue(any(e["reason"] == "unmappable_windows_path" for e in snap["errors"]))


class HeroicDiscoverySyncTest(unittest.TestCase):
    def test_sync_epic_writes_manifest_and_appdata_path(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            game_dir = tmp / "Games" / "Heroic" / "Epic Game"
            game_dir.mkdir(parents=True)
            (game_dir / "Fallout4.exe").write_bytes(b"stub")
            cfg = _make_heroic_config(
                tmp,
                {
                    "legendary_installed": {
                        "epic1": {
                            "app_name": "epic1",
                            "title": "Epic Test",
                            "install_path": str(game_dir),
                            "platform": "Windows",
                            "executable": "Fallout4.exe",
                        }
                    },
                    "legendary_metadata": {
                        "asset_infos": {
                            "Windows": {
                                "app_name": "epic1",
                                "asset_id": "epic1",
                                "build_version": "1.0.0",
                                "catalog_item_id": "c80a76de890145edbe0d41679dbccc66",
                                "label_name": "Live-Windows",
                                "namespace": "b7b42e2078524ab386a8b2a9856ef557",
                                "sidecar_rev": 0,
                            }
                        }
                    },
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            self.assertEqual(len(snap["games"]), 1)
            game = snap["games"][0]
            managed_dir = tmp / "ovls"
            result = heroic_discovery.sync_epic_games(str(prefix), home=tmp, games=[game], managed_dir=managed_dir)
            epic = result["epic"]
            self.assertEqual(len(epic), 1)
            epic_root = managed_dir / "epic"
            manifest = epic_root / "Manifests" / "epic1.item"
            self.assertTrue(manifest.is_file())
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(data["AppName"], "epic1")
            self.assertEqual(data["DisplayName"], "Epic Test")
            self.assertEqual(data["LaunchExecutable"], "Fallout4.exe")
            self.assertEqual(data["CatalogItemId"], "c80a76de890145edbe0d41679dbccc66")
            self.assertEqual(data["CatalogNamespace"], "b7b42e2078524ab386a8b2a9856ef557")
            self.assertTrue(str(data["InstallLocation"]).startswith("Z:\\"))
            reg_text = (prefix / "pfx" / "system.reg").read_text(encoding="utf-8")
            self.assertIn("[Software", reg_text)
            self.assertIn("EpicGamesLauncher", reg_text)
            self.assertIn("AppDataPath", reg_text)

    def test_sync_epic_missing_executable_skips_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            game_dir = tmp / "Games" / "Heroic" / "Epic Game"
            nested = game_dir / "Binaries" / "Win64"
            nested.mkdir(parents=True)
            (nested / "PVRTexTool.exe").write_bytes(b"stub")
            cfg = _make_heroic_config(
                tmp,
                {
                    "legendary_installed": {
                        "epic1": {
                            "app_name": "epic1",
                            "title": "Epic Test",
                            "install_path": str(game_dir),
                            "platform": "Windows",
                        }
                    },
                    "legendary_metadata": {
                        "asset_infos": {
                            "Windows": {
                                "app_name": "epic1",
                                "asset_id": "epic1",
                                "build_version": "1.0.0",
                                "catalog_item_id": "c80a76de890145edbe0d41679dbccc66",
                                "label_name": "Live-Windows",
                                "namespace": "b7b42e2078524ab386a8b2a9856ef557",
                                "sidecar_rev": 0,
                            }
                        }
                    },
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            game = snap["games"][0]
            result = heroic_discovery.sync_epic_games(str(prefix), home=tmp, games=[game], managed_dir=tmp / "ovls")
            # No executable in Heroic and no safe fallback -> no .item at all;
            # a random nested .exe is never substituted.
            self.assertEqual(result["epic"], [])
            self.assertTrue(any(e["reason"] == "missing_epic_launch_executable" for e in result["errors"]))
            self.assertFalse((tmp / "ovls" / "epic" / "Manifests" / "epic1.item").exists())

    def test_sync_epic_missing_install_location_skips_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            game = {
                "runner": "legendary",
                "heroic_id": "epic1",
                "title": "Epic Test",
                "catalog_item_id": "c80a76de890145edbe0d41679dbccc66",
                "catalog_namespace": "b7b42e2078524ab386a8b2a9856ef557",
                "executable": "Fallout4.exe",
            }
            result = heroic_discovery.sync_epic_games(str(prefix), home=tmp, games=[game], managed_dir=tmp / "ovls")
            self.assertEqual(result["epic"], [])
            self.assertTrue(any(e["reason"] == "missing_epic_install_location" for e in result["errors"]))
            self.assertFalse((tmp / "ovls" / "epic" / "Manifests" / "epic1.item").exists())

    def test_sync_epic_missing_catalog_ids_skips_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            game_dir = tmp / "Games" / "Heroic" / "Epic Game"
            game_dir.mkdir(parents=True)
            (game_dir / "Fallout4.exe").write_bytes(b"stub")
            cfg = _make_heroic_config(
                tmp,
                {
                    "legendary_installed": {
                        "epic1": {
                            "app_name": "epic1",
                            "title": "Epic Test",
                            "install_path": str(game_dir),
                            "platform": "Windows",
                            "executable": "Fallout4.exe",
                        }
                    },
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            game = snap["games"][0]
            result = heroic_discovery.sync_epic_games(str(prefix), home=tmp, games=[game], managed_dir=tmp / "ovls")
            self.assertEqual(result["epic"], [])
            self.assertTrue(any(e["reason"] == "missing_epic_catalog_ids" for e in result["errors"]))
            epic_root = tmp / "ovls" / "epic"
            self.assertFalse((epic_root / "Manifests" / "epic1.item").exists())

    def test_sync_gog_writes_client_and_game_entries(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            gog_dir = tmp / "Games" / "Heroic" / "GOG Game"
            gog_dir.mkdir(parents=True)
            cfg = _make_heroic_config(
                tmp,
                {
                    "gog_installed": {
                        "installed": [{"appName": "12345", "install_path": str(gog_dir), "platform": "windows"}]
                    },
                    "gog_library": {"games": [{"appName": "12345", "title": "GOG Test"}]},
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            gog_games = [g for g in snap["games"] if g["runner"] == "gog"]
            self.assertEqual(len(gog_games), 1)
            managed_dir = tmp / "ovls"
            result = heroic_discovery.sync_gog_games(str(prefix), home=tmp, games=gog_games, managed_dir=managed_dir)
            self.assertEqual(len(result["gog"]), 1)
            self.assertIsNotNone(result["client"])
            reg_text = (prefix / "pfx" / "system.reg").read_text(encoding="utf-8")
            self.assertIn("GalaxyClient", reg_text)
            self.assertIn("ovls-12345", reg_text)
            self.assertIn('"gameID"="12345"', reg_text)
            self.assertIn('"startMenu"="GOG Test"', reg_text)

    def test_sync_gog_skips_existing_game_id(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text(
                "WINE REGISTRY Version 2\n"
                "[Software\\\\Wow6432Node\\\\GOG.com\\\\Games\\\\1711230643] 1791559462\n"
                '"gameID"="1711230643"\n'
                '"path"="C:\\\\Program Files (x86)\\\\GOG Galaxy\\\\Games\\\\Game"\n',
                encoding="utf-8",
            )
            game = {
                "runner": "gog",
                "heroic_id": "1711230643",
                "title": "GOG Test",
                "windows_install_path": "Z:\\Games\\Heroic\\GOG Game",
            }
            result = heroic_discovery.sync_gog_games(
                str(prefix), home=tmp, games=[game], managed_dir=tmp / "ovls"
            )
            self.assertEqual(len(result["gog"]), 1)
            entry = result["gog"][0]
            self.assertEqual(entry["status"], "skipped_duplicate_game_id")
            self.assertIn(
                "Software\\Wow6432Node\\GOG.com\\Games\\1711230643",
                entry["existing_sections"],
            )
            self.assertIsNone(entry["registry"])
            reg_text = (prefix / "pfx" / "system.reg").read_text(encoding="utf-8")
            self.assertNotIn("ovls-1711230643", reg_text)
            # The user entry is untouched.
            self.assertIn("[Software\\\\Wow6432Node\\\\GOG.com\\\\Games\\\\1711230643]", reg_text)
            self.assertIn('"gameID"="1711230643"', reg_text)
            self.assertIn('"path"="C:\\\\Program Files (x86)\\\\GOG Galaxy\\\\Games\\\\Game"', reg_text)

    def test_sync_gog_second_run_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            system_reg = prefix / "pfx" / "system.reg"
            system_reg.write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            game = {
                "runner": "gog",
                "heroic_id": "12345",
                "title": "GOG Test",
                "windows_install_path": "Z:\\Games\\Heroic\\GOG Game",
            }
            first = heroic_discovery.sync_gog_games(
                str(prefix), home=tmp, games=[game], managed_dir=tmp / "ovls"
            )
            after_first = system_reg.read_bytes()
            second = heroic_discovery.sync_gog_games(
                str(prefix), home=tmp, games=[game], managed_dir=tmp / "ovls"
            )
            self.assertEqual(system_reg.read_bytes(), after_first)
            self.assertEqual(first["gog"][0]["registry"]["status"], "ok")
            self.assertEqual(second["gog"][0]["registry"]["status"], "ok")
            self.assertFalse(second["gog"][0]["registry"]["written"])

    def test_sync_gog_multiple_games_skips_only_duplicate(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text(
                "WINE REGISTRY Version 2\n"
                "[Software\\\\Wow6432Node\\\\GOG.com\\\\Games\\\\111] 1791559462\n"
                '"gameID"="111"\n',
                encoding="utf-8",
            )
            games = [
                {"runner": "gog", "heroic_id": "111", "title": "Existing",
                 "windows_install_path": "Z:\\Games\\Heroic\\Existing"},
                {"runner": "gog", "heroic_id": "222", "title": "New",
                 "windows_install_path": "Z:\\Games\\Heroic\\New"},
            ]
            result = heroic_discovery.sync_gog_games(
                str(prefix), home=tmp, games=games, managed_dir=tmp / "ovls"
            )
            by_id = {entry["heroic_id"]: entry for entry in result["gog"]}
            self.assertEqual(by_id["111"]["status"], "skipped_duplicate_game_id")
            self.assertEqual(by_id["222"]["registry"]["status"], "ok")
            reg_text = (prefix / "pfx" / "system.reg").read_text(encoding="utf-8")
            self.assertNotIn("ovls-111", reg_text)
            self.assertIn("ovls-222", reg_text)
            self.assertIn('"gameID"="111"', reg_text)
            self.assertIn('"gameID"="222"', reg_text)

    def test_sync_managed_games_dispatches_epic_and_gog(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            epic_dir = tmp / "Games" / "Heroic" / "Epic Game"
            epic_dir.mkdir(parents=True)
            gog_dir = tmp / "Games" / "Heroic" / "GOG Game"
            gog_dir.mkdir(parents=True)
            cfg = _make_heroic_config(
                tmp,
                {
                    "legendary_installed": {
                        "epic1": {
                            "app_name": "epic1",
                            "title": "Epic Test",
                            "install_path": str(epic_dir),
                            "platform": "Windows",
                            "executable": "Fallout4.exe",
                        }
                    },
                    "legendary_metadata": {
                        "asset_infos": {
                            "Windows": {
                                "app_name": "epic1",
                                "asset_id": "epic1",
                                "build_version": "1.0.0",
                                "catalog_item_id": "c80a76de890145edbe0d41679dbccc66",
                                "label_name": "Live-Windows",
                                "namespace": "b7b42e2078524ab386a8b2a9856ef557",
                                "sidecar_rev": 0,
                            }
                        }
                    },
                    "gog_installed": {
                        "installed": [{"appName": "12345", "install_path": str(gog_dir), "platform": "windows"}]
                    },
                    "gog_library": {"games": [{"appName": "12345", "title": "GOG Test"}]},
                },
            )
            snap = heroic_discovery.build_snapshot(str(prefix), heroic_config_dir=str(cfg))
            result = heroic_discovery.sync_managed_games(
                str(prefix), home=tmp, games=snap["games"], managed_dir=tmp / "ovls"
            )
            self.assertEqual(len(result["epic"]), 1)
            self.assertEqual(len(result["gog"]), 1)
            self.assertEqual(result["errors"], [])

    # ------------------------------------------------------------------
    # Update, ownership and cleanup
    # ------------------------------------------------------------------

    def _epic_game(self, tmp, game_id, exe="game.exe", folder=None):
        game_dir = tmp / "Games" / (folder or game_id)
        game_dir.mkdir(parents=True)
        (game_dir / exe).write_bytes(b"stub")
        return {
            "runner": "legendary",
            "heroic_id": game_id,
            "title": f"Epic {game_id}",
            "catalog_item_id": "c80a76de890145edbe0d41679dbccc66",
            "catalog_namespace": "b7b42e2078524ab386a8b2a9856ef557",
            "linux_install_path": str(game_dir),
            "executable": exe,
        }

    def _gog_game(self, game_id, path):
        return {
            "runner": "gog",
            "heroic_id": game_id,
            "title": f"GOG {game_id}",
            "windows_install_path": path,
        }

    def test_sync_epic_updates_changed_install_path_and_executable(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            managed = tmp / "ovls"
            item = managed / "epic" / "Manifests" / "epic1.item"
            heroic_discovery.sync_epic_games(
                str(prefix), home=tmp,
                games=[self._epic_game(tmp, "epic1", "a.exe", folder="A")],
                managed_dir=managed,
            )
            first = json.loads(item.read_text(encoding="utf-8"))
            heroic_discovery.sync_epic_games(
                str(prefix), home=tmp,
                games=[self._epic_game(tmp, "epic1", "b.exe", folder="B")],
                managed_dir=managed,
            )
            second = json.loads(item.read_text(encoding="utf-8"))
            self.assertNotEqual(first["InstallLocation"], second["InstallLocation"])
            self.assertTrue(second["InstallLocation"].endswith("B"))
            self.assertEqual(second["LaunchExecutable"], "b.exe")

    def test_sync_gog_updates_changed_install_path(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            managed = tmp / "ovls"
            heroic_discovery.sync_gog_games(
                str(prefix), home=tmp,
                games=[self._gog_game("111", "Z:\\Games\\One")], managed_dir=managed,
            )
            heroic_discovery.sync_gog_games(
                str(prefix), home=tmp,
                games=[self._gog_game("111", "Z:\\Games\\Two")], managed_dir=managed,
            )
            values = registry.read_section_values(
                prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-111"
            )
            self.assertEqual(values["path"], "Z:\\Games\\Two")

    def test_sync_gog_writes_ownership_marker(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            heroic_discovery.sync_gog_games(
                str(prefix), home=tmp,
                games=[self._gog_game("111", "Z:\\Games\\One")], managed_dir=tmp / "ovls",
            )
            values = registry.read_section_values(
                prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-111"
            )
            self.assertEqual(
                values[heroic_discovery.MANAGED_MARKER_NAME],
                heroic_discovery.MANAGED_MARKER_VALUE,
            )

    def test_sync_gog_skips_unowned_ovls_section(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            registry.ensure_reg_values(
                prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-111",
                {"gameID": "999", "path": "C:\\User\\Game", "startMenu": "User Game"},
            )
            result = heroic_discovery.sync_gog_games(
                str(prefix), home=tmp,
                games=[self._gog_game("111", "Z:\\Games\\One")], managed_dir=tmp / "ovls",
            )
            self.assertEqual(result["gog"][0]["status"], "skipped_unowned_section")
            values = registry.read_section_values(
                prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-111"
            )
            self.assertEqual(values["gameID"], "999")
            self.assertEqual(values["path"], "C:\\User\\Game")
            self.assertNotIn(heroic_discovery.MANAGED_MARKER_NAME, values)

    def test_sync_gog_upgrades_legacy_unmarked_section(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            registry.ensure_reg_values(
                prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-111",
                {"gameID": "111", "path": "Z:\\Old", "startMenu": "Old"},
            )
            heroic_discovery.sync_gog_games(
                str(prefix), home=tmp,
                games=[self._gog_game("111", "Z:\\New")], managed_dir=tmp / "ovls",
            )
            values = registry.read_section_values(
                prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-111"
            )
            self.assertEqual(values["path"], "Z:\\New")
            self.assertEqual(
                values[heroic_discovery.MANAGED_MARKER_NAME],
                heroic_discovery.MANAGED_MARKER_VALUE,
            )

    def test_cleanup_removes_only_stale_managed_records(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            managed = tmp / "ovls"
            epic_keep = self._epic_game(tmp, "epic1", folder="EpicOne")
            epic_stale = self._epic_game(tmp, "epic2", folder="EpicTwo")
            gog_keep = self._gog_game("111", "Z:\\Games\\One")
            gog_stale = self._gog_game("222", "Z:\\Games\\Two")
            heroic_discovery.sync_managed_games(
                str(prefix), home=tmp,
                games=[epic_keep, epic_stale, gog_keep, gog_stale], managed_dir=managed,
            )
            manifests = managed / "epic" / "Manifests"
            self.assertTrue((manifests / "epic1.item").is_file())
            self.assertTrue((manifests / "epic2.item").is_file())
            result = heroic_discovery.sync_managed_games(
                str(prefix), home=tmp, games=[epic_keep, gog_keep], managed_dir=managed,
                cleanup=True,
            )
            self.assertFalse((manifests / "epic2.item").exists())
            self.assertTrue((manifests / "epic1.item").is_file())
            reg_text = (prefix / "pfx" / "system.reg").read_text(encoding="utf-8")
            self.assertNotIn("ovls-222", reg_text)
            self.assertIn("ovls-111", reg_text)
            self.assertEqual(result["cleanup"]["gog_removed"], [
                r"Software\Wow6432Node\GOG.com\Games\ovls-222"
            ])
            self.assertEqual(result["cleanup"]["errors"], [])

    def test_cleanup_keeps_unowned_and_mismatched_sections(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            system_reg = prefix / "pfx" / "system.reg"
            system_reg.write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            # No marker: a legacy/foreign section is never removed.
            registry.ensure_reg_values(
                prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-777",
                {"gameID": "777", "path": "C:\\User\\Seven"},
            )
            # Marker present but gameID does not match the section suffix.
            registry.ensure_reg_values(
                prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-778",
                {
                    "gameID": "999",
                    "path": "C:\\User\\Nine",
                    heroic_discovery.MANAGED_MARKER_NAME: heroic_discovery.MANAGED_MARKER_VALUE,
                },
            )
            before = system_reg.read_bytes()
            result = heroic_discovery.cleanup_managed_games(str(prefix), home=tmp, games=[])
            self.assertEqual(system_reg.read_bytes(), before)
            self.assertEqual(result["gog_removed"], [])
            # Only the marked section is considered; the unmarked one is never
            # even a cleanup candidate.
            self.assertEqual(
                result["gog_kept"], [r"Software\Wow6432Node\GOG.com\Games\ovls-778"]
            )

    def test_cleanup_keeps_foreign_sections_and_protected_ids(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            system_reg = prefix / "pfx" / "system.reg"
            system_reg.write_text(
                "WINE REGISTRY Version 2\n"
                "[Software\\\\Wow6432Node\\\\GOG.com\\\\Games\\\\1711230643] 1791559462\n"
                '"gameID"="1711230643"\n'
                '"path"="C:\\\\GOG Galaxy\\\\Game"\n',
                encoding="utf-8",
            )
            heroic_discovery.sync_gog_games(
                str(prefix), home=tmp,
                games=[self._gog_game("111", "Z:\\Games\\One")], managed_dir=tmp / "ovls",
            )
            result = heroic_discovery.cleanup_managed_games(
                str(prefix), home=tmp, games=[], protected_ids=["111"]
            )
            reg_text = system_reg.read_text(encoding="utf-8")
            self.assertIn("Games\\\\1711230643", reg_text)
            self.assertIn("ovls-111", reg_text)
            self.assertEqual(result["gog_removed"], [])

    def test_cleanup_clears_shared_keys_only_without_games(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            managed = tmp / "ovls"
            epic = self._epic_game(tmp, "epic1")
            gog = self._gog_game("111", "Z:\\Games\\One")
            heroic_discovery.sync_managed_games(
                str(prefix), home=tmp, games=[epic, gog], managed_dir=managed,
            )
            self.assertIn(
                "AppDataPath",
                registry.read_section_values(prefix, heroic_discovery.EPIC_LAUNCHER_KEY),
            )
            self.assertIn(
                "client",
                registry.read_section_values(prefix, heroic_discovery.GOG_CLIENT_KEY),
            )
            # Games still present: shared values stay.
            heroic_discovery.cleanup_managed_games(
                str(prefix), home=tmp, games=[epic, gog], managed_dir=managed,
            )
            self.assertIn(
                "AppDataPath",
                registry.read_section_values(prefix, heroic_discovery.EPIC_LAUNCHER_KEY),
            )
            # No games left: shared values are removed.
            result = heroic_discovery.cleanup_managed_games(
                str(prefix), home=tmp, games=[], managed_dir=managed,
            )
            self.assertNotIn(
                "AppDataPath",
                registry.read_section_values(prefix, heroic_discovery.EPIC_LAUNCHER_KEY) or {},
            )
            self.assertNotIn(
                "client",
                registry.read_section_values(prefix, heroic_discovery.GOG_CLIENT_KEY) or {},
            )
            self.assertEqual(result["shared"]["epic_appdata_path"], "removed")
            self.assertEqual(result["shared"]["gog_client"], "removed")

    def test_sync_epic_does_not_rewrite_unchanged_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            managed = tmp / "ovls"
            game = self._epic_game(tmp, "epic1")
            heroic_discovery.sync_epic_games(
                str(prefix), home=tmp, games=[game], managed_dir=managed,
            )
            with mock.patch.object(heroic_discovery, "_write_bytes_atomic") as writer:
                heroic_discovery.sync_epic_games(
                    str(prefix), home=tmp, games=[game], managed_dir=managed,
                )
            writer.assert_not_called()

    def test_sync_without_z_mapping_does_not_raise(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "dosdevices" / "z:").unlink()
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            epic = self._epic_game(tmp, "epic1")
            epic["windows_install_path"] = "C:\\Epic\\Game"
            gog = self._gog_game("111", None)
            gog["linux_install_path"] = str(tmp / "Games" / "EpicOne")
            result = heroic_discovery.sync_managed_games(
                str(prefix), home=tmp, games=[epic, gog], managed_dir=tmp / "ovls",
            )
            self.assertIsNone(result["client"])
            self.assertEqual(result["gog"][0]["registry"]["status"], "ok")
            self.assertIsNone(result["epic"][0]["app_data_path"])

    def test_sync_without_registry_reports_status(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            epic = self._epic_game(tmp, "epic1")
            gog = self._gog_game("111", "Z:\\Games\\One")
            result = heroic_discovery.sync_managed_games(
                str(prefix), home=tmp, games=[epic, gog], managed_dir=tmp / "ovls",
            )
            self.assertEqual(result["gog"][0]["registry"]["status"], "no_registry")
            self.assertEqual(result["client"]["status"], "no_registry")
            self.assertEqual(result["epic"][0]["registry"]["status"], "no_registry")
            self.assertTrue((tmp / "ovls" / "epic" / "Manifests" / "epic1.item").is_file())

    def test_cleanup_keeps_foreign_shared_values(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            registry.ensure_reg_values(
                prefix, heroic_discovery.EPIC_LAUNCHER_KEY,
                {"AppDataPath": "C:\\ProgramData\\Epic\\Data"},
            )
            registry.ensure_reg_values(
                prefix, heroic_discovery.GOG_CLIENT_KEY,
                {"client": "C:\\Program Files (x86)\\GOG Galaxy"},
            )
            result = heroic_discovery.cleanup_managed_games(
                str(prefix), home=tmp, games=[], managed_dir=tmp / "ovls"
            )
            self.assertEqual(result["shared"]["epic_appdata_path"], "not_owned")
            self.assertEqual(result["shared"]["gog_client"], "not_owned")
            self.assertEqual(
                registry.read_section_values(prefix, heroic_discovery.EPIC_LAUNCHER_KEY)["AppDataPath"],
                "C:\\ProgramData\\Epic\\Data",
            )
            self.assertEqual(
                registry.read_section_values(prefix, heroic_discovery.GOG_CLIENT_KEY)["client"],
                "C:\\Program Files (x86)\\GOG Galaxy",
            )

    def test_cleanup_dry_run_reports_without_writing(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            system_reg = prefix / "pfx" / "system.reg"
            system_reg.write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            managed = tmp / "ovls"
            heroic_discovery.sync_managed_games(
                str(prefix), home=tmp,
                games=[self._epic_game(tmp, "epic1"), self._gog_game("111", "Z:\\Games\\One")],
                managed_dir=managed,
            )
            before = system_reg.read_bytes()
            item = managed / "epic" / "Manifests" / "epic1.item"
            result = heroic_discovery.cleanup_managed_games(
                str(prefix), home=tmp, games=[], managed_dir=managed, dry_run=True
            )
            self.assertEqual(system_reg.read_bytes(), before)
            self.assertTrue(item.is_file())
            self.assertEqual(
                result["gog_removed"], [r"Software\Wow6432Node\GOG.com\Games\ovls-111"]
            )
            self.assertEqual(result["epic_removed"], [str(item)])

    def test_cleanup_without_registry_reports_no_registry(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            result = heroic_discovery.cleanup_managed_games(
                str(prefix), home=tmp, games=[], managed_dir=tmp / "ovls"
            )
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["shared"]["epic_appdata_path"], "no_registry")
            self.assertEqual(result["shared"]["gog_client"], "no_registry")

    def test_purge_managed_data_removes_owned_and_keeps_foreign(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text(
                "WINE REGISTRY Version 2\n"
                "[Software\\\\Wow6432Node\\\\GOG.com\\\\Games\\\\1711230643] 1791559462\n"
                '"gameID"="1711230643"\n'
                '"path"="C:\\\\User\\\\Game"\n',
                encoding="utf-8",
            )
            managed = tmp / "ovls"
            heroic_discovery.sync_managed_games(
                str(prefix), home=tmp,
                games=[self._epic_game(tmp, "epic1"), self._gog_game("111", "Z:\\Games\\One")],
                managed_dir=managed,
            )
            item = managed / "epic" / "Manifests" / "epic1.item"
            self.assertTrue(item.is_file())

            result = heroic_discovery.purge_managed_data(
                str(prefix), home=tmp, managed_dir=managed
            )

            self.assertFalse(item.exists())
            self.assertFalse((managed / "epic").exists())
            self.assertEqual(
                result["gog_removed"], [r"Software\Wow6432Node\GOG.com\Games\ovls-111"]
            )
            reg_text = (prefix / "pfx" / "system.reg").read_text(encoding="utf-8")
            self.assertNotIn("ovls-111", reg_text)
            self.assertIn("Games\\\\1711230643", reg_text)
            self.assertNotIn("AppDataPath", reg_text)
            self.assertNotIn('"client"', reg_text)

    def test_purge_managed_data_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            system_reg = prefix / "pfx" / "system.reg"
            system_reg.write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            managed = tmp / "ovls"
            heroic_discovery.sync_managed_games(
                str(prefix), home=tmp,
                games=[self._gog_game("111", "Z:\\Games\\One")], managed_dir=managed,
            )
            before = system_reg.read_bytes()
            result = heroic_discovery.purge_managed_data(
                str(prefix), home=tmp, managed_dir=managed, dry_run=True
            )
            self.assertEqual(system_reg.read_bytes(), before)
            self.assertIn(r"Software\Wow6432Node\GOG.com\Games\ovls-111", result["gog_removed"])
            self.assertTrue((managed / "gog").exists() is False)  # never created

    def test_empty_games_keep_records_without_cleanup_flag(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
            managed = tmp / "ovls"
            heroic_discovery.sync_managed_games(
                str(prefix), home=tmp, games=[self._gog_game("111", "Z:\\Games\\One")],
                managed_dir=managed,
            )
            heroic_discovery.sync_managed_games(
                str(prefix), home=tmp, games=[], managed_dir=managed,
            )
            self.assertIn(
                "ovls-111", (prefix / "pfx" / "system.reg").read_text(encoding="utf-8")
            )


class HeroicDiscoveryExtensionIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ovls-hdisc-"))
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
        # Isolate from real Heroic config on the host.
        self._heroic_patch = mock.patch("heroic.find_all_heroic_configs", return_value=[])
        self._heroic_patch.start()

    def tearDown(self):
        self._heroic_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_install_writes_heroic_discovery_snapshot(self):
        import extension_installer

        result = extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self.assertIn(result["status"], ("installed", "unchanged"))
        snap_path = self.target / "heroic-discovery.json"
        self.assertTrue(snap_path.is_file())
        data = json.loads(snap_path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["games"], [])
        self.assertIn("prefix_path", data)

    def test_remove_extension_removes_heroic_discovery(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        removed = extension_installer.remove_extension(str(self.prefix))
        self.assertIn("heroic-discovery.json", removed["removed_files"])
        self.assertFalse((self.target / "heroic-discovery.json").exists())

    def test_invalid_heroic_snapshot_type_reported(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        snap_path = self.target / "heroic-discovery.json"
        snap_path.unlink()
        snap_path.mkdir()  # bad type
        result = extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self.assertEqual(result["status"], "invalid_managed_file")

    def test_refresh_heroic_snapshot_writes_file(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        snap_path = self.target / "heroic-discovery.json"
        snap_path.unlink()
        result = extension_installer.refresh_heroic_snapshot(str(self.prefix), home=self.home)
        self.assertEqual(result["status"], "written")
        self.assertTrue(snap_path.is_file())

    def test_install_extension_runs_managed_sync(self):
        import extension_installer

        with mock.patch.object(
            heroic_discovery,
            "sync_managed_games",
            return_value={"epic": [], "gog": [], "client": None, "errors": []},
        ) as sync:
            extension_installer.install_extension(
                str(self.ext_source), str(self.prefix), home=self.home
            )
        sync.assert_called_once()
        args, kwargs = sync.call_args
        self.assertEqual(args[0], str(self.prefix))
        self.assertEqual(kwargs["home"], self.home)
        self.assertEqual(kwargs["games"], [])

    def test_refresh_heroic_snapshot_returns_sync_result(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        (self.target / "heroic-discovery.json").unlink()
        marker = {"epic": [], "gog": [], "client": None, "errors": []}
        with mock.patch.object(heroic_discovery, "sync_managed_games", return_value=marker):
            result = extension_installer.refresh_heroic_snapshot(str(self.prefix), home=self.home)
        self.assertEqual(result["status"], "written")
        self.assertEqual(result["sync"], marker)

    def test_refresh_reports_error_when_sync_fails(self):
        import extension_installer

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        with mock.patch.object(
            heroic_discovery, "sync_managed_games", side_effect=RuntimeError("boom")
        ):
            result = extension_installer.refresh_heroic_snapshot(str(self.prefix), home=self.home)
        self.assertEqual(result["status"], "error")
        self.assertIn("boom", result["reason"])

    def test_install_continues_when_sync_fails(self):
        import extension_installer

        with mock.patch.object(
            heroic_discovery, "sync_managed_games", side_effect=RuntimeError("boom")
        ):
            result = extension_installer.install_extension(
                str(self.ext_source), str(self.prefix), home=self.home
            )
        self.assertEqual(result["status"], "installed")
        self.assertTrue((self.target / "heroic-discovery.json").is_file())

    def _managed_section(self):
        import registry

        (self.prefix / "pfx" / "system.reg").write_text(
            "WINE REGISTRY Version 2\n", encoding="utf-8"
        )
        registry.ensure_reg_values(
            self.prefix,
            r"Software\Wow6432Node\GOG.com\Games\ovls-777",
            {
                "gameID": "777",
                "path": "C:\\Old\\Game",
                heroic_discovery.MANAGED_MARKER_NAME: heroic_discovery.MANAGED_MARKER_VALUE,
            },
        )

    def test_refresh_skips_cleanup_when_heroic_absent(self):
        import extension_installer
        import registry

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self._managed_section()
        result = extension_installer.refresh_heroic_snapshot(str(self.prefix), home=self.home)
        self.assertIn(result["status"], ("unchanged", "written"))
        values = registry.read_section_values(
            self.prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-777"
        )
        self.assertEqual(values["gameID"], "777")

    def test_refresh_blocks_cleanup_when_heroic_store_unreadable(self):
        import extension_installer
        import registry

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self._managed_section()
        cfg = _make_heroic_config(self.tmp, {})
        (cfg / "gog_store").mkdir(exist_ok=True)
        (cfg / "gog_store" / "installed.json").write_text("{broken", encoding="utf-8")
        with mock.patch.object(heroic, "find_all_heroic_configs", return_value=[cfg]), \
                mock.patch.object(
                    heroic_discovery, "managed_data_dir", return_value=self.tmp / "ovls"
                ):
            result = extension_installer.refresh_heroic_snapshot(str(self.prefix), home=self.home)
        self.assertIn(result["status"], ("unchanged", "written"))
        values = registry.read_section_values(
            self.prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-777"
        )
        self.assertEqual(values["gameID"], "777")

    def test_refresh_cleans_stale_records_when_heroic_present(self):
        import extension_installer
        import registry

        extension_installer.install_extension(
            str(self.ext_source), str(self.prefix), home=self.home
        )
        self._managed_section()
        cfg = _make_heroic_config(self.tmp, {})
        with mock.patch.object(heroic, "find_all_heroic_configs", return_value=[cfg]), \
                mock.patch.object(
                    heroic_discovery, "managed_data_dir", return_value=self.tmp / "ovls"
                ):
            result = extension_installer.refresh_heroic_snapshot(str(self.prefix), home=self.home)
        self.assertIn(result["status"], ("unchanged", "written"))
        self.assertIsNone(
            registry.read_section_values(
                self.prefix, r"Software\Wow6432Node\GOG.com\Games\ovls-777"
            )
        )


class HeroicDiscoveryConflictTest(unittest.TestCase):
    """Conflicting Native/Flatpak entries must not reach the snapshot silently."""

    def _two_configs(self, tmp: Path, native_path: Path, flatpak_path: Path):
        import heroic

        native = tmp / "native-heroic"
        flatpak = tmp / "flatpak-heroic"
        for cfg in (native, flatpak):
            cfg.mkdir(parents=True, exist_ok=True)
            _write_json(cfg / "config.json", {"defaultSettings": {}})
        _write_json(native / "gog_store" / "installed.json",
                    {"installed": [{"appName": "g1", "install_path": str(native_path)}]})
        _write_json(flatpak / "gog_store" / "installed.json",
                    {"installed": [{"appName": "g1", "install_path": str(flatpak_path)}]})
        return [native, flatpak]

    def test_conflict_excluded_and_reported_in_errors(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            native_path = _make_game_dir(tmp, "NativeGame")
            flatpak_path = _make_game_dir(tmp, "FlatpakGame")
            configs = self._two_configs(tmp, native_path, flatpak_path)
            with mock.patch.object(heroic, "find_all_heroic_configs", return_value=configs):
                snap = heroic_discovery.build_snapshot(str(prefix))
            self.assertEqual(snap["games"], [])
            reasons = [e["reason"] for e in snap["errors"]]
            self.assertIn("conflicting_install_path", reasons)
            entry = [e for e in snap["errors"] if e["reason"] == "conflicting_install_path"][0]
            self.assertEqual(entry["runner"], "gog")
            self.assertEqual(entry["heroic_id"], "g1")

    def test_snapshot_schema_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            native_path = _make_game_dir(tmp, "NativeGame")
            flatpak_path = _make_game_dir(tmp, "FlatpakGame")
            configs = self._two_configs(tmp, native_path, flatpak_path)
            with mock.patch.object(heroic, "find_all_heroic_configs", return_value=configs):
                snap = heroic_discovery.build_snapshot(str(prefix))
            self.assertEqual(snap["schema_version"], 1)
            self.assertEqual(sorted(snap.keys()),
                             ["errors", "games", "generated_at", "prefix_path", "schema_version"])

    def test_conflict_does_not_block_other_games(self):
        import heroic

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            prefix = _make_prefix(tmp)
            native_path = _make_game_dir(tmp, "NativeGame")
            flatpak_path = _make_game_dir(tmp, "FlatpakGame")
            ok_path = _make_game_dir(tmp, "GoodGame")
            native = tmp / "native-heroic"
            flatpak = tmp / "flatpak-heroic"
            for cfg in (native, flatpak):
                cfg.mkdir(parents=True, exist_ok=True)
                _write_json(cfg / "config.json", {"defaultSettings": {}})
            _write_json(native / "gog_store" / "installed.json", {"installed": [
                {"appName": "g1", "install_path": str(native_path)},
                {"appName": "ok", "install_path": str(ok_path)},
            ]})
            _write_json(flatpak / "gog_store" / "installed.json", {"installed": [
                {"appName": "g1", "install_path": str(flatpak_path)},
            ]})
            with mock.patch.object(heroic, "find_all_heroic_configs", return_value=[native, flatpak]):
                snap = heroic_discovery.build_snapshot(str(prefix))
            self.assertEqual([g["heroic_id"] for g in snap["games"]], ["ok"])
            self.assertTrue(any(e["reason"] == "conflicting_install_path" for e in snap["errors"]))

    def test_old_snapshot_without_conflict_reason_still_loads(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "heroic-discovery.json"
            p.write_text(json.dumps({
                "schema_version": 1,
                "generated_at": "2026-12-01T00:00:00Z",
                "prefix_path": "/p",
                "games": [],
                "errors": [],
            }), encoding="utf-8")
            data, err = heroic_discovery.load_snapshot(p)
            self.assertIsNone(err)
            self.assertEqual(data["schema_version"], 1)

    def test_snapshot_bytes_and_semantic_stable_with_new_reason(self):
        snap = {
            "schema_version": 1,
            "generated_at": "2026-12-01T00:00:00Z",
            "prefix_path": "/p",
            "games": [],
            "errors": [{"runner": "gog", "heroic_id": "g1", "title": "G",
                        "reason": "conflicting_install_path"}],
        }
        raw = heroic_discovery.snapshot_bytes(snap)
        self.assertIn(b"conflicting_install_path", raw)
        parsed = json.loads(raw.decode("utf-8"))
        self.assertEqual(parsed["schema_version"], 1)
        # semantic_snapshot ignores only generated_at
        self.assertEqual(
            heroic_discovery.semantic_snapshot(parsed)["errors"][0]["reason"],
            "conflicting_install_path",
        )


class HeroicDiscoverySnapshotValidationTest(unittest.TestCase):
    def test_load_snapshot_rejects_wrong_schema(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "heroic-discovery.json"
            p.write_text(json.dumps({"schema_version": 999, "games": []}), encoding="utf-8")
            data, err = heroic_discovery.load_snapshot(p)
            self.assertIsNone(data)
            self.assertEqual(err, "invalid:schema_version")

    def test_load_snapshot_rejects_non_object(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "heroic-discovery.json"
            p.write_text("[]", encoding="utf-8")
            data, err = heroic_discovery.load_snapshot(p)
            self.assertIsNone(data)
            self.assertEqual(err, "invalid:not_object")

    def test_load_snapshot_rejects_games_not_list(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "heroic-discovery.json"
            p.write_text(json.dumps({"schema_version": 1, "games": {}}), encoding="utf-8")
            data, err = heroic_discovery.load_snapshot(p)
            self.assertIsNone(data)
            self.assertEqual(err, "invalid:games")

    def test_refresh_invalid_managed_file_reports_error(self):
        import extension_installer

        tmp = Path(tempfile.mkdtemp(prefix="ovls-hdisc-"))
        try:
            prefix = tmp / "compatdata"
            dosdevices = prefix / "pfx" / "dosdevices"
            dosdevices.mkdir(parents=True)
            zroot = tmp / "zroot"
            home = zroot / "home" / "deck"
            home.mkdir(parents=True)
            (dosdevices / "z:").symlink_to(zroot, target_is_directory=True)
            vortex = prefix / "pfx" / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Vortex"
            (vortex / "plugins").mkdir(parents=True)
            ext_source = Path(__file__).resolve().parents[2] / "src" / "extension"
            target = vortex / "plugins" / "ovls-linux-support"
            with mock.patch("heroic.find_all_heroic_configs", return_value=[]):
                extension_installer.install_extension(str(ext_source), str(prefix), home=home)
                snap_path = target / "heroic-discovery.json"
                snap_path.unlink()
                snap_path.mkdir()
                result = extension_installer.refresh_heroic_snapshot(str(prefix), home=home)
            self.assertEqual(result["status"], "invalid_managed_file")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_package_verify_refreshes_heroic_snapshot(self):
        import extension_installer
        import package

        tmp = Path(tempfile.mkdtemp(prefix="ovls-hdisc-verify-"))
        try:
            prefix = tmp / "compatdata"
            (prefix / "pfx" / "drive_c").mkdir(parents=True)
            with mock.patch.object(package, "detect_prefix", return_value=prefix),                  mock.patch.object(package, "manifest_status", return_value={"status": "ok", "version": "0", "expected_version": "0", "missing": [], "modified": [], "unsafe": []}),                  mock.patch.object(package.shortcuts, "status", return_value={"status": "ok"}),                  mock.patch.object(package.desktop, "_wrapper_path", return_value=tmp / "ovls-nxm"),                  mock.patch.object(package, "_read_text", return_value=str(package.installed_entry_point())),                  mock.patch.object(package, "_find_extension_dir", return_value=tmp / "ext"),                  mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=False),                  mock.patch.object(package.steam_shortcuts, "status", return_value={"status": "ok"}),                  mock.patch.object(package.installer, "verify", return_value={"status": "ok"}),                  mock.patch.object(extension_installer, "refresh_heroic_snapshot", return_value={"status": "unchanged", "target": "x"}) as refresh:
                result = package.verify(prefix=str(prefix))
            self.assertEqual(result["status"], "ok")
            refresh.assert_called_once_with(str(prefix))
            self.assertEqual(result.get("heroic_discovery_snapshot", {}).get("status"), "unchanged")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_package_update_refreshes_heroic_snapshot(self):
        """Update goes through package.install(update=True) and must refresh snapshot."""
        import extension_installer
        import package

        tmp = Path(tempfile.mkdtemp(prefix="ovls-hdisc-update-"))
        try:
            prefix = tmp / "compatdata"
            (prefix / "pfx" / "drive_c").mkdir(parents=True)
            app_root = tmp / "app"
            app_root.mkdir()
            (app_root / package.MANIFEST_NAME).write_text("{}", encoding="utf-8")
            with mock.patch.object(package, "app_root", return_value=app_root), \
                 mock.patch.object(package, "detect_prefix", return_value=prefix), \
                 mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=True), \
                 mock.patch.object(package.heroic_shortcuts, "wait_until_closed", return_value=True), \
                 mock.patch.object(package, "copy_tree", return_value={"status": "unchanged", "app": "x", "files": 0, "backup": None, "previous": True, "refresh": True}), \
                 mock.patch.object(package, "save_prefix"), \
                 mock.patch.object(package, "manifest_status", return_value={"status": "ok", "version": "0", "expected_version": "0", "missing": [], "modified": [], "unsafe": []}), \
                 mock.patch.object(package.installer, "install", return_value={"status": "ok"}), \
                 mock.patch.object(package.desktop, "install_handler", return_value={"status": "ok"}), \
                 mock.patch.object(package.shortcuts, "install", return_value={"status": "ok"}), \
                 mock.patch.object(package.steam_shortcuts, "integrate", return_value={"status": "ok"}), \
                 mock.patch.object(extension_installer, "refresh_heroic_snapshot", return_value={"status": "written", "target": "x"}) as refresh:
                result = package.install(prefix=str(prefix), update=True)
            refresh.assert_called_once_with(str(prefix))
            self.assertEqual(result.get("heroic_discovery_snapshot", {}).get("status"), "written")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_uninstall_restores_before_launch_and_removes_refresher_script(self):
        """Uninstall delegates to heroic_shortcuts.restore (which handles hook + script cleanup)."""
        import heroic_shortcuts
        import package

        tmp = Path(tempfile.mkdtemp(prefix="ovls-hdisc-uninstall-"))
        try:
            prefix = tmp / "compatdata"
            (prefix / "pfx" / "drive_c").mkdir(parents=True)
            isolated_data = tmp / "data"
            env = mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(isolated_data)}, clear=False)
            env.start()
            self.addCleanup(env.stop)
            script = heroic_shortcuts.refresher_script_path()
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text("#!/bin/sh\n# Managed by OVLS — do not edit.\nexit 0\n", encoding="utf-8")
            os.chmod(script, 0o755)

            restore_result = {"status": "ok", "restored": [{"app_name": "vtx1", "field": "beforeLaunchScriptPath"}]}
            with mock.patch.object(heroic_shortcuts.desktop, "data_home", return_value=isolated_data), \
                 mock.patch.object(package, "detect_prefix", return_value=prefix), \
                 mock.patch.object(package.extension_installer, "is_installed", return_value=True), \
                 mock.patch.object(package, "_is_heroic_vortex_prefix", return_value=True), \
                 mock.patch.object(package.heroic_shortcuts, "restore", return_value=restore_result) as restore_mock, \
                 mock.patch.object(package.installer, "uninstall", return_value={"status": "ok"}), \
                 mock.patch.object(package, "remove_copy", return_value={"status": "ok"}), \
                 mock.patch.object(package, "remove_user_logs", return_value={"status": "ok"}), \
                 mock.patch.object(package, "remove_config"), \
                 mock.patch.object(package, "_remove_owned_temp_files", return_value=0), \
                 mock.patch.object(package, "_remove_update_cache_files", return_value=0), \
                 mock.patch.object(package, "_remove_owned_probe_files", return_value=0), \
                 mock.patch.object(package, "_remove_registry_backups", return_value=0), \
                 mock.patch.object(package.desktop, "remove_mimeapps_backups", return_value=0), \
                 mock.patch.object(package.steam_shortcuts, "cleanup_orphaned_temps", return_value=0), \
                 mock.patch.object(package, "remove_backups", return_value=0), \
                 mock.patch.object(package, "_remove_empty_dir", return_value=False):
                result = package.uninstall(prefix=str(prefix))
            restore_mock.assert_called_once()
            self.assertEqual(restore_mock.call_args.kwargs.get("prefix"), str(prefix))
            self.assertEqual(result.get("heroic_restore"), restore_result)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
