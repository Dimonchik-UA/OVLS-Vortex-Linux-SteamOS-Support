import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import lutris_shortcuts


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
    service_id TEXT,
    has_custom_banner INTEGER,
    has_custom_coverart_big INTEGER
)
"""

GAME_YAML = """game:
  exe: {exe}
  prefix: {prefix}
game_slug: vortex
name: Vortex
system:
  env:
    LC_ALL: ''
wine:
  version: ge-proton
"""


def _write_db(root, rows):
    path = Path(root) / "pga.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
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


class LutrisShortcutsTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.env = mock.patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "XDG_CONFIG_HOME": "",
                "XDG_DATA_HOME": "",
                "XDG_CACHE_HOME": "",
                "XDG_STATE_HOME": str(self.tmp / "state"),
            },
        )
        self.env.start()
        self.prefix = self.home / "Games" / "vortex"
        (self.prefix / "drive_c" / "users").mkdir(parents=True)
        vortex = self.prefix / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        (self.prefix / "pfx").symlink_to(".")
        self.native = self.home / ".local" / "share" / "lutris"

    def tearDown(self):
        self.env.stop()
        self._tmp.cleanup()

    def _install(self, exe):
        _write_db(
            self.native,
            [(1, "Vortex", "vortex", "wine", None, str(self.prefix), 1, "vortex-1", None, None)],
        )
        games = self.native / "games"
        games.mkdir(parents=True, exist_ok=True)
        (games / "vortex-1.yml").write_text(
            GAME_YAML.format(exe=exe, prefix=self.prefix), encoding="utf-8"
        )
        return games / "vortex-1.yml"

    def _icon(self):
        return (
            self.home / ".local" / "share" / "icons" / "hicolor" / "128x128" / "apps"
            / "lutris_vortex.png"
        )

    def _banner(self):
        return self.native / "banners" / "vortex.jpg"

    def _cover(self):
        return self.native / "coverart" / "vortex.jpg"

    def _name(self):
        connection = sqlite3.connect(str(self.native / "pga.db"))
        try:
            return connection.execute("SELECT name FROM games WHERE id = 1").fetchone()[0]
        finally:
            connection.close()

    def _flags(self):
        connection = sqlite3.connect(str(self.native / "pga.db"))
        try:
            return tuple(
                connection.execute(
                    "SELECT has_custom_banner, has_custom_coverart_big FROM games WHERE id = 1"
                ).fetchone()
            )
        finally:
            connection.close()


class TestIntegrate(LutrisShortcutsTestCase):
    def test_updates_setup_stub_and_installs_icon(self):
        config = self._install("/games/vortex/drive_c/Program Files/Vortex/Vortex-Setup.exe")
        result = lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(result["status"], "ok")
        text = config.read_text(encoding="utf-8")
        self.assertIn("Program Files/Vortex/Vortex.exe", text)
        self.assertNotIn("Vortex-Setup.exe", text)
        self.assertTrue(self._icon().is_file())
        self.assertTrue(self._banner().is_file())
        self.assertTrue(self._cover().is_file())
        self.assertEqual(self._flags(), (1, 1))
        self.assertEqual(self._name(), "Vortex (OVLS)")
        self.assertTrue(lutris_shortcuts.baseline_path().is_file())
        self.assertEqual(lutris_shortcuts.status(prefix=str(self.prefix))["status"], "ok")

    def test_status_ok_when_exe_was_already_correct(self):
        expected = str(self.prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe")
        config = self._install(expected)
        result = lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(result["status"], "ok")
        self.assertIsNone(
            __import__("json").loads(lutris_shortcuts.baseline_path().read_text())["entries"][str(config)]["managed_exe"]
        )
        self.assertEqual(lutris_shortcuts.status(prefix=str(self.prefix))["status"], "ok")

    def test_keeps_working_user_exe(self):
        user_exe = self.home / "custom" / "Vortex.exe"
        user_exe.parent.mkdir()
        user_exe.write_bytes(b"user")
        config = self._install(str(user_exe))
        result = lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(result["games"][0]["exe"], "skipped:user_exe_kept")
        self.assertIn(str(user_exe), config.read_text(encoding="utf-8"))

    def test_idempotent(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        first = (self._icon().read_bytes(), lutris_shortcuts.baseline_path().read_bytes())
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        second = (self._icon().read_bytes(), lutris_shortcuts.baseline_path().read_bytes())
        self.assertEqual(first, second)

    def test_not_applicable_without_vortex_game(self):
        _write_db(self.native, [])
        result = lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(result["status"], "not_applicable")

    def test_reintegrate_keeps_user_modified_name(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        connection = sqlite3.connect(str(self.native / "pga.db"))
        try:
            connection.execute("UPDATE games SET name = 'My Vortex' WHERE id = 1")
            connection.commit()
        finally:
            connection.close()
        result = lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(self._name(), "My Vortex")
        self.assertEqual(result["games"][0]["name"], "skipped:user_modified")

    def test_reintegrate_keeps_user_modified_banner(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self._banner().write_bytes(b"user-banner")
        result = lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(self._banner().read_bytes(), b"user-banner")
        self.assertEqual(result["games"][0]["banner"], "skipped:user_modified")

    def test_reintegrate_keeps_user_modified_icon(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self._icon().write_bytes(b"user-icon")
        result = lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(self._icon().read_bytes(), b"user-icon")
        self.assertEqual(result["games"][0]["icon"], "skipped:user_modified")

    def test_flatpak_entry_is_integrated(self):
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        _write_db(
            flatpak,
            [(2, "Vortex", "vortex", "wine", None, str(self.prefix), 1, "vortex-2", None, None)],
        )
        games = flatpak / "games"
        games.mkdir(parents=True, exist_ok=True)
        (games / "vortex-2.yml").write_text(
            GAME_YAML.format(
                exe=self.prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe",
                prefix=self.prefix,
            ),
            encoding="utf-8",
        )
        result = lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(result["status"], "ok")
        self.assertTrue((flatpak / "banners" / "vortex.jpg").is_file())
        self.assertTrue((flatpak / "coverart" / "vortex.jpg").is_file())
        connection = sqlite3.connect(str(flatpak / "pga.db"))
        try:
            row = connection.execute(
                "SELECT name, has_custom_banner, has_custom_coverart_big FROM games WHERE id = 2"
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(row, ("Vortex (OVLS)", 1, 1))


class TestRestore(LutrisShortcutsTestCase):
    def test_restores_exe_and_removes_icon(self):
        original = "/games/vortex/setup.exe"
        config = self._install(original)
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        result = lutris_shortcuts.restore(prefix=str(self.prefix))
        self.assertEqual(result["status"], "ok")
        self.assertIn(original, config.read_text(encoding="utf-8"))
        self.assertFalse(self._icon().exists())
        self.assertFalse(self._banner().exists())
        self.assertFalse(self._cover().exists())
        self.assertEqual(self._flags(), (0, 0))
        self.assertEqual(self._name(), "Vortex")
        self.assertFalse(lutris_shortcuts.baseline_path().exists())

    def test_restores_previous_banner(self):
        self._install("/games/vortex/setup.exe")
        self._banner().parent.mkdir(parents=True)
        self._banner().write_bytes(b"old-banner")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertNotEqual(self._banner().read_bytes(), b"old-banner")
        lutris_shortcuts.restore(prefix=str(self.prefix))
        self.assertEqual(self._banner().read_bytes(), b"old-banner")

    def test_restores_previous_icon(self):
        self._install("/games/vortex/setup.exe")
        self._icon().parent.mkdir(parents=True)
        self._icon().write_bytes(b"old-icon")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertNotEqual(self._icon().read_bytes(), b"old-icon")
        lutris_shortcuts.restore(prefix=str(self.prefix))
        self.assertEqual(self._icon().read_bytes(), b"old-icon")

    def test_user_modified_name_is_kept(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        connection = sqlite3.connect(str(self.native / "pga.db"))
        try:
            connection.execute("UPDATE games SET name = 'My Vortex' WHERE id = 1")
            connection.commit()
        finally:
            connection.close()
        result = lutris_shortcuts.restore(prefix=str(self.prefix))
        self.assertIn({"config": str(self.native / "games" / "vortex-1.yml"), "reason": "user_modified_name"}, result["skipped"])
        self.assertEqual(self._name(), "My Vortex")

    def test_user_cleared_exe_is_kept(self):
        config = self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        lines = [
            line for line in config.read_text(encoding="utf-8").splitlines()
            if "exe:" not in line
        ]
        config.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = lutris_shortcuts.restore(prefix=str(self.prefix))
        self.assertIn("user_modified_exe", {item["reason"] for item in result["skipped"]})
        self.assertNotIn("setup.exe", config.read_text(encoding="utf-8"))

    def test_user_modified_values_are_kept(self):
        config = self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        text = config.read_text(encoding="utf-8").replace(
            "Program Files/Vortex/Vortex.exe", "Program Files/Vortex/User.exe"
        )
        config.write_text(text, encoding="utf-8")
        self._icon().write_bytes(b"user-icon")
        result = lutris_shortcuts.restore(prefix=str(self.prefix))
        reasons = {item["reason"] for item in result["skipped"]}
        self.assertEqual(reasons, {"user_modified_exe", "user_modified_icon"})
        self.assertIn("User.exe", config.read_text(encoding="utf-8"))
        self.assertEqual(self._icon().read_bytes(), b"user-icon")

    def _set_db(self, statement, params=()):
        connection = sqlite3.connect(str(self.native / "pga.db"))
        try:
            connection.execute(statement, params)
            connection.commit()
        finally:
            connection.close()

    def test_user_modified_banner_flag_only_is_kept(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self._set_db("UPDATE games SET has_custom_banner = 0 WHERE id = 1")

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertIn("user_modified_banner_flag", {item["reason"] for item in result["skipped"]})
        self.assertFalse(self._banner().exists())
        self.assertFalse(self._cover().exists())
        self.assertEqual(self._flags(), (0, 0))
        self.assertEqual(self._name(), "Vortex")
        self.assertFalse(lutris_shortcuts.baseline_path().exists())

    def test_user_modified_banner_file_keeps_file_and_flag(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self._banner().write_bytes(b"user-banner")

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertIn("user_modified_banner", {item["reason"] for item in result["skipped"]})
        self.assertEqual(self._banner().read_bytes(), b"user-banner")
        self.assertFalse(self._cover().exists())
        self.assertEqual(self._flags(), (1, 0))
        self.assertEqual(self._name(), "Vortex")

    def test_user_modified_banner_file_and_flag_are_both_kept(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self._banner().write_bytes(b"user-banner")
        self._set_db("UPDATE games SET has_custom_banner = 0 WHERE id = 1")

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(self._banner().read_bytes(), b"user-banner")
        self.assertEqual(self._flags(), (0, 0))
        self.assertEqual(self._name(), "Vortex")

    def test_only_one_field_changed_restores_the_rest(self):
        config = self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self._icon().write_bytes(b"user-icon")

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertEqual({item["reason"] for item in result["skipped"]}, {"user_modified_icon"})
        self.assertEqual(self._icon().read_bytes(), b"user-icon")
        self.assertIn("/games/vortex/setup.exe", config.read_text(encoding="utf-8"))
        self.assertEqual(self._flags(), (0, 0))
        self.assertEqual(self._name(), "Vortex")

    def test_missing_media_backup_fails_and_keeps_baseline(self):
        self._install("/games/vortex/setup.exe")
        self._banner().parent.mkdir(parents=True)
        self._banner().write_bytes(b"old-banner")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        baseline = lutris_shortcuts.baseline_path()
        entry = next(iter(__import__("json").loads(baseline.read_text())["entries"].values()))
        for backup in entry["banner"]["backups"]:
            Path(backup).unlink()
        managed_banner = self._banner().read_bytes()

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "attention_required")
        self.assertIn("restore_failed_banner", {item["reason"] for item in result["skipped"]})
        self.assertTrue(baseline.is_file())
        self.assertEqual(self._banner().read_bytes(), managed_banner)

    def test_corrupt_baseline_fails_without_touching_lutris(self):
        config = self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        baseline = lutris_shortcuts.baseline_path()
        baseline.write_text("{not json", encoding="utf-8")

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(result["reason"], "invalid_baseline")
        self.assertEqual(baseline.read_text(encoding="utf-8"), "{not json")
        self.assertEqual(self._name(), "Vortex (OVLS)")
        self.assertEqual(self._flags(), (1, 1))
        self.assertIn("Program Files/Vortex/Vortex.exe", config.read_text(encoding="utf-8"))

    def test_missing_baseline_is_noop_and_preserves_current_values(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        lutris_shortcuts.baseline_path().unlink()

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result, {"status": "ok", "restored": [], "skipped": []})
        self.assertEqual(self._name(), "Vortex (OVLS)")
        self.assertEqual(self._flags(), (1, 1))

    def test_flag_write_failure_keeps_baseline_and_retry_succeeds(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))

        with mock.patch.object(lutris_shortcuts, "_set_flag", return_value=False):
            result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "attention_required")
        reasons = {item["reason"] for item in result["skipped"]}
        self.assertIn("restore_failed_banner_flag", reasons)
        self.assertIn("restore_failed_cover_flag", reasons)
        self.assertTrue(lutris_shortcuts.baseline_path().is_file())
        self.assertEqual(self._flags(), (1, 1))

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertFalse(lutris_shortcuts.baseline_path().exists())
        self.assertEqual(self._flags(), (0, 0))

        repeated = lutris_shortcuts.restore(prefix=str(self.prefix))
        self.assertEqual(repeated, {"status": "ok", "restored": [], "skipped": []})
        self.assertEqual(self._flags(), (0, 0))

    def test_name_write_failure_keeps_baseline_and_retry_succeeds(self):
        self._install("/games/vortex/setup.exe")
        lutris_shortcuts.integrate(prefix=str(self.prefix))

        with mock.patch.object(lutris_shortcuts, "_set_game_name", return_value=False):
            result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "attention_required")
        self.assertIn("restore_failed_name", {item["reason"] for item in result["skipped"]})
        self.assertTrue(lutris_shortcuts.baseline_path().is_file())
        self.assertEqual(self._name(), "Vortex (OVLS)")

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(self._name(), "Vortex")
        self.assertFalse(lutris_shortcuts.baseline_path().exists())

    def test_empty_original_name_is_restored(self):
        self._install("/games/vortex/setup.exe")
        self._set_db("UPDATE games SET name = '' WHERE id = 1")
        lutris_shortcuts.integrate(prefix=str(self.prefix))
        self.assertEqual(self._name(), "Vortex (OVLS)")

        result = lutris_shortcuts.restore(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(self._name(), "")

    def test_set_flag_and_name_require_existing_row(self):
        self._install("/games/vortex/setup.exe")
        db_path = self.native / "pga.db"
        self.assertFalse(lutris_shortcuts._set_flag(db_path, 999, "has_custom_banner", 0))
        self.assertFalse(lutris_shortcuts._set_game_name(db_path, 999, "Vortex"))


if __name__ == "__main__":
    unittest.main()
