"""Tests for src/linux-support/package.py.

Every test builds a throw-away HOME/XDG tree and a fake Proton prefix inside
this directory. No real prefix, desktop entry or installed copy is touched.
"""

import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
sys.path.insert(0, str(PROJECT / "src" / "linux-support"))

import core  # noqa: E402
import desktop  # noqa: E402
import extension_installer  # noqa: E402
import filesystem  # noqa: E402
import installer  # noqa: E402
import package  # noqa: E402
import updater  # noqa: E402

EXTENSION_SOURCE = PROJECT / "src" / "extension"


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _copy_package(destination):
    """Create a temporary package tree from the real project sources."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT / "installer" / "install.sh", destination / "install.sh")
    shutil.copy2(PROJECT / "README.md", destination / "README.md")
    shutil.copytree(
        PROJECT / "src" / "linux-support",
        destination / "src" / "linux-support",
        ignore=shutil.ignore_patterns("__pycache__", "*.log"),
    )
    shutil.copytree(
        EXTENSION_SOURCE,
        destination / "src" / "extension",
    )
    return destination


def _build_prefix(root):
    prefix = Path(root) / "compatdata"
    pfx = prefix / "pfx"
    profile = pfx / "drive_c" / "users" / "steamuser"
    plugins = profile / "AppData" / "Roaming" / "Vortex" / "plugins"
    plugins.mkdir(parents=True)
    vortex_app = pfx / "drive_c" / "Program Files" / "Vortex"
    vortex_app.mkdir(parents=True)
    (vortex_app / "Vortex.exe").write_bytes(b"stub")
    (vortex_app / "Uninstall Vortex.exe").write_bytes(b"stub")
    (pfx / "system.reg").write_text(
        "WINE REGISTRY Version 2\n"
        ";; All keys relative to REGISTRY\\\\Machine\n"
        "\n"
        "#arch=win64\n"
        "\n"
        "[Software\\\\Classes\\\\nxm] 1791559462\n"
        '@="\\"C:\\\\Program Files\\\\Vortex\\\\Vortex.exe\\" -d \\"%1\\""\n',
        encoding="utf-8",
    )
    steam = pfx / "drive_c" / "Program Files (x86)" / "Steam"
    steam.mkdir(parents=True)
    dosdevices = pfx / "dosdevices"
    dosdevices.mkdir()
    (dosdevices / "c:").symlink_to("../drive_c", target_is_directory=True)
    (dosdevices / "z:").symlink_to("/", target_is_directory=True)
    return prefix


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ovls-package-", dir=str(HERE)))
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.state = self.root / "state"
        self.home = self.root / "home"
        self.desktop_dir = self.root / "Desktop"
        self.apps_dir = self.data / "applications"
        self.app = self.data / "ovls"
        self.package = _copy_package(self.root / "package")
        self.prefix = _build_prefix(self.root)
        # A fake Steam root keeps installer.ensure_steam_library inside the test.
        self.steam_root = self.home / ".local" / "share" / "Steam"
        (self.steam_root / "steamapps").mkdir(parents=True)

        self.env = mock.patch.dict(
            os.environ,
            {
                "XDG_DATA_HOME": str(self.data),
                "XDG_CONFIG_HOME": str(self.config),
                "XDG_STATE_HOME": str(self.state),
                "XDG_DESKTOP_DIR": str(self.desktop_dir),
                "HOME": str(self.home),
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)

        self.default = {"value": None}

        def current_default(runner=None):
            return self.default["value"]

        def set_default(desktop_id, runner=None):
            self.default["value"] = desktop_id
            return True

        for target, name, replacement in (
            (package.steam_shortcuts, "_steam_running", lambda: False),
            (desktop, "current_default", current_default),
            (desktop, "_set_default", set_default),
            (desktop, "_update_desktop_database", lambda directory: None),
            (
                desktop,
                "repair_portal_nxm_choice",
                lambda *_a, **_k: {"status": "skipped", "marker": None},
            ),
        ):
            patcher = mock.patch.object(target, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _install(self, **kwargs):
        return package.install(
            package_root=str(self.package), prefix=str(self.prefix), **kwargs
        )

    def _extension_target(self):
        _vortex_dir, plugins_dir = extension_installer.resolve_plugin_directory(
            self.prefix
        )
        return plugins_dir / extension_installer.EXTENSION_ID

    def test_staging_cleanup_removes_only_dead_owner_ovls_dirs(self):
        staging_root = self.root / "staging"
        staging_root.mkdir()
        orphan = staging_root / ".ovls-stage-2147483647-orphan01"
        active = staging_root / f".ovls-stage-{os.getpid()}-active01"
        untagged = staging_root / ".ovls-stage-legacy"
        for directory in (orphan, active, untagged):
            directory.mkdir()
            (directory / "marker").write_text("keep?", encoding="utf-8")

        package._cleanup_orphaned_staging_dirs(staging_root)

        self.assertFalse(orphan.exists())
        self.assertTrue(active.exists())
        self.assertTrue(untagged.exists())

    def test_install_copies_package_and_configures_prefix(self):
        result = self._install()

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["copy"]["status"], "installed")
        self.assertTrue((self.app / "MANIFEST.sha256").is_file())
        self.assertTrue((self.app / "README.md").is_file(), "user guide must be installed")
        self.assertIn("README.md", (self.app / "MANIFEST.sha256").read_text(encoding="utf-8"))
        self.assertEqual(
            (self.app / "VERSION").read_text(encoding="utf-8").strip(), "1.0.0"
        )
        self.assertTrue((self.app / "install.sh").is_file())
        self.assertTrue((self.app / "src" / "linux-support" / "ovls.py").is_file())

        wrapper = (self.app / "ovls-nxm").read_text(encoding="utf-8")
        self.assertIn(
            str(self.app / "src" / "linux-support" / "ovls.py"), wrapper
        )
        self.assertNotIn(
            str(PROJECT / "src" / "linux-support" / "ovls.py"), wrapper
        )

        for path in self.app.rglob("*"):
            if path.is_file() and path.suffix in (".py", ".sh"):
                self.assertNotIn("Work_ChatGPT", path.read_text(encoding="utf-8"), str(path))

        saved = json.loads(
            (self.config / "ovls" / "config.json").read_text(encoding="utf-8")
        )
        self.assertEqual(saved["prefix"], str(self.prefix.resolve()))

        self.assertEqual(result["shortcuts"]["status"], "ok", result["shortcuts"])
        for path in (
            self.apps_dir / "ovls-vortex.desktop",
            self.apps_dir / "ovls-manager.desktop",
            self.desktop_dir / "ovls-vortex.desktop",
            self.app / "bin" / "ovls-vortex",
            self.app / "bin" / "ovls-manager",
        ):
            self.assertTrue(path.is_file(), str(path))
        self.assertFalse((self.desktop_dir / "ovls-manager.desktop").exists())
        self.assertIn(
            "X-OVLS-Managed=true",
            (self.apps_dir / "ovls-vortex.desktop").read_text(encoding="utf-8"),
        )
        for name in ("ovls-vortex", "ovls-manager"):
            wrapper = (self.app / "bin" / name).read_text(encoding="utf-8")
            self.assertIn(
                str(self.app / "src" / "linux-support" / "ovls.py"), wrapper
            )
            self.assertNotIn(
                str(PROJECT / "src" / "linux-support" / "ovls.py"), wrapper
            )

        target = self.prefix / (
            "pfx/drive_c/users/steamuser/AppData/Roaming/Vortex/plugins/"
            + extension_installer.EXTENSION_ID
        )
        for name in extension_installer.MANAGED_FILES:
            self.assertEqual((target / name).read_bytes(), (EXTENSION_SOURCE / name).read_bytes())

        verified = package.verify(prefix=str(self.prefix))
        self.assertEqual(verified["status"], "ok", verified)

    def _install_lutris_entry(self):
        """A Lutris-managed Vortex entry pointing at self.prefix."""
        lutris_dir = self.home / ".local" / "share" / "lutris"
        games = lutris_dir / "games"
        games.mkdir(parents=True)
        connection = sqlite3.connect(str(lutris_dir / "pga.db"))
        try:
            connection.execute(
                "CREATE TABLE games (id INTEGER PRIMARY KEY, name TEXT, slug TEXT, "
                "runner TEXT, executable TEXT, directory TEXT, installed INTEGER, "
                "configpath TEXT, service TEXT, service_id TEXT, "
                "has_custom_banner INTEGER, has_custom_coverart_big INTEGER)"
            )
            connection.execute(
                "INSERT INTO games (id, name, slug, runner, directory, installed, configpath) "
                "VALUES (1, 'Vortex', 'vortex', 'wine', ?, 1, 'vortex-1')",
                (str(self.prefix),),
            )
            connection.commit()
        finally:
            connection.close()
        (games / "vortex-1.yml").write_text(
            "game:\n"
            f"  exe: {self.prefix}/pfx/drive_c/Program Files/Vortex/Vortex.exe\n"
            f"  prefix: {self.prefix}\n"
            "wine:\n  version: ge-proton\n",
            encoding="utf-8",
        )

    def _install_heroic_entry(self):
        """A Heroic sideload Vortex app whose winePrefix is self.prefix."""
        cfg_dir = self.home / ".config" / "heroic"
        app_name = "vtx1"
        vortex_exe = self.prefix / "pfx/drive_c/Program Files/Vortex/Vortex.exe"
        library = {
            "games": [
                {
                    "runner": "sideload",
                    "app_name": app_name,
                    "title": "Vortex Installer",
                    "install": {
                        "executable": str(vortex_exe),
                        "platform": "Windows",
                        "is_dlc": False,
                    },
                    "folder_name": str(vortex_exe.parent),
                    "is_installed": True,
                    "canRunOffline": True,
                }
            ]
        }
        (cfg_dir / "sideload_apps").mkdir(parents=True)
        (cfg_dir / "sideload_apps" / "library.json").write_text(
            json.dumps(library, indent=2), encoding="utf-8"
        )
        (cfg_dir / "GamesConfig").mkdir()
        (cfg_dir / "GamesConfig" / f"{app_name}.json").write_text(
            json.dumps(
                {
                    app_name: {
                        "winePrefix": str(self.prefix),
                        "wineVersion": {
                            "bin": "/usr/bin/proton",
                            "name": "Proton-Test",
                            "type": "proton",
                        },
                    },
                    "version": "v0",
                    "explicit": True,
                }
            ),
            encoding="utf-8",
        )
        (cfg_dir / "config.json").write_text(
            json.dumps({"defaultSettings": {}, "version": "v0"}), encoding="utf-8"
        )
        return app_name

    def test_heroic_only_prefix_full_cycle_without_steam(self):
        # Only Heroic: no Steam inside the prefix and no Steam on the host.
        shutil.rmtree(self.prefix / "pfx/drive_c/Program Files (x86)/Steam")
        shutil.rmtree(self.steam_root)
        self._install_heroic_entry()

        with mock.patch("heroic_shortcuts.wait_until_closed", return_value=True):
            installed = self._install()
            self.assertEqual(installed["status"], "ok", installed)
            self.assertEqual(installed["prefix_kind"], "heroic")
            self.assertEqual(installed["steam_shortcut"]["reason"], "not_applicable")

            verified = package.verify(prefix=str(self.prefix))
            self.assertEqual(verified["status"], "ok", verified)
            self.assertEqual(verified["prefix_kind"], "heroic")

            removed = package.uninstall(prefix=str(self.prefix))
        self.assertEqual(removed["status"], "ok", removed)
        self.assertEqual(removed["prefix_kind"], "heroic")

    def test_lutris_only_prefix_full_cycle_without_steam(self):
        # Only Lutris: no Steam inside the prefix and no Steam on the host.
        shutil.rmtree(self.prefix / "pfx/drive_c/Program Files (x86)/Steam")
        shutil.rmtree(self.steam_root)
        self._install_lutris_entry()

        with mock.patch("lutris_wait.wait_until_closed", return_value=True):
            installed = self._install()
            self.assertEqual(installed["status"], "ok", installed)
            self.assertEqual(installed["prefix_kind"], "lutris")
            self.assertEqual(installed["steam_shortcut"]["reason"], "managed_by_lutris")

            verified = package.verify(prefix=str(self.prefix))
            self.assertEqual(verified["status"], "ok", verified)
            self.assertEqual(verified["prefix_kind"], "lutris")

            removed = package.uninstall(prefix=str(self.prefix))
        self.assertEqual(removed["status"], "ok", removed)
        self.assertEqual(removed["prefix_kind"], "lutris")

    def test_repeated_install_is_idempotent(self):
        self._install()
        manifest = (self.app / "MANIFEST.sha256").read_text(encoding="utf-8")
        second = self._install()

        self.assertEqual(second["copy"]["status"], "unchanged")
        self.assertEqual(second["installation"]["extension"]["status"], "unchanged")
        self.assertEqual(
            (self.app / "MANIFEST.sha256").read_text(encoding="utf-8"), manifest
        )

    def test_install_saves_steam_shortcut_appid(self):
        integration = {
            "status": "ok",
            "reason": None,
            "appid": -1994544712,
            "path": "/tmp/shortcuts.vdf",
            "backup": None,
            "changed": True,
        }
        with mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(
                 package.steam_shortcuts, "integrate", return_value=integration
             ) as integrate:
            result = self._install()

        integrate.assert_called_once()
        self.assertEqual(result["steam_shortcut"], integration)
        saved = json.loads(
            (self.config / "ovls" / "config.json").read_text(encoding="utf-8")
        )
        self.assertEqual(saved["steam_shortcut_appid"], -1994544712)

    def test_steam_shortcut_failure_does_not_abort_install(self):
        with mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(
                 package.steam_shortcuts,
                 "integrate",
                 side_effect=OSError("Steam configuration is unavailable"),
             ):
            result = self._install()

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["steam_shortcut"]["status"], "attention_required")
        saved = json.loads(
            (self.config / "ovls" / "config.json").read_text(encoding="utf-8")
        )
        self.assertNotIn("steam_shortcut_appid", saved)

    def test_verify_reports_steam_shortcut_status(self):
        self._install()
        state = {
            "status": "attention_required",
            "reason": "not_integrated",
            "appid": None,
            "path": None,
        }
        with mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(package, "load_steam_shortcut_appid", return_value=None), \
             mock.patch.object(package.steam_shortcuts, "status", return_value=state):
            verified = package.verify(prefix=str(self.prefix))
        self.assertEqual(verified["steam_shortcut"], state)
        self.assertEqual(verified["status"], "attention_required")

    def test_verify_tolerates_skipped_steam_shortcut_without_a_target(self):
        self._install()
        state = {
            "status": "skipped",
            "reason": "shortcut_not_found",
            "appid": None,
            "path": None,
        }
        with mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(package, "load_steam_shortcut_appid", return_value=None), \
             mock.patch.object(package.steam_shortcuts, "status", return_value=state):
            verified = package.verify(prefix=str(self.prefix))
        self.assertEqual(verified["status"], "ok")
        self.assertEqual(verified["steam_shortcut"], state)

    def test_dry_run_does_not_fail_on_steam_shortcut_error(self):
        with mock.patch.object(
            package.steam_shortcuts,
            "integrate",
            side_effect=OSError("Steam configuration is unavailable"),
        ):
            result = self._install(dry_run=True)

        self.assertTrue(result["dry_run"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["steam_shortcut"]["status"], "attention_required")
        self.assertIn("Steam configuration", result["steam_shortcut"]["reason"])

    def test_dry_run_passes_preview_flags_to_steam_shortcut(self):
        integration = {
            "status": "would_update",
            "reason": None,
            "appid": -1994544712,
            "path": "/tmp/shortcuts.vdf",
            "backup": None,
            "changed": True,
        }
        with mock.patch.object(
            package.steam_shortcuts, "integrate", return_value=integration
        ) as integrate:
            result = self._install(dry_run=True)

        integrate.assert_called_once()
        self.assertIs(integrate.call_args.kwargs["dry_run"], True)
        self.assertIs(integrate.call_args.kwargs["wait"], False)
        self.assertEqual(result["steam_shortcut"], integration)

    def test_update_integrates_steam_shortcut(self):
        self._install()
        integration = {
            "status": "ok",
            "reason": None,
            "appid": -123456789,
            "path": "/tmp/shortcuts.vdf",
            "backup": None,
            "changed": True,
        }
        with mock.patch.object(package.steam_shortcuts, "appid_from_prefix", return_value=123456), \
             mock.patch.object(
                 package.steam_shortcuts, "integrate", return_value=integration
             ) as integrate:
            result = self._install(update=True)

        integrate.assert_called_once()
        self.assertEqual(result["steam_shortcut"], integration)
        saved = json.loads(
            (self.config / "ovls" / "config.json").read_text(encoding="utf-8")
        )
        self.assertEqual(saved["steam_shortcut_appid"], -123456789)

    def test_update_refreshes_shortcuts(self):
        self._install()
        entry = self.apps_dir / "ovls-vortex.desktop"
        entry.write_text(
            entry.read_text(encoding="utf-8") + "# stale\n", encoding="utf-8"
        )

        result = self._install(update=True)

        self.assertEqual(result["shortcuts"]["status"], "ok")
        self.assertIn("X-OVLS-Managed=true", entry.read_text(encoding="utf-8"))
        self.assertNotIn("# stale", entry.read_text(encoding="utf-8"))

    def test_dry_run_writes_no_shortcuts(self):
        result = self._install(dry_run=True)

        self.assertTrue(result["dry_run"])
        self.assertFalse(self.app.exists())
        self.assertFalse((self.apps_dir / "ovls-vortex.desktop").exists())
        self.assertFalse((self.desktop_dir / "ovls-vortex.desktop").exists())
        self.assertIn("would_write", result["shortcuts"])

    def test_self_refresh_from_installed_copy(self):
        self._install()

        with mock.patch.object(package, "copy_tree") as copy_tree:
            result = package.install(
                package_root=str(self.app), prefix=str(self.prefix), update=True
            )

        copy_tree.assert_not_called()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["copy"]["status"], "unchanged")
        self.assertTrue(result["copy"]["refresh"])
        self.assertEqual(result["shortcuts"]["status"], "ok")
        self.assertTrue((self.app / "MANIFEST.sha256").is_file())

    def test_failed_self_refresh_keeps_the_installed_copy(self):
        self._install()
        manifest = (self.app / "MANIFEST.sha256").read_text(encoding="utf-8")

        with mock.patch.object(installer, "install", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                package.install(
                    package_root=str(self.app), prefix=str(self.prefix), update=True
                )

        self.assertEqual(
            (self.app / "MANIFEST.sha256").read_text(encoding="utf-8"), manifest
        )
        self.assertTrue((self.app / "src" / "linux-support" / "ovls.py").is_file())

    def test_foreign_shortcut_is_not_overwritten(self):
        self.apps_dir.mkdir(parents=True)
        foreign = self.apps_dir / "ovls-vortex.desktop"
        foreign.write_text("[Desktop Entry]\nName=My Vortex\n", encoding="utf-8")

        result = self._install()

        self.assertEqual(result["shortcuts"]["status"], "attention_required")
        self.assertIn(str(foreign), [item["path"] for item in result["shortcuts"]["skipped"]])
        self.assertIn("My Vortex", foreign.read_text(encoding="utf-8"))

        package.uninstall(prefix=str(self.prefix))
        self.assertTrue(foreign.is_file())

    def test_update_replaces_files_and_removes_stale(self):
        self._install()
        notes = self.app / "notes.txt"
        notes.write_text("user file\n", encoding="utf-8")

        support = self.package / "src" / "linux-support"
        (support / "core.py").write_text(
            (support / "core.py").read_text(encoding="utf-8") + "\n# updated\n",
            encoding="utf-8",
        )
        (support / "extra.py").write_text("EXTRA = True\n", encoding="utf-8")
        (support / "diagnostics.py").unlink()

        result = self._install(update=True)

        self.assertEqual(result["copy"]["status"], "updated")
        self.assertIn("src/linux-support/extra.py", result["copy"]["changed"])
        self.assertIn("src/linux-support/diagnostics.py", result["copy"]["stale"])

        installed_support = self.app / "src" / "linux-support"
        self.assertIn("# updated", (installed_support / "core.py").read_text(encoding="utf-8"))
        self.assertTrue((installed_support / "extra.py").is_file())
        self.assertFalse((installed_support / "diagnostics.py").exists())
        self.assertEqual(notes.read_text(encoding="utf-8"), "user file\n")

        manifest = (self.app / "MANIFEST.sha256").read_text(encoding="utf-8")
        self.assertIn("src/linux-support/extra.py", manifest)
        self.assertNotIn("diagnostics.py", manifest)

        backup = Path(result["copy"]["backup"])
        self.assertTrue((backup / "src" / "linux-support" / "diagnostics.py").is_file())
        self.assertTrue((backup / "src" / "linux-support" / "core.py").is_file())

    def test_failed_update_restores_previous_copy(self):
        self._install()
        notes = self.app / "notes.txt"
        notes.write_text("user file\n", encoding="utf-8")
        manifest = (self.app / "MANIFEST.sha256").read_text(encoding="utf-8")
        original = (self.app / "src" / "linux-support" / "core.py").read_bytes()

        support = self.package / "src" / "linux-support"
        (support / "core.py").write_text('VERSION = "0.3.1"\n# new version\n', encoding="utf-8")
        (support / "extra.py").write_text("EXTRA = True\n", encoding="utf-8")

        with mock.patch.object(installer, "install", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self._install(update=True)

        self.assertEqual(
            (self.app / "src" / "linux-support" / "core.py").read_bytes(), original
        )
        self.assertFalse((self.app / "src" / "linux-support" / "extra.py").exists())
        self.assertEqual(
            (self.app / "MANIFEST.sha256").read_text(encoding="utf-8"), manifest
        )
        self.assertEqual(notes.read_text(encoding="utf-8"), "user file\n")

    def test_failed_first_install_leaves_no_copy(self):
        with mock.patch.object(installer, "install", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self._install()

        self.assertFalse((self.app / "MANIFEST.sha256").exists())
        self.assertFalse((self.app / "src").exists())

    def test_extension_attention_rolls_back_first_install(self):
        attention = {
            "status": "attention_required",
            "extension": {"status": "invalid_managed_file"},
        }
        with mock.patch.object(installer, "install", return_value=attention), \
             mock.patch.object(package.desktop, "install_handler") as handler, \
             mock.patch.object(package.shortcuts, "install") as shortcuts_install, \
             mock.patch.object(
                 extension_installer, "refresh_heroic_snapshot"
             ) as snapshot:
            result = self._install()

        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(result["installation"], attention)
        self.assertTrue(result["copy"]["rolled_back"])
        self.assertEqual(
            result["nxm_handler"],
            {"status": "skipped", "reason": "extension_attention_required"},
        )
        self.assertEqual(result["shortcuts"]["status"], "skipped")
        handler.assert_not_called()
        shortcuts_install.assert_not_called()
        snapshot.assert_not_called()
        self.assertFalse((self.app / "MANIFEST.sha256").exists())
        self.assertFalse((self.app / "src").exists())
        self.assertFalse((self.config / "ovls" / "config.json").exists())

    def test_extension_attention_rolls_back_update(self):
        self._install()
        notes = self.app / "notes.txt"
        notes.write_text("user file\n", encoding="utf-8")
        manifest = (self.app / "MANIFEST.sha256").read_bytes()
        version = (self.app / "VERSION").read_bytes()
        original = (self.app / "src" / "linux-support" / "core.py").read_bytes()

        support = self.package / "src" / "linux-support"
        (support / "core.py").write_text(
            (support / "core.py").read_text(encoding="utf-8") + "\n# updated\n",
            encoding="utf-8",
        )
        (support / "extra.py").write_text("EXTRA = True\n", encoding="utf-8")

        attention = {
            "status": "attention_required",
            "extension": {"status": "invalid_managed_file"},
        }
        with mock.patch.object(installer, "install", return_value=attention), \
             mock.patch.object(package.desktop, "install_handler") as handler:
            result = self._install(update=True)

        self.assertEqual(result["status"], "attention_required")
        self.assertTrue(result["copy"]["rolled_back"])
        handler.assert_not_called()
        self.assertEqual(
            (self.app / "src" / "linux-support" / "core.py").read_bytes(), original
        )
        self.assertFalse((self.app / "src" / "linux-support" / "extra.py").exists())
        self.assertEqual((self.app / "MANIFEST.sha256").read_bytes(), manifest)
        self.assertEqual((self.app / "VERSION").read_bytes(), version)
        self.assertEqual(notes.read_text(encoding="utf-8"), "user file\n")

    def test_extension_attention_keeps_copy_on_self_refresh(self):
        self._install()
        manifest = (self.app / "MANIFEST.sha256").read_bytes()
        config = (self.config / "ovls" / "config.json").read_bytes()

        attention = {
            "status": "attention_required",
            "extension": {"status": "invalid_managed_file"},
        }
        with mock.patch.object(installer, "install", return_value=attention), \
             mock.patch.object(package.desktop, "install_handler") as handler, \
             mock.patch.object(package.shortcuts, "install") as shortcuts_install:
            result = package.install(
                package_root=str(self.app), prefix=str(self.prefix), update=True
            )

        self.assertEqual(result["status"], "attention_required")
        self.assertFalse(result["copy"]["rolled_back"])
        handler.assert_not_called()
        shortcuts_install.assert_not_called()
        self.assertEqual((self.app / "MANIFEST.sha256").read_bytes(), manifest)
        self.assertEqual((self.config / "ovls" / "config.json").read_bytes(), config)

    def test_real_extension_refusal_rolls_back_shared_copy(self):
        self._install()
        target = self._extension_target()
        info_before = (target / "info.json").read_bytes()
        host = target / extension_installer.HOST_FILE
        host.unlink()
        host.mkdir()

        manifest = (self.app / "MANIFEST.sha256").read_bytes()
        original = (self.app / "src" / "linux-support" / "core.py").read_bytes()
        support = self.package / "src" / "linux-support"
        (support / "core.py").write_text(
            (support / "core.py").read_text(encoding="utf-8") + "\n# updated\n",
            encoding="utf-8",
        )
        (support / "extra.py").write_text("EXTRA = True\n", encoding="utf-8")

        with mock.patch.object(package.desktop, "install_handler") as handler:
            result = self._install(update=True)

        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(
            result["installation"]["extension"]["status"], "invalid_host_file"
        )
        self.assertTrue(result["copy"]["rolled_back"])
        handler.assert_not_called()
        self.assertEqual(
            (self.app / "src" / "linux-support" / "core.py").read_bytes(), original
        )
        self.assertFalse((self.app / "src" / "linux-support" / "extra.py").exists())
        self.assertEqual((self.app / "MANIFEST.sha256").read_bytes(), manifest)
        self.assertEqual((target / "info.json").read_bytes(), info_before)

    def test_extension_refusal_dry_run_writes_nothing(self):
        self._install()
        target = self._extension_target()
        host = target / extension_installer.HOST_FILE
        host.unlink()
        host.mkdir()

        manifest = (self.app / "MANIFEST.sha256").read_bytes()
        config = (self.config / "ovls" / "config.json").read_bytes()
        core = (self.app / "src" / "linux-support" / "core.py").read_bytes()

        result = self._install(update=True, dry_run=True)

        self.assertTrue(result["dry_run"])
        self.assertEqual(result["status"], "attention_required")
        self.assertEqual(
            result["installation"]["extension"]["status"], "invalid_host_file"
        )
        self.assertEqual((self.app / "MANIFEST.sha256").read_bytes(), manifest)
        self.assertEqual((self.config / "ovls" / "config.json").read_bytes(), config)
        self.assertEqual(
            (self.app / "src" / "linux-support" / "core.py").read_bytes(), core
        )

    def test_uninstall_keeps_user_files_and_removes_own_backups(self):
        self._install()
        notes = self.app / "notes.txt"
        notes.write_text("user file\n", encoding="utf-8")
        backups = self.app / "backups"
        self.assertTrue(backups.is_dir())

        result = package.uninstall(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["installation"]["extension"]["status"], "removed")
        self.assertFalse((self.app / "MANIFEST.sha256").exists())
        self.assertFalse((self.app / "src").exists())
        self.assertFalse((self.app / "ovls-nxm").exists())
        self.assertFalse((self.apps_dir / "ovls-vortex.desktop").exists())
        self.assertFalse((self.apps_dir / "ovls-manager.desktop").exists())
        self.assertFalse((self.desktop_dir / "ovls-vortex.desktop").exists())
        self.assertFalse((self.app / "bin" / "ovls-vortex").exists())
        self.assertTrue(notes.is_file())
        self.assertFalse(backups.exists())
        self.assertFalse((self.config / "ovls" / "config.json").exists())

    def test_uninstall_removes_empty_data_and_state_dirs(self):
        self._install()
        self.assertTrue(self.app.is_dir())
        state_dir = self.state / "ovls"
        launch_log = state_dir / "launch.log"
        launch_log.parent.mkdir(parents=True, exist_ok=True)
        launch_log.write_text("log", encoding="utf-8")
        nxm_log = self.app / "nxm.log"
        nxm_log.write_text("log", encoding="utf-8")

        with mock.patch.object(package.desktop, "remove_mimeapps_backups"):
            result = package.uninstall(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["empty_dirs_removed"], {"data": True, "state": True})
        self.assertFalse(self.app.exists())
        self.assertFalse(state_dir.exists())
        self.assertFalse(nxm_log.exists())

    def test_uninstall_without_prefix_keeps_copy(self):
        self._install()
        with mock.patch.object(package, "is_prefix", return_value=False):
            result = package.uninstall()

        self.assertEqual(result["status"], "blocked")
        self.assertTrue(result["copy_kept"])
        self.assertTrue((self.app / "src" / "linux-support" / "ovls.py").is_file())
        self.assertTrue((self.config / "ovls" / "config.json").is_file())
        self.assertTrue((self.apps_dir / "ovls-vortex.desktop").is_file())
        self.assertTrue((self.desktop_dir / "ovls-vortex.desktop").is_file())

    def test_uninstall_without_ovls_keeps_copy(self):
        self._install()
        shutil.rmtree(self._extension_target())

        with mock.patch.object(package.installer, "uninstall") as installer_uninstall, \
             mock.patch.object(package.shortcuts, "remove") as shortcuts_remove, \
             mock.patch.object(package, "remove_copy") as remove_copy, \
             mock.patch.object(package, "remove_config") as remove_config:
            result = package.uninstall(prefix=str(self.prefix))

        installer_uninstall.assert_not_called()
        shortcuts_remove.assert_not_called()
        remove_copy.assert_not_called()
        remove_config.assert_not_called()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "ovls_not_installed")
        self.assertTrue(result["copy_kept"])
        self.assertTrue((self.app / "src" / "linux-support" / "ovls.py").is_file())
        self.assertTrue((self.config / "ovls" / "config.json").is_file())
        self.assertTrue((self.apps_dir / "ovls-vortex.desktop").is_file())
        self.assertTrue((self.desktop_dir / "ovls-vortex.desktop").is_file())
        self.assertTrue((self.app / "ovls-nxm").is_file())

    def test_uninstall_with_damaged_extension_is_blocked(self):
        self._install()
        # The directory exists but is no longer a valid OVLS Extension.
        (self._extension_target() / "info.json").unlink()

        with mock.patch.object(package.installer, "uninstall") as installer_uninstall, \
             mock.patch.object(package.shortcuts, "remove") as shortcuts_remove, \
             mock.patch.object(package, "remove_copy") as remove_copy, \
             mock.patch.object(package, "remove_config") as remove_config:
            result = package.uninstall(prefix=str(self.prefix))

        installer_uninstall.assert_not_called()
        shortcuts_remove.assert_not_called()
        remove_copy.assert_not_called()
        remove_config.assert_not_called()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "ovls_not_installed")
        self.assertTrue((self.app / "src" / "linux-support" / "ovls.py").is_file())
        self.assertTrue((self.config / "ovls" / "config.json").is_file())
        self.assertTrue((self.app / "ovls-nxm").is_file())

    def test_uninstall_with_ovls_uses_full_removal_path(self):
        self._install()

        with mock.patch.object(
            package.installer, "uninstall", wraps=installer.uninstall
        ) as installer_uninstall, \
             mock.patch.object(
                 package.shortcuts, "remove", wraps=package.shortcuts.remove
             ) as shortcuts_remove, \
             mock.patch.object(
                 package, "remove_copy", wraps=package.remove_copy
             ) as remove_copy, \
             mock.patch.object(
                 package, "remove_config", wraps=package.remove_config
             ) as remove_config:
            result = package.uninstall(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok")
        installer_uninstall.assert_called_once()
        shortcuts_remove.assert_called_once()
        remove_copy.assert_called_once()
        remove_config.assert_called_once()
        self.assertFalse((self.app / "src").exists())
        self.assertFalse((self.config / "ovls" / "config.json").exists())

    def _import_ovls(self):
        with mock.patch.object(core, "setup_logging", return_value=mock.Mock()):
            import ovls  # noqa: E402
        return ovls

    def test_uninstall_cli_uses_full_package_uninstall(self):
        ovls = self._import_ovls()
        full_result = {"status": "ok", "unrestored": []}
        argv = ["ovls.py", "uninstall", "--prefix", str(self.prefix)]

        with mock.patch.object(ovls.package, "uninstall", return_value=full_result) as full, \
             mock.patch.object(ovls.installer, "uninstall") as partial, \
             mock.patch.object(sys, "argv", argv), \
             mock.patch("sys.stdout", io.StringIO()), \
             mock.patch("sys.stderr", io.StringIO()):
            code = ovls.main()

        self.assertEqual(code, 0)
        full.assert_called_once_with(prefix=str(self.prefix))
        partial.assert_not_called()

    def test_uninstall_cli_rejects_partial_flags(self):
        ovls = self._import_ovls()
        for flag, extra in (("--no-desktop", []), ("--desktop-dir", [str(self.apps_dir)])):
            with self.subTest(flag=flag):
                argv = ["ovls.py", "uninstall", "--prefix", str(self.prefix), flag] + extra
                with mock.patch.object(sys, "argv", argv), \
                     mock.patch("sys.stderr", io.StringIO()):
                    with self.assertRaises(SystemExit) as context:
                        ovls.main()
                self.assertEqual(context.exception.code, 2)

    def test_manifest_cannot_delete_outside_the_copy(self):
        self._install()
        outside = self.root / "outside"
        outside.mkdir()
        secret = outside / "secret.txt"
        secret.write_text("keep me\n", encoding="utf-8")

        link = self.app / "linkdir"
        link.symlink_to(outside, target_is_directory=True)

        manifest = self.app / "MANIFEST.sha256"
        manifest.write_text(
            manifest.read_text(encoding="utf-8")
            + f"{_sha256(secret)}  ../outside/secret.txt\n"
            + f"{_sha256(secret)}  {secret}\n"
            + f"{_sha256(secret)}  linkdir/secret.txt\n",
            encoding="utf-8",
        )

        result = package.remove_copy()

        self.assertTrue(secret.is_file())
        self.assertTrue(link.is_symlink())
        self.assertIn("../outside/secret.txt", result["skipped"])
        self.assertIn(str(secret), result["skipped"])
        self.assertIn("linkdir/secret.txt", result["skipped"])

    def test_manifest_internal_alias_cannot_delete_real_file(self):
        self._install()
        directory = self.app / "src" / "linux-support"
        secret = directory / "secret.txt"
        secret.write_text("keep me\n", encoding="utf-8")
        alias = self.app / "alias"
        alias.symlink_to(directory, target_is_directory=True)

        manifest = self.app / "MANIFEST.sha256"
        manifest.write_text(
            manifest.read_text(encoding="utf-8")
            + f"{_sha256(secret)}  alias/secret.txt\n",
            encoding="utf-8",
        )

        result = package.remove_copy()

        self.assertTrue(secret.is_file())
        self.assertTrue(alias.is_symlink())
        self.assertIn("alias/secret.txt", result["skipped"])

    def test_install_requires_a_prefix(self):
        with mock.patch.object(package, "is_prefix", return_value=False):
            with self.assertRaises(ValueError):
                self._install()
        self.assertFalse((self.app / "MANIFEST.sha256").exists())

    def test_install_refuses_to_run_from_the_installed_copy(self):
        self._install()
        with self.assertRaises(ValueError):
            package.install(package_root=str(self.app), prefix=str(self.prefix))

    def test_update_writes_version_from_package_core_not_running_process(self):
        self._install()
        core_file = self.package / "src" / "linux-support" / "core.py"
        original = core_file.read_text(encoding="utf-8")
        self.assertIn('VERSION = "1.0.0"', original)
        core_file.write_text(
            original.replace('VERSION = "1.0.0"', 'VERSION = "0.3.1"'),
            encoding="utf-8",
        )

        # Running process is deliberately older than the package being installed.
        with mock.patch.object(package.core, "VERSION", "0.0.1"):
            result = self._install(update=True)

        self.assertEqual(result["copy"]["status"], "updated")
        self.assertEqual((self.app / "VERSION").read_text(encoding="utf-8").strip(), "0.3.1")
        installed_core = (self.app / "src" / "linux-support" / "core.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('VERSION = "0.3.1"', installed_core)
        self.assertEqual(updater.current_local_version(), "0.3.1")

    def test_update_rejects_package_without_readable_staged_version(self):
        self._install()
        core_file = self.package / "src" / "linux-support" / "core.py"
        core_file.write_text("# no version here\n", encoding="utf-8")
        original_version = (self.app / "VERSION").read_text(encoding="utf-8")

        with mock.patch.object(package.core, "VERSION", "0.9.9"):
            with self.assertRaises(ValueError):
                self._install(update=True)

        self.assertEqual((self.app / "VERSION").read_text(encoding="utf-8"), original_version)
        self.assertEqual(updater.current_local_version(), "1.0.0")

    def test_install_fails_when_post_install_verification_fails(self):
        self._install()
        original_version = (self.app / "VERSION").read_text(encoding="utf-8")
        core_file = self.package / "src" / "linux-support" / "core.py"
        core_file.write_text(
            core_file.read_text(encoding="utf-8").replace(
                'VERSION = "1.0.0"', 'VERSION = "0.3.1"'
            ),
            encoding="utf-8",
        )
        bad_state = {
            "status": "attention_required",
            "version_status": "outdated",
            "version": "0.1.0",
            "expected_version": "0.3.1",
            "missing": [],
            "modified": [],
            "unsafe": [],
        }

        with mock.patch.object(package, "manifest_status", return_value=bad_state):
            with self.assertRaises(ValueError):
                self._install(update=True)

        self.assertEqual((self.app / "VERSION").read_text(encoding="utf-8"), original_version)

    def test_update_prunes_directory_emptied_by_stale_removal(self):
        nested = self.package / "src" / "linux-support" / "legacy_stub"
        nested.mkdir()
        (nested / "old.py").write_text("OLD = True\n", encoding="utf-8")
        self._install()
        self.assertTrue((self.app / "src/linux-support/legacy_stub/old.py").is_file())

        shutil.rmtree(nested)
        result = self._install(update=True)

        self.assertIn("src/linux-support/legacy_stub/old.py", result["copy"]["stale"])
        self.assertFalse((self.app / "src/linux-support/legacy_stub").exists())
        self.assertTrue((self.app / "src/linux-support/core.py").is_file())

    def test_update_repairs_stale_version_without_file_changes(self):
        self._install()
        (self.app / "VERSION").write_text("0.0.1\n", encoding="utf-8")

        result = self._install(update=True)

        self.assertEqual(result["copy"]["status"], "updated")
        self.assertEqual(result["copy"]["changed"], [])
        self.assertEqual(result["copy"]["stale"], [])
        self.assertEqual((self.app / "VERSION").read_text(encoding="utf-8").strip(), "1.0.0")
        self.assertTrue((self.app / "MANIFEST.sha256").is_file())

    def test_repeated_update_of_same_version_is_still_idempotent(self):
        self._install()
        first = (self.app / "VERSION").read_text(encoding="utf-8")

        result = self._install(update=True)

        self.assertEqual(result["copy"]["status"], "unchanged")
        self.assertEqual((self.app / "VERSION").read_text(encoding="utf-8"), first)

    def test_failed_update_restores_previous_version(self):
        self._install()
        original_version = (self.app / "VERSION").read_text(encoding="utf-8")
        core_file = self.package / "src" / "linux-support" / "core.py"
        core_file.write_text(
            core_file.read_text(encoding="utf-8").replace(
                'VERSION = "1.0.0"', 'VERSION = "0.3.1"'
            ),
            encoding="utf-8",
        )

        with mock.patch.object(installer, "install", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self._install(update=True)

        self.assertEqual((self.app / "VERSION").read_text(encoding="utf-8"), original_version)
        self.assertIn(
            'VERSION = "1.0.0"',
            (self.app / "src" / "linux-support" / "core.py").read_text(encoding="utf-8"),
        )

    def test_rollback_removes_version_file_when_it_was_absent(self):
        self._install()
        (self.app / "VERSION").unlink()
        core_file = self.package / "src" / "linux-support" / "core.py"
        core_file.write_text(
            core_file.read_text(encoding="utf-8").replace(
                'VERSION = "1.0.0"', 'VERSION = "0.3.1"'
            ),
            encoding="utf-8",
        )

        with mock.patch.object(installer, "install", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self._install(update=True)

        self.assertFalse((self.app / "VERSION").exists())
        self.assertIn(
            'VERSION = "1.0.0"',
            (self.app / "src" / "linux-support" / "core.py").read_text(encoding="utf-8"),
        )

    def test_rollback_restores_empty_version_file_exactly(self):
        self._install()
        (self.app / "VERSION").write_text("", encoding="utf-8")
        core_file = self.package / "src" / "linux-support" / "core.py"
        core_file.write_text(
            core_file.read_text(encoding="utf-8").replace(
                'VERSION = "1.0.0"', 'VERSION = "0.3.1"'
            ),
            encoding="utf-8",
        )

        with mock.patch.object(installer, "install", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self._install(update=True)

        version_file = self.app / "VERSION"
        self.assertTrue(version_file.is_file())
        self.assertEqual(version_file.read_text(encoding="utf-8"), "")

    def test_manifest_status_accepts_version_matching_installed_core(self):
        self._install()

        state = package.manifest_status()

        self.assertEqual(state["status"], "ok")
        self.assertEqual(state["version_status"], "ok")
        self.assertEqual(state["version"], "1.0.0")
        self.assertEqual(state["expected_version"], "1.0.0")

    def test_manifest_status_rejects_outdated_version(self):
        self._install()
        (self.app / "VERSION").write_text("0.0.9\n", encoding="utf-8")

        state = package.manifest_status()

        self.assertEqual(state["status"], "attention_required")
        self.assertEqual(state["version_status"], "outdated")
        self.assertEqual(state["version"], "0.0.9")

    def test_manifest_status_rejects_empty_version(self):
        self._install()
        (self.app / "VERSION").write_text("", encoding="utf-8")

        state = package.manifest_status()

        self.assertEqual(state["status"], "attention_required")
        self.assertEqual(state["version_status"], "empty")
        self.assertEqual(state["version"], "")

    def test_manifest_status_rejects_missing_version(self):
        self._install()
        (self.app / "VERSION").unlink()

        state = package.manifest_status()

        self.assertEqual(state["status"], "attention_required")
        self.assertEqual(state["version_status"], "missing")
        self.assertIsNone(state["version"])


    def _refresh_manifest_digest(self, relative):
        manifest = self.app / "MANIFEST.sha256"
        entries = package._parse_manifest(manifest.read_text(encoding="utf-8"))
        entries[relative] = _sha256(self.app / relative)
        manifest.write_text(package._manifest_text(entries), encoding="utf-8")

    def test_self_refresh_repairs_stale_version_without_copy_tree(self):
        self._install()
        (self.app / "VERSION").write_text("0.0.1\n", encoding="utf-8")

        with mock.patch.object(package, "copy_tree", side_effect=AssertionError("copy_tree called")), \
                mock.patch.object(
                    package.installer, "install",
                    return_value={"status": "ok", "extension": {"status": "unchanged"}},
                ), \
                mock.patch.object(package.desktop, "install_handler", return_value={"status": "unchanged"}):
            result = package.install(
                package_root=str(self.app), prefix=str(self.prefix), update=True
            )

        self.assertEqual(result["copy"]["status"], "unchanged")
        self.assertEqual((self.app / "VERSION").read_text(encoding="utf-8"), "1.0.0\n")
        self.assertEqual(package.manifest_status()["status"], "ok")

    def test_self_refresh_dry_run_with_stale_version_writes_nothing(self):
        self._install()
        (self.app / "VERSION").write_text("0.0.1\n", encoding="utf-8")
        manifest = (self.app / "MANIFEST.sha256").read_bytes()

        with mock.patch.object(package, "copy_tree", side_effect=AssertionError("copy_tree called")) as copy_tree:
            result = package.install(
                package_root=str(self.app),
                prefix=str(self.prefix),
                update=True,
                dry_run=True,
            )

        copy_tree.assert_not_called()
        self.assertTrue(result["dry_run"])
        self.assertEqual((self.app / "VERSION").read_text(encoding="utf-8"), "0.0.1\n")
        self.assertEqual((self.app / "MANIFEST.sha256").read_bytes(), manifest)
        self.assertEqual(result["copy"]["status"], "would_update")
        self.assertEqual(
            result["copy"]["version_repair"],
            {"current": "0.0.1", "expected": "1.0.0"},
        )

    def test_failed_chmod_removes_already_copied_file(self):
        real_chmod = package.os.chmod
        state = {"failed": False}

        def fail_on_install_chmod(path, mode):
            target = Path(path)
            if (not state["failed"] and self.app in target.parents
                    and "backups" not in target.parts and ".ovls-stage-" not in target.parts):
                state["failed"] = True
                raise OSError("chmod boom")
            return real_chmod(path, mode)

        with mock.patch.object(package.os, "chmod", side_effect=fail_on_install_chmod):
            with self.assertRaises(OSError):
                self._install()

        self.assertTrue(state["failed"])
        leftovers = [
            p for p in self.app.rglob("*")
            if p.is_file() and "backups" not in p.parts
        ]
        self.assertEqual(leftovers, [], leftovers)

    def test_manifest_status_rejects_version_symlink_and_update_replaces_it(self):
        self._install()
        target = self.app / "version-target"
        target.write_text("1.0.0\n", encoding="utf-8")
        version = self.app / "VERSION"
        version.unlink()
        version.symlink_to(target)

        state = package.manifest_status()
        self.assertEqual(state["status"], "attention_required")
        self.assertEqual(state["version_status"], "unsafe")

        self._install(update=True)

        self.assertFalse(version.is_symlink())
        self.assertEqual(version.read_text(encoding="utf-8"), "1.0.0\n")

    def test_manifest_status_rejects_conflicting_core_versions(self):
        self._install()
        legacy = self.app / "legacy" / "core.py"
        legacy.parent.mkdir()
        legacy.write_text('VERSION = "0.3.1"\n', encoding="utf-8")
        self._refresh_manifest_digest("legacy/core.py")
        (self.app / "VERSION").write_text("0.3.1\n", encoding="utf-8")

        state = package.manifest_status()

        self.assertEqual(state["status"], "attention_required")
        self.assertEqual(state["version_status"], "unknown")

    def test_version_parser_rejects_malformed_core_assignments(self):
        parse = package._version_from_core_text
        self.assertEqual(parse('VERSION = "0.1.0"\n'), "0.1.0")
        self.assertEqual(
            parse('"""\nVERSION = "9.9.9"\n"""\nVERSION = "0.1.0"\n'), "0.1.0"
        )
        for text in (
            'VERSION = "0.1.0\'\n',
            'VERSION = "0.1.\n0"\n',
            'VERSION = 0.1.0\n',
            'VERSION = "0.1.0"\nVERSION = "0.2.2"\n',
        ):
            self.assertIsNone(parse(text), text)

    def test_manifest_status_survives_unreadable_file(self):
        self._install()
        with mock.patch.object(package, "_sha256", side_effect=OSError("nope")):
            state = package.manifest_status()
        self.assertEqual(state["status"], "attention_required")
        self.assertTrue(state["modified"])

    def test_install_is_cancelled_before_any_change_when_steam_stays_open(self):
        with mock.patch.object(
            package.steam_shortcuts, "appid_from_prefix", return_value=123456
        ), mock.patch.object(
            package.steam_shortcuts, "wait_until_closed", return_value=False
        ):
            result = self._install()

        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["reason"], "steam_running")
        self.assertFalse((self.app / "MANIFEST.sha256").exists())
        self.assertFalse((self.app / "src").exists())
        self.assertFalse((self.config / "ovls" / "config.json").exists())
        self.assertFalse((self.apps_dir / "ovls-vortex.desktop").exists())

    def test_uninstall_restores_steam_and_cleans_all_own_artifacts(self):
        self._install()
        cache = updater.cache_path()
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text("{}", encoding="utf-8")
        temp_root = Path(tempfile.gettempdir())
        update_dir = temp_root / "ovls-update-12345-abcd1234"
        update_dir.mkdir(exist_ok=True)
        self.addCleanup(shutil.rmtree, update_dir, ignore_errors=True)
        help_file = temp_root / "ovls-help-abc12345.txt"
        help_file.write_text("help", encoding="utf-8")
        self.addCleanup(help_file.unlink, missing_ok=True)
        mime_config = self.config / "mimeapps.list.ovls-backup-2026-01-01T00-00-00Z"
        mime_config.write_text("", encoding="utf-8")
        mime_data = self.apps_dir / "mimeapps.list.ovls-backup-2026-01-01T00-00-00Z"
        mime_data.write_text("", encoding="utf-8")
        registry_backup = self.prefix / "pfx" / "system.reg.ovls-backup"
        registry_backup.write_text("backup", encoding="utf-8")
        baseline = package.steam_shortcuts.baseline_path()
        baseline.parent.mkdir(parents=True, exist_ok=True)
        baseline.write_text("{}", encoding="utf-8")
        pending = package.steam_shortcuts.pending_path()
        pending.write_text("{}", encoding="utf-8")
        staging = (
            self.prefix
            / "pfx/drive_c/users/steamuser/AppData/Roaming/Vortex/mods/game"
            / "__vortex_staging_folder"
        )
        staging.mkdir(parents=True)
        settings = staging.parent.parent / "state.v2" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings_text = '{"settings":{"mods":{"installPath":{"game":"C:/x"}}}}'
        settings.write_text(settings_text, encoding="utf-8")
        notes = self.app / "notes.txt"
        notes.write_text("keep", encoding="utf-8")
        foreign = self.root / "foreign.txt"
        foreign.write_text("keep", encoding="utf-8")
        probe_dir = self.data / ".ovls_case_test"
        probe_dir.mkdir()
        probe_src = self.config / ".ovls_hardlink_src"
        probe_dst = self.config / ".ovls_hardlink_dst"
        probe_src.write_bytes(b"test")
        probe_dst.write_bytes(b"test")
        foreign_probe = self.state / ".ovls_hardlink_src"
        foreign_probe.write_bytes(b"not-ovls")
        steam_config = self.steam_root / "userdata" / "111" / "config"
        steam_config.mkdir(parents=True)
        (steam_config / "shortcuts.vdf").write_bytes(b"\x08shortcuts\x00\x08")
        steam_temp = steam_config / ".ovls-shortcuts-abc12345"
        steam_temp.write_bytes(b"temp")
        grid_temp = steam_config / "grid" / ".ovls-artwork-abc12345"
        grid_temp.parent.mkdir()
        grid_temp.write_bytes(b"temp")
        system_reg = (self.prefix / "pfx" / "system.reg").read_bytes()

        restore_result = {
            "status": "ok",
            "baseline": None,
            "restored": ["shortcut:AppName"],
            "unrestored": [],
        }
        with mock.patch.object(
            package.steam_shortcuts, "appid_from_prefix", return_value=123456
        ), mock.patch.object(
            package.steam_shortcuts, "restore", return_value=restore_result
        ) as restore:
            result = package.uninstall(prefix=str(self.prefix))

        restore.assert_called_once()
        self.assertEqual(restore.call_args.kwargs.get("timeout"), package.steam_shortcuts.STEAM_WAIT_SECONDS)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["steam_restore"], restore_result)
        for path in (
            cache,
            update_dir,
            help_file,
            mime_config,
            mime_data,
            registry_backup,
            baseline,
            pending,
            probe_dir,
            probe_src,
            probe_dst,
            steam_temp,
            grid_temp,
            self.app / "backups",
            self.app / "MANIFEST.sha256",
            self.app / "ovls-nxm",
            self.config / "ovls" / "config.json",
        ):
            self.assertFalse(path.exists(), str(path))
        self.assertTrue(foreign_probe.is_file())
        self.assertEqual(foreign_probe.read_bytes(), b"not-ovls")
        self.assertTrue(notes.is_file())
        self.assertTrue(foreign.is_file())
        self.assertTrue(staging.is_dir())
        self.assertEqual(settings.read_text(encoding="utf-8"), settings_text)
        after_reg = (self.prefix / "pfx" / "system.reg").read_text(encoding="utf-8")
        after_lines = after_reg.splitlines()
        # Only the OVLS-managed discovery values are removed; every other
        # registry line (including the Vortex uninstall registration) is kept.
        for line in system_reg.decode("utf-8").splitlines():
            if '"client"' in line or '"AppDataPath"' in line:
                continue
            self.assertIn(line, after_lines)
        self.assertFalse(
            any('"client"' in line or '"AppDataPath"' in line for line in after_lines)
        )

        repeated = package.uninstall(prefix=str(self.prefix))
        self.assertEqual(repeated["status"], "blocked")
        self.assertEqual(repeated["reason"], "ovls_not_installed")
        self.assertTrue(notes.is_file())

    def test_uninstall_removes_recorded_probes_in_steam_root(self):
        self._install()
        case_dir, _ = filesystem._create_case_probe(str(self.steam_root))
        src, dst, _ = filesystem._create_hardlink_probes(str(self.steam_root))
        os.link(src, dst)
        legacy_src = self.steam_root / ".ovls_hardlink_src"
        legacy_src.write_bytes(b"test")
        legacy_foreign = self.steam_root / ".ovls_hardlink_dst"
        legacy_foreign.write_bytes(b"keepme")
        foreign = self.steam_root / "keep.txt"
        foreign.write_text("keep", encoding="utf-8")
        registry = filesystem.diagnostic_probe_registry_path()
        self.assertTrue(registry.is_file())

        result = package.uninstall(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok", result)
        probe_removed = result["cleanup"]["probe_files"]
        for path in (case_dir, src, dst, str(legacy_src)):
            self.assertIn(os.path.abspath(path), probe_removed)
            self.assertFalse(Path(path).exists(), path)
        self.assertEqual(legacy_foreign.read_bytes(), b"keepme")
        self.assertEqual(foreign.read_text(encoding="utf-8"), "keep")
        self.assertFalse(registry.exists())

    def test_uninstall_removes_recorded_probes_from_arbitrary_path(self):
        self._install()
        arbitrary = self.root / "arbitrary-check"
        arbitrary.mkdir()
        case_dir, _ = filesystem._create_case_probe(str(arbitrary))
        src, dst, _ = filesystem._create_hardlink_probes(str(arbitrary))
        os.link(src, dst)
        foreign_same_name = arbitrary / ".ovls_hardlink_src"
        foreign_same_name.write_bytes(b"user")
        foreign_other = arbitrary / "notes.txt"
        foreign_other.write_text("keep", encoding="utf-8")

        result = package.uninstall(prefix=str(self.prefix))

        self.assertEqual(result["status"], "ok", result)
        probe_removed = result["cleanup"]["probe_files"]
        for path in (case_dir, src, dst):
            self.assertIn(os.path.abspath(path), probe_removed)
            self.assertFalse(Path(path).exists(), path)
        self.assertEqual(foreign_same_name.read_bytes(), b"user")
        self.assertEqual(foreign_other.read_text(encoding="utf-8"), "keep")
        self.assertFalse(filesystem.diagnostic_probe_registry_path().exists())

    def test_uninstall_keep_shared_removes_prefix_integration_only(self):
        self._install()
        manifest = self.app / "MANIFEST.sha256"
        config = self.config / "ovls" / "config.json"
        desktop_file = self.apps_dir / "ovls-vortex.desktop"
        self.assertTrue(manifest.is_file())
        self.assertTrue(config.is_file())
        self.assertTrue(desktop_file.is_file())
        self.assertTrue(self._extension_target().is_dir())

        result = package.uninstall(prefix=str(self.prefix), keep_shared=True)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["shortcuts"]["reason"], "keep_shared")
        self.assertEqual(result["copy"]["status"], "kept")
        self.assertFalse(self._extension_target().exists())
        self.assertTrue(manifest.is_file())
        self.assertTrue(config.is_file())
        self.assertTrue(desktop_file.is_file())


class SafeTargetTest(unittest.TestCase):
    """_safe_target() never follows a parent link, but keeps link entries."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ovls-safe-", dir=str(HERE)))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_allows_regular_paths(self):
        nested = self.root / "src" / "linux-support"
        nested.mkdir(parents=True)
        managed = nested / "core.py"
        managed.write_text("ok", encoding="utf-8")

        self.assertEqual(
            package._safe_target(self.root, "src/linux-support/core.py"), managed
        )

    def test_rejects_internal_parent_alias_and_nested_chain(self):
        real = self.root / "src"
        real.mkdir()
        (real / "core.py").write_text("keep", encoding="utf-8")
        alias = self.root / "alias"
        alias.symlink_to(real, target_is_directory=True)
        nested = self.root / "nested"
        nested.mkdir()
        nested_alias = nested / "alias"
        nested_alias.symlink_to(real, target_is_directory=True)

        self.assertIsNone(package._safe_target(self.root, "alias/core.py"))
        self.assertIsNone(package._safe_target(self.root, "nested/alias/core.py"))

    def test_rejects_absolute_traversal_and_external_links(self):
        outside_root = Path(tempfile.mkdtemp(prefix="ovls-safe-out-", dir=str(HERE)))
        self.addCleanup(shutil.rmtree, outside_root, ignore_errors=True)
        secret = outside_root / "secret.txt"
        secret.write_text("keep", encoding="utf-8")
        final_link = self.root / "link.txt"
        final_link.symlink_to(secret)
        parent_link = self.root / "external"
        parent_link.symlink_to(outside_root, target_is_directory=True)

        self.assertIsNone(package._safe_target(self.root, "../outside/secret.txt"))
        self.assertIsNone(package._safe_target(self.root, str(secret)))
        self.assertIsNone(package._safe_target(self.root, "link.txt"))
        self.assertIsNone(package._safe_target(self.root, "external/secret.txt"))
        self.assertEqual(secret.read_text(encoding="utf-8"), "keep")

    def test_final_symlink_is_removed_as_the_managed_entry(self):
        real = self.root / "real.txt"
        real.write_text("data", encoding="utf-8")
        link = self.root / "link.txt"
        link.symlink_to(real)

        target = package._safe_target(self.root, "link.txt")
        self.assertEqual(target, link)
        self.assertTrue(package._remove_path(target, self.root))
        self.assertFalse(link.is_symlink())
        self.assertEqual(real.read_text(encoding="utf-8"), "data")


if __name__ == "__main__":
    unittest.main(verbosity=2)
