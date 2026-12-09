import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import extension_installer
import filesystem
import state_v2


def _text(value):
    return json.dumps(value).encode("utf-8")


class EnsureStagingFoldersTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.home = self.tmp / "home"
        self.lib = self.home / ".local" / "share" / "Steam" / "steamapps" / "common"
        self.mods_root = self.home / "Vortex Mods"
        self.prefix = self.tmp / "prefix"
        drive_c = self.prefix / "pfx" / "drive_c"
        (drive_c / "users" / "steamuser" / "AppData" / "Roaming" / "Vortex" / "plugins").mkdir(
            parents=True
        )
        (drive_c / "Program Files" / "Vortex").mkdir(parents=True)
        dosdevices = self.prefix / "pfx" / "dosdevices"
        dosdevices.mkdir(parents=True)
        (dosdevices / "z:").symlink_to("/", target_is_directory=True)
        (dosdevices / "c:").symlink_to("../drive_c", target_is_directory=True)
        self.lib.mkdir(parents=True)

        self.volumes = [
            {
                "anchor": filesystem.wine_path_from_host(self.home, Path("/")),
                "modsRoot": filesystem.wine_path_from_host(self.mods_root, Path("/")),
            }
        ]
        volumes_patch = mock.patch.object(
            extension_installer, "_host_volumes", return_value=self.volumes
        )
        volumes_patch.start()
        self.addCleanup(volumes_patch.stop)

    def _values(self, staging_by_game, instance="inst-1"):
        values = {}
        if instance is not None:
            values[b"app###instanceId"] = _text(instance)
        for game_id, staging in staging_by_game.items():
            values[("settings###mods###installPath###%s" % game_id).encode("utf-8")] = _text(staging)
            game_path = self.lib / game_id
            values[
                ("settings###gameMode###discovered###%s###path" % game_id).encode("utf-8")
            ] = _text(filesystem.wine_path_from_host(game_path, Path("/")))
        return values

    def _ensure(self, values):
        with mock.patch.object(state_v2, "read_state", return_value=values):
            return extension_installer.ensure_staging_folders(str(self.prefix))

    def test_volume_target_folder_created_with_tag(self):
        target_wine = filesystem.wine_path_from_host(
            self.mods_root / "cyberpunk2077", Path("/")
        )
        values = self._values({"cyberpunk2077": target_wine})

        result = self._ensure(values)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            result["created"], [str((self.mods_root / "cyberpunk2077").resolve())]
        )
        tag = self.mods_root / "cyberpunk2077" / "__vortex_staging_folder"
        self.assertEqual(
            json.loads(tag.read_text(encoding="utf-8")),
            {"instance": "inst-1", "game": "cyberpunk2077"},
        )
        again = self._ensure(values)
        self.assertEqual(again["created"], [])

    def test_default_c_staging_untouched(self):
        # Games still on the in-prefix default staging (symlink deploy works
        # for them) must not be moved or have folders created on the volume.
        values = self._values(
            {
                "batmanarkhamknight": (
                    "C:\\users\\steamuser\\AppData\\Roaming\\Vortex"
                    "\\batmanarkhamknight\\mods"
                )
            }
        )

        result = self._ensure(values)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["created"], [])
        self.assertFalse(self.mods_root.exists())

    def test_existing_folder_and_foreign_tag_preserved(self):
        target = self.mods_root / "cyberpunk2077"
        target.mkdir(parents=True)
        tag = target / "__vortex_staging_folder"
        tag.write_text('{"instance":"other","game":"cyberpunk2077"}', encoding="utf-8")
        values = self._values(
            {"cyberpunk2077": filesystem.wine_path_from_host(target, Path("/"))}
        )

        result = self._ensure(values)

        self.assertEqual(result["created"], [])
        self.assertEqual(tag.read_text(encoding="utf-8"), '{"instance":"other","game":"cyberpunk2077"}')

    def test_without_instance_folder_created_without_tag(self):
        target_wine = filesystem.wine_path_from_host(
            self.mods_root / "cyberpunk2077", Path("/")
        )
        values = self._values({"cyberpunk2077": target_wine}, instance=None)

        result = self._ensure(values)

        self.assertEqual(
            result["created"], [str((self.mods_root / "cyberpunk2077").resolve())]
        )
        self.assertFalse((self.mods_root / "cyberpunk2077" / "__vortex_staging_folder").exists())


if __name__ == "__main__":
    unittest.main()
