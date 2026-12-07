import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import lutris_hooks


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

GAME_YAML = """game:
  exe: {prefix}/drive_c/Program Files/Vortex/Vortex.exe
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


def _write_config(root, configpath, text):
    games = Path(root) / "games"
    games.mkdir(parents=True, exist_ok=True)
    (games / ("%s.yml" % configpath)).write_text(text, encoding="utf-8")


def _make_vortex_prefix(root):
    root = Path(root)
    (root / "drive_c" / "users").mkdir(parents=True)
    vortex = root / "drive_c" / "Program Files" / "Vortex"
    vortex.mkdir(parents=True)
    (vortex / "Vortex.exe").write_bytes(b"stub")
    if not (root / "pfx").exists():
        (root / "pfx").symlink_to(".")
    return root


class LutrisHooksTestCase(unittest.TestCase):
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
        self.prefix = _make_vortex_prefix(self.home / "Games" / "vortex")
        self.native = self.home / ".local" / "share" / "lutris"
        _write_db(self.native, [(1, "Vortex", "vortex", "wine", None, str(self.prefix), 1, "vortex-1", None, None)])
        _write_config(self.native, "vortex-1", GAME_YAML.format(prefix=self.prefix))
        self.config_path = self.native / "games" / "vortex-1.yml"

    def tearDown(self):
        self.env.stop()
        self._tmp.cleanup()

    def _text(self):
        return self.config_path.read_text(encoding="utf-8")


class TestYamlField(LutrisHooksTestCase):
    def test_set_and_remove(self):
        self.assertTrue(lutris_hooks.set_prelaunch_command(self.config_path, "/managed/script prefix"))
        text = self._text()
        self.assertIn("prelaunch_command: '/managed/script prefix'", text)
        self.assertIn("  env:", text)
        self.assertTrue(lutris_hooks.set_prelaunch_command(self.config_path, None))
        self.assertNotIn("prelaunch_command", self._text())

    def test_adds_system_section(self):
        path = self.tmp / "no-system.yml"
        path.write_text("game:\n  prefix: /x\nwine:\n  version: ge-proton\n", encoding="utf-8")
        self.assertTrue(lutris_hooks.set_prelaunch_command(path, "/script /prefix"))
        text = path.read_text(encoding="utf-8")
        self.assertIn("system:\n  prelaunch_command: '/script /prefix'\n", text)
        self.assertTrue(text.endswith("\n"))

    def test_no_change_when_absent_and_removing(self):
        self.assertFalse(lutris_hooks.set_prelaunch_command(self.config_path, None))

    def test_inline_section_is_not_corrupted(self):
        path = self.tmp / "inline.yml"
        original = "game:\n  prefix: /x\nsystem: {}\n"
        path.write_text(original, encoding="utf-8")
        self.assertFalse(lutris_hooks.set_prelaunch_command(path, "/script /prefix"))
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_original_yaml_backed_up_once(self):
        original = self.config_path.read_bytes()
        lutris_hooks.set_prelaunch_command(self.config_path, "/script /prefix")
        lutris_hooks.set_prelaunch_command(self.config_path, "/script2 /prefix")
        backup_dir = self.home / ".local" / "share" / "ovls" / "backups" / "lutris-yaml"
        backups = list(backup_dir.iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)

    def test_crlf_preserved(self):
        self.config_path.write_bytes(
            b"game:\r\n  prefix: /x\r\nsystem:\r\n  env:\r\n    A: '1'\r\n"
        )
        self.assertTrue(lutris_hooks.set_prelaunch_command(self.config_path, "/script /prefix"))
        data = self.config_path.read_bytes()
        self.assertIn(b"  prelaunch_command:", data)
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))

    def test_existing_indent_preserved(self):
        self.config_path.write_text(
            "game:\n  prefix: /x\nsystem:\n    prelaunch_command: /old\n    env:\n        A: '1'\n",
            encoding="utf-8",
        )
        self.assertTrue(lutris_hooks.set_prelaunch_command(self.config_path, "/script /prefix"))
        text = self._text()
        self.assertEqual(text.count("prelaunch_command"), 1)
        self.assertIn("    prelaunch_command: '/script /prefix'", text)
        self.assertNotIn("/old", text)

    def test_reader_accepts_indented_prelaunch(self):
        import lutris

        self.config_path.write_text(
            "game:\n  prefix: /x\nsystem:\n    prelaunch_command: /old\n", encoding="utf-8"
        )
        self.assertEqual(lutris._read_game_config(self.config_path)["prelaunch_command"], "/old")


class TestInstall(LutrisHooksTestCase):
    def test_install_sets_managed_value(self):
        result = lutris_hooks.install(prefix=str(self.prefix))
        self.assertEqual(result["status"], "ok")
        text = self._text()
        self.assertIn("prelaunch_command:", text)
        self.assertIn(str(lutris_hooks.prelaunch_script_path()), text)
        self.assertIn(str(self.prefix), text)
        # The rest of the file is preserved.
        self.assertIn("wine:\n  version: ge-proton", text)
        self.assertIn("LC_ALL", text)
        script = lutris_hooks.prelaunch_script_path()
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK))
        body = script.read_text(encoding="utf-8")
        self.assertIn("refresh-lutris-discovery", body)
        self.assertIn("flatpak-spawn --host", body)
        baseline = lutris_hooks.baseline_path()
        self.assertTrue(baseline.is_file())

    def test_install_is_idempotent(self):
        lutris_hooks.install(prefix=str(self.prefix))
        first = self._text()
        lutris_hooks.install(prefix=str(self.prefix))
        self.assertEqual(first, self._text())
        self.assertEqual(self._text().count("prelaunch_command"), 1)

    def test_not_applicable_without_vortex_game(self):
        _write_db(self.native, [])
        _write_config(self.native, "vortex-1", GAME_YAML.format(prefix=self.prefix))
        result = lutris_hooks.install(prefix=str(self.prefix))
        self.assertEqual(result["status"], "not_applicable")

    def test_other_game_untouched(self):
        other = self.home / "Games" / "other"
        other.mkdir()
        _write_db(
            self.native,
            [
                (1, "Vortex", "vortex", "wine", None, str(self.prefix), 1, "vortex-1", None, None),
                (2, "Other", "other", "wine", None, str(other), 1, "other-1", None, None),
            ],
        )
        _write_config(self.native, "other-1", "game:\n  prefix: %s\n" % other)
        lutris_hooks.install(prefix=str(self.prefix))
        self.assertNotIn("prelaunch_command", (self.native / "games" / "other-1.yml").read_text(encoding="utf-8"))

    def test_native_and_flatpak(self):
        flatpak = self.home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        _write_db(flatpak, [(2, "Vortex", "vortex", "wine", None, str(self.prefix), 1, "vortex-2", None, None)])
        _write_config(flatpak, "vortex-2", GAME_YAML.format(prefix=self.prefix))
        result = lutris_hooks.install(prefix=str(self.prefix))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["games"]), 2)
        for path in (self.config_path, flatpak / "games" / "vortex-2.yml"):
            self.assertIn("prelaunch_command", path.read_text(encoding="utf-8"))
        restored = lutris_hooks.restore(prefix=str(self.prefix))
        self.assertEqual(len(restored["restored"]), 2)
        for path in (self.config_path, flatpak / "games" / "vortex-2.yml"):
            self.assertNotIn("prelaunch_command", path.read_text(encoding="utf-8"))


class TestRestore(LutrisHooksTestCase):
    def test_restore_removes_managed_value(self):
        lutris_hooks.install(prefix=str(self.prefix))
        result = lutris_hooks.restore(prefix=str(self.prefix))
        self.assertEqual(result["status"], "ok")
        self.assertNotIn("prelaunch_command", self._text())
        self.assertIn("wine:\n  version: ge-proton", self._text())
        self.assertFalse(lutris_hooks.prelaunch_script_path().exists())
        self.assertFalse(lutris_hooks.baseline_path().exists())

    def test_restore_original_user_value(self):
        _write_config(
            self.native,
            "vortex-1",
            GAME_YAML.format(prefix=self.prefix).replace(
                "system:\n  env:", "system:\n  prelaunch_command: /usr/bin/foo\n  env:"
            ),
        )
        lutris_hooks.install(prefix=str(self.prefix))
        self.assertIn(str(lutris_hooks.prelaunch_script_path()), self._text())
        lutris_hooks.restore(prefix=str(self.prefix))
        self.assertIn("prelaunch_command: /usr/bin/foo", self._text())

    def test_user_modified_value_is_kept(self):
        lutris_hooks.install(prefix=str(self.prefix))
        text = self._text().replace(
            str(lutris_hooks.prelaunch_script_path()), "/usr/bin/user-command"
        )
        self.config_path.write_text(text, encoding="utf-8")
        result = lutris_hooks.restore(prefix=str(self.prefix))
        self.assertEqual(result["skipped"][0]["reason"], "user_modified")
        self.assertIn("/usr/bin/user-command", self._text())
        # The script is kept: the user's value may still reference it.
        self.assertTrue(lutris_hooks.prelaunch_script_path().exists())

    def test_user_cleared_value_is_kept(self):
        _write_config(
            self.native,
            "vortex-1",
            GAME_YAML.format(prefix=self.prefix).replace(
                "system:\n  env:", "system:\n  prelaunch_command: /usr/bin/foo\n  env:"
            ),
        )
        lutris_hooks.install(prefix=str(self.prefix))
        lines = [
            line for line in self._text().splitlines()
            if "prelaunch_command" not in line
        ]
        self.config_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = lutris_hooks.restore(prefix=str(self.prefix))
        self.assertEqual(result["skipped"][0]["reason"], "user_modified")
        self.assertNotIn("prelaunch_command", self._text())

    def test_status_states(self):
        self.assertEqual(lutris_hooks.status(prefix=str(self.prefix))["status"], "not_applicable")
        lutris_hooks.install(prefix=str(self.prefix))
        self.assertEqual(lutris_hooks.status(prefix=str(self.prefix))["status"], "ok")
        self.config_path.write_text(
            self._text().replace("prelaunch_command:", "prelaunch_command_old:"), encoding="utf-8"
        )
        self.assertEqual(
            lutris_hooks.status(prefix=str(self.prefix))["status"], "attention_required"
        )


if __name__ == "__main__":
    unittest.main()
