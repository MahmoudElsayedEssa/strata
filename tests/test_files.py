import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata import files


class FileTest(unittest.TestCase):
    """How a private file is written; what `os.replace` does on Windows is in `test_runfolder`."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "kept.txt"

    def names(self):
        return sorted(path.name for path in self.folder.iterdir())

    def test_text_and_bytes_are_written_as_they_are(self):
        for content, stored in (("line\nظهر\n", "line\nظهر\n".encode("utf-8")), (b"\x00\r\n", b"\x00\r\n")):
            files.write_private(self.path, content)
            self.assertEqual((self.path.read_bytes(), self.names()), (stored, ["kept.txt"]))

    @unittest.skipUnless(os.name == "posix", "POSIX modes and links")
    def test_only_the_owner_can_read_it_and_a_link_is_not_followed(self):
        other = self.folder / "other.txt"
        other.write_text("theirs", encoding="utf-8")
        os.symlink(str(other), str(self.path))
        files.write_private(self.path, "mine")
        self.assertEqual((other.read_text(encoding="utf-8"), self.path.is_symlink()), ("theirs", False))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_a_failure_keeps_the_old_file_and_leaves_nothing_behind(self):
        files.write_private(self.path, "old")
        for step in ("fsync", "replace"):
            with self.subTest(step), mock.patch("strata.files.os." + step, side_effect=OSError("disk full")), self.assertRaises(OSError):
                files.write_private(self.path, "new")
        with self.assertRaises(UnicodeEncodeError):  # before anything is made
            files.write_private(self.path, "\ud800")
        self.assertEqual((self.path.read_text(encoding="utf-8"), self.names()), ("old", ["kept.txt"]))


class FolderTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_run_folder_is_private_to_its_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strata-runs" / "run-1"
            files.make_private_folder(path)
            self.assertTrue(path.is_dir())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
            files.make_private_folder(path)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_two_runs_creating_the_same_parent_do_not_fail(self):
        real_mkdir = os.mkdir
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / "strata-runs"
            path = parent / "run-1"
            raced = []

            def racing_mkdir(name, mode=0o777):
                if not raced:
                    raced.append(name)
                    real_mkdir(str(parent), 0o755)
                return real_mkdir(name, mode)

            with mock.patch("strata.files.os.mkdir", racing_mkdir):
                files.make_private_folder(path)
            self.assertTrue(raced)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)

    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_existing_runs_folder_is_tightened_to_owner_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            above = Path(tmp) / "work"
            runs = above / "strata-runs"
            runs.mkdir(parents=True)
            os.chmod(above, 0o755)
            os.chmod(runs, 0o755)
            path = runs / "run-1"
            files.make_private_folder(path, root=runs)
            self.assertEqual(stat.S_IMODE(runs.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(above.stat().st_mode), 0o755)
            os.chmod(runs, 0o755)
            files.make_private_folder(path, root=runs)
            self.assertEqual(stat.S_IMODE(runs.stat().st_mode), 0o700)

    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_a_symlinked_runs_folder_is_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "elsewhere"
            target.mkdir()
            os.chmod(target, 0o755)
            runs = Path(tmp) / "strata-runs"
            os.symlink(str(target), str(runs))
            files.make_private_folder(runs / "run-1", root=runs)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)


if __name__ == "__main__":
    unittest.main()
