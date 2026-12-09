import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import bottles_hooks

VORTEX_PROGRAM_ID = "11111111-2222-3333-4444-555555555555"
OTHER_PROGRAM_ID = "22222222-3333-4444-5555-666666666666"

BOTTLE_YML = """\
Name: TestBottle
Runner: soda-9.0-1
Path: TestBottle
Environment: Application
External_Programs:
    11111111-2222-3333-4444-555555555555:
        name: Vortex
        path: C:\\Program Files\\Vortex\\Vortex.exe
        executable: Vortex.exe
        pre_script: null
        pre_script_args: null
    22222222-3333-4444-5555-666666666666:
        name: Epic Games Store
        path: C:\\Program Files (x86)\\Epic Games\\Launcher\\Portal\\Binaries\\Win32\\EpicGamesLauncher.exe
        executable: EpicGamesLauncher.exe
        pre_script: /usr/bin/true
"""

UMU_GAME_YML = """\
id: 33333333-4444-5555-6666-777777777777
name: vortex-test
executable: {prefix}/pfx/drive_c/Program Files/Vortex/Vortex.exe
prefix:
  path: prefixes/33333333-4444-5555-6666-777777777777
  managed: true
proton: GE-Proton
game_id: umu-default
store: none
state: ready
arguments: []
working_directory: null
environment: {}
"""


class BottlesHooksTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.data_home = self.tmp / "data"
        self.env = mock.patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "XDG_DATA_HOME": str(self.data_home),
                "XDG_CONFIG_HOME": str(self.tmp / "config"),
                "XDG_STATE_HOME": str(self.tmp / "state"),
                "XDG_CACHE_HOME": "",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self._tmp.cleanup)
        wait_patcher = mock.patch.object(
            bottles_hooks.bottles_wait, "wait_until_closed", return_value=True
        )
        self.wait = wait_patcher.start()
        self.addCleanup(wait_patcher.stop)

    def native_base(self):
        return self.data_home / "bottles"

    def write_bottle(self, text=BOTTLE_YML):
        base = self.native_base()
        bottle_dir = base / "bottles" / "TestBottle"
        bottle_dir.mkdir(parents=True)
        (bottle_dir / "bottle.yml").write_text(text, encoding="utf-8")
        vortex = bottle_dir / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        (bottle_dir / "drive_c" / "users").mkdir(parents=True, exist_ok=True)
        return bottle_dir

    def test_install_sets_pre_script_and_baseline(self):
        bottle_path = self.write_bottle()

        result = bottles_hooks.install(prefix=str(bottle_path))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["programs"][0]["status"], "installed")
        config_path = bottle_path / "bottle.yml"
        text = config_path.read_text(encoding="utf-8")
        self.assertIn("pre_script: %s" % (bottles_hooks.prelaunch_script_path(),), text)
        self.assertIn("--prefix %s" % (bottle_path,), text)
        # The other program's own pre_script is untouched.
        self.assertIn("pre_script: /usr/bin/true", text)
        script = bottles_hooks.prelaunch_script_path()
        self.assertTrue(script.is_file())
        self.assertIn("refresh-bottles-discovery", script.read_text(encoding="utf-8"))
        self.assertTrue(bottles_hooks.baseline_path().is_file())
        fields = bottles_hooks._read_program_fields(config_path, VORTEX_PROGRAM_ID)
        self.assertEqual(fields["pre_script"]["value"], str(script))

    def test_install_idempotent(self):
        bottle_path = self.write_bottle()
        bottles_hooks.install(prefix=str(bottle_path))

        result = bottles_hooks.install(prefix=str(bottle_path))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["programs"][0]["status"], "unchanged")

    def test_restore_roundtrip(self):
        bottle_path = self.write_bottle()
        bottles_hooks.install(prefix=str(bottle_path))

        result = bottles_hooks.restore(prefix=str(bottle_path))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["restored"]), 1)
        self.assertEqual(result["skipped"], [])
        text = (bottle_path / "bottle.yml").read_text(encoding="utf-8")
        self.assertIn("pre_script: null", text)
        self.assertFalse(bottles_hooks.baseline_path().exists())
        self.assertFalse(bottles_hooks.prelaunch_script_path().exists())

    def test_user_modified_restore_skips(self):
        bottle_path = self.write_bottle()
        bottles_hooks.install(prefix=str(bottle_path))
        config_path = bottle_path / "bottle.yml"
        bottles_hooks._set_program_fields(
            config_path, VORTEX_PROGRAM_ID, {"pre_script": "/bin/echo user-hook"}
        )

        result = bottles_hooks.restore(prefix=str(bottle_path))

        self.assertEqual(result["restored"], [])
        self.assertEqual(result["skipped"][0]["reason"], "user_modified")
        self.assertIn("/bin/echo user-hook", config_path.read_text(encoding="utf-8"))
        self.assertTrue(bottles_hooks.baseline_path().is_file())

    def test_bottles_running_timeout_writes_nothing(self):
        bottle_path = self.write_bottle()
        self.wait.return_value = False
        before = (bottle_path / "bottle.yml").read_bytes()

        result = bottles_hooks.install(prefix=str(bottle_path))

        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(result["reason"], "bottles_running_timeout")
        self.assertEqual((bottle_path / "bottle.yml").read_bytes(), before)

    def test_umu_only_is_not_applicable(self):
        base = self.native_base()
        base.mkdir(parents=True)
        uuid = "33333333-4444-5555-6666-777777777777"
        prefix_dir = base / "umu" / "prefixes" / uuid
        vortex = prefix_dir / "pfx" / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        (prefix_dir / "pfx" / "drive_c" / "users").mkdir(parents=True, exist_ok=True)
        game_dir = base / "umu" / "games" / uuid
        game_dir.mkdir(parents=True)
        game_yml = game_dir / "game.yml"
        game_yml.write_text(
            UMU_GAME_YML.replace("{prefix}", str(prefix_dir)), encoding="utf-8"
        )
        before = game_yml.read_bytes()

        result = bottles_hooks.install(prefix=str(prefix_dir))

        self.assertEqual(result["status"], "not_applicable")
        self.assertEqual(game_yml.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
