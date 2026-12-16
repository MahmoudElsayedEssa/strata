import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata import cli

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "profiles" / "sample"


def strata(*args):
    return subprocess.run([sys.executable, "-m", "strata", *args], cwd=ROOT, capture_output=True,
                          encoding="utf-8", timeout=30)


class CliTest(unittest.TestCase):
    def test_version_prints_name_and_version(self):
        done = subprocess.run([sys.executable, "-m", "strata", "--version"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout.strip(), r"^strata \d+\.\d+\.\d+$")

    def test_screens_lists_and_searches_the_catalogue(self):
        done = strata("screens", "usage", "--profile", str(SAMPLE))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("MyUsage", done.stdout)
        self.assertNotIn("PayBill", done.stdout)
        self.assertNotIn("Home", done.stdout)
        arabic = strata("screens", "استهلاك", "--profile", str(SAMPLE))
        self.assertEqual(arabic.returncode, 0, arabic.stderr)
        self.assertIn("MyUsage", arabic.stdout)
        everything = strata("screens", "--profile", str(SAMPLE))
        for name in ("MyUsage", "PayBill", "Home"):
            self.assertIn(name, everything.stdout)

    def test_screens_json_output(self):
        done = strata("screens", "pay", "--profile", str(SAMPLE), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout)
        self.assertEqual(data["schema"], "strata/1")
        self.assertEqual([s["id"] for s in data["screens"]], ["PayBill"])

    def test_screens_with_a_bad_or_missing_catalogue_exits_2(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        shutil.copy(SAMPLE / "profile.json", Path(tmp.name) / "profile.json")
        missing = strata("screens", "--profile", tmp.name)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("strata profile build", missing.stderr)
        self.assertNotIn("Traceback", missing.stderr)
        (Path(tmp.name) / "catalogue.json").write_text("[oops", encoding="utf-8")
        bad = strata("screens", "--profile", tmp.name)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("catalogue.json", bad.stderr)
        unknown = strata("screens", "--profile", "nosuchapp")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("nosuchapp", unknown.stderr)

    def test_screens_text_shows_the_expected_activity(self):
        done = strata("screens", "usage", "--profile", str(SAMPLE))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("com.example.shop.usage.UsageActivity", done.stdout)
        app = strata("screens", "launch", "--profile", str(SAMPLE))
        self.assertEqual(app.stdout.splitlines()[0], "app\tApp\tapp")

    def test_a_stream_that_cannot_be_reconfigured_does_not_stop_the_tool(self):
        class Stuck:
            encoding = "ascii"

            def reconfigure(self, **kwargs):
                raise ValueError("cannot change the encoding now")

        for error in (ValueError, OSError):
            with self.subTest(error=error.__name__):
                stuck = Stuck()
                stuck.reconfigure = lambda **kwargs: (_ for _ in ()).throw(error("no"))
                with mock.patch.object(sys, "stdout", stuck), mock.patch.object(sys, "stderr", stuck):
                    cli._utf8_output()
    def test_profile_build_writes_a_proposed_catalogue(self):
        from tests.test_build_profile import SOURCE_BLOCK
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "sample"
        shutil.copytree(SAMPLE, folder)
        data = json.loads((folder / "profile.json").read_text(encoding="utf-8"))
        data["source"] = SOURCE_BLOCK
        (folder / "profile.json").write_text(json.dumps(data), encoding="utf-8")
        reviewed = (folder / "catalogue.json").read_bytes()
        done = strata("profile", "build", "--profile", str(folder), "--repo", str(ROOT / "tests" / "fixtures" / "source"))
        self.assertEqual(done.returncode, 0, done.stderr)
        proposed = folder / "catalogue.proposed.json"
        self.assertIn(str(proposed), done.stdout)
        self.assertIn("5 screens", done.stdout)
        self.assertIn("2 endpoints", done.stdout)
        self.assertEqual([s["id"] for s in json.loads(proposed.read_text(encoding="utf-8"))["screens"]][:2],
                         ["app", "MyUsage"])
        self.assertEqual((folder / "catalogue.json").read_bytes(), reviewed)

    def test_profile_build_refusals_exit_2(self):
        done = strata("profile", "build", "--profile", str(SAMPLE), "--repo", str(ROOT / "tests" / "fixtures" / "source"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("source.registry_file", done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertFalse((SAMPLE / "catalogue.proposed.json").exists())
        missing = strata("profile", "build", "--profile", str(SAMPLE), "--repo", str(ROOT / "no-such-folder"))
        self.assertEqual(missing.returncode, 2)
        self.assertNotIn("Traceback", missing.stderr)


if __name__ == "__main__":
    unittest.main()
