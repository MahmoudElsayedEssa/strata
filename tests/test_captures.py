import unittest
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

    def test_run_folders_are_git_ignored(self):
        lines = (ROOT / ".gitignore").read_text().splitlines()
        self.assertIn("strata-runs/", [x.strip() for x in lines])

    def test_whitespace_only_activity_counts_as_unknown(self):
        policy = captures.CapturePolicy(LISTED, False)
        self.assertFalse(policy.may_take("  ", None))
        self.assertFalse(policy.may_take(" \t", "home"))
        self.assertTrue(captures.CapturePolicy([], False).may_take("  ", None))



if __name__ == "__main__":
    unittest.main()
