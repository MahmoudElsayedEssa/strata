import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from strata import blame
from strata.errors import Refused

WHERE = "com.example.ui.Bundles.show(Bundles.kt:2)"


@unittest.skipUnless(shutil.which("git"), "needs git")
class BlameTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name).resolve() / "app"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "me@example.com")
        self.git("config", "user.name", "Me")
        self.write("one\ntwo\nthree\n")
        self.commit("Show the list")

    def git(self, *arguments, **env):
        subprocess.run(["git", *arguments], cwd=str(self.repo), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, **env))

    def write(self, text, path="app/src/main/java/com/example/ui/Bundles.kt"):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    def commit(self, subject, name="Me", email="me@example.com"):
        self.git("add", "-A")
        self.git("-c", "commit.gpgsign=false", "commit", "-q", "-m", subject, GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_NAME=name,
                 GIT_COMMITTER_EMAIL=email, GIT_AUTHOR_DATE="2026-12-20T12:00:00", GIT_COMMITTER_DATE="2026-12-20T12:00:00")

    def look(self, where=WHERE):
        return blame.line_of(where, blame.repository(self.repo))

    def test_a_committed_line_names_the_commit_and_whether_it_is_yours(self):
        found = self.look()
        self.assertEqual((found["state"], found["mine"], found["author"], found["date"], found["summary"], found["fileChanged"]),
                         ("committed", True, "Me", "2026-12-20", "Show the list", False))
        self.assertRegex(blame.sentence(found), r"^app/src/main/java/com/example/ui/Bundles\.kt:2  last changed by you on 2026-12-20 \([0-9a-f]{10} Show the list\)$")
        self.write("one\nTWO\nthree\n")
        self.commit("Sort it", "Sara", "sara@example.com")
        self.assertIn("last changed by Sara on 2026-12-20", blame.sentence(self.look()))

    def test_a_line_you_changed_and_did_not_commit(self):
        self.write("one\nTWO\nthree\n")
        self.assertEqual(self.look()["state"], "not-committed")
        self.assertIn("changed by you, not committed", blame.sentence(self.look()))

    def test_another_line_of_the_file_is_not_committed(self):
        self.write("one\ntwo\nTHREE\n")
        found = self.look()
        self.assertEqual((found["state"], found["fileChanged"]), ("committed", True))
        self.assertIn("other changes that are not committed", blame.sentence(found))

    def test_a_new_file_and_a_line_that_is_not_there(self):
        self.write("a\nb\n", "app/src/main/java/com/example/ui/New.kt")
        self.assertEqual(self.look("com.example.ui.New.show(New.kt:2)")["state"], "new-file")
        gone = self.look("com.example.ui.Bundles.show(Bundles.kt:99)")
        self.assertEqual(gone["state"], "gone")
        self.assertIn("built from another version", blame.sentence(gone))

    def test_the_folder_of_the_package_decides_between_two_files_of_one_name(self):
        self.write("x\ny\n", "other/src/com/example/other/Bundles.kt")
        self.assertEqual(self.look()["file"], "app/src/main/java/com/example/ui/Bundles.kt")
        self.assertIsNone(self.look("com.example.third.Bundles.show(Bundles.kt:2)"))  # either could be meant: no guess

    def test_a_kotlin_file_outside_the_folder_of_its_package_is_found_by_its_name(self):
        self.write("x\ny\n", "app/src/main/kotlin/Lonely.kt")
        self.assertEqual(self.look("com.example.deep.LonelyKt.show$lambda$1(Lonely.kt:1)")["file"], "app/src/main/kotlin/Lonely.kt")

    def test_what_is_no_line_of_this_code_has_no_answer(self):
        for where in ("", None, "android.view.View.performClick(View.java:7506)", "com.example.ui.Bundles.show(Bundles.kt)", "GET /v1/me",
                      "com.example.X.y(--upload-pack=x.kt:1)", "com.example.X.y(*.kt:1)"):
            with self.subTest(where):
                self.assertIsNone(self.look(where))
        self.assertIsNone(blame.line_of(WHERE, None))

    def test_a_folder_without_git_is_refused_when_named_and_ignored_when_not(self):
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(os.rmdir, str(outside))
        for folder in (outside, outside / "missing"):
            with self.assertRaises(Refused):
                blame.repository(folder)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(str(outside))
        self.assertIsNone(blame.repository())

    def test_a_git_hook_that_starts_strata_does_not_point_it_at_the_hook_s_repository(self):
        os.environ["GIT_DIR"] = str(self.repo / "nowhere")
        self.addCleanup(os.environ.pop, "GIT_DIR", None)
        self.assertEqual(self.look()["state"], "committed")


if __name__ == "__main__":
    unittest.main()
