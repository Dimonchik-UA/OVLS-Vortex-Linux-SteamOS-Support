import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import bottles_env

CLASSIC_YML = """\
Name: TestBottle
Runner: soda-9.0-1
Path: TestBottle
Environment: Application
Environment_Variables: {}
External_Programs:
    11111111-2222-3333-4444-555555555555:
        name: Vortex
        path: C:\\Program Files\\Vortex\\Vortex.exe
        executable: Vortex.exe
"""

CLASSIC_YML_WITH_ZERO = CLASSIC_YML.replace(
    "Environment_Variables: {}",
    "Environment_Variables:\n    DOTNET_SYSTEM_GLOBALIZATION_INVARIANT: '0'",
)

UMU_YML = """\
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


class BottlesEnvTestCase(unittest.TestCase):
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
            bottles_env.bottles_wait, "wait_until_closed", return_value=True
        )
        self.wait = wait_patcher.start()
        self.addCleanup(wait_patcher.stop)

    def native_base(self):
        return self.data_home / "bottles"

    def write_classic(self, text=CLASSIC_YML):
        bottle_dir = self.native_base() / "bottles" / "TestBottle"
        bottle_dir.mkdir(parents=True)
        (bottle_dir / "bottle.yml").write_text(text, encoding="utf-8")
        vortex = bottle_dir / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        (bottle_dir / "drive_c" / "users").mkdir(parents=True, exist_ok=True)
        return bottle_dir

    def write_umu(self):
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
        (game_dir / "game.yml").write_text(
            UMU_YML.replace("{prefix}", str(prefix_dir)), encoding="utf-8"
        )
        return prefix_dir, game_dir / "game.yml"

    def test_classic_install_sets_var_and_restore_removes(self):
        bottle_path = self.write_classic()
        config_path = bottle_path / "bottle.yml"

        result = bottles_env.install(prefix=str(bottle_path))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["entries"][0]["status"], "installed")
        text = config_path.read_text(encoding="utf-8")
        self.assertIn("Environment_Variables:\n    DOTNET_SYSTEM_GLOBALIZATION_INVARIANT: '1'", text)
        self.assertIn("External_Programs:", text)

        again = bottles_env.install(prefix=str(bottle_path))
        self.assertEqual(again["entries"][0]["status"], "unchanged")

        restored = bottles_env.restore(prefix=str(bottle_path))
        self.assertEqual(restored["status"], "ok")
        self.assertEqual(len(restored["restored"]), 1)
        text = config_path.read_text(encoding="utf-8")
        self.assertIn("Environment_Variables: {}", text)
        self.assertNotIn("DOTNET_SYSTEM_GLOBALIZATION_INVARIANT", text)
        self.assertFalse(bottles_env.baseline_path().exists())

    def test_classic_original_value_restored(self):
        bottle_path = self.write_classic(CLASSIC_YML_WITH_ZERO)
        bottles_env.install(prefix=str(bottle_path))

        bottles_env.restore(prefix=str(bottle_path))

        text = (bottle_path / "bottle.yml").read_text(encoding="utf-8")
        self.assertIn("DOTNET_SYSTEM_GLOBALIZATION_INVARIANT: '0'", text)

    def test_user_modified_restore_skips(self):
        bottle_path = self.write_classic()
        bottles_env.install(prefix=str(bottle_path))
        config_path = bottle_path / "bottle.yml"
        bottles_env._set_env_var(config_path, "Environment_Variables", "0")

        result = bottles_env.restore(prefix=str(bottle_path))

        self.assertEqual(result["restored"], [])
        self.assertEqual(result["skipped"][0]["reason"], "user_modified")
        self.assertIn("'0'", config_path.read_text(encoding="utf-8"))
        self.assertTrue(bottles_env.baseline_path().is_file())

    def test_umu_only_is_not_applicable(self):
        # UMU/GE-Proton does not hit the libicuuc problem, so OVLS must
        # not write the env var into UMU game configs at all.
        prefix_dir, game_yml = self.write_umu()
        before = game_yml.read_bytes()

        result = bottles_env.install(prefix=str(prefix_dir))

        self.assertEqual(result["status"], "not_applicable")
        self.assertEqual(game_yml.read_bytes(), before)

    def test_bottles_running_timeout_writes_nothing(self):
        bottle_path = self.write_classic()
        self.wait.return_value = False
        before = (bottle_path / "bottle.yml").read_bytes()

        result = bottles_env.install(prefix=str(bottle_path))

        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(result["reason"], "bottles_running_timeout")
        self.assertEqual((bottle_path / "bottle.yml").read_bytes(), before)

    def test_no_bottles_prefix_not_applicable(self):
        result = bottles_env.install(prefix=str(self.tmp / "nowhere"))
        self.assertEqual(result["status"], "not_applicable")


if __name__ == "__main__":
    unittest.main()
