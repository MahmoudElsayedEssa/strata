import os
import stat
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from strata import captures

ROOT = Path(__file__).resolve().parent.parent
LISTED = ["com.example.pay.CardActivity", "otp_screen"]


class CapturesTest(unittest.TestCase):
    def test_capture_is_kept_only_for_a_finding_or_an_aborted_test(self):
        policy = captures.CapturePolicy(LISTED, False)
        self.assertTrue(policy.keep("finding"))
        self.assertTrue(policy.keep("aborted"))
        self.assertFalse(policy.keep("passed"))

    def test_no_capture_on_a_listed_screen(self):
        policy = captures.CapturePolicy(LISTED, False)
        self.assertFalse(policy.may_take("com.example/com.example.pay.CardActivity", None))
        self.assertFalse(policy.may_take("com.example/.pay.CardActivity", None))
        self.assertFalse(policy.may_take("com.example/.Other", "otp_screen"))
        self.assertTrue(policy.may_take("com.example/.HomeActivity", "home"))
        self.assertFalse(policy.may_take(None, None))
        self.assertFalse(policy.may_take(None, "home"))
        self.assertFalse(policy.may_take("", None))
        self.assertFalse(policy.may_take("", "home"))
        self.assertFalse(policy.may_take("", "otp_screen"))
        for empty in (None, ""):
            self.assertTrue(captures.CapturePolicy([], False).may_take(empty, None))
            self.assertTrue(captures.CapturePolicy([], False).may_take(empty, "home"))
        self.assertTrue(policy.may_take("com.example/.xCardActivity", None))
        self.assertEqual(policy.evidence_text("com.example/.pay.CardActivity", None), "capture withheld")
        self.assertEqual(captures.WITHHELD, "capture withheld")

    def test_no_captures_flag_turns_them_off_and_says_evidence_is_reduced(self):
        policy = captures.CapturePolicy(LISTED, True)
        self.assertFalse(policy.keep("finding"))
        self.assertFalse(policy.may_take("com.example/.HomeActivity", "home"))
        self.assertIn("reduced", policy.report_note().lower())
        self.assertEqual(captures.CapturePolicy(LISTED, False).report_note(), "")

    def test_recipe_that_needs_captures_is_announced_before_the_run(self):
        recipes = [{"name": "bigtext", "needs_captures": True}, {"name": "rotate"}]
        notes = captures.notes_before_run(recipes, False)
        self.assertEqual(len(notes), 1)
        self.assertIn("bigtext", notes[0])
        self.assertNotIn("rotate", notes[0])
        off = captures.notes_before_run(recipes, True)
        self.assertEqual(len(off), 1)
        self.assertIn("bigtext", off[0])
        self.assertIn("reduced evidence", off[0])
        self.assertEqual(captures.notes_before_run([{"name": "rotate"}], False), [])

    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_run_folder_is_private_to_its_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strata-runs" / "run-1"
            captures.make_private_folder(path)
            self.assertTrue(path.is_dir())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
            captures.make_private_folder(path)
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

            with mock.patch("strata.captures.os.mkdir", racing_mkdir):
                captures.make_private_folder(path)
            self.assertTrue(raced)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)

    def test_run_folders_are_git_ignored(self):
        lines = (ROOT / ".gitignore").read_text().splitlines()
        self.assertIn("strata-runs/", [x.strip() for x in lines])


    def test_whitespace_only_activity_counts_as_unknown(self):
        policy = captures.CapturePolicy(LISTED, False)
        self.assertFalse(policy.may_take("  ", None))
        self.assertFalse(policy.may_take(" \t", "home"))
        self.assertTrue(captures.CapturePolicy([], False).may_take("  ", None))

    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_existing_runs_folder_is_tightened_to_owner_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            above = Path(tmp) / "work"
            runs = above / "strata-runs"
            runs.mkdir(parents=True)
            os.chmod(above, 0o755)
            os.chmod(runs, 0o755)
            path = runs / "run-1"
            captures.make_private_folder(path, root=runs)
            self.assertEqual(stat.S_IMODE(runs.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(above.stat().st_mode), 0o755)
            os.chmod(runs, 0o755)
            captures.make_private_folder(path, root=runs)
            self.assertEqual(stat.S_IMODE(runs.stat().st_mode), 0o700)


    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_a_symlinked_runs_folder_is_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "elsewhere"
            target.mkdir()
            os.chmod(target, 0o755)
            runs = Path(tmp) / "strata-runs"
            os.symlink(str(target), str(runs))
            captures.make_private_folder(runs / "run-1", root=runs)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)


if __name__ == "__main__":
    unittest.main()
