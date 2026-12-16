import dataclasses
import json
import random
import shutil
import tempfile
import unittest
from pathlib import Path

from strata import device as device_module, prepare, runner
from strata.errors import Refused
from tests.fakes import FakeDevice
from tests.test_device import phone_answers
from tests.test_prepare import (ADB, APP_PID, PACKAGE, PROFILE, PS, SAMPLE, FakeRun, environment_text, listing,
                                log_line, request)

PLANS = Path(__file__).parent / "fixtures" / "plans"
RECENT = "logcat -d -t 2000"
DESIGNED = ("profile", "device", "package", "screens", "recipes", "plan", "events", "seed", "max_minutes", "dry_run",
            "detach", "json", "yes", "allow_production_backend", "skip_refused", "no_captures", "runs",
            "from_request", "replay")


class RunnerCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.profile_folder = self.tmp / "profile"
        self.profile_folder.mkdir()
        (self.profile_folder / "profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        shutil.copy(SAMPLE / "catalogue.json", self.profile_folder / "catalogue.json")
        (self.profile_folder / "plans").mkdir()
        shutil.copy(PLANS / "two-tests.json", self.profile_folder / "plans" / "two-tests.json")
        self.runs = self.tmp / "runs"
        self.locks = self.tmp / "locks"
        self.consent = self.tmp / "consent"
        self.journal = self.tmp / "journal"
        self.out, self.err = [], []
        answers = phone_answers()
        answers[prepare.ENV_COMMAND] = environment_text()
        self.device = FakeDevice(answers=answers)
        self.fake_run = FakeRun()

    def recent(self, *urls):
        lines = "\n".join(log_line(50 + n, APP_PID, request(url)) for n, url in enumerate(urls))
        self.device.answers.update({RECENT: lines, PS: "PID RSS NAME\n%d 1000 %s" % (APP_PID, PACKAGE)})

    def options(self, **changes):
        changes.setdefault("profile", str(self.profile_folder))
        changes.setdefault("runs", str(self.runs))
        return runner.Options(**changes)

    def env(self, run=None, **changes):
        changes.setdefault("adb_path", ADB)
        changes.setdefault("run", run or self.fake_run)
        changes.setdefault("make_device", lambda path, serial: self.device)
        changes.setdefault("journal_folder", self.journal)
        changes.setdefault("lock_folder", self.locks)
        changes.setdefault("consent_folder", self.consent)
        changes.setdefault("interactive", False)
        changes.setdefault("write", self.out.append)
        changes.setdefault("write_error", self.err.append)
        changes.setdefault("rng", random.Random(5))
        return runner.Env(**changes)


class TestsForTest(RunnerCase):
    def test_grid_tests_come_from_the_screens_and_recipes(self):
        options = self.options(screens=("Home",), recipes=("taps", "sweep"), seed=7)
        _, catalogue, meta, tests = runner.tests_for(options, self.env())
        self.assertEqual([t["id"] for t in tests], ["t1", "t2"])
        self.assertEqual([t["seed"] for t in tests], [7, 7])
        self.assertEqual(meta["name"], None)
        self.assertEqual(meta["maxMinutes"], None)
        self.assertTrue(catalogue)

    def test_a_plan_file_gives_its_tests_and_its_time_limit_and_the_flag_wins(self):
        _, _, meta, tests = runner.tests_for(self.options(plan="two-tests"), self.env())
        self.assertEqual((meta["name"], meta["maxMinutes"]), ("checkout", 30))
        self.assertEqual([t["screen"]["id"] for t in tests], ["MyUsage", "PayBill"])
        _, _, meta, _ = runner.tests_for(self.options(plan="two-tests", max_minutes=3), self.env())
        self.assertEqual(meta["maxMinutes"], 3)

    def test_a_plan_with_screen_recipe_events_or_seed_flags_is_refused(self):
        for name, value in (("screens", ("Home",)), ("recipes", ("taps",)), ("events", 100), ("seed", 0)):
            with self.subTest(name):
                options = self.options(plan="two-tests", **{name: value})
                with self.assertRaises(Refused) as caught:
                    runner.tests_for(options, self.env())
                self.assertIn("--plan takes its screens, recipes, events and seeds from the file", str(caught.exception))
                self.assertEqual(caught.exception.exit_code, 2)

    def test_no_screen_or_no_recipe_is_refused(self):
        for name, options in (("none", self.options()), ("no recipe", self.options(screens=("Home",))),
                              ("no screen", self.options(recipes=("taps",)))):
            with self.subTest(name):
                with self.assertRaises(Refused) as caught:
                    runner.tests_for(options, self.env())
                self.assertIn("Give at least one --screen and one --recipe", str(caught.exception))

    def test_a_bad_time_limit_is_refused(self):
        for value in (0, -1, float("nan"), True):
            with self.subTest(repr(value)):
                options = self.options(screens=("Home",), recipes=("taps",), max_minutes=value)
                with self.assertRaises(Refused) as caught:
                    runner.tests_for(options, self.env())
                self.assertTrue(str(caught.exception).startswith("--max-minutes must be a number above 0"))


class DryRunTest(RunnerCase):
    def test_dry_run_prints_the_estimate_refusals_skipped_and_notes_and_changes_nothing(self):
        self.recent("https://mab.etisalat.com.eg/x")
        options = self.options(screens=("Home",), recipes=("taps", "sweep"), seed=1, dry_run=True,
                               allow_production_backend=True)
        outcome = runner.dry_run(options, self.env())
        self.assertEqual(outcome, runner.Outcome(0, None, None))
        text = "".join(self.out)
        self.assertEqual(self.err, [])
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("Dry run: 1 tests, about "), lines[0])
        self.assertIn("s (events × pace + bursts × boundary + open)", lines[0])
        self.assertEqual(lines[1].split("  ")[0], "t2 Home · sweep")
        self.assertIn("seed 1", lines[1])
        self.assertIn("Refused t1 (taps): not run: not allowed on this backend", lines)
        self.assertIn("Backend (a guess from recent log lines): production", lines)
        self.assertEqual(lines[-1], "Backend (a guess from recent log lines): production")
        reads = ["getprop", "wm size", "wm density", "dumpsys battery", "pm list features", "pm list packages",
                 "dumpsys package " + PACKAGE, device_module.LAUNCHER_QUERY.format(PACKAGE), prepare.ENV_COMMAND]
        self.assertEqual(self.device.log, reads + [PS, RECENT])  # an allowlist: reads only, nothing is changed
        for folder in (self.runs, self.locks, self.consent, self.journal):
            self.assertFalse(folder.exists(), folder)

    def test_dry_run_under_json_is_one_object(self):
        self.recent("https://stg.etisalat.eg/a")
        options = self.options(screens=("Home",), recipes=("taps",), seed=1, dry_run=True, json=True)
        outcome = runner.dry_run(options, self.env())
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(len(self.out), 1)
        self.assertTrue(self.out[0].endswith("\n"))
        data = json.loads(self.out[0])
        self.assertEqual(data["type"], "dry-run")
        self.assertEqual(sorted(data), sorted(["type", "tests", "refused", "skipped", "estimate", "captureNotes",
                                               "backend", "device", "app"]))
        self.assertEqual(data["backend"]["class"], "test")
        self.assertEqual(data["app"]["package"], PACKAGE)
        self.assertEqual(self.err, [])

    def test_dry_run_with_no_captures_says_reduced_evidence(self):
        self.recent("https://stg.etisalat.eg/a")
        options = self.options(screens=("Home",), recipes=("bigtext",), seed=1, dry_run=True, no_captures=True)
        runner.dry_run(options, self.env())
        self.assertIn("reduced evidence", "".join(self.out))

    def test_a_refusal_prints_one_json_line_or_one_error_line(self):
        for name, run in (("unusable", FakeRun(listing("devices-unusable.txt"))), ("none", FakeRun(
                "List of devices attached\n\n"))):
            with self.subTest(name, mode="json"):
                self.out.clear()
                self.err.clear()
                options = self.options(screens=("Home",), recipes=("taps",), seed=1, dry_run=True, json=True)
                outcome = runner.dry_run(options, self.env(run=run))
                self.assertEqual(outcome, runner.Outcome(2, None, None))
                self.assertEqual(len(self.out), 1)
                data = json.loads(self.out[0])
                self.assertEqual((data["type"], data["status"], data["exitCode"]), ("run-ended", "refused", 2))
                self.assertIn("No device is connected", data["reason"])
                self.assertEqual(self.err, [])
            with self.subTest(name, mode="text"):
                self.out.clear()
                self.err.clear()
                options = self.options(screens=("Home",), recipes=("taps",), seed=1, dry_run=True)
                outcome = runner.dry_run(options, self.env(run=run))
                self.assertEqual(outcome.exit_code, 2)
                self.assertEqual(self.out, [])
                self.assertEqual(len(self.err), 1)
                self.assertTrue(self.err[0].startswith("strata: ") and self.err[0].endswith("\n"))
                self.assertIn("No device is connected", self.err[0])

    def test_refusal_uses_the_exit_code_of_the_error(self):
        outcome = runner.refusal(self.options(json=True), self.env(), Refused("x"))
        self.assertEqual(outcome.exit_code, 2)
        outcome = runner.refusal(self.options(), self.env(), prepare.NotRestored("left over"))
        self.assertEqual(outcome, runner.Outcome(4, None, None))
        self.assertEqual(self.err[-1], "strata: left over\n")


class RequestTest(RunnerCase):
    def full(self):
        values = dict(profile="shop", device="emulator-5554", package=PACKAGE, screens=("Home", "PayBill"),
                      recipes=("taps", "sweep"), plan="checkout", events=120, seed=9, max_minutes=2.5,
                      dry_run=True, detach=True, json=True, yes=True, allow_production_backend=True,
                      skip_refused=True, no_captures=True, runs="out", from_request="/x/y",
                      replay={"target": "F-0001", "run": "r1", "untilFirst": True})
        self.assertEqual(sorted(values), sorted(DESIGNED))
        return runner.Options(**values)

    def test_the_request_round_trips_the_options_and_the_tests(self):
        options = self.full()
        _, _, _, tests = runner.tests_for(self.options(screens=("Home", "PayBill"), recipes=("taps", "sweep")),
                                          self.env())
        self.assertEqual(len({t["seed"] for t in tests}), len(tests))
        data = runner.options_to_request(options, tests)
        self.assertEqual(data["schema"], "strata/1")
        self.assertEqual(sorted(data["options"]), sorted(DESIGNED))
        self.assertEqual(data["options"]["screens"], ["Home", "PayBill"])
        again, back = runner.options_from_request(json.loads(json.dumps(data)))
        self.assertEqual(again, options)
        self.assertEqual(back, tests)
        self.assertNotIn("tests", runner.options_to_request(options))
        self.assertEqual(runner.options_from_request(runner.options_to_request(runner.Options())),
                         (runner.Options(), None))

    def test_a_missing_option_takes_its_default(self):
        options, tests = runner.options_from_request({"schema": "strata/1", "options": {"yes": True}})
        self.assertEqual(options, dataclasses.replace(runner.Options(), yes=True))
        self.assertIsNone(tests)

    def test_a_bad_request_is_refused_naming_the_file(self):
        good = {"schema": "strata/1", "options": {}}
        bad = [
            ("a list", []),
            ("another schema", {"schema": "strata/2", "options": {}}),
            ("no options", {"schema": "strata/1"}),
            ("an unknown option", {"schema": "strata/1", "options": {"dry_runs": True}}),
            ("a text flag", {"schema": "strata/1", "options": {"yes": "true"}}),
            ("a text for screens", {"schema": "strata/1", "options": {"screens": "home"}}),
            ("a bool seed", {"schema": "strata/1", "options": {"seed": True}}),
            ("a text events", {"schema": "strata/1", "options": {"events": "5"}}),
            ("a bool minutes", {"schema": "strata/1", "options": {"max_minutes": True}}),
            ("a number profile", {"schema": "strata/1", "options": {"profile": 3}}),
            ("a list replay", {"schema": "strata/1", "options": {"replay": []}}),
            ("tests as an object", dict(good, tests={})),
        ]
        for name, data in bad:
            with self.subTest(name):
                with self.assertRaises(Refused) as caught:
                    runner.options_from_request(data, where="/runs/r1/request.json")
                self.assertIn("/runs/r1/request.json", str(caught.exception))
                self.assertEqual(caught.exception.exit_code, 2)
        with self.assertRaises(Refused) as caught:
            runner.options_from_request(bad[3][1])
        self.assertIn('Did you mean "dry_run"?', str(caught.exception))
        self.assertIn("request.json", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
