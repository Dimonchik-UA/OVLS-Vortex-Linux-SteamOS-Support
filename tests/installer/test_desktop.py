"""Tests for src/linux-support/desktop.py and the NXM launch path.

All paths are throw-away directories inside Tests/Installer. No real desktop
entry, mimeapps.list or Vortex process is touched.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
sys.path.insert(0, str(PROJECT / "src" / "linux-support"))

import desktop  # noqa: E402
import proton  # noqa: E402


class FakeRunner:
    """Stand-in for `xdg-mime` that keeps the default in memory."""

    def __init__(self, default=None):
        self.default = default
        self.calls = []

    def __call__(self, arguments):
        self.calls.append(list(arguments))
        if arguments[:2] == ["query", "default"]:
            return CompletedProcess(arguments, 0, (self.default or "") + "\n", "")
        if arguments[0] == "default":
            self.default = arguments[1]
            return CompletedProcess(arguments, 0, "", "")
        return CompletedProcess(arguments, 0, "", "")


class DesktopHandlerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ovls-desktop-", dir=str(HERE)))
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.state = self.root / "state"
        self.apps = self.data / "applications"
        self.apps.mkdir(parents=True)
        self.prefix = self.root / "compatdata"
        self.prefix.mkdir()
        self.env = mock.patch.dict(
            os.environ,
            {
                "XDG_DATA_HOME": str(self.data),
                "XDG_CONFIG_HOME": str(self.config),
                "XDG_STATE_HOME": str(self.state),
                "HOME": str(self.root / "home"),
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.database = mock.patch.object(desktop, "_update_desktop_database")
        self.database.start()
        self.addCleanup(self.database.stop)
        self.portal = mock.patch.object(
            desktop,
            "repair_portal_nxm_choice",
            return_value={
                "status": "unavailable",
                "app_id": desktop.PORTAL_APP_ID,
                "previous_handler": None,
                "marker": None,
            },
        )
        self.portal.start()
        self.addCleanup(self.portal.stop)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_install_creates_wrapper_and_desktop(self):
        runner = FakeRunner("com.nexusmods.vortex.dev.desktop")
        result = desktop.install_handler(
            self.prefix, PROJECT, applications_dir=self.apps, runner=runner
        )

        self.assertEqual(result["status"], "installed")
        self.assertTrue(result["registered"])
        self.assertEqual(result["previous"], "com.nexusmods.vortex.dev.desktop")

        wrapper = Path(result["wrapper"])
        self.assertTrue(wrapper.is_file())
        self.assertTrue(wrapper.stat().st_mode & stat.S_IXUSR)
        wrapper_text = wrapper.read_text(encoding="utf-8")
        self.assertIn(str(PROJECT / "src" / "linux-support" / "ovls.py"), wrapper_text)
        self.assertIn("--prefix", wrapper_text)
        self.assertIn('--uri "$1"', wrapper_text)

        entry = Path(result["desktop"])
        self.assertEqual(entry.parent, self.apps)
        text = entry.read_text(encoding="utf-8")
        self.assertIn("Terminal=false", text)
        self.assertIn("MimeType=x-scheme-handler/nxm;", text)
        self.assertIn(f"Exec={wrapper} %u", text)

        previous = self.data / "ovls" / "nxm-previous-default"
        self.assertEqual(previous.read_text(encoding="utf-8").strip(), "com.nexusmods.vortex.dev.desktop")
        self.assertIn(
            ["default", "ovls-nxm.desktop", "x-scheme-handler/nxm"], runner.calls
        )

    def test_install_registers_in_data_mimeapps(self):
        data_mimeapps = self.apps / "mimeapps.list"
        data_mimeapps.write_text(
            "[Default Applications]\n"
            "x-scheme-handler/nxm=amethystmodmanager-nxm.desktop\n"
            "\n"
            "[Added Associations]\n"
            "x-scheme-handler/nxm=amethystmodmanager-nxm.desktop\n"
            "x-scheme-handler/gale=amethystmodmanager-gale.desktop\n",
            encoding="utf-8",
        )
        runner = FakeRunner("com.nexusmods.vortex.dev.desktop")
        result = desktop.install_handler(
            self.prefix, PROJECT, applications_dir=self.apps, runner=runner
        )

        self.assertTrue(result["data_registered"])
        self.assertEqual(result["data_previous"], "amethystmodmanager-nxm.desktop")
        text = data_mimeapps.read_text(encoding="utf-8")
        self.assertIn(
            "x-scheme-handler/nxm=ovls-nxm.desktop;amethystmodmanager-nxm.desktop", text
        )
        self.assertIn("x-scheme-handler/gale=amethystmodmanager-gale.desktop", text)
        state = (self.data / "ovls" / "nxm-previous-default").read_text(encoding="utf-8")
        self.assertEqual(
            state.splitlines(),
            ["com.nexusmods.vortex.dev.desktop", "amethystmodmanager-nxm.desktop"],
        )

    def test_remove_restores_data_previous_handler(self):
        previous_id = "amethystmodmanager-nxm.desktop"
        (self.apps / previous_id).write_text("[Desktop Entry]\n", encoding="utf-8")
        data_mimeapps = self.apps / "mimeapps.list"
        data_mimeapps.write_text(
            "[Default Applications]\n"
            f"x-scheme-handler/nxm={previous_id}\n"
            "\n"
            "[Added Associations]\n"
            f"x-scheme-handler/nxm={previous_id}\n",
            encoding="utf-8",
        )
        runner = FakeRunner("com.nexusmods.vortex.dev.desktop")
        desktop.install_handler(self.prefix, PROJECT, applications_dir=self.apps, runner=runner)
        removed = desktop.remove_handler(applications_dir=self.apps, runner=runner)

        self.assertEqual(removed["data_restored"], previous_id)
        self.assertEqual(desktop._mimeapps_default(data_mimeapps), previous_id)
        self.assertNotIn(desktop.HANDLER_ID, data_mimeapps.read_text(encoding="utf-8"))

    def test_handler_state_reports_data_drift(self):
        runner = FakeRunner(desktop.HANDLER_ID)
        desktop.install_handler(self.prefix, PROJECT, applications_dir=self.apps, runner=runner)
        (self.apps / "mimeapps.list").write_text(
            "[Default Applications]\n"
            "x-scheme-handler/nxm=amethystmodmanager-nxm.desktop\n",
            encoding="utf-8",
        )
        state = desktop.handler_state(applications_dir=self.apps, runner=runner)
        self.assertEqual(state["status"], "incomplete")
        self.assertTrue(state["registered"])
        self.assertFalse(state["data_registered"])
        self.assertEqual(state["data_default"], "amethystmodmanager-nxm.desktop")

    def test_repeated_install_is_unchanged(self):
        runner = FakeRunner(None)
        desktop.install_handler(self.prefix, PROJECT, applications_dir=self.apps, runner=runner)
        second = desktop.install_handler(
            self.prefix, PROJECT, applications_dir=self.apps, runner=runner
        )
        self.assertEqual(second["status"], "unchanged")
        self.assertTrue(second["registered"])
        self.assertEqual(runner.default, desktop.HANDLER_ID)

    def test_dry_run_writes_nothing(self):
        result = desktop.install_handler(
            self.prefix, PROJECT, dry_run=True, applications_dir=self.apps, runner=FakeRunner(None)
        )
        self.assertEqual(result["status"], "would_install")
        self.assertFalse((self.data / "ovls").exists())
        self.assertFalse((self.apps / desktop.HANDLER_ID).exists())
        self.assertFalse((self.apps / "mimeapps.list").exists())

    def test_handler_state(self):
        missing = desktop.handler_state(applications_dir=self.apps, runner=FakeRunner(None))
        self.assertEqual(missing["status"], "missing")

        desktop.install_handler(
            self.prefix, PROJECT, applications_dir=self.apps, runner=FakeRunner(None)
        )
        runner = FakeRunner(desktop.HANDLER_ID)
        state = desktop.handler_state(applications_dir=self.apps, runner=runner)
        self.assertEqual(state["status"], "ok")
        self.assertTrue(state["registered"])

    def test_remove_restores_previous_handler(self):
        previous_id = "com.nexusmods.vortex.dev.desktop"
        (self.apps / previous_id).write_text("[Desktop Entry]\n", encoding="utf-8")
        runner = FakeRunner(previous_id)
        desktop.install_handler(self.prefix, PROJECT, applications_dir=self.apps, runner=runner)

        removed = desktop.remove_handler(applications_dir=self.apps, runner=runner)
        self.assertEqual(removed["status"], "removed")
        self.assertEqual(removed["restored"], previous_id)
        self.assertEqual(runner.default, previous_id)
        self.assertFalse((self.apps / desktop.HANDLER_ID).exists())
        self.assertFalse((self.data / "ovls").exists())

    def test_remove_without_previous_cleans_mimeapps(self):
        mimeapps = self.config / "mimeapps.list"
        mimeapps.parent.mkdir(parents=True)
        mimeapps.write_text(
            "[Default Applications]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;org.example.Other.desktop;\n"
            "\n"
            "[Added Associations]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;foo.desktop;\n",
            encoding="utf-8",
        )
        runner = FakeRunner(desktop.HANDLER_ID)
        desktop.install_handler(self.prefix, PROJECT, applications_dir=self.apps, runner=runner)
        desktop.remove_handler(applications_dir=self.apps, runner=runner)

        text = mimeapps.read_text(encoding="utf-8")
        self.assertIn("x-scheme-handler/nxm=org.example.Other.desktop;", text)
        self.assertIn("x-scheme-handler/nxm=foo.desktop;", text)
        self.assertNotIn("ovls-nxm.desktop", text)
        backups = list(self.config.glob("mimeapps.list.ovls-backup-*"))
        self.assertEqual(len(backups), 1)

    def test_remove_cleans_secondary_association_when_other_handler_is_default(self):
        config_mimeapps = self.config / "mimeapps.list"
        config_mimeapps.parent.mkdir(parents=True, exist_ok=True)
        config_mimeapps.write_text(
            "[Added Associations]\n"
            "x-scheme-handler/nxm=amethystmodmanager-nxm.desktop;ovls-nxm.desktop;\n",
            encoding="utf-8",
        )
        data_mimeapps = self.apps / "mimeapps.list"
        data_mimeapps.write_text(
            "[Added Associations]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;foo.desktop;\n",
            encoding="utf-8",
        )
        runner = FakeRunner("amethystmodmanager-nxm.desktop")

        removed = desktop.remove_handler(applications_dir=self.apps, runner=runner)

        self.assertEqual(removed["status"], "removed")
        self.assertIsNone(removed["restored"])
        self.assertEqual(runner.default, "amethystmodmanager-nxm.desktop")
        config_text = config_mimeapps.read_text(encoding="utf-8")
        data_text = data_mimeapps.read_text(encoding="utf-8")
        self.assertNotIn("ovls-nxm.desktop", config_text)
        self.assertNotIn("ovls-nxm.desktop", data_text)
        self.assertIn("x-scheme-handler/nxm=amethystmodmanager-nxm.desktop", config_text)
        self.assertIn("x-scheme-handler/nxm=foo.desktop;", data_text)

    def test_desktop_temp_cleanup_preserves_live_and_unrelated_files(self):
        target = self.apps / desktop.HANDLER_ID
        active = self.apps / f".{target.name}-{os.getpid()}-active01.tmp"
        orphan = self.apps / f".{target.name}-2147483647-orphan01.tmp"
        unrelated = self.apps / ".someone-elses.tmp"
        for item in (active, orphan, unrelated):
            item.write_text("temp", encoding="utf-8")

        desktop._write_text(target, "replacement")

        self.assertTrue(active.exists())
        self.assertFalse(orphan.exists())
        self.assertTrue(unrelated.exists())

    def write_mimeapps(self, text):
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "mimeapps.list").write_text(text, encoding="utf-8")

    def write_mimeapps_bytes(self, data):
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "mimeapps.list").write_bytes(data)

    def _mimeapps_with_handler(self, newline):
        return (
            "# user note" + newline
            + newline
            + "[Default Applications]" + newline
            + "x-scheme-handler/nxm=ovls-nxm.desktop;org.example.Other.desktop;" + newline
            + "text/plain=other.desktop;" + newline
            + newline
            + "[Added Associations]" + newline
            + "x-scheme-handler/nxm=ovls-nxm.desktop;foo.desktop;" + newline
        )

    def handler_entry(self):
        return (
            "[Default Applications]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;org.example.Other.desktop;\n"
        )

    def backups(self):
        return sorted(self.config.glob("mimeapps.list.ovls-backup-*"))

    def test_identical_content_does_not_add_a_backup(self):
        self.write_mimeapps(self.handler_entry())
        self.assertTrue(desktop._remove_default_entry())
        self.assertEqual(len(self.backups()), 1)

        self.write_mimeapps(self.handler_entry())
        with mock.patch.object(desktop.shutil, "copy2", wraps=desktop.shutil.copy2) as copy:
            self.assertTrue(desktop._remove_default_entry())
        copy.assert_not_called()
        self.assertEqual(len(self.backups()), 1)

    def test_changed_content_replaces_older_backup_and_keeps_restore_point(self):
        self.write_mimeapps(self.handler_entry())
        desktop._remove_default_entry()
        first = self.backups()[0]

        before_second = self.handler_entry() + "[Added Associations]\nfoo/bar=other.desktop;\n"
        self.write_mimeapps(before_second)
        self.assertTrue(desktop._remove_default_entry())

        backups = self.backups()
        self.assertEqual(len(backups), 1)
        self.assertNotEqual(backups[0], first)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), before_second)

    def test_backup_survives_when_write_fails(self):
        self.write_mimeapps(self.handler_entry())
        desktop._remove_default_entry()
        first = self.backups()[0]

        self.write_mimeapps(self.handler_entry() + "[Added Associations]\nfoo/bar=x.desktop;\n")
        with mock.patch.object(desktop, "_write_text", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                desktop._remove_default_entry()

        self.assertTrue(first.is_file())
        self.assertGreaterEqual(len(self.backups()), 1)

    def test_repeated_register_remove_cycles_stay_bounded(self):
        for cycle in range(5):
            self.write_mimeapps(
                self.handler_entry() + f"[Added Associations]\nfoo/{cycle}=x.desktop;\n"
            )
            desktop._remove_default_entry()
        self.assertEqual(len(self.backups()), 1)

    def test_remove_preserves_preamble_blank_lines_and_repeated_sections(self):
        before = (
            "# local settings\n"
            "\n"
            "[Default Applications]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;org.example.Other.desktop;\n"
            "text/plain=other.desktop;\n"
            "\n"
            "[Added Associations]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;foo.desktop;\n"
            "\n"
            "[Default Applications]\n"
            "x-scheme-handler/abc=another.desktop;\n"
        )
        expected = (
            "# local settings\n"
            "\n"
            "[Default Applications]\n"
            "x-scheme-handler/nxm=org.example.Other.desktop;\n"
            "text/plain=other.desktop;\n"
            "\n"
            "[Added Associations]\n"
            "x-scheme-handler/nxm=foo.desktop;\n"
            "\n"
            "[Default Applications]\n"
            "x-scheme-handler/abc=another.desktop;\n"
        )
        self.write_mimeapps(before)

        self.assertTrue(desktop._remove_default_entry())

        self.assertEqual((self.config / "mimeapps.list").read_text(encoding="utf-8"), expected)

    def test_remove_handler_keeps_user_mimeapps_content_in_both_files(self):
        text = (
            "# user note\n"
            "\n"
            "[Default Applications]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;org.example.Other.desktop;\n"
            "\n"
            "[Default Applications]\n"
            "text/plain=my.editor.desktop;\n"
        )
        self.write_mimeapps(text)
        self.apps.mkdir(parents=True, exist_ok=True)
        (self.apps / "mimeapps.list").write_text(text, encoding="utf-8")

        desktop.remove_handler(applications_dir=self.apps, runner=FakeRunner(desktop.HANDLER_ID))

        for path in (self.config / "mimeapps.list", self.apps / "mimeapps.list"):
            result = path.read_text(encoding="utf-8")
            self.assertIn("# user note", result)
            self.assertIn("x-scheme-handler/nxm=org.example.Other.desktop;", result)
            self.assertIn("text/plain=my.editor.desktop;", result)
            self.assertEqual(result.count("[Default Applications]"), 2)
            self.assertNotIn("ovls-nxm.desktop", result)
            self.assertNotIn(result, text)

    def _assert_remove_preserves_newline(self, newline):
        before = self._mimeapps_with_handler(newline).encode("utf-8")
        expected = before.replace(b"ovls-nxm.desktop;", b"")
        self.write_mimeapps_bytes(before)
        data_mimeapps = self.apps / "mimeapps.list"
        data_mimeapps.write_bytes(before)

        desktop.remove_handler(
            applications_dir=self.apps, runner=FakeRunner(desktop.HANDLER_ID)
        )

        self.assertEqual((self.config / "mimeapps.list").read_bytes(), expected)
        self.assertEqual(data_mimeapps.read_bytes(), expected)

    def test_remove_handler_preserves_crlf(self):
        self._assert_remove_preserves_newline("\r\n")

    def test_remove_handler_preserves_cr(self):
        self._assert_remove_preserves_newline("\r")

    def test_remove_handler_preserves_lf(self):
        self._assert_remove_preserves_newline("\n")

    def test_mimeapps_default_reads_spacing_around_scheme(self):
        self.write_mimeapps(
            "[Default Applications]\n"
            "  x-scheme-handler/nxm = ovls-nxm.desktop ; org.example.Other.desktop ;\n"
        )

        self.assertEqual(
            desktop._mimeapps_default(self.config / "mimeapps.list"),
            desktop.HANDLER_ID,
        )

    def test_remove_preserves_spacing_around_scheme_and_values(self):
        before = (
            "[Default Applications]\n"
            "  x-scheme-handler/nxm = ovls-nxm.desktop ; org.example.Other.desktop ;  foo.desktop ;\n"
        )
        expected = (
            "[Default Applications]\n"
            "  x-scheme-handler/nxm = org.example.Other.desktop ;  foo.desktop ;\n"
        )
        self.write_mimeapps(before)

        self.assertTrue(desktop._remove_default_entry())

        self.assertEqual((self.config / "mimeapps.list").read_text(encoding="utf-8"), expected)

    def test_remove_preserves_mixed_newlines(self):
        before = (
            "# note\r\n"
            "[Default Applications]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;foo.desktop;\r"
            "text/plain=other.desktop;\n"
        ).encode("utf-8")
        expected = (
            "# note\r\n"
            "[Default Applications]\n"
            "x-scheme-handler/nxm=foo.desktop;\r"
            "text/plain=other.desktop;\n"
        ).encode("utf-8")
        self.write_mimeapps_bytes(before)

        self.assertTrue(desktop._remove_default_entry())

        self.assertEqual((self.config / "mimeapps.list").read_bytes(), expected)

    def test_remove_handles_missing_final_newline(self):
        before = (
            "[Default Applications]\n"
            "x-scheme-handler/nxm=ovls-nxm.desktop;foo.desktop;"
        ).encode("utf-8")
        expected = b"[Default Applications]\nx-scheme-handler/nxm=foo.desktop;"
        self.write_mimeapps_bytes(before)

        self.assertTrue(desktop._remove_default_entry())

        self.assertEqual((self.config / "mimeapps.list").read_bytes(), expected)

    def test_remove_non_utf8_file_is_left_untouched(self):
        before = (
            b"# bad \xff\n"
            b"[Default Applications]\n"
            b"x-scheme-handler/nxm=ovls-nxm.desktop;\n"
        )
        self.write_mimeapps_bytes(before)

        self.assertFalse(desktop._remove_default_entry())

        self.assertEqual((self.config / "mimeapps.list").read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_backup_keeps_crlf_bytes(self):
        before = self._mimeapps_with_handler("\r\n").encode("utf-8")
        self.write_mimeapps_bytes(before)

        self.assertTrue(desktop._remove_default_entry())

        backups = self.backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), before)


class FakeFlatpakRunner:
    """Deterministic stand-in for `flatpak permissions` / `permission-remove`."""

    def __init__(self, outputs=None):
        self.outputs = list(outputs or [])
        self.calls = []

    def __call__(self, arguments):
        self.calls.append(list(arguments))
        if not self.outputs:
            return CompletedProcess(arguments, 1, "", "flatpak: no data\n")
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        code, stdout, stderr = output
        return CompletedProcess(arguments, code, stdout, stderr)


def portal_row(app_id="com.google.Chrome", handler="steam_http_loader"):
    return (
        f"{desktop.PORTAL_TABLE}\t{desktop.SCHEME}\t{app_id}\t"
        f"{handler},3,3\t0x00\n"
    )


class PortalRepairTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ovls-portal-", dir=str(HERE)))
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.apps = self.data / "applications"
        self.apps.mkdir(parents=True)
        self.prefix = self.root / "compatdata"
        self.prefix.mkdir()
        self.env = mock.patch.dict(
            os.environ,
            {
                "XDG_DATA_HOME": str(self.data),
                "XDG_CONFIG_HOME": str(self.config),
                "XDG_STATE_HOME": str(self.root / "state"),
                "HOME": str(self.root / "home"),
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.database = mock.patch.object(desktop, "_update_desktop_database")
        self.database.start()
        self.addCleanup(self.database.stop)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def install(self, portal_runner, xdg=None):
        return desktop.install_handler(
            self.prefix,
            PROJECT,
            applications_dir=self.apps,
            runner=xdg or FakeRunner(None),
            portal_runner=portal_runner,
        )

    def test_stale_chrome_handler_is_cleared_with_one_targeted_command(self):
        runner = FakeFlatpakRunner(
            [(0, portal_row(), ""), (0, "", ""), (0, "", "")]
        )
        result = desktop.repair_portal_nxm_choice(runner)

        self.assertEqual(result["status"], "cleared")
        self.assertEqual(result["previous_handler"], "steam_http_loader")
        self.assertEqual(
            runner.calls,
            [
                ["permissions", desktop.PORTAL_TABLE, desktop.SCHEME],
                [
                    "permission-remove",
                    "--",
                    desktop.PORTAL_TABLE,
                    desktop.SCHEME,
                    desktop.PORTAL_APP_ID,
                ],
                ["permissions", desktop.PORTAL_TABLE, desktop.SCHEME],
            ],
        )

    def test_read_back_with_other_handler_is_cleared(self):
        runner = FakeFlatpakRunner(
            [
                (0, portal_row(), ""),
                (0, "", ""),
                (0, portal_row(handler=desktop.HANDLER_NAME), ""),
            ]
        )
        result = desktop.repair_portal_nxm_choice(runner)
        self.assertEqual(result["status"], "cleared")
        self.assertEqual(result["marker"], desktop.PORTAL_MARKER)

    def test_read_back_still_stale_is_error_without_marker(self):
        runner = FakeFlatpakRunner(
            [(0, portal_row(), ""), (0, "", ""), (0, portal_row(), "")]
        )
        result = desktop.repair_portal_nxm_choice(runner)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["marker"])

    def test_safe_handlers_are_noop(self):
        for handler in ("ovls-nxm", "amethystmodmanager-nxm", "unknown.desktop"):
            with self.subTest(handler=handler):
                runner = FakeFlatpakRunner([(0, portal_row(handler=handler), "")])
                result = desktop.repair_portal_nxm_choice(runner)
                self.assertEqual(result["status"], "unchanged")
                self.assertEqual(result["previous_handler"], handler)
                self.assertEqual(len(runner.calls), 1)

    def test_missing_record_is_noop(self):
        runner = FakeFlatpakRunner(
            [(1, "", f"ошибка: No entry for {desktop.SCHEME}\n")]
        )
        result = desktop.repair_portal_nxm_choice(runner)
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(result["marker"], desktop.PORTAL_MARKER)
        self.assertEqual(len(runner.calls), 1)

    def test_other_app_id_is_noop(self):
        runner = FakeFlatpakRunner([(0, portal_row(app_id="org.mozilla.firefox"), "")])
        result = desktop.repair_portal_nxm_choice(runner)
        self.assertEqual(result["status"], "unchanged")
        self.assertIsNone(result["previous_handler"])
        self.assertFalse(any("permission-remove" in call for call in runner.calls))

    def test_multiple_rows_only_target_chrome(self):
        rows = portal_row(app_id="org.mozilla.firefox", handler="other") + portal_row()
        runner = FakeFlatpakRunner([(0, rows, ""), (0, "", ""), (0, "", "")])
        result = desktop.repair_portal_nxm_choice(runner)
        self.assertEqual(result["status"], "cleared")
        self.assertEqual(
            [call for call in runner.calls if call[0] == "permission-remove"],
            [
                [
                    "permission-remove",
                    "--",
                    desktop.PORTAL_TABLE,
                    desktop.SCHEME,
                    desktop.PORTAL_APP_ID,
                ]
            ],
        )

    def test_invalid_tsv_is_safe_error(self):
        runner = FakeFlatpakRunner(
            [(0, f"{desktop.PORTAL_TABLE}\t{desktop.SCHEME}\tcom.google.Chrome\n", "")]
        )
        result = desktop.repair_portal_nxm_choice(runner)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["marker"])
        self.assertFalse(any("permission-remove" in call for call in runner.calls))

    def test_ambiguous_chrome_rows_are_safe_error(self):
        runner = FakeFlatpakRunner([(0, portal_row() + portal_row(), "")])
        result = desktop.repair_portal_nxm_choice(runner)
        self.assertEqual(result["status"], "error")
        self.assertFalse(any("permission-remove" in call for call in runner.calls))

    def test_flatpak_missing_is_unavailable(self):
        with mock.patch.object(desktop.shutil, "which", return_value=None):
            result = desktop.repair_portal_nxm_choice()
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["marker"])

    def test_dbus_unavailable_is_unavailable(self):
        runner = FakeFlatpakRunner(
            [(1, "", "Cannot autolaunch D-Bus without X11 $DISPLAY\n")]
        )
        result = desktop.repair_portal_nxm_choice(runner)
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["marker"])

    def test_permission_read_error_is_nonfatal(self):
        runner = FakeFlatpakRunner([(1, "", "Permission denied\n")])
        result = self.install(runner)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["portal"]["status"], "error")
        self.assertFalse(any("permission-remove" in call for call in runner.calls))

    def test_permission_remove_error_is_nonfatal(self):
        runner = FakeFlatpakRunner([(0, portal_row(), ""), (1, "", "Permission denied\n")])
        result = self.install(runner)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["portal"]["status"], "error")
        self.assertNotIn(
            desktop.PORTAL_MARKER,
            (self.data / "ovls" / "nxm-previous-default").read_text(encoding="utf-8"),
        )

    def test_timeout_is_nonfatal(self):
        runner = FakeFlatpakRunner([subprocess.TimeoutExpired("flatpak", desktop.PORTAL_TIMEOUT)])
        result = self.install(runner)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["portal"]["status"], "error")

    def test_repeated_install_does_not_remove_again(self):
        runner = FakeFlatpakRunner(
            [(0, portal_row(), ""), (0, "", ""), (0, "", "")]
        )
        first = self.install(runner)
        self.assertEqual(first["portal"]["status"], "cleared")
        self.assertEqual(len(runner.calls), 3)

        second = self.install(runner)
        self.assertEqual(second["portal"]["status"], "skipped")
        self.assertEqual(len(runner.calls), 3)

    def test_user_choice_after_repair_is_not_touched(self):
        state = self.data / "ovls" / "nxm-previous-default"
        state.parent.mkdir(parents=True)
        state.write_text("\n\nportal-repaired=done\n", encoding="utf-8")
        runner = FakeFlatpakRunner([(0, portal_row(handler="amethystmodmanager-nxm"), "")])
        result = self.install(runner)
        self.assertEqual(result["portal"]["status"], "skipped")
        self.assertFalse(any("permission-remove" in call for call in runner.calls))

    def test_dry_run_and_uninstall_do_not_call_flatpak(self):
        runner = FakeFlatpakRunner([])
        dry = desktop.install_handler(
            self.prefix,
            PROJECT,
            dry_run=True,
            applications_dir=self.apps,
            runner=FakeRunner(None),
            portal_runner=runner,
        )
        desktop.remove_handler(applications_dir=self.apps, runner=FakeRunner(None))
        self.assertEqual(dry["portal"]["status"], "skipped")
        self.assertEqual(runner.calls, [])

    def test_old_one_line_state_stays_compatible(self):
        previous = "old.desktop"
        (self.apps / previous).write_text("[Desktop Entry]\n", encoding="utf-8")
        state = self.data / "ovls" / "nxm-previous-default"
        state.parent.mkdir(parents=True)
        state.write_text(previous + "\n", encoding="utf-8")

        xdg = FakeRunner(previous)
        result = self.install(FakeFlatpakRunner([(0, "", "")]), xdg=xdg)
        self.assertEqual(result["portal"]["status"], "unchanged")
        self.assertEqual(
            state.read_text(encoding="utf-8").splitlines(),
            [previous, "", desktop.PORTAL_MARKER],
        )

        removed = desktop.remove_handler(applications_dir=self.apps, runner=xdg)
        self.assertEqual(removed["restored"], previous)
        self.assertEqual(removed["portal"], "kept_user_choice")
        self.assertFalse(state.exists())

    def test_remove_handler_reports_portal_not_applicable_without_marker(self):
        removed = desktop.remove_handler(applications_dir=self.apps, runner=FakeRunner(None))
        self.assertEqual(removed["portal"], "not_applicable")

    def test_old_two_line_state_stays_compatible(self):
        host_previous = "old-host.desktop"
        data_previous = "old-data.desktop"
        for name in (host_previous, data_previous):
            (self.apps / name).write_text("[Desktop Entry]\n", encoding="utf-8")
        (self.apps / "mimeapps.list").write_text(
            "[Default Applications]\n"
            f"x-scheme-handler/nxm={data_previous}\n",
            encoding="utf-8",
        )
        state = self.data / "ovls" / "nxm-previous-default"
        state.parent.mkdir(parents=True)
        state.write_text(host_previous + "\n" + data_previous + "\n", encoding="utf-8")

        xdg = FakeRunner(host_previous)
        result = self.install(FakeFlatpakRunner([(0, "", "")]), xdg=xdg)
        self.assertEqual(
            state.read_text(encoding="utf-8").splitlines(),
            [host_previous, data_previous, desktop.PORTAL_MARKER],
        )
        removed = desktop.remove_handler(applications_dir=self.apps, runner=xdg)
        self.assertEqual(removed["restored"], host_previous)
        self.assertEqual(removed["data_restored"], data_previous)


class NxmCommandTest(unittest.TestCase):
    def test_prepare_launch_forwards_download_argument(self):
        root = Path(tempfile.mkdtemp(prefix="ovls-nxm-", dir=str(HERE)))
        self.addCleanup(shutil.rmtree, root, True)
        proton_path = root / "proton"
        proton_path.write_text("#!/bin/sh\n", encoding="utf-8")
        proton_path.chmod(0o755)
        vortex_path = root / "Vortex.exe"
        vortex_path.write_bytes(b"stub")
        prefix = root / "compatdata"
        (prefix / "pfx").mkdir(parents=True)
        steam = root / "steam"
        steam.mkdir()

        command, env = proton._prepare_launch(
            str(proton_path),
            str(vortex_path),
            str(prefix),
            steam_client_path=str(steam),
            vortex_args=["-d", "nxm://falloutnv/mods/1/files/2"],
        )
        self.assertEqual(command[0], str(proton_path))
        self.assertEqual(command[1], "run")
        self.assertEqual(command[2], str(vortex_path))
        self.assertEqual(command[-2:], ["-d", "nxm://falloutnv/mods/1/files/2"])
        self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(prefix))


if __name__ == "__main__":
    unittest.main(verbosity=2)
