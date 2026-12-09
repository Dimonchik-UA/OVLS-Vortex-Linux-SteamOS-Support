"""Tests for the non-fatal Steam shortcut integration."""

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

import steam  # noqa: E402
import steam_shortcuts as ss  # noqa: E402

FIXTURE = HERE / "fixtures" / "shortcuts.vdf"
INSTALLER_APPID = -1994544712
INTEGRATED_APPID = -252572324


def _entry(kind, name, value):
    payload = value + b"\0" if kind == 1 else value
    return bytes([kind]) + name + b"\0" + payload


class SteamShortcutsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ovls-steam-shortcuts-", dir=str(HERE)))
        self.home = self.root / "home"
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.steam_root = self.home / ".local" / "share" / "Steam"
        self.user_config = self.steam_root / "userdata" / "111111111" / "config"
        self.user_config.mkdir(parents=True)
        self.path = self.user_config / "shortcuts.vdf"
        shutil.copy2(FIXTURE, self.path)
        self.original = FIXTURE.read_bytes()
        self.artwork_source = self.root / "artwork-source"
        self.artwork_source.mkdir()

        self.env = mock.patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "XDG_DATA_HOME": str(self.data),
                "XDG_CONFIG_HOME": str(self.config),
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        for target, name, replacement in (
            (steam, "find_steam_root", lambda: str(self.steam_root)),
            (ss, "_steam_running", lambda: False),
            (ss, "_artwork_source_dir", lambda: self.artwork_source),
        ):
            patcher = mock.patch.object(target, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _prefix(self, appid):
        return self.steam_root / "steamapps" / "compatdata" / str(appid & 0xFFFFFFFF)

    def _root(self, path=None):
        root, trailing = ss.parse((path or self.path).read_bytes())
        return root, trailing

    def _find(self, root, appid):
        return ss._match_appid(root, appid)

    def _vdf(self, records, trailing=b"\x08\x08"):
        body = b"".join(
            b"\x00" + str(index).encode() + b"\x00" + entries + b"\x08"
            for index, entries in enumerate(records)
        )
        return b"\x00shortcuts\x00" + body + trailing

    def _record(self, appid=None, exe=b'"old"', extra=b""):
        entries = b""
        if appid is not None:
            entries += _entry(2, b"appid", (appid & 0xFFFFFFFF).to_bytes(4, "little"))
        return (
            entries
            + _entry(1, b"AppName", b"Old Vortex")
            + _entry(1, b"Exe", exe)
            + extra
        )

    def _seed_artwork(self):
        for name, _ in ss.ARTWORK_ASSETS:
            (self.artwork_source / name).write_bytes(b"ovls-" + name.encode())

    def _artwork_data(self):
        return {
            name: (self.artwork_source / name).read_bytes()
            for name, _ in ss.ARTWORK_ASSETS
        }

    def _baseline_payload(self):
        return json.loads(ss.baseline_path().read_text(encoding="utf-8"))

    def _write_baseline(self, payload):
        ss.baseline_path().write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def _seed_snapshot(self, stamp, data=None, artwork=None):
        steam_dir = ss._backup_dir() / stamp / "steam"
        steam_dir.mkdir(parents=True)
        (steam_dir / "111111111-shortcuts.vdf").write_bytes(
            self.original if data is None else data
        )
        for name, data in (artwork or {}).items():
            (steam_dir / f"111111111-{name}").write_bytes(data)
        return steam_dir

    def _rename_in_snapshot(self, steam_dir, name):
        path = steam_dir / "111111111-shortcuts.vdf"
        root, trailing = ss.parse(path.read_bytes())
        target = self._find(root, INSTALLER_APPID)
        ss._set_string(target[2], b"AppName", name)
        path.write_bytes(ss._write_map(root) + trailing)

    def test_fixture_roundtrip_is_byte_identical(self):
        root, trailing = ss.parse(self.original)
        self.assertEqual(ss._write_map(root) + trailing, self.original)
        self.assertTrue(trailing)
        self.assertTrue(set(trailing) == {8})

    def test_negative_appid_updates_only_its_record(self):
        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["appid"], INSTALLER_APPID)
        self.assertTrue(result["changed"])
        self.assertEqual(Path(result["backup"]).read_bytes(), self.original)

        old_root, _ = ss.parse(self.original)
        new_root, trailing = self._root()
        self.assertTrue(set(trailing) == {8})
        target = self._find(new_root, INSTALLER_APPID)
        for name, value in ss.desired_fields().items():
            self.assertEqual(ss._string(target[2], name), value)
        self.assertEqual(ss._int_value(target[2], b"appid"), INSTALLER_APPID)
        for index in (0, 2):
            self.assertEqual(
                ss._write_entry(old_root[2][index]), ss._write_entry(new_root[2][index])
            )

    def test_saved_appid_is_used_for_an_already_integrated_shortcut(self):
        appid = INTEGRATED_APPID
        result = ss.integrate(self._prefix(12345), saved_appid=appid)

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["appid"], appid)
        root, _ = self._root()
        target = self._find(root, appid)
        self.assertEqual(ss._string(target[2], b"AppName"), b"Vortex (OVLS)")

        written = self.path.read_bytes()
        repeated = ss.integrate(self._prefix(12345), saved_appid=appid)
        self.assertEqual(repeated["status"], "ok")
        self.assertFalse(repeated["changed"])
        self.assertEqual(self.path.read_bytes(), written)

    def test_multiple_userdata_files_keep_other_files_untouched(self):
        other = self.steam_root / "userdata" / "222222222" / "config" / "shortcuts.vdf"
        other.parent.mkdir(parents=True)
        other_data = self._vdf([self._record(12345)])
        other.write_bytes(other_data)

        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(other.read_bytes(), other_data)
        self.assertNotEqual(self.path.read_bytes(), self.original)

    def test_steam_running_timeout_skips_without_writing(self):
        times = iter([0, 301])
        with mock.patch.object(ss, "_steam_running", return_value=True), \
                mock.patch.object(ss, "_clock", side_effect=lambda: next(times)), \
                mock.patch.object(ss, "_sleep") as sleep:
            self.assertFalse(ss._wait_for_steam(timeout=300))
        sleep.assert_not_called()

        with mock.patch.object(ss, "_wait_for_steam", return_value=False):
            result = ss.integrate(self._prefix(INSTALLER_APPID))
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "steam_running")
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_steam_closed_before_deadline_allows_write(self):
        states = iter([True, True, False])
        times = iter([0, 1])
        with mock.patch.object(ss, "_steam_running", side_effect=lambda: next(states)), \
                mock.patch.object(ss, "_clock", side_effect=lambda: next(times)), \
                mock.patch.object(ss, "_sleep") as sleep:
            self.assertTrue(ss._wait_for_steam(timeout=300))
        sleep.assert_called_once_with(2.0)

    def test_write_failure_is_attention_required(self):
        real_write = ss._write_atomic

        def fail_shortcut_write(path, data, prefix=".ovls-shortcuts-"):
            if Path(path).name == "shortcuts.vdf":
                raise OSError("read-only")
            return real_write(path, data, prefix)

        with mock.patch.object(ss, "_write_atomic", side_effect=fail_shortcut_write):
            result = ss.integrate(self._prefix(INSTALLER_APPID))
        self.assertEqual(result["status"], "attention_required")
        self.assertTrue(result["reason"].startswith("write_failed"))
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_unknown_fields_and_types_are_preserved(self):
        appid = INSTALLER_APPID
        extra = (
            _entry(5, b"WideName", "Wide".encode("utf-16-le") + b"\0")
            + _entry(7, b"BigNumber", (123456789).to_bytes(8, "little"))
            + _entry(3, b"FloatValue", b"\0\0\x80?")
            + _entry(4, b"Pointer", b"\0" * 8)
            + _entry(6, b"Enabled", b"\x01")
        )
        record = (
            _entry(2, b"appid", (appid & 0xFFFFFFFF).to_bytes(4, "little"))
            + _entry(1, b"AppName", b"Old Vortex")
            + _entry(1, b"Exe", b'"old"')
            + _entry(1, b"StartDir", b"/old")
            + _entry(1, b"icon", b"old")
            + extra
        )
        data = b"\x00shortcuts\x00" + b"\x00" + b"0\x00" + record + b"\x08\x08\x08"
        self.path.write_bytes(data)
        root, trailing = ss.parse(data)
        self.assertEqual(ss._write_map(root) + trailing, data)

        result = ss.integrate(self._prefix(appid))

        self.assertEqual(result["status"], "ok", result)
        updated, new_trailing = self._root()
        target = self._find(updated, appid)
        self.assertEqual(
            b"".join(ss._write_entry(entry) for entry in target[2] if entry[0] != 1),
            _entry(2, b"appid", (appid & 0xFFFFFFFF).to_bytes(4, "little")) + extra,
        )
        self.assertEqual(new_trailing, trailing)

    def test_installer_heuristic_is_used_on_first_integration(self):
        appid = 999
        self.path.write_bytes(
            self._vdf([self._record(appid, exe=b'"C:\\vortex-setup.exe"')])
        )

        result = ss.integrate(self._prefix(12345))

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["appid"], appid)
        root, _ = self._root()
        target = self._find(root, appid)
        self.assertEqual(ss._string(target[2], b"Exe"), ss.desired_fields()[b"Exe"])

    def test_installer_heuristic_is_not_used_after_integration(self):
        appid = 999
        data = self._vdf([self._record(appid, exe=b'"C:\\vortex-setup.exe"')])
        self.path.write_bytes(data)

        result = ss.integrate(self._prefix(12345), saved_appid=777)

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "shortcut_not_found")
        self.assertEqual(self.path.read_bytes(), data)

    def test_installer_heuristic_requires_one_match_across_users(self):
        appid = 999
        data = self._vdf([self._record(appid, exe=b'"C:\\vortex-setup.exe"')])
        self.path.write_bytes(data)
        other = self.steam_root / "userdata" / "222222222" / "config" / "shortcuts.vdf"
        other.parent.mkdir(parents=True)
        other.write_bytes(data)

        result = ss.integrate(self._prefix(12345))

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "shortcut_not_found")
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(other.read_bytes(), data)

    def test_appid_match_wins_over_installer_heuristic(self):
        installer_exe = b'"C:\\vortex-setup.exe"'
        self.path.write_bytes(
            self._vdf(
                [
                    self._record(999, exe=installer_exe),
                    self._record(INSTALLER_APPID),
                ]
            )
        )

        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        root, _ = self._root()
        self.assertEqual(ss._string(self._find(root, 999)[2], b"Exe"), installer_exe)
        target = self._find(root, INSTALLER_APPID)
        self.assertEqual(ss._string(target[2], b"Exe"), ss.desired_fields()[b"Exe"])

    def test_no_shortcuts_file_is_skipped(self):
        with mock.patch.object(ss, "_shortcut_files", return_value=[]):
            result = ss.integrate(self._prefix(INSTALLER_APPID))
            state = ss.status(self._prefix(INSTALLER_APPID))
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "no_shortcuts_file")
        self.assertEqual(state["status"], "skipped")
        self.assertEqual(state["reason"], "no_shortcuts_file")

    def test_shortcut_not_found_is_skipped_without_writing(self):
        result = ss.integrate(self._prefix(12345), saved_appid=777)

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "shortcut_not_found")
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_parse_failure_is_attention_required(self):
        self.path.write_bytes(b"\x00shortcuts\x00\x000\x00\x09bad\x00\x08\x08")

        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "attention_required")
        self.assertTrue(result["reason"].startswith("parse_failed"))
        self.assertEqual(ss.status(self._prefix(INSTALLER_APPID))["status"], "attention_required")

    def test_roundtrip_guard_rejects_lossy_data(self):
        with mock.patch.object(ss, "_write_map", return_value=b"broken"):
            with self.assertRaisesRegex(ValueError, "roundtrip mismatch"):
                ss.parse(self.original)

    def test_dry_run_reports_would_update_without_writing_or_waiting(self):
        with mock.patch.object(ss, "_wait_for_steam") as wait, \
                mock.patch.object(ss, "_write_atomic") as write:
            result = ss.integrate(self._prefix(INSTALLER_APPID), dry_run=True)

        self.assertEqual(result["status"], "would_update")
        self.assertTrue(result["changed"])
        self.assertEqual(self.path.read_bytes(), self.original)
        wait.assert_not_called()
        write.assert_not_called()

    def test_write_atomic_preserves_mode_and_removes_temp_file(self):
        mode = self.path.stat().st_mode & 0o7777

        ss._write_atomic(self.path, b"new")

        self.assertEqual(self.path.read_bytes(), b"new")
        self.assertEqual(self.path.stat().st_mode & 0o7777, mode)
        self.assertEqual(list(self.path.parent.glob(".ovls-shortcuts-*")), [])

    def test_write_atomic_removes_temp_on_replace_failure(self):
        with mock.patch.object(ss.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                ss._write_atomic(self.path, b"new")

        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(list(self.path.parent.glob(".ovls-shortcuts-*")), [])


    def test_artwork_is_installed_in_same_profile_with_appid_names(self):
        self._seed_artwork()
        other_grid = self.steam_root / "userdata" / "222222222" / "config" / "grid"
        other_grid.mkdir(parents=True)
        other_file = other_grid / "999p.png"
        other_file.write_bytes(b"other game")

        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        artwork = result["artwork"]
        self.assertEqual(artwork["status"], "ok", artwork)
        self.assertEqual(Path(artwork["path"]), self.user_config / "grid")
        data = self._artwork_data()
        expected = {
            f"{INSTALLER_APPID & 0xFFFFFFFF}{suffix}": data[name]
            for name, suffix in ss.ARTWORK_ASSETS
        }
        self.assertEqual(set(artwork["files"]), set(expected))
        self.assertEqual(
            {path.name: path.read_bytes() for path in (self.user_config / "grid").iterdir()},
            expected,
        )
        self.assertEqual(other_file.read_bytes(), b"other game")

    def test_artwork_uses_saved_appid_of_matching_shortcut(self):
        self._seed_artwork()

        result = ss.integrate(self._prefix(12345), saved_appid=INTEGRATED_APPID)

        self.assertEqual(result["status"], "ok", result)
        appid = str(INTEGRATED_APPID & 0xFFFFFFFF)
        grid = self.user_config / "grid"
        data = self._artwork_data()
        for name, suffix in ss.ARTWORK_ASSETS:
            self.assertEqual((grid / f"{appid}{suffix}").read_bytes(), data[name])

    def test_existing_artwork_is_backed_up_before_replacement(self):
        self._seed_artwork()
        target = self.user_config / "grid" / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"old artwork")

        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(len(result["artwork"]["backups"]), 1)
        self.assertEqual(Path(result["artwork"]["backups"][0]).read_bytes(), b"old artwork")
        self.assertEqual(
            target.read_bytes(), self._artwork_data()["library_grid_600x900.png"]
        )

    def test_repeat_install_does_not_rewrite_artwork(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        grid = self.user_config / "grid"
        before = {
            path.name: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in grid.iterdir()
        }

        second = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(second["status"], "ok", second)
        self.assertFalse(second["changed"])
        self.assertEqual(second["artwork"]["status"], "ok")
        self.assertEqual(second["artwork"]["backups"], [])
        after = {
            path.name: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in grid.iterdir()
        }
        self.assertEqual(after, before)

    def test_steam_running_skips_artwork_without_creating_grid(self):
        self._seed_artwork()
        with mock.patch.object(ss, "_wait_for_steam", return_value=False):
            result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["artwork"]["status"], "skipped")
        self.assertEqual(result["artwork"]["reason"], "steam_running")
        self.assertFalse((self.user_config / "grid").exists())

    def test_ambiguous_appid_skips_artwork(self):
        self._seed_artwork()
        self.path.write_bytes(
            self._vdf([self._record(None, exe=b'"C:\\vortex-setup.exe"')])
        )

        result = ss.integrate(self._prefix(12345))

        self.assertEqual(result["status"], "ok", result)
        self.assertIsNone(result["appid"])
        self.assertEqual(result["artwork"]["status"], "skipped")
        self.assertEqual(result["artwork"]["reason"], "ambiguous_appid")
        self.assertFalse((self.user_config / "grid").exists())

    def test_missing_artwork_assets_are_skipped(self):
        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["artwork"]["status"], "skipped")
        self.assertEqual(result["artwork"]["reason"], "artwork_not_available")

    def test_baseline_is_captured_once_with_original_fields_and_artwork(self):
        self._seed_artwork()
        grid = self.user_config / "grid"
        grid.mkdir(parents=True)
        cover = grid / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        cover.write_bytes(b"old cover")

        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["baseline"]["status"], "created")
        path = ss.baseline_path()
        self.assertTrue(path.is_file())
        first = path.read_bytes()
        payload = json.loads(first)
        entry = next(iter(payload["entries"].values()))
        self.assertEqual(entry["fields"]["AppName"]["value"], ss._encode(b"VortexSetup.exe"))
        self.assertTrue(entry["artwork"][cover.name]["existed"])
        self.assertEqual(entry["artwork"][cover.name]["value"], ss._encode(b"old cover"))
        header = grid / f"{INSTALLER_APPID & 0xFFFFFFFF}.png"
        self.assertFalse(entry["artwork"][header.name]["existed"])

        ss.integrate(self._prefix(INSTALLER_APPID))
        self.assertEqual(path.read_bytes(), first)

    def test_legacy_shortcut_does_not_get_a_new_baseline(self):
        result = ss.integrate(self._prefix(12345), saved_appid=INTEGRATED_APPID)

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["baseline"]["status"], "legacy")
        self.assertFalse(ss.baseline_path().exists())

    def test_restore_returns_original_fields_and_artwork(self):
        self._seed_artwork()
        grid = self.user_config / "grid"
        grid.mkdir(parents=True)
        cover = grid / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        cover.write_bytes(b"old cover")
        ss.integrate(self._prefix(INSTALLER_APPID))

        restored = ss.restore(self._prefix(INSTALLER_APPID), timeout=None, wait=False)

        self.assertEqual(restored["status"], "ok", restored)
        root, _ = self._root()
        target = self._find(root, INSTALLER_APPID)
        old_root, _ = ss.parse(self.original)
        old_entry = self._find(old_root, INSTALLER_APPID)
        for name in ss.desired_fields():
            self.assertEqual(ss._string(target[2], name), ss._string(old_entry[2], name))
        self.assertEqual(cover.read_bytes(), b"old cover")
        self.assertEqual([path.name for path in grid.iterdir()], [cover.name])
        for index in (0, 2):
            self.assertEqual(
                ss._write_entry(root[2][index]), ss._write_entry(old_root[2][index])
            )

    def test_legacy_restore_uses_oldest_pre_integration_backup(self):
        self._seed_artwork()
        grid = self.user_config / "grid"
        grid.mkdir(parents=True)
        cover = grid / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        cover.write_bytes(b"old cover")
        self._seed_snapshot(
            "2020-01-01_000000_000001", artwork={cover.name: b"old cover"}
        )
        newer = self._seed_snapshot(
            "2020-01-02_000000_000001", artwork={cover.name: b"newer cover"}
        )
        self._rename_in_snapshot(newer, b"Newer Vortex")
        ss.integrate(self._prefix(INSTALLER_APPID))
        ss.baseline_path().unlink()

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "ok", restored)
        self.assertEqual(restored["baseline_source"], "backup")
        root, _ = self._root()
        target = self._find(root, INSTALLER_APPID)
        self.assertEqual(ss._string(target[2], b"AppName"), b"VortexSetup.exe")
        self.assertEqual(cover.read_bytes(), b"old cover")
        self.assertEqual([path.name for path in grid.iterdir()], [cover.name])
        self.assertFalse(ss.baseline_path().exists())

    def test_restore_synthesizes_plain_entry_without_baseline(self):
        self._seed_artwork()
        integrated = ss.integrate(self._prefix(INSTALLER_APPID))
        Path(integrated["backup"]).write_bytes(self.path.read_bytes())
        ss.baseline_path().unlink()

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "ok", restored)
        self.assertEqual(restored["baseline_source"], "synthetic")
        root, _ = self._root()
        target = self._find(root, INSTALLER_APPID)
        self.assertEqual(ss._string(target[2], b"AppName"), b"Vortex")
        self.assertEqual(
            ss._string(target[2], b"Exe"),
            b'"C:\\Program Files\\Vortex\\Vortex.exe"',
        )
        self.assertEqual(
            ss._string(target[2], b"StartDir"), b"C:\\Program Files\\Vortex\\"
        )
        self.assertIsNone(ss._string(target[2], b"icon"))
        grid = self.user_config / "grid"
        self.assertEqual(list(grid.iterdir()), [])

    def test_legacy_restore_keeps_user_changes_and_foreign_artwork(self):
        self._seed_artwork()
        grid = self.user_config / "grid"
        grid.mkdir(parents=True)
        cover = grid / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        cover.write_bytes(b"old cover")
        foreign = grid / "999999999p.png"
        foreign.write_bytes(b"other game")
        self._seed_snapshot("2020-01-01_000000_000001", artwork={cover.name: b"old cover"})
        ss.integrate(self._prefix(INSTALLER_APPID))
        ss.baseline_path().unlink()
        root, trailing = self._root()
        target = self._find(root, INSTALLER_APPID)
        ss._set_string(target[2], b"Exe", b'"user edited"')
        self.path.write_bytes(ss._write_map(root) + trailing)
        cover.write_bytes(b"user cover")

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "attention_required")
        reasons = {item["element"]: item["reason"] for item in restored["unrestored"]}
        self.assertEqual(reasons["shortcut:Exe"], "modified_since_ovls")
        self.assertIn(f"artwork:{cover.name}:kept_user_version", restored["restored"])
        root, _ = self._root()
        target = self._find(root, INSTALLER_APPID)
        self.assertEqual(ss._string(target[2], b"Exe"), b'"user edited"')
        self.assertEqual(cover.read_bytes(), b"user cover")
        self.assertEqual(foreign.read_bytes(), b"other game")

    def test_legacy_restore_uses_saved_appid_when_prefix_has_no_shortcut(self):
        self._seed_artwork()
        old_data = self._vdf([self._record(INTEGRATED_APPID)])
        self.path.write_bytes(old_data)
        self._seed_snapshot("2020-01-01_000000_000001", data=old_data)

        restored = ss.restore(
            self._prefix(12345), saved_appid=INTEGRATED_APPID, wait=False
        )

        self.assertEqual(restored["status"], "ok", restored)
        self.assertEqual(restored["baseline_source"], "backup")
        root, _ = self._root()
        target = self._find(root, INTEGRATED_APPID)
        self.assertEqual(ss._string(target[2], b"AppName"), b"Old Vortex")

    def test_restore_refuses_baseline_for_another_prefix(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        before = self.path.read_bytes()
        payload = self._baseline_payload()
        entry = next(iter(payload["entries"].values()))
        entry["prefix"] = str(self.root / "other-prefix")
        self._write_baseline(payload)

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "skipped")
        self.assertEqual(restored["reason"], "baseline_entry_not_found")
        self.assertEqual(self.path.read_bytes(), before)

    def test_restore_refuses_baseline_for_another_steam_user(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        before = self.path.read_bytes()
        payload = self._baseline_payload()
        entry = next(iter(payload["entries"].values()))
        entry["user"] = "999999999"
        self._write_baseline(payload)

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "skipped")
        self.assertEqual(restored["reason"], "baseline_entry_not_found")
        self.assertEqual(self.path.read_bytes(), before)

    def test_restore_refuses_baseline_for_another_appid(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        before = self.path.read_bytes()
        payload = self._baseline_payload()
        entry = next(iter(payload["entries"].values()))
        entry["appid"] = 12345
        self._write_baseline(payload)

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "skipped")
        self.assertEqual(restored["reason"], "baseline_entry_not_found")
        self.assertEqual(self.path.read_bytes(), before)

    def test_restore_refuses_ambiguous_baseline(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        before = self.path.read_bytes()
        payload = self._baseline_payload()
        key, entry = next(iter(payload["entries"].items()))
        payload["entries"][key + "-copy"] = dict(entry)
        self._write_baseline(payload)

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "skipped")
        self.assertEqual(restored["reason"], "baseline_entry_not_found")
        self.assertEqual(self.path.read_bytes(), before)

    def test_restore_accepts_saved_appid_equal_to_prefix_appid(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))

        restored = ss.restore(
            self._prefix(INSTALLER_APPID),
            saved_appid=INSTALLER_APPID,
            wait=False,
        )

        self.assertEqual(restored["status"], "ok", restored)
        self.assertIsNone(restored["reason"])

    def test_integrate_uses_unique_appid_match_across_profiles(self):
        appid = 999
        self.path.write_bytes(self._vdf([self._record(appid)]))
        other = self.steam_root / "userdata" / "222222222" / "config" / "shortcuts.vdf"
        other.parent.mkdir(parents=True)
        other.write_bytes(self._vdf([self._record(12345)]))

        result = ss.integrate(self._prefix(appid))

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["appid"], appid)

    def test_integrate_refuses_duplicate_appid_across_profiles(self):
        appid = 999
        data = self._vdf([self._record(appid)])
        self.path.write_bytes(data)
        other = self.steam_root / "userdata" / "222222222" / "config" / "shortcuts.vdf"
        other.parent.mkdir(parents=True)
        other.write_bytes(data)

        result = ss.integrate(self._prefix(appid))

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "shortcut_not_found")
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(other.read_bytes(), data)

    def test_integrate_refuses_duplicate_appid_inside_one_vdf(self):
        appid = 999
        root, trailing = ss.parse(self._vdf([self._record(appid), self._record(appid)]))
        data = ss._write_map(root) + trailing
        self.path.write_bytes(data)

        result = ss.integrate(self._prefix(appid))

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "shortcut_not_found")
        self.assertEqual(self.path.read_bytes(), data)

    def test_find_restore_target_refuses_duplicate_appid_across_profiles(self):
        ss.integrate(self._prefix(INSTALLER_APPID))
        entry = next(iter(self._baseline_payload()["entries"].values()))
        other = self.steam_root / "userdata" / "222222222" / "config" / "shortcuts.vdf"
        other.parent.mkdir(parents=True)
        other.write_bytes(self.path.read_bytes())

        self.assertIsNone(ss._find_restore_target(entry))

    def test_find_restore_target_refuses_duplicate_appid_inside_one_vdf(self):
        ss.integrate(self._prefix(INSTALLER_APPID))
        entry = next(iter(self._baseline_payload()["entries"].values()))
        root, trailing = self._root()
        duplicate_root, _ = ss._read_map(
            self._vdf([self._record(INSTALLER_APPID, exe=b'"duplicate"')]), 0
        )
        root[2].append(duplicate_root[2][0])
        self.path.write_bytes(ss._write_map(root) + trailing)

        self.assertIsNone(ss._find_restore_target(entry))

    def test_restore_refuses_duplicate_appid_across_profiles(self):
        ss.integrate(self._prefix(INSTALLER_APPID))
        before = self.path.read_bytes()
        other = self.steam_root / "userdata" / "222222222" / "config" / "shortcuts.vdf"
        other.parent.mkdir(parents=True)
        other.write_bytes(before)

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "skipped")
        self.assertEqual(restored["reason"], "baseline_entry_not_found")
        self.assertEqual(self.path.read_bytes(), before)

    def test_integrate_accepts_saved_appid_equal_to_prefix_appid(self):
        self.path.write_bytes(self._vdf([self._record(INSTALLER_APPID)]))
        before = self.path.read_bytes()

        result = ss.integrate(
            self._prefix(INSTALLER_APPID), saved_appid=INSTALLER_APPID
        )

        self.assertEqual(result["status"], "ok", result)
        self.assertNotEqual(self.path.read_bytes(), before)

    def test_integrate_refuses_when_prefix_and_saved_appid_match_different_shortcuts(self):
        prefix_appid, saved_appid = 999, 1000
        data = self._vdf([self._record(prefix_appid), self._record(saved_appid)])
        self.path.write_bytes(data)

        result = ss.integrate(self._prefix(prefix_appid), saved_appid=saved_appid)

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "shortcut_not_found")
        self.assertEqual(self.path.read_bytes(), data)

    def test_status_refuses_when_prefix_and_saved_appid_match_different_shortcuts(self):
        prefix_appid, saved_appid = 999, 1000
        self.path.write_bytes(
            self._vdf([self._record(prefix_appid), self._record(saved_appid)])
        )

        result = ss.status(self._prefix(prefix_appid), saved_appid=saved_appid)

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "shortcut_not_found")

    def test_find_restore_target_refuses_shortcut_for_other_user(self):
        ss.integrate(self._prefix(INSTALLER_APPID))
        entry = next(iter(self._baseline_payload()["entries"].values()))
        entry["user"] = "999999999"

        self.assertIsNone(ss._find_restore_target(entry))

    def test_find_restore_target_uses_stored_path_outside_discovered_profiles(self):
        ss.integrate(self._prefix(INSTALLER_APPID))
        entry = next(iter(self._baseline_payload()["entries"].values()))
        alt = self.steam_root / "userdata" / "111111111" / "alt" / "shortcuts.vdf"
        alt.parent.mkdir(parents=True)
        alt.write_bytes(self.path.read_bytes())
        self.path.write_bytes(self._vdf([self._record(12345)]))
        entry["shortcut"] = str(alt)

        found = ss._find_restore_target(entry)

        self.assertIsNotNone(found)
        self.assertEqual(found[0], alt)

    def test_restore_keeps_user_artwork_and_reports_shortcut_conflict(self):
        self._seed_artwork()
        grid = self.user_config / "grid"
        grid.mkdir(parents=True)
        cover = grid / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        cover.write_bytes(b"old cover")
        ss.integrate(self._prefix(INSTALLER_APPID))

        root, trailing = self._root()
        target = self._find(root, INSTALLER_APPID)
        ss._set_string(target[2], b"Exe", b'"user edited"')
        self.path.write_bytes(ss._write_map(root) + trailing)
        cover.write_bytes(b"user cover")

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "attention_required")
        reasons = {item["element"]: item["reason"] for item in restored["unrestored"]}
        self.assertEqual(reasons["shortcut:Exe"], "modified_since_ovls")
        root, _ = self._root()
        target = self._find(root, INSTALLER_APPID)
        self.assertEqual(ss._string(target[2], b"Exe"), b'"user edited"')
        self.assertEqual(cover.read_bytes(), b"user cover")
        self.assertIn(
            f"artwork:{cover.name}:kept_user_version", restored["restored"]
        )
        for name, suffix in ss.ARTWORK_ASSETS:
            if suffix == "p.png":
                continue
            self.assertFalse((grid / f"{INSTALLER_APPID & 0xFFFFFFFF}{suffix}").exists())

    def test_pending_restore_blocks_integration_until_retry_succeeds(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        ovls_exe = ss.desired_fields()[b"Exe"]
        ss.save_pending(
            "write_failed", [{"element": "shortcut:Exe", "reason": "write_failed"}]
        )
        root, trailing = self._root()
        target = self._find(root, INSTALLER_APPID)
        ss._set_string(target[2], b"Exe", b'"user edited"')
        self.path.write_bytes(ss._write_map(root) + trailing)
        conflicted = self.path.read_bytes()

        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(result["reason"], "restore_pending_failed")
        self.assertTrue(result["pending"])
        self.assertEqual(self.path.read_bytes(), conflicted)
        self.assertTrue(ss.pending_path().is_file())

        root, trailing = self._root()
        target = self._find(root, INSTALLER_APPID)
        ss._set_string(target[2], b"Exe", ovls_exe)
        self.path.write_bytes(ss._write_map(root) + trailing)

        result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        self.assertFalse(ss.pending_path().exists())
        root, _ = self._root()
        target = self._find(root, INSTALLER_APPID)
        self.assertEqual(ss._string(target[2], b"Exe"), ovls_exe)

    def test_dry_run_with_pending_keeps_shortcut_artwork_and_state_files(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        ss.save_pending(
            "write_failed", [{"element": "shortcut:Exe", "reason": "write_failed"}]
        )
        grid = self.user_config / "grid"
        artwork_paths = [
            grid / f"{INSTALLER_APPID & 0xFFFFFFFF}{suffix}"
            for _name, suffix in ss.ARTWORK_ASSETS
        ]
        self.assertTrue(all(path.is_file() for path in artwork_paths))
        before = {
            path: path.read_bytes()
            for path in [self.path, ss.pending_path(), ss.baseline_path(), *artwork_paths]
        }

        with mock.patch.object(ss, "_wait_for_steam") as wait, \
                mock.patch.object(ss, "_write_atomic") as write:
            ss.integrate(self._prefix(INSTALLER_APPID), dry_run=True)

        wait.assert_not_called()
        write.assert_not_called()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, path)

    def test_dry_run_with_pending_conflict_keeps_pending_and_shortcut(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        ovls_exe = ss.desired_fields()[b"Exe"]
        ss.save_pending(
            "write_failed", [{"element": "shortcut:Exe", "reason": "write_failed"}]
        )
        root, trailing = self._root()
        target = self._find(root, INSTALLER_APPID)
        ss._set_string(target[2], b"Exe", b'"user edited"')
        self.path.write_bytes(ss._write_map(root) + trailing)
        shortcut_before = self.path.read_bytes()
        pending_before = ss.pending_path().read_bytes()

        with mock.patch.object(ss, "_wait_for_steam") as wait, \
                mock.patch.object(ss, "_write_atomic") as write:
            result = ss.integrate(self._prefix(INSTALLER_APPID), dry_run=True)

        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(result["reason"], "restore_pending_failed")
        wait.assert_not_called()
        write.assert_not_called()
        self.assertEqual(self.path.read_bytes(), shortcut_before)
        self.assertEqual(ss.pending_path().read_bytes(), pending_before)
        root, _ = self._root()
        target = self._find(root, INSTALLER_APPID)
        self.assertEqual(ss._string(target[2], b"Exe"), b'"user edited"')
        self.assertNotEqual(ss._string(target[2], b"Exe"), ovls_exe)

    def test_restore_uses_recorded_hash_when_bundle_changes_between_versions(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        (self.artwork_source / "library_grid_600x900.png").write_bytes(b"new bundle")

        restored = ss.restore(self._prefix(INSTALLER_APPID), wait=False)

        self.assertEqual(restored["status"], "ok", restored)
        cover = (
            self.user_config
            / "grid"
            / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        )
        self.assertFalse(cover.exists())
        self.assertNotIn(f"artwork:{cover.name}:kept_user_version", restored["restored"])

    def test_cleanup_orphaned_temps_removes_only_ovls_atomic_files(self):
        shortcut_temp = self.user_config / ".ovls-shortcuts-abc12345"
        shortcut_temp.write_bytes(b"temp")
        grid = self.user_config / "grid"
        grid.mkdir()
        artwork_temp = grid / ".ovls-artwork-def67890"
        artwork_temp.write_bytes(b"temp")
        foreign = self.user_config / "user-shortcuts-abc12345"
        foreign.write_bytes(b"keep")

        removed = ss.cleanup_orphaned_temps()

        self.assertIn(str(shortcut_temp), removed)
        self.assertIn(str(artwork_temp), removed)
        self.assertFalse(shortcut_temp.exists())
        self.assertFalse(artwork_temp.exists())
        self.assertTrue(foreign.is_file())

    def test_restore_wait_is_unlimited_only_without_timeout(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))

        states = iter([True, True, False])
        with mock.patch.object(ss, "_steam_running", side_effect=lambda: next(states)), \
                mock.patch.object(ss, "_sleep") as sleep:
            restored = ss.restore(self._prefix(INSTALLER_APPID), timeout=None)
        self.assertEqual(restored["status"], "ok", restored)
        sleep.assert_called_once_with(ss.STEAM_POLL_SECONDS)

        with mock.patch.object(ss, "_steam_running", return_value=True), \
                mock.patch.object(ss, "_clock", side_effect=[0, 301]), \
                mock.patch.object(ss, "_sleep"):
            timed = ss.restore(self._prefix(INSTALLER_APPID), timeout=300)
        self.assertEqual(timed["status"], "attention_required")
        self.assertEqual(timed["reason"], "steam_running")
        self.assertTrue(timed["unrestored"])

    def test_artwork_write_failure_does_not_fail_installation(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        target = self.user_config / "grid" / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        before = target.read_bytes()
        (self.artwork_source / "library_grid_600x900.png").write_bytes(b"new artwork")
        real_write = ss._write_atomic

        def fail_artwork(path, data, prefix=".ovls-shortcuts-"):
            if prefix == ".ovls-artwork-":
                raise OSError("read-only")
            return real_write(path, data, prefix)

        with mock.patch.object(ss, "_write_atomic", side_effect=fail_artwork):
            result = ss.integrate(self._prefix(INSTALLER_APPID))

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["artwork"]["status"], "attention_required")
        self.assertTrue(result["artwork"]["reason"].startswith("artwork_write_failed"))
        self.assertEqual(target.read_bytes(), before)

    def test_status_reports_artwork_state(self):
        self._seed_artwork()
        ss.integrate(self._prefix(INSTALLER_APPID))
        state = ss.status(self._prefix(INSTALLER_APPID))
        self.assertEqual(state["status"], "ok")
        self.assertEqual(state["artwork"]["status"], "ok")

        target = self.user_config / "grid" / f"{INSTALLER_APPID & 0xFFFFFFFF}p.png"
        target.unlink()
        state = ss.status(self._prefix(INSTALLER_APPID))
        self.assertEqual(state["status"], "ok")
        self.assertEqual(state["artwork"]["status"], "skipped")
        self.assertEqual(state["artwork"]["reason"], "artwork_not_installed")

    def test_dry_run_reports_artwork_without_writing(self):
        self._seed_artwork()
        with mock.patch.object(ss, "_wait_for_steam") as wait, \
                mock.patch.object(ss, "_write_atomic") as write:
            result = ss.integrate(self._prefix(INSTALLER_APPID), dry_run=True)

        self.assertEqual(result["status"], "would_update")
        self.assertEqual(result["artwork"]["status"], "would_update")
        self.assertFalse((self.user_config / "grid").exists())
        wait.assert_not_called()
        write.assert_not_called()

    def test_shortcut_not_found_skips_artwork(self):
        result = ss.integrate(self._prefix(12345), saved_appid=777)

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["artwork"]["status"], "skipped")
        self.assertEqual(result["artwork"]["reason"], "shortcut_not_found")
        self.assertIsNone(result["artwork"]["path"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
