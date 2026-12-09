import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "linux-support"))

import filesystem


class FilesystemProbeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.dir = self.root / "check"
        self.dir.mkdir()
        self.state = self.root / "state"
        env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state)})
        env.start()
        self.addCleanup(env.stop)

    def _unique_leftovers(self):
        return sorted(
            name for name in os.listdir(self.dir)
            if name.startswith((".ovls_case_test_", ".ovls_hardlink_src_", ".ovls_hardlink_dst_"))
        )

    def test_preexisting_empty_case_dir_is_preserved(self):
        case_dir = self.dir / ".ovls_case_test"
        case_dir.mkdir()

        result = filesystem.check_case_sensitivity(str(self.dir))

        self.assertTrue(result["exists"])
        self.assertIs(result["case_sensitive"], True)
        self.assertTrue(case_dir.is_dir())
        self.assertEqual(self._unique_leftovers(), [])

    def test_preexisting_nonempty_case_dir_is_preserved(self):
        case_dir = self.dir / ".ovls_case_test"
        case_dir.mkdir()
        keep = case_dir / "keep.txt"
        keep.write_text("keep", encoding="utf-8")

        result = filesystem.check_case_sensitivity(str(self.dir))

        self.assertIs(result["case_sensitive"], True)
        self.assertEqual(keep.read_text(encoding="utf-8"), "keep")
        self.assertEqual(self._unique_leftovers(), [])

    def test_preexisting_hardlink_src_is_preserved(self):
        src = self.dir / ".ovls_hardlink_src"
        src.write_bytes(b"user-data")

        result = filesystem.check_hardlink(str(self.dir))

        self.assertTrue(result["supported"])
        self.assertEqual(src.read_bytes(), b"user-data")
        self.assertEqual(self._unique_leftovers(), [])

    def test_preexisting_hardlink_dst_is_preserved(self):
        dst = self.dir / ".ovls_hardlink_dst"
        dst.write_bytes(b"user-data")

        result = filesystem.check_hardlink(str(self.dir))

        self.assertTrue(result["supported"])
        self.assertEqual(dst.read_bytes(), b"user-data")
        self.assertEqual(self._unique_leftovers(), [])

    def test_preexisting_hardlink_dst_directory_is_preserved(self):
        src = self.dir / ".ovls_hardlink_src"
        src.write_bytes(b"user-src")
        dst = self.dir / ".ovls_hardlink_dst"
        dst.mkdir()
        (dst / "keep.txt").write_text("keep", encoding="utf-8")

        result = filesystem.check_hardlink(str(self.dir))

        self.assertTrue(result["supported"])
        self.assertEqual(src.read_bytes(), b"user-src")
        self.assertTrue((dst / "keep.txt").is_file())
        self.assertEqual(self._unique_leftovers(), [])

    def test_hardlink_src_symlink_target_is_preserved(self):
        target = self.root / "target.txt"
        target.write_bytes(b"target-data")
        link = self.dir / ".ovls_hardlink_src"
        link.symlink_to(target)

        result = filesystem.check_hardlink(str(self.dir))

        self.assertTrue(result["supported"])
        self.assertEqual(target.read_bytes(), b"target-data")
        self.assertTrue(link.is_symlink())
        self.assertEqual(self._unique_leftovers(), [])

    def test_hardlink_src_dangling_symlink_is_preserved(self):
        missing = self.root / "missing-target.txt"
        link = self.dir / ".ovls_hardlink_src"
        link.symlink_to(missing)

        result = filesystem.check_hardlink(str(self.dir))

        self.assertTrue(result["supported"])
        self.assertTrue(link.is_symlink())
        self.assertFalse(missing.exists())
        self.assertEqual(self._unique_leftovers(), [])

    def test_hardlink_dst_symlink_is_preserved(self):
        target = self.root / "dst-target.txt"
        target.write_bytes(b"dst-target")
        link = self.dir / ".ovls_hardlink_dst"
        link.symlink_to(target)

        result = filesystem.check_hardlink(str(self.dir))

        self.assertTrue(result["supported"])
        self.assertEqual(target.read_bytes(), b"dst-target")
        self.assertTrue(link.is_symlink())
        self.assertEqual(self._unique_leftovers(), [])

    def test_successful_checks_leave_no_probes(self):
        case_result = filesystem.check_case_sensitivity(str(self.dir))
        link_result = filesystem.check_hardlink(str(self.dir))

        self.assertIs(case_result["case_sensitive"], True)
        self.assertTrue(link_result["supported"])
        self.assertEqual(self._unique_leftovers(), [])
        self.assertFalse(filesystem.diagnostic_probe_registry_path().exists())

    def test_hardlink_link_failure_preserves_preexisting_and_cleans_own(self):
        src = self.dir / ".ovls_hardlink_src"
        src.write_bytes(b"user-src")
        dst = self.dir / ".ovls_hardlink_dst"
        dst.write_bytes(b"user-dst")

        with mock.patch("os.link", side_effect=OSError("link failed")):
            result = filesystem.check_hardlink(str(self.dir))

        self.assertFalse(result["supported"])
        self.assertEqual(src.read_bytes(), b"user-src")
        self.assertEqual(dst.read_bytes(), b"user-dst")
        self.assertEqual(self._unique_leftovers(), [])
        self.assertFalse(filesystem.diagnostic_probe_registry_path().exists())

    def test_case_create_failure_preserves_preexisting(self):
        case_dir = self.dir / ".ovls_case_test"
        case_dir.mkdir()

        with mock.patch("tempfile.mkdtemp", side_effect=OSError("cannot create")):
            result = filesystem.check_case_sensitivity(str(self.dir))

        self.assertIsNone(result["case_sensitive"])
        self.assertTrue(case_dir.is_dir())
        self.assertEqual(self._unique_leftovers(), [])

    def test_checks_on_missing_path(self):
        missing = str(self.root / "nope")

        case_result = filesystem.check_case_sensitivity(missing)
        link_result = filesystem.check_hardlink(missing)

        self.assertEqual(case_result, {"path": missing, "exists": False, "case_sensitive": None})
        self.assertEqual(link_result, {"path": missing, "supported": False})

    def test_recorded_crash_leftovers_cleaned_foreign_preserved(self):
        # Stage two crashed hardlink pairs and two case dirs via the same
        # creation helpers the checks use, then link one pair.
        case_removed, _ = filesystem._create_case_probe(str(self.dir))
        case_kept, _ = filesystem._create_case_probe(str(self.dir))
        (Path(case_kept) / "keep.txt").write_text("keep", encoding="utf-8")

        src_removed, dst_removed, _ = filesystem._create_hardlink_probes(str(self.dir))
        os.link(src_removed, dst_removed)
        src_kept, dst_kept, _ = filesystem._create_hardlink_probes(str(self.dir))
        os.link(src_kept, dst_kept)
        # Foreign modification of a recorded probe: same inode, new content.
        Path(src_kept).write_bytes(b"foreign")

        registry = filesystem.diagnostic_probe_registry_path()
        with registry.open("a", encoding="utf-8") as handle:
            handle.write("not json\n")

        removed = filesystem.cleanup_recorded_probes()

        self.assertIn(os.path.abspath(case_removed), removed)
        self.assertIn(os.path.abspath(src_removed), removed)
        self.assertIn(os.path.abspath(dst_removed), removed)
        self.assertFalse(Path(case_removed).exists())
        self.assertFalse(Path(src_removed).exists())
        self.assertFalse(Path(dst_removed).exists())
        # Modified probe (now foreign content) and nonempty case dir stay.
        self.assertEqual(Path(src_kept).read_bytes(), b"foreign")
        self.assertEqual(Path(dst_kept).read_bytes(), b"foreign")
        self.assertTrue((Path(case_kept) / "keep.txt").is_file())
        self.assertFalse(registry.exists())
        # Second cleanup is a harmless no-op.
        self.assertEqual(filesystem.cleanup_recorded_probes(), [])
