import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import installer
import steam


def _make_prefix(root: Path) -> Path:
    prefix = root / "prefix"
    users = prefix / "pfx" / "drive_c" / "users" / "steamuser"
    users.mkdir(parents=True)
    (prefix / "pfx" / "drive_c" / "Program Files" / "Vortex").mkdir(parents=True)
    (prefix / "pfx" / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe").write_bytes(b"x")
    (prefix / "pfx" / "drive_c" / "Program Files (x86)" / "Steam").mkdir(parents=True)
    dd = prefix / "pfx" / "dosdevices"
    dd.mkdir()
    (dd / "c:").symlink_to("../drive_c")
    (dd / "z:").symlink_to("/")
    # A more specific drive than z:, pointing at the test root so the fixture
    # does not depend on the developer's home directory.
    (dd / "x:").symlink_to(str(root))
    return prefix


class SteamLibraryRepairTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ovls-librepair-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.prefix = _make_prefix(self.root)
        self.steam_root = self.root / "Steam"
        (self.steam_root / "steamapps").mkdir(parents=True)
        # The registered library must exist: read_library_folders() drops
        # missing paths, which made these tests depend on the developer's host.
        self.library = self.root / "SteamLibrary"
        (self.library / "steamapps").mkdir(parents=True)
        (self.steam_root / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n' % self.library,
            encoding="utf-8",
        )
        self.patch = mock.patch.object(steam, "find_steam_root", return_value=str(self.steam_root))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def _vdf(self):
        return self.prefix / "pfx/drive_c/Program Files (x86)/Steam/config/libraryfolders.vdf"

    def test_repairs_unresolvable_drive_letter(self):
        self._vdf().parent.mkdir(parents=True, exist_ok=True)
        self._vdf().write_text(
            '"LibraryFolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"S:\\\\.local\\\\share\\\\Steam"\n\t}\n}\n',
            encoding="utf-8",
        )

        state = installer.ensure_steam_library(self.prefix)

        self.assertEqual(state["action"], "repaired")
        self.assertEqual(state["broken_library_paths"], ["S:/.local/share/Steam"])
        text = self._vdf().read_text(encoding="utf-8")
        self.assertNotIn('"S:', text)
        expected = installer.filesystem.wine_path_from_host(
            Path(self.library), Path("/")
        )
        self.assertIn(f'"path"\t\t"{expected}"', text)

    def test_generates_z_drive_even_when_more_specific_drive_exists(self):
        # x: -> test root is more specific than z:, but only z: is permanent.
        state = installer.ensure_steam_library(self.prefix)

        self.assertEqual(state["action"], "created")
        text = self._vdf().read_text(encoding="utf-8")
        expected = installer.filesystem.wine_path_from_host(
            Path(self.library), Path("/")
        )
        self.assertIn(f'"path"\t\t"{expected}"', text)

    def test_keeps_resolvable_existing_file(self):
        self._vdf().parent.mkdir(parents=True, exist_ok=True)
        self._vdf().write_text(
            '"LibraryFolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"X:\\\\Games\\\\Steam"\n\t}\n}\n',
            encoding="utf-8",
        )
        before = self._vdf().read_text(encoding="utf-8")

        state = installer.ensure_steam_library(self.prefix)

        self.assertEqual(state["action"], "present")
        self.assertEqual(self._vdf().read_text(encoding="utf-8"), before)

    def test_dry_run_reports_repair(self):
        self._vdf().parent.mkdir(parents=True, exist_ok=True)
        original = '"LibraryFolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"S:\\\\bad"\n\t}\n}\n'
        self._vdf().write_text(original, encoding="utf-8")

        state = installer.ensure_steam_library(self.prefix, dry_run=True)

        self.assertEqual(state["action"], "would_repair")
        self.assertEqual(self._vdf().read_text(encoding="utf-8"), original)
