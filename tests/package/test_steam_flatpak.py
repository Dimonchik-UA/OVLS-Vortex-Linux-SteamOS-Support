import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import diagnostics
import package
import proton
import steam
import steam_shortcuts


class SteamFlatpakTestCase(unittest.TestCase):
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
        root = self.home / ".local" / "share" / "Steam"
        (root / "steamapps" / "compatdata").mkdir(parents=True, exist_ok=True)
        return root

    def flatpak_root(self):
        root = (
            self.home / ".var" / "app" / "com.valvesoftware.Steam"
            / ".local" / "share" / "Steam"
        )
        (root / "steamapps" / "compatdata").mkdir(parents=True, exist_ok=True)
        return root

    def write_libraryfolders(self, root, libraries):
        vdf = Path(root) / "steamapps" / "libraryfolders.vdf"
        lines = ['"libraryfolders"', "{"]
        for index, library in enumerate(libraries):
            lines.append(f'    "{index}"')
            lines.append("    {")
            lines.append(f'        "path"        "{str(library)}"')
            lines.append("    }")
        lines.append("}")
        vdf.write_text("\n".join(lines), encoding="utf-8")

    def make_prefix(self, root, appid):
        prefix = Path(root) / "steamapps" / "compatdata" / str(appid)
        (prefix / "pfx" / "drive_c" / "users").mkdir(parents=True, exist_ok=True)
        vortex = prefix / "pfx" / "drive_c" / "Program Files" / "Vortex"
        vortex.mkdir(parents=True, exist_ok=True)
        (vortex / "Vortex.exe").write_bytes(b"stub")
        return prefix.resolve()

    def make_game(self, root, appid):
        path = Path(root) / "steamapps" / ("appmanifest_%s.acf" % appid)
        path.write_text('"AppState"\n{\n    "appid"    "%s"\n}\n' % appid, encoding="utf-8")

    def make_proton(self, root, name):
        tool = Path(root) / "compatibilitytools.d" / name
        tool.mkdir(parents=True, exist_ok=True)
        (tool / "proton").write_text("", encoding="utf-8")
        return tool


class TestFindSteamRoots(SteamFlatpakTestCase):
    def test_native_and_flatpak_both_found_native_first(self):
        native = self.native_root()
        flatpak = self.flatpak_root()

        roots = steam.find_all_steam_roots()
        self.assertEqual(
            [(r["type"], r["root"]) for r in roots],
            [("native", str(native)), ("flatpak", str(flatpak))],
        )
        self.assertEqual(steam.find_steam_root(), str(native))

    def test_flatpak_only_is_primary_root(self):
        flatpak = self.flatpak_root()

        self.assertEqual(steam.find_steam_root(), str(flatpak))
        roots = steam.find_all_steam_roots()
        self.assertEqual([(r["type"], r["root"]) for r in roots], [("flatpak", str(flatpak))])

    def test_absent(self):
        self.assertIsNone(steam.find_steam_root())
        self.assertEqual(steam.find_all_steam_roots(), [])

    def test_symlinked_native_deduped(self):
        native = self.native_root()
        link_parent = self.home / ".steam"
        link_parent.mkdir(parents=True)
        (link_parent / "root").symlink_to(native, target_is_directory=True)

        roots = steam.find_all_steam_roots()
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0]["type"], "native")


class TestFlatpakPrefixes(SteamFlatpakTestCase):
    def test_flatpak_only_prefix_detected(self):
        flatpak = self.flatpak_root()
        self.write_libraryfolders(flatpak, [flatpak])
        prefix = self.make_prefix(flatpak, 999)

        self.assertEqual(steam.find_vortex_prefixes(str(flatpak)), [prefix])
        self.assertIn(prefix, package.detect_prefix_candidates())
        self.assertEqual(package._prefix_kind(str(prefix)), "steam")

    def test_both_roots_prefixes_detected(self):
        native = self.native_root()
        flatpak = self.flatpak_root()
        self.write_libraryfolders(native, [native])
        self.write_libraryfolders(flatpak, [flatpak])
        native_prefix = self.make_prefix(native, 111)
        flatpak_prefix = self.make_prefix(flatpak, 222)

        candidates = package.detect_prefix_candidates()
        self.assertIn(native_prefix, candidates)
        self.assertIn(flatpak_prefix, candidates)


class TestProtonAggregation(SteamFlatpakTestCase):
    def test_versions_aggregated_native_wins_duplicates(self):
        native = self.native_root()
        flatpak = self.flatpak_root()
        native_tool = self.make_proton(native, "GE-ProtonA")
        self.make_proton(flatpak, "GE-ProtonA")
        flatpak_only = self.make_proton(flatpak, "GE-ProtonB")

        versions = proton.find_proton_versions()
        a_paths = [p for p in versions if os.path.basename(p) == "GE-ProtonA"]
        self.assertEqual(a_paths, [str(native_tool)])
        self.assertIn(str(flatpak_only), versions)

    def test_default_proton_flatpak_only(self):
        flatpak = self.flatpak_root()
        tool = self.make_proton(flatpak, "GE-ProtonX")

        self.assertEqual(proton.default_proton(), str(tool / "proton"))


class TestDiagnosticsAndShortcuts(SteamFlatpakTestCase):
    def test_diagnostics_steam_installs(self):
        native = self.native_root()
        flatpak = self.flatpak_root()
        self.make_game(native, 111)
        self.make_game(flatpak, 222)
        self.make_game(flatpak, 333)

        result = diagnostics.collect_all(steam_root=False)
        installs = result["steam_installs"]
        self.assertEqual(
            [(i["type"], i["game_count"]) for i in installs],
            [("native", 1), ("flatpak", 2)],
        )
        self.assertEqual(installs[1]["root"], str(flatpak))

    def test_shortcut_files_flatpak_only(self):
        flatpak = self.flatpak_root()
        shortcuts = flatpak / "userdata" / "123" / "config" / "shortcuts.vdf"
        shortcuts.parent.mkdir(parents=True)
        shortcuts.write_bytes(b"stub")

        self.assertEqual(steam_shortcuts._shortcut_files(), [shortcuts])


if __name__ == "__main__":
    unittest.main()
