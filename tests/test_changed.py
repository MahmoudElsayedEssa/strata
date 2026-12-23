import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from strata import changed
from strata.errors import Refused

CATALOGUE = [{"id": name, "expectedActivity": "com.example.ui.%sActivity" % name} for name in ("Home", "Usage", "Pay", "A", "B", "C", "D", "E", "F")]
CATALOGUE.insert(1, {"id": "HomeAgain", "expectedActivity": "com.example.ui.HomeActivity"})
PROFILE = {"blocked_screens": ["PayActivity"]}


def screen(*names, hops=1):
    return {"name": "x", "kind": "fragment", "path": "x", "activities": ["com.example.ui.%sActivity" % name for name in names], "hops": hops, "from": []}


def codesoul(answer=None, code=0, error="", fails=None):
    def run(command, **options):
        run.command = command
        if fails:
            raise fails
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return SimpleNamespace(returncode=code, stdout=text.encode(), stderr=error.encode())
    return run


def answer(*screens, files=("a/Row.kt",), not_placed=()):
    return {"extractor": "changed-screens/1", "files": [{"path": path, "kind": "modified"} for path in files], "screens": list(screens),
            "notPlaced": list(not_placed), "notWalkedThrough": []}


class CodesoulTest(unittest.TestCase):
    def find(self, run):
        return changed.find("/src", PROFILE, CATALOGUE, run=run)

    def test_the_screens_nearest_to_the_change_come_first_and_each_once(self):
        run = codesoul(answer(screen("Usage", "Home", hops=3), screen("Usage", hops=1)))
        found = self.find(run)
        self.assertEqual((found.screens, found.left_out, found.note), (["Usage", "Home"], [], None))
        self.assertEqual(run.command, ["codesoul", "check", "--json", "--repo", "/src"])
        self.assertEqual(list(changed.lines(found)), ["Changed: 1 file. Screens that use it: Usage, Home."])

    def test_what_is_not_checked_is_said_with_the_reason(self):
        found = self.find(codesoul(answer(screen("Pay", hops=0), screen("Inner", hops=0), screen("A", "B", "C", "D", "E", "F"),
                                          files=("a/Row.kt", "res/layout/row.xml"), not_placed=["res/layout/row.xml"])))
        self.assertEqual(found.screens, ["A", "B", "C", "D", "E"])
        self.assertEqual({one["screen"]: one["reason"] for one in found.left_out},
                         {"PayActivity": "blocked in the profile", "InnerActivity": "not in the catalogue", "F": "more than 5 screens (name one to check it)"})
        text = "\n".join(changed.lines(found))
        for part in ("Changed: 2 files. Screens that use them: A, B", "Not checked, blocked in the profile: PayActivity\n", "No screen found for: row.xml"):
            self.assertIn(part, text)

    def test_a_long_list_is_cut_for_a_person_and_whole_for_a_program(self):
        found = self.find(codesoul(answer(screen(*("X%d" % i for i in range(9))))))
        self.assertEqual(len(found.to_dict()["leftOut"]), 9)
        self.assertEqual(list(changed.lines(found))[1:], ["  Not checked, not in the catalogue: X0Activity, X1Activity, X2Activity, X3Activity, X4Activity and 4 more"])

    def test_nothing_changed_and_nothing_to_check(self):
        self.assertEqual(list(changed.lines(self.find(codesoul(answer(files=()))))), ["Nothing is changed that is not committed."])
        self.assertIn("No screen to check.", next(changed.lines(self.find(codesoul(answer(not_placed=["a/Row.kt"]))))))

    def test_a_codesoul_that_cannot_say_it_now_is_a_refusal_with_its_reason(self):
        for run, said in ((codesoul("", 1, "Error: HEAD 1234 is not in the index: run codesoul index first"), "run codesoul index first"),
                          (codesoul("", 1), "no reason given"), (codesoul("no json"), "cannot be read"), (codesoul({"files": 3}), "cannot be read"),
                          (codesoul(answer(dict(screen("Home"), hops="1"))), "cannot be read"),
                          (codesoul(fails=subprocess.TimeoutExpired("codesoul", 180)), "did not answer")):
            with self.subTest(said), self.assertRaisesRegex(Refused, said):
                self.find(run)


@unittest.skipUnless(shutil.which("git"), "needs git")
class WithoutCodesoulTest(unittest.TestCase):
    def test_only_a_changed_activity_itself_is_found_and_that_is_said(self):
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
            source = Path(folder) / "app" / "com" / "example" / "ui"
            source.mkdir(parents=True)
            for name in ("HomeActivity.kt", "Row with space.kt", "NotHomeActivity.kt"):
                (source / name).write_text("x")
            for run, why in ((codesoul(fails=FileNotFoundError()), "is not installed"), (codesoul("", 1, "Error: no such option --json"), "is too old")):
                found = changed.find(folder, PROFILE, CATALOGUE, run=run)
                self.assertEqual(found.screens, ["Home"])
                self.assertEqual([path.rsplit("/", 1)[-1] for path in found.not_placed], ["NotHomeActivity.kt", "Row with space.kt"])
                self.assertIn(why, found.note)
                short = [{"id": "Home", "expectedActivity": ".HomeActivity"}]  # as a catalogue may write it
                self.assertEqual(changed.find(folder, PROFILE, short, run=run).screens, ["Home"])
                self.assertEqual(changed.find(folder, PROFILE, short, run=codesoul(answer(screen("Home")))).screens, ["Home"])
                self.assertIn("only activities you changed themselves", "\n".join(changed.lines(found)))


if __name__ == "__main__":
    unittest.main()
