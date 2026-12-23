import dataclasses
import datetime
import json
import os
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata import (device as device_module, engine, events, history, manifests, observe, plan, prepare, report,
                    results, runfolder)
from strata import runner
from strata.observe import BACKEND_CHANGED
from strata.errors import home_as_tilde, Refused
from strata.detectors import Detection
from strata.logline import CLOCK_COMMAND
from strata.journal import Journal
from strata.lock import DeviceLock
from tests.fakes import FakeDevice, FakeStream
from tests.test_bursts import FRONT, GUARD, LOCK, MAIN_FRONT, WRITTEN, Device as BurstDevice, read as read_screen
from tests.test_device import phone_answers
from tests.test_observe import crash
from tests.test_prepare import (ADB, APP_PID, CLOCK_NOW, PACKAGE, PROFILE, PS, SAMPLE, Clock, FakeRun,
                                environment_text, inline, listing, log_line, request)

PLANS = Path(__file__).parent / "fixtures" / "plans"
RECENT = "logcat -d -t 2000"
DESIGNED = ("profile", "device", "package", "screens", "recipes", "plan", "events", "seed", "max_minutes", "dry_run",
            "detach", "json", "yes", "allow_production_backend", "allow_production_taps", "skip_refused", "no_captures",
            "runs", "from_request", "replay")


def spawn(target):
    """Runs a log reader until it has read what there is; what stops Monkey after a cut would go on until the burst ends."""
    if "CutWatch" not in target.__qualname__:
        inline(target)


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
                      allow_production_taps=True, skip_refused=True, no_captures=True, runs="out",
                      from_request="/x/y",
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
            ("a list", [], None),
            ("another schema", {"schema": "strata/2", "options": {}}, "schema"),
            ("no options", {"schema": "strata/1"}, "options"),
            ("an unknown option", {"schema": "strata/1", "options": {"dry_runs": True}}, "dry_runs"),
            ("a text flag", {"schema": "strata/1", "options": {"yes": "true"}}, "yes"),
            ("a text taps flag", {"schema": "strata/1", "options": {"allow_production_taps": "true"}},
             "allow_production_taps"),
            ("a text for screens", {"schema": "strata/1", "options": {"screens": "home"}}, "screens"),
            ("a number among the screens", {"schema": "strata/1", "options": {"screens": ["Home", 1]}}, "screens"),
            ("a number among the recipes", {"schema": "strata/1", "options": {"recipes": ["taps", 1]}}, "recipes"),
            ("a bool seed", {"schema": "strata/1", "options": {"seed": True}}, "seed"),
            ("a text events", {"schema": "strata/1", "options": {"events": "5"}}, "events"),
            ("a bool minutes", {"schema": "strata/1", "options": {"max_minutes": True}}, "max_minutes"),
            ("a number profile", {"schema": "strata/1", "options": {"profile": 3}}, "profile"),
            ("a list replay", {"schema": "strata/1", "options": {"replay": []}}, "replay"),
            ("no runs folder", {"schema": "strata/1", "options": {"runs": None}}, "runs"),
            ("tests as an object", dict(good, tests={}), "tests"),
        ]
        for name, data, key in bad:
            with self.subTest(name):
                with self.assertRaises(Refused) as caught:
                    runner.options_from_request(data, where="/runs/r1/request.json")
                self.assertIn("/runs/r1/request.json", str(caught.exception))
                if key:
                    self.assertIn(key, str(caught.exception))
                self.assertEqual(caught.exception.exit_code, 2)
        with self.assertRaises(Refused) as caught:
            runner.options_from_request(bad[3][1])
        self.assertIn('Did you mean "dry_run"?', str(caught.exception))
        self.assertIn("request.json", str(caught.exception))

    def test_an_unknown_request_key_is_shown_safely_and_cut(self):
        for name, key in (("long", "x" * 200), ("control characters", "a\nb\x1b[31m")):
            with self.subTest(name):
                with self.assertRaises(Refused) as caught:
                    runner.options_from_request({"schema": "strata/1", "options": {key: True}})
                message = str(caught.exception)
                self.assertNotIn("x" * 61, message)
                self.assertNotIn("\n", message)
                self.assertNotIn("\x1b", message)
                self.assertIn("is not an option", message)

    def test_a_request_without_a_runs_folder_never_reaches_a_run(self):
        self.assertEqual(runner.Options().runs, "strata-runs")
        options, _ = runner.options_from_request({"schema": "strata/1", "options": {}})
        self.assertEqual(options.runs, "strata-runs")


class GivenTestsTest(RunnerCase):
    def bad_recipe_tests(self):
        _, _, _, tests = runner.tests_for(self.options(screens=("Home",), recipes=("taps",), seed=1), self.env())
        broken = dict(tests[0], recipe={})
        return {"empty": [], "a recipe with no keys": [broken],
                "a recipe without stressors": [dict(tests[0], recipe={k: v for k, v in tests[0]["recipe"].items()
                                                                      if k != "stressors"})],
                "a recipe without burst": [dict(tests[0], recipe={k: v for k, v in tests[0]["recipe"].items()
                                                                  if k != "burst"})],
                "a recipe without throttleMs": [dict(tests[0], recipe={k: v for k, v in tests[0]["recipe"].items()
                                                                       if k != "throttleMs"})]}

    def test_dry_run_with_given_tests_refuses_bad_tests(self):
        for name, tests in self.bad_recipe_tests().items():
            with self.subTest(name):
                self.out.clear()
                self.err.clear()
                outcome = runner.dry_run(self.options(dry_run=True), self.env(), tests=tests)
                self.assertEqual(outcome, runner.Outcome(2, None, None))
                self.assertEqual(self.fake_run.calls, [])
                self.assertEqual(self.device.log, [])
                self.assertEqual(self.out, [])
                self.assertTrue(self.err[0].startswith("strata: "))

    def test_run_with_given_tests_refuses_a_recipe_with_missing_keys_before_anything_is_written(self):
        for name, tests in self.bad_recipe_tests().items():
            with self.subTest(name):
                outcome = runner.run(self.options(), self.env(), tests=tests)
                self.assertEqual(outcome, runner.Outcome(2, None, None))
                self.assertEqual(self.fake_run.calls, [])
                self.assertFalse(self.runs.exists())

    def test_the_device_is_opened_with_the_capture_setting_of_the_options(self):
        self.recent("https://stg.etisalat.eg/a")
        real = prepare.open_device
        for no_captures in (False, True):
            with self.subTest(no_captures=no_captures):
                with mock.patch.object(prepare, "open_device", wraps=real) as spy:
                    runner.dry_run(self.options(screens=("Home",), recipes=("taps",), seed=1, no_captures=no_captures),
                                   self.env())
                self.assertIs(spy.call_args.kwargs["captures_off"], no_captures)


EMULATOR = "List of devices attached\nemulator-5554\tdevice product:sdk_gphone model:sdk transport_id:1\n"
EMULATOR_SERIAL = "emulator-5554"
STAGING = "https://stg.etisalat.eg/api/profile"
PRODUCTION = "https://mab.etisalat.com.eg/rest/account"
FORCE_STOP = "am force-stop " + PACKAGE
LATER = "17:08:55.000"


class RunDevice(BurstDevice):
    """An emulator that runs real bursts. The first log stream (the cold start's) gives `cold_lines`, the first one
    after the device time was read for the second time (the observer's, per test) gives `test_lines`."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cold_lines, self.test_lines = [], []
        self.date_reads = 0
        self.on(CLOCK_COMMAND, self._read_date)

    def _read_date(self):
        self.date_reads += 1

    def stream(self, command):
        self.log.append("stream " + command)
        lines = []
        if self.date_reads == 1:
            lines, self.cold_lines = self.cold_lines, []
        elif self.date_reads >= 2:
            lines, self.test_lines = self.test_lines, []
        return FakeStream(lines)


class FakeSignals:
    """A `signal` module that records what is installed."""
    SIGINT = 2
    SIG_DFL = 0

    def __init__(self, fail=None):
        self.handlers = {self.SIGINT: "old"}
        self.calls = []
        self.fail = fail

    def getsignal(self, number):
        return self.handlers[number]

    def signal(self, number, handler):
        if self.fail:
            raise self.fail
        self.calls.append((number, handler))
        self.handlers[number] = handler


class RunCase(RunnerCase):
    """A run on an emulator: the real engine, the real observer and recorder; `run_test` is faked unless a test says."""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.fake_run = FakeRun(EMULATOR)
        answers = phone_answers()
        answers.update({
            prepare.ENV_COMMAND: environment_text(), CLOCK_COMMAND: CLOCK_NOW, FRONT: MAIN_FRONT,
            LOCK: read_screen("window-unlocked.txt"), GUARD: (WRITTEN / "guard" / "guard-before.txt").read_text(
                encoding="utf-8"),
            PS: "PID RSS NAME\n%d 150000 %s" % (APP_PID, PACKAGE), events.AREA_COMMAND: "Physical size: 1080x2400\n---strata---\n"})
        self.device = RunDevice(answers=answers, settings={"system screen_off_timeout": "60000"})
        self.device.cold_lines = [log_line(50, APP_PID, request(STAGING))]

    def env(self, run=None, **changes):
        changes.setdefault("clock", self.clock.clock)
        changes.setdefault("sleep", self.clock.sleep)
        changes.setdefault("spawn", spawn)
        changes.setdefault("install_interrupts", False)
        return super().env(run, **changes)

    def run_options(self, **changes):
        changes.setdefault("screens", ("Home",))
        changes.setdefault("recipes", ("taps",))
        changes.setdefault("seed", 7)
        changes.setdefault("events", 100)
        return self.options(**changes)

    def cold(self, *lines):
        """The log lines the next cold start reads (and a device whose clock has not been read yet)."""
        self.device.cold_lines = list(lines)
        self.device.date_reads = 0

    def fake_test(self, state="passed", reason=None, during=None, raises=None):
        """A `run_test` that emits like the real one and returns a blank result with its bursts filled."""
        def run_test(session, test):
            session.runlog.emit("test-started", test=test["id"], screen=test["screen"]["id"],
                                recipe=test["recipe"]["name"])
            session.runlog.emit("burst", test=test["id"], burst=1, seed=test["seed"], events=test["events"],
                                eventsFile="bursts/b001.mks", injected=test["events"], rssMb=None)
            if during:
                during(session, test)
            if raises:
                raise raises
            result = engine.blank_result(test, state, reason)
            result["bursts"] = [{"n": 1, "seed": test["seed"], "events": test["events"]}]
            session.runlog.emit("test-ended", test=test["id"], state=state, reason=reason)
            return result
        return run_test

    def results_of(self, outcome):
        return json.loads((outcome.folder / "results.json").read_text(encoding="utf-8"))

    def event_types(self, outcome):
        text = (outcome.folder / "events.ndjson").read_text(encoding="utf-8")
        return [json.loads(row) for row in text.splitlines()]

    def locks_left(self):
        return list(self.locks.glob("*.lock")) if self.locks.exists() else []


class RunTest(RunCase):
    # -- before the device ----------------------------------------------------------------------

    def test_a_bad_plan_in_the_foreground_exits_2_and_writes_nothing(self):
        options = self.run_options(recipes=("nosuch",))
        outcome = runner.run(options, self.env())
        self.assertEqual(outcome, runner.Outcome(2, None, None))
        self.assertFalse(self.runs.exists())
        self.assertEqual(self.fake_run.calls, [])
        self.assertEqual(len(self.err), 1)
        self.assertTrue(self.err[0].startswith("strata: "))

    def test_a_bad_test_list_in_a_detached_child_writes_a_refused_results(self):
        run_id, folder = runfolder.new_run(self.runs, datetime.datetime(2026, 12, 16, 10, 0, 0))
        options = self.run_options(from_request=str(folder), json=True)
        _, _, _, tests = runner.tests_for(self.run_options(), self.env())
        tests[0]["seed"] = "7"
        runfolder.write_json(folder / runfolder.REQUEST, runner.options_to_request(options, tests))
        outcome = runner.run(options, self.env(), tests=tests)
        self.assertEqual(outcome, runner.Outcome(2, run_id, folder))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["runId"]), ("refused", 2, run_id))
        self.assertIn("seed", data["reason"])
        self.assertEqual(self.fake_run.calls, [])
        self.assertEqual(self.event_types(outcome)[-1]["type"], "run-ended")
        self.assertEqual(self.event_types(outcome)[-1]["status"], "refused")
        self.assertIsNone(runfolder.read_pid(folder))  # F3: results are written, the pid file is gone
        self.assertTrue((folder / "report.html").exists())
        self.assertEqual(self.locks_left(), [])

    def test_the_pid_stays_when_the_final_results_are_not_saved(self):
        """F3 R1/R3"""
        with mock.patch.object(runner, "_save"):
            outcome = runner.run(self.run_options(screens=("app",)), self.env())
        self.assertFalse(runfolder.results_final(outcome.folder))
        self.assertEqual(runfolder.read_pid(outcome.folder), os.getpid())

    def test_given_tests_skip_the_plan_loader_but_not_its_checks(self):
        _, _, _, tests = runner.tests_for(self.run_options(), self.env())
        bad = [dict(tests[0], seed=None)]
        boom = AssertionError("the plan loader must not run")
        with mock.patch.object(plan, "load_plan", side_effect=boom), mock.patch.object(plan, "grid", side_effect=boom):
            outcome = runner.run(self.run_options(), self.env(), tests=bad)
            self.assertEqual(outcome, runner.Outcome(2, None, None))
            self.assertEqual(self.fake_run.calls, [])
            self.device.cold_lines = [log_line(50, APP_PID, request(STAGING))]
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()), tests=tests)
        self.assertEqual(outcome.exit_code, 0)

    # -- one run, end to end --------------------------------------------------------------------

    def test_one_test_end_to_end_on_a_fake_device(self):
        self.device.test_lines = crash(LATER, pid=APP_PID)
        profile = json.loads((self.profile_folder / "profile.json").read_text(encoding="utf-8"))
        profile["app_frame_prefixes"] = ["com.etisalat."]
        (self.profile_folder / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
        options = self.run_options(screens=("app",))
        outcome = runner.run(options, self.env())
        self.assertEqual(outcome.exit_code, 1)
        folder = outcome.folder
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["restored"]), ("completed", 1, True))
        self.assertEqual(len(data["findings"]), 1)
        finding = data["findings"][0]
        self.assertEqual(finding["history"]["state"], "new")
        self.assertEqual(data["tests"][0]["state"], "found")
        self.assertEqual(data["tests"][0]["findingIds"], [finding["id"]])
        self.assertIn(finding["signature"], (folder / "report.html").read_text(encoding="utf-8"))
        index = json.loads((self.runs / "index.json").read_text(encoding="utf-8"))
        self.assertEqual([r["runId"] for r in index["runs"]], [outcome.run_id])
        self.assertTrue((folder / "tests" / "t1" / "manifest.json").exists())
        self.assertTrue((folder / "tests" / "t1" / "bursts" / "b001.mks").exists())
        self.assertIsNone(runfolder.read_pid(folder))  # F3: results are written, the pid file is gone
        again, given = runner.options_from_request(json.loads((folder / "request.json").read_text(encoding="utf-8")))
        self.assertEqual(again, options)
        self.assertEqual([t["id"] for t in given], ["t1"])
        self.assertEqual(data["backend"]["class"], "test")
        self.assertEqual(data["backend"]["evidence"], [{"host": "stg.etisalat.eg", "kind": "test", "calls": 1}])
        self.assertEqual(self.locks_left(), [])
        self.assertTrue(any(line.startswith("Report: ") for line in self.out))
        self.assertEqual(self.err, [])

    def test_a_tap_recipe_on_a_production_backend_is_refused_with_exit_2(self):
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        outcome = runner.run(self.run_options(), self.env())
        self.assertEqual(outcome.exit_code, 2)
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"]), ("refused", 2))
        self.assertEqual(data["backend"]["class"], "production")
        self.assertEqual(data["backend"]["evidence"], [{"host": "mab.etisalat.com.eg", "kind": "production", "calls": 1}])
        last = self.event_types(outcome)[-1]
        self.assertEqual((last["type"], last["status"], last["exitCode"]), ("run-ended", "refused", 2))
        self.assertFalse([c for c in self.device.log if c.startswith("monkey")])
        self.assertEqual(self.locks_left(), [])
        self.assertTrue(any("strata: " in line for line in self.err))
        self.assertIn("--allow-production-taps", data["reason"])
        self.assertTrue((outcome.folder / "report.html").exists())
        self.assertEqual(Journal(self.device, EMULATOR_SERIAL, self.journal).pending(), [])

    def ready_profile(self):
        path = self.profile_folder / "profile.json"
        profile = json.loads(path.read_text(encoding="utf-8"))
        profile.update({"blocked_screens": ["com.shop.PayActivity"], "login_activities": ["com.shop.LoginActivity"]})
        path.write_text(json.dumps(profile), encoding="utf-8")

    def test_a_tap_recipe_on_production_runs_with_both_flags(self):
        self.ready_profile()
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        options = self.run_options(allow_production_backend=True, allow_production_taps=True)
        outcome = runner.run(options, self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(data["acknowledged"], "--allow-production-backend --allow-production-taps")
        self.assertEqual(data["tests"][0]["state"], "passed")
        self.assertIn("taps were sent", (outcome.folder / "report.html").read_text(encoding="utf-8"))

    def test_a_tap_recipe_on_production_with_both_flags_needs_the_profile_lists(self):
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        options = self.run_options(allow_production_backend=True, allow_production_taps=True)
        outcome = runner.run(options, self.env(run_test=self.fake_test()))
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("blocked_screens", self.results_of(outcome)["reason"])
        self.assertFalse([c for c in self.device.log if c.startswith("monkey")])

    def test_yes_and_json_never_stand_in_for_the_taps_flag(self):
        self.ready_profile()
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        options = self.run_options(allow_production_backend=True, yes=True, json=True)
        outcome = runner.run(options, self.env(run_test=self.fake_test()))
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("--allow-production-taps", self.results_of(outcome)["reason"])

    def test_a_taps_flag_without_the_backend_flag_is_refused(self):
        self.ready_profile()
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        outcome = runner.run(self.run_options(allow_production_taps=True), self.env(run_test=self.fake_test()))
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("--allow-production-backend", self.results_of(outcome)["reason"])

    def switched_run(self, profile_without=None, recipes=("taps", "sweep"), screens=("Home", "PayBill"), **flags):
        """A run that starts on test; t1 ends because the backend turned to production; t2 and t3 come after."""
        self.ready_profile()
        if profile_without:
            path = self.profile_folder / "profile.json"
            profile = json.loads(path.read_text(encoding="utf-8"))
            del profile[profile_without]
            path.write_text(json.dumps(profile), encoding="utf-8")
        self.device.cold_lines = [log_line(50, APP_PID, request(STAGING))]
        switch = self.fake_test(state="aborted", reason="%s: mab.etisalat.com.eg" % BACKEND_CHANGED)
        passed = self.fake_test()

        def run_test(session, test):
            if test["id"] != "t1":
                return passed(session, test)
            result = switch(session, test)
            result["signal"] = "backend"
            return result
        options = self.run_options(screens=screens, recipes=recipes, **flags)
        outcome = runner.run(options, self.env(run_test=run_test))
        return outcome, self.results_of(outcome), (outcome.folder / "report.html").read_text(encoding="utf-8")

    def test_the_session_gets_the_catalogue(self):
        self.ready_profile()
        seen = []
        outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test(during=lambda session, test: seen.append(session.catalogue))))
        self.assertEqual(outcome.exit_code, 0)
        self.assertTrue(seen and seen[0])
        self.assertIn("Home", [entry.get("id") for entry in seen[0]])

    def test_a_switch_to_production_that_keeps_tap_tests_records_the_taps_opt_in(self):
        _, data, page = self.switched_run(allow_production_backend=True, allow_production_taps=True)
        self.assertEqual(data["backend"]["class"], "test")
        self.assertEqual(data["tests"][1]["state"], "passed")
        self.assertEqual(data["acknowledged"], "--allow-production-backend --allow-production-taps")
        self.assertIn("taps were sent", page)

    def test_a_switch_with_only_the_backend_flag_drops_tap_tests_and_records_no_taps(self):
        _, data, page = self.switched_run(allow_production_backend=True)
        self.assertNotIn("taps", data.get("acknowledged", ""))
        self.assertNotIn("taps were sent", page)
        self.assertEqual({t["id"]: t["state"] for t in data["tests"] if t["recipe"]["name"] == "taps"}["t3"], "notrun")

    def test_a_switch_with_both_flags_but_no_login_activities_drops_the_later_tap_tests(self):
        _, data, _ = self.switched_run(profile_without="login_activities", allow_production_backend=True,
                                       allow_production_taps=True)
        self.assertEqual([t["state"] for t in data["tests"] if t["recipe"]["name"] == "taps"][1:], ["notrun"])
        self.assertEqual(data["acknowledged"], "--allow-production-backend --allow-production-taps")

    def test_a_backend_change_found_only_at_the_end_of_the_run_records_the_opt_in(self):
        change = [{"kind": "backend", "class": "production", "host": "mab.etisalat.com.eg"}]
        cases = (("both flags", dict(allow_production_backend=True, allow_production_taps=True),
                  "--allow-production-backend --allow-production-taps", "taps were sent"),
                 ("backend flag only", dict(allow_production_backend=True), "--allow-production-backend", None),
                 ("no flag", {}, None, None))
        for name, flags, expected, line in cases:
            with self.subTest(name):
                self.ready_profile()
                self.device.cold_lines = [log_line(50, APP_PID, request(STAGING))]
                with mock.patch.object(observe.Observer, "end_run", return_value=change):
                    outcome = runner.run(self.run_options(recipes=("taps",), **flags),
                                         self.env(run_test=self.fake_test()))
                data = self.results_of(outcome)
                page = (outcome.folder / "report.html").read_text(encoding="utf-8")
                self.assertEqual(data.get("acknowledged"), expected)
                self.assertEqual("taps were sent" in page, line is not None)

    def test_a_backend_change_at_the_end_with_no_tap_test_run_records_no_taps(self):
        change = [{"kind": "backend", "class": "production", "host": "mab.etisalat.com.eg"}]
        self.ready_profile()
        self.device.cold_lines = [log_line(50, APP_PID, request(STAGING))]
        with mock.patch.object(observe.Observer, "end_run", return_value=change):
            outcome = runner.run(self.run_options(recipes=("sweep",), allow_production_backend=True,
                                                  allow_production_taps=True), self.env(run_test=self.fake_test()))
        self.assertEqual(self.results_of(outcome).get("acknowledged"), "--allow-production-backend")
        page = (outcome.folder / "report.html").read_text(encoding="utf-8")
        self.assertNotIn("taps were sent", page)
        self.assertIn("mab.etisalat.com.eg", page)

    def test_a_tap_test_cut_off_and_a_backend_change_at_the_end_still_records_the_taps(self):
        """R14: `run_plan` fails after a tap test started; the end of the run finds the backend change."""
        change = [{"kind": "backend", "class": "production", "host": "mab.etisalat.com.eg"}]
        self.ready_profile()
        self.device.cold_lines = [log_line(50, APP_PID, request(STAGING))]

        def cut(session, tests, *args, **kwargs):
            test = tests[0]
            session.runlog.emit("test-started", test=test["id"], screen=test["screen"]["id"],
                                recipe=test["recipe"]["name"])
            raise RuntimeError("boom")
        options = self.run_options(allow_production_backend=True, allow_production_taps=True)
        with mock.patch.object(engine, "run_plan", cut), \
                mock.patch.object(observe.Observer, "end_run", return_value=change):
            outcome = runner.run(options, self.env())
        data = self.results_of(outcome)
        self.assertEqual(data["acknowledged"], "--allow-production-backend --allow-production-taps")
        self.assertIn("taps were sent", (outcome.folder / "report.html").read_text(encoding="utf-8"))

    def test_a_tap_test_whose_start_never_reached_the_listeners_still_records_the_taps(self):
        """R17: the run log fails at `test-started` (listeners never see it); the started hook still ran."""
        change = [{"kind": "backend", "class": "production", "host": "mab.etisalat.com.eg"}]
        self.ready_profile()
        self.device.cold_lines = [log_line(50, APP_PID, request(STAGING))]

        def cut(session, tests, *args, **kwargs):
            test = tests[0]
            session.hooks.test_started(test, session.runlog.test_folder(test["id"]))
            raise RuntimeError("the log write failed")
        options = self.run_options(allow_production_backend=True, allow_production_taps=True)
        with mock.patch.object(engine, "run_plan", cut), \
                mock.patch.object(observe.Observer, "end_run", return_value=change):
            outcome = runner.run(options, self.env())
        self.assertNotIn("test-started", [e["type"] for e in self.event_types(outcome)])
        self.assertEqual(self.results_of(outcome)["acknowledged"],
                         "--allow-production-backend --allow-production-taps")

    def test_a_run_refused_for_the_profile_says_no_taps_were_sent(self):
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        options = self.run_options(allow_production_backend=True, allow_production_taps=True)
        outcome = runner.run(options, self.env(run_test=self.fake_test()))
        self.assertEqual(outcome.exit_code, 2)
        self.assertNotIn("taps were sent", (outcome.folder / "report.html").read_text(encoding="utf-8"))
        self.assertNotIn("taps", self.results_of(outcome).get("acknowledged", ""))

    def test_a_tap_test_cut_off_before_its_end_still_records_the_taps(self):
        """`run_plan` fails after a tap test started and before it ended: the run goes to `_ended_early`."""
        for name, error in (("a Strata failure", RuntimeError("boom")), ("a second Ctrl-C", KeyboardInterrupt())):
            with self.subTest(name):
                self.ready_profile()
                self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]

                def cut(session, tests, *args, **kwargs):
                    test = tests[0]
                    session.runlog.emit("test-started", test=test["id"], screen=test["screen"]["id"],
                                        recipe=test["recipe"]["name"])
                    raise error
                options = self.run_options(allow_production_backend=True, allow_production_taps=True)
                with mock.patch.object(engine, "run_plan", cut):
                    outcome = runner.run(options, self.env())
                self.assertNotIn("test-ended", [e["type"] for e in self.event_types(outcome)])
                data = self.results_of(outcome)
                self.assertEqual(data["acknowledged"], "--allow-production-backend --allow-production-taps")
                self.assertIn("taps were sent", (outcome.folder / "report.html").read_text(encoding="utf-8"))

    def test_the_running_results_carry_the_taps_flag_on_the_same_event(self):
        self.ready_profile()
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        seen = []

        def during(session, test):
            path = self.runs
            files = list(path.glob("*/results.json"))
            seen.append(json.loads(files[0].read_text(encoding="utf-8")).get("acknowledged") if files else None)
        options = self.run_options(allow_production_backend=True, allow_production_taps=True)
        runner.run(options, self.env(run_test=self.fake_test(during=during)))
        self.assertEqual(seen, ["--allow-production-backend --allow-production-taps"])

    def test_a_switch_with_only_the_backend_flag_records_the_backend_flag(self):
        _, data, page = self.switched_run(recipes=("sweep",), allow_production_backend=True)
        self.assertEqual(data["acknowledged"], "--allow-production-backend")
        self.assertNotIn("taps were sent", page)

    def test_a_tap_test_that_ends_with_the_switch_records_both_flags(self):
        _, data, page = self.switched_run(recipes=("taps", "sweep"), screens=("Home",),
                                          allow_production_backend=True, allow_production_taps=True)
        self.assertEqual(data["acknowledged"], "--allow-production-backend --allow-production-taps")
        self.assertIn("taps were sent", page)

    def test_a_run_of_no_tap_recipes_with_both_flags_has_no_taps_row(self):
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        options = self.run_options(recipes=("sweep",), allow_production_backend=True, allow_production_taps=True)
        outcome = runner.run(options, self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual(data["acknowledged"], "--allow-production-backend")
        self.assertNotIn("taps were sent", (outcome.folder / "report.html").read_text(encoding="utf-8"))

    def test_a_run_on_test_without_a_switch_records_no_acknowledgement(self):
        self.device.cold_lines = [log_line(50, APP_PID, request(STAGING))]
        options = self.run_options(allow_production_backend=True, allow_production_taps=True)
        outcome = runner.run(options, self.env(run_test=self.fake_test()))
        self.assertNotIn("acknowledged", self.results_of(outcome))

    def test_options_from_request_takes_allow_production_taps_only_as_true(self):
        options, _ = runner.options_from_request({"schema": "strata/1", "options": {"allow_production_taps": True}})
        self.assertIs(options.allow_production_taps, True)
        with self.assertRaises(Refused) as caught:
            runner.options_from_request({"schema": "strata/1", "options": {"allow_production_taps": "true"}})
        self.assertIn("allow_production_taps", str(caught.exception))

    def test_skip_refused_runs_the_rest_and_marks_the_others(self):
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]
        options = self.run_options(recipes=("taps", "sweep"), allow_production_backend=True, skip_refused=True)
        outcome = runner.run(options, self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual({t["id"]: t["state"] for t in data["tests"]}, {"t1": "notrun", "t2": "passed"})
        self.assertEqual(data["tests"][0]["reason"], "not run: not allowed on this backend")
        self.assertEqual(data["acknowledged"], "--allow-production-backend")
        self.assertEqual(data["backend"]["class"], "production")
        self.assertEqual(outcome.exit_code, 3)

    # -- the device -----------------------------------------------------------------------------

    def test_a_live_run_on_the_device_refuses_the_second(self):
        DeviceLock(EMULATOR_SERIAL, "run-x", self.locks, alive=lambda pid: True).acquire()
        outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test(), alive=lambda pid: True))
        self.assertEqual(outcome.exit_code, 2)
        data = self.results_of(outcome)
        self.assertEqual(data["status"], "refused")
        self.assertIn("run-x", data["reason"])
        self.assertIn("run-x", "".join(self.err))
        self.assertNotIn(FORCE_STOP, self.device.log)
        self.assertEqual(len(self.locks_left()), 1)  # the other run's lock is still there

    def leftover(self):
        self.device.settings["system font_scale"] = "1.0"
        journal = Journal(self.device, EMULATOR_SERIAL, self.journal)
        journal.change("font", read="settings get system font_scale", apply="settings put system font_scale 1.5",
                       restore="settings put system font_scale {original}")
        self.device.log.clear()

    def test_leftover_changes_are_restored_before_the_cold_start(self):
        self.leftover()
        outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        self.assertEqual(outcome.exit_code, 0)
        self.assertLess(self.device.log.index("settings put system font_scale 1.0"), self.device.log.index(FORCE_STOP))
        self.assertEqual(self.device.settings["system font_scale"], "1.0")

    def test_leftovers_that_stay_give_exit_4_and_restored_false(self):
        self.leftover()
        self.device.refuse.add("system font_scale")
        outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        self.assertEqual(outcome.exit_code, 4)
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["restored"]), ("refused", 4, False))
        self.assertIn("strata restore", data["reason"])
        self.assertNotIn(FORCE_STOP, self.device.log)
        self.assertEqual(self.locks_left(), [])
        self.assertEqual(self.event_types(outcome)[-1]["exitCode"], 4)

    # -- output and consent ---------------------------------------------------------------------

    def test_json_mode_prints_only_event_lines(self):
        outcome = runner.run(self.run_options(json=True), self.env(run_test=self.fake_test()))
        self.assertEqual(outcome.exit_code, 0)
        parsed = [json.loads(line) for line in "".join(self.out).splitlines()]
        self.assertTrue(all(isinstance(item, dict) and "type" in item for item in parsed))
        self.assertEqual(parsed[0]["type"], "run-started")
        self.assertEqual(parsed[-1]["type"], "run-ended")
        self.assertEqual(self.err, [])
        self.assertTrue(all(line.endswith("\n") for line in self.out))

    def test_a_real_phone_without_consent_under_json_exits_2_naming_yes(self):
        self.fake_run = FakeRun()  # a phone, not an emulator
        outcome = runner.run(self.run_options(json=True), self.env(run_test=self.fake_test()))
        self.assertEqual(outcome.exit_code, 2)
        data = self.results_of(outcome)
        self.assertEqual(data["status"], "refused")
        self.assertIn("--yes", data["reason"])
        last = json.loads("".join(self.out).splitlines()[-1])
        self.assertEqual((last["type"], last["status"], last["exitCode"]), ("run-ended", "refused", 2))
        self.assertNotIn(FORCE_STOP, self.device.log)
        self.assertFalse(self.consent.exists())
        self.assertEqual(self.locks_left(), [])

    def test_a_detached_child_never_asks(self):
        self.fake_run = FakeRun()
        run_id, folder = runfolder.new_run(self.runs, datetime.datetime(2026, 12, 16, 10, 0, 0))
        options = self.run_options(from_request=str(folder))
        _, _, _, tests = runner.tests_for(options, self.env())
        asked = []

        def ask(question):
            asked.append(question)
            raise AssertionError("a detached child must not ask")

        runfolder.write_json(folder / runfolder.REQUEST, runner.options_to_request(options, tests))
        outcome = runner.run(options, self.env(interactive=True, ask=ask, run_test=self.fake_test()), tests=tests)
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("--yes", self.results_of(outcome)["reason"])
        self.assertEqual(asked, [])

    # -- while it runs --------------------------------------------------------------------------

    def test_results_json_exists_after_the_first_burst(self):
        seen = []

        def during(session, test):
            data = json.loads((session.runlog.folder / "results.json").read_text(encoding="utf-8"))
            seen.append((data["status"], data["startedAt"], data["backend"]["class"]))

        outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test(during=during)))
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "running")
        self.assertRegex(seen[0][1], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertEqual(seen[0][2], "test")
        self.assertEqual(self.results_of(outcome)["status"], "completed")

    def test_the_observer_is_the_first_hook_part_and_the_manifest_writer_the_second(self):
        seen = []
        outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test(
            during=lambda session, test: seen.append(list(session.hooks.parts)))))
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual([type(part) for part in seen[0]], [observe.Observer, manifests.ManifestWriter])

    def test_the_lock_is_released_whatever_happens(self):
        production = [log_line(50, APP_PID, request(PRODUCTION))]
        failing = mock.patch.object(report, "write", side_effect=OSError("disk full"))
        cases = (
            ("refused in run_plan", production, self.fake_test(), None),
            ("run_test raising", None, self.fake_test(raises=RuntimeError("boom")), None),
            ("report.write raising", None, self.fake_test(), failing),
        )
        for name, cold, run_test, patcher in cases:
            with self.subTest(name):
                self.cold(*(cold or [log_line(50, APP_PID, request(STAGING))]))
                if patcher:
                    with patcher as write:
                        outcome = runner.run(self.run_options(), self.env(run_test=run_test))  # nothing escapes run
                    write.assert_called_once()
                    self.assertEqual(outcome.exit_code, 0)
                else:
                    runner.run(self.run_options(), self.env(run_test=run_test))
                self.assertEqual(self.locks_left(), [])

    def test_a_cleanup_step_that_fails_does_not_skip_the_others(self):
        signals = FakeSignals()
        for name, error in (("an error", OSError("cannot delete")), ("an interrupt", KeyboardInterrupt())):
            with self.subTest(name):
                signals.calls.clear()
                for left in self.locks_left():  # the failing release left its lock behind
                    left.unlink()
                self.cold(log_line(50, APP_PID, request(STAGING)))
                env = self.env(run_test=self.fake_test(), signals=signals, install_interrupts=True)
                with mock.patch.object(DeviceLock, "release", side_effect=error):
                    if isinstance(error, KeyboardInterrupt):
                        with self.assertRaises(KeyboardInterrupt):
                            runner.run(self.run_options(), env)
                    else:
                        outcome = runner.run(self.run_options(), env)
                        self.assertEqual(outcome.exit_code, 0)
                self.assertEqual(signals.handlers[signals.SIGINT], "old")  # the handlers were put back anyway
                self.assertEqual(len(signals.calls), 2)
                folder = max(self.runs.glob("20*"))
                self.assertTrue(json.loads((folder / "events.ndjson").read_text(encoding="utf-8").splitlines()[-1]))

    def test_a_refusal_is_written_with_no_results_writer_on_the_recorder(self):
        self.cold(log_line(50, APP_PID, request(PRODUCTION)))
        original = runner._refused
        listeners = []

        def spy(options, env, recording, *args):
            listeners.append([type(item) for item in recording.listeners])
            return original(options, env, recording, *args)

        failing = runner.recorder.Recorder.__init__

        def init(recording, runlog, given=()):
            failing(recording, runlog, given)
            recording.add(self.always_raises)

        with mock.patch.object(runner, "_refused", spy), mock.patch.object(runner.recorder.Recorder, "__init__", init):
            outcome = runner.run(self.run_options(), self.env())
        self.assertEqual(len(listeners), 1)
        self.assertNotIn(runner.results.ResultsWriter, listeners[0])
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"]), ("refused", 2))

    @staticmethod
    def always_raises(record):
        raise RuntimeError("a listener that always fails")

    # -- the handlers ---------------------------------------------------------------------------

    def test_the_interrupt_handlers_are_installed_and_put_back_on_every_path(self):
        production = [log_line(50, APP_PID, request(PRODUCTION))]
        failing = mock.patch.object(report, "write", side_effect=OSError("disk full"))
        for name, cold, patcher in (("success", None, None), ("refused", production, None),
                                    ("report.write raising", None, failing)):
            with self.subTest(name):
                signals = FakeSignals()
                self.cold(*(cold or [log_line(50, APP_PID, request(STAGING))]))
                env = self.env(run_test=self.fake_test(), signals=signals, install_interrupts=True)
                if patcher:
                    with patcher:
                        self.assertEqual(runner.run(self.run_options(), env).exit_code, 0)  # nothing escapes run
                else:
                    runner.run(self.run_options(), env)
                self.assertEqual(len(signals.calls), 2)
                self.assertTrue(callable(signals.calls[0][1]))
                self.assertEqual(signals.calls[1], (signals.SIGINT, "old"))
                self.assertEqual(signals.handlers[signals.SIGINT], "old")

    def test_a_signal_module_that_refuses_handlers_does_not_stop_the_run_or_the_stop_file(self):
        signals = FakeSignals(fail=ValueError("signal only works in main thread"))
        run_test = self.fake_test(during=lambda session, test: runfolder.request_stop(session.runlog.folder))
        outcome = runner.run(self.run_options(recipes=("taps", "sweep")),
                             self.env(run_test=run_test, signals=signals, install_interrupts=True))
        data = self.results_of(outcome)
        self.assertEqual(data["status"], "stopped")
        self.assertEqual([t["state"] for t in data["tests"]], ["passed", "notrun"])
        self.assertEqual(data["tests"][1]["reason"], "not run: stopped")
        self.assertEqual(outcome.exit_code, 3)


class EndOfRunTest(RunCase):
    """7m-3: stops, failures and the end of a run. Whatever happens the journal is restored, the lock released and
    the report written; `results.json` never goes back to `running`."""

    def two_tests(self, **changes):
        return self.run_options(recipes=("taps", "sweep"), **changes)

    def leak(self, test="t1", capture=None):
        detection = Detection("leak", "ab12cd", "static Cache.activity", ["leak"], "12-16 10:10:00.000", 31687, "")
        evidence = {"capture": capture} if capture else None
        return lambda observer: observer.findings.add(detection, test, 1, 1, evidence=evidence)

    def leak_with_event(self, test="t1"):
        """`leak`, and the `finding` event the observer's leak wait writes with it."""
        add = self.leak(test)

        def add_and_say(observer):
            add(observer)
            finding = observer.findings.all()[-1]
            observer.runlog.emit("finding", test=test, burst=1, finding=finding["id"], kind=finding["kind"],
                                 signature=finding["signature"], frame=finding["frame"])
        return add_and_say

    def end_run_adding(self, add):
        """`Observer.end_run` that first adds a finding the way 7n-2's leak analysis does."""
        original = observe.Observer.end_run

        def end_run(observer):
            add(observer)
            return original(observer)
        return mock.patch.object(observe.Observer, "end_run", end_run)

    def test_a_stop_file_finishes_the_test_and_marks_the_rest_not_run(self):
        run_test = self.fake_test(during=lambda session, test: runfolder.request_stop(session.runlog.folder))
        outcome = runner.run(self.two_tests(), self.env(run_test=run_test))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], outcome.exit_code), ("stopped", 3, 3))
        self.assertEqual([(t["state"], t["reason"]) for t in data["tests"]],
                         [("passed", None), ("notrun", "not run: stopped")])
        self.assertTrue((outcome.folder / "report.html").exists())
        self.assertEqual(self.locks_left(), [])

    def test_the_observer_reads_the_log_on_from_where_the_cold_start_stopped(self):
        """FR-S2: a production call between the two is seen."""
        real, times = prepare.cold_start, []

        def cold_start(*args, **kwargs):
            cold = real(*args, **kwargs)
            times.append(cold.log_time)
            return cold
        with mock.patch.object(prepare, "cold_start", cold_start), mock.patch.object(observe, "Observer", wraps=observe.Observer) as made:
            runner.run(self.two_tests(), self.env())
        self.assertTrue(times[0])
        self.assertEqual(made.call_args.kwargs["since"], times[0])

    def test_a_stop_request_ends_the_leak_wait_at_the_end_of_the_run_at_once(self):
        """7n-2 round 3 (FR-K4): the runner gives the Observer the stop source, so a run that was asked to stop does not
        wait up to 120 s for a LeakCanary analysis."""
        self.device.test_lines = [log_line(49, APP_PID, "Dumping the heap because 5 retained objects", tag="LeakCanary")]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            self.clock.sleep(seconds)

        def during(session, test):
            session.hooks.test_started(test, session.runlog.test_folder(test["id"]))
            session.hooks.measured(test["id"], 1, [APP_PID])  # the observer learns the app's process id
            session.hooks.test_ended(engine.blank_result(test, "passed", None))  # the analysis is still running
            runfolder.request_stop(session.runlog.folder)

        outcome = runner.run(self.two_tests(), self.env(run_test=self.fake_test(during=during), sleep=sleep))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], outcome.exit_code), ("stopped", 3, 3))
        self.assertNotIn(observe.LEAK_STEP_S, sleeps)
        details = [e.get("detail") for e in self.event_types(outcome) if e["type"] == "strata-error"]
        self.assertNotIn("leak wait ended: a stop was requested", details)
        self.assertEqual(data["stratErrors"], [])
        self.assertIn(observe.LEAK_NOTE_STOP % "t1", data["notes"])
        self.assertEqual([(t["state"], t["reason"]) for t in data["tests"]],
                         [("passed", None), ("notrun", "not run: stopped")])
        self.assertTrue((outcome.folder / "report.html").exists())

    def test_a_stop_requested_before_the_last_test_ended_skips_the_leak_wait(self):
        """FR-K4 (7n-2 review): a stop that came while the test ran is seen at the first check of the wait: no sleep, a
        run note that says the analysis was not waited for, and the run still ends `completed` with the test's own state."""
        self.device.test_lines = [log_line(49, APP_PID, "Dumping the heap because 5 retained objects", tag="LeakCanary")]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            self.clock.sleep(seconds)

        def during(session, test):
            runfolder.request_stop(session.runlog.folder)  # before the test ends
            session.hooks.test_started(test, session.runlog.test_folder(test["id"]))
            session.hooks.measured(test["id"], 1, [APP_PID])
            session.hooks.test_ended(engine.blank_result(test, "passed", None))

        outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test(during=during), sleep=sleep))
        data = self.results_of(outcome)
        self.assertNotIn(observe.LEAK_STEP_S, sleeps)
        self.assertIn(observe.LEAK_NOTE_STOP % "t1", data["notes"])
        self.assertEqual(data["stratErrors"], [])
        self.assertEqual([e for e in self.event_types(outcome) if e["type"] == "leak-wait"], [])

    def test_ctrl_c_twice_still_restores_and_writes_the_report(self):
        signals = FakeSignals()
        calls = []

        def during(session, test):
            handler = signals.handlers[signals.SIGINT]
            calls.append(handler)
            handler(signals.SIGINT, None)
            handler(signals.SIGINT, None)  # the second one raises KeyboardInterrupt inside the test

        outcome = runner.run(self.two_tests(), self.env(run_test=self.fake_test(during=during), signals=signals,
                                                       install_interrupts=True))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], outcome.exit_code, data["restored"]), ("stopped", 3, True))
        self.assertEqual(len(calls), 1)
        self.assertEqual(Journal(self.device, EMULATOR_SERIAL, self.journal).pending(), [])
        self.assertTrue((outcome.folder / "report.html").exists())
        self.assertEqual(signals.handlers[signals.SIGINT], "old")
        self.assertEqual(self.locks_left(), [])

    def test_ctrl_c_twice_during_the_cold_start_ends_the_run_stopped(self):
        signals = FakeSignals()
        seen = []

        def sleep(seconds):
            self.clock.sleep(seconds)
            if len(seen) < 2:
                seen.append(seconds)
                signals.handlers[signals.SIGINT](signals.SIGINT, None)

        outcome = runner.run(self.two_tests(), self.env(run_test=self.fake_test(), signals=signals,
                                                       install_interrupts=True, sleep=sleep))
        self.assertEqual(len(seen), 2)
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["restored"], outcome.exit_code), ("stopped", 3, True, 3))
        self.assertEqual(data["reason"], "stopped at once before the first test")
        self.assertEqual([(t["state"], t["reason"]) for t in data["tests"]], [("notrun", "not run: stopped")] * 2)
        self.assertFalse(data["backend"])
        self.assertEqual(self.event_types(outcome)[-1]["type"], "run-ended")
        self.assertEqual(self.event_types(outcome)[-1]["status"], "stopped")
        self.assertTrue((outcome.folder / "report.html").exists())
        self.assertEqual(self.locks_left(), [])
        self.assertEqual(signals.handlers[signals.SIGINT], "old")

    def test_a_failure_in_the_cold_start_restores_the_journal_and_ends_interrupted(self):
        def cold_start(prepared, *args, **kwargs):
            self.device.settings["system font_scale"] = "1.0"
            prepared.journal.change("font", read="settings get system font_scale",
                                    apply="settings put system font_scale 1.5",
                                    restore="settings put system font_scale {original}")
            raise RuntimeError("boom")

        with mock.patch.object(prepare, "cold_start", cold_start):
            outcome = runner.run(self.two_tests(), self.env(run_test=self.fake_test()))  # nothing escapes run
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["restored"], outcome.exit_code),
                         ("interrupted", 3, True, 3))
        self.assertEqual(data["reason"], "Strata failed: RuntimeError: boom")
        self.assertEqual([(t["state"], t["reason"]) for t in data["tests"]], [("notrun", "not run: Strata failed")] * 2)
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertEqual(Journal(self.device, EMULATOR_SERIAL, self.journal).pending(), [])
        self.assertTrue((outcome.folder / "report.html").exists())
        self.assertEqual(self.locks_left(), [])
        self.assertEqual(self.event_types(outcome)[-1]["status"], "interrupted")

    def test_a_failure_before_the_first_test_that_cannot_restore_exits_4(self):
        def cold_start(prepared, *args, **kwargs):
            self.device.settings["system font_scale"] = "1.0"
            prepared.journal.change("font", read="settings get system font_scale",
                                    apply="settings put system font_scale 1.5",
                                    restore="settings put system font_scale {original}")
            self.device.refuse.add("system font_scale")
            raise RuntimeError("boom")

        with mock.patch.object(prepare, "cold_start", cold_start):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["restored"], outcome.exit_code),
                         ("interrupted", 4, False, 4))
        self.assertTrue(data["problems"])
        self.assertEqual(self.locks_left(), [])

    def test_a_device_gone_still_writes_the_report_and_exits_3(self):
        def during(session, test):
            if test["id"] == "t1":
                self.fake_run.listing = "List of devices attached\n\n"

        outcome = runner.run(self.two_tests(), self.env(run_test=self.fake_test(during=during)))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], outcome.exit_code), ("interrupted", 3))
        self.assertEqual(data["tests"][1]["state"], "notrun")
        self.assertTrue((outcome.folder / "report.html").exists())
        self.assertEqual(self.locks_left(), [])

    def test_a_report_or_history_failure_is_a_strata_error_and_keeps_the_exit_code(self):
        for name, target, part in (("report.write", report, "report"), ("history.update", history, "history")):
            with self.subTest(name):
                self.cold(log_line(50, APP_PID, request(STAGING)))
                with mock.patch.object(target, name.split(".")[1], side_effect=OSError("disk full")):
                    outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
                self.assertEqual(outcome.exit_code, 0)
                data = self.results_of(outcome)
                self.assertEqual((data["status"], data["exitCode"]), ("completed", 0))
                self.assertIn({"test": None, "detail": part + ": OSError: disk full", "t": None}, data["stratErrors"])
                events_seen = self.event_types(outcome)
                kinds = [e["type"] for e in events_seen]
                self.assertIn("strata-error", kinds[kinds.index("run-ended"):])
                self.assertEqual(self.locks_left(), [])

    def test_a_backend_change_left_at_the_end_is_said_and_is_not_a_finding(self):
        pending = [{"kind": "backend", "class": "production", "host": "mab.etisalat.com.eg"}]
        with mock.patch.object(observe.Observer, "end_run", return_value=pending):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual(data["findings"], [])
        self.assertIn("backend changed: mab.etisalat.com.eg (seen at the end of the run; no test was left to stop)",
                      data["notes"])
        self.assertEqual(data["reason"], "backend changed: mab.etisalat.com.eg")
        self.assertEqual((data["status"], data["exitCode"], data["backend"]["class"]), ("completed", 0, "test"))
        self.assertNotIn("mab.etisalat.com.eg", report.render(data, shareable=True))

    def test_a_finding_added_after_its_test_ended_is_listed_with_that_test(self):
        with self.end_run_adding(self.leak("t1")):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual(len(data["findings"]), 1)
        test = data["tests"][0]
        self.assertEqual((test["state"], test["findingIds"]), ("found", [data["findings"][0]["id"]]))
        self.assertEqual((outcome.exit_code, data["exitCode"]), (1, 1))

    def test_a_late_finding_does_not_lower_a_worse_exit_code(self):
        run_test = self.fake_test(during=lambda session, test: runfolder.request_stop(session.runlog.folder))
        with self.end_run_adding(self.leak("t1")):
            outcome = runner.run(self.two_tests(), self.env(run_test=run_test))
        data = self.results_of(outcome)
        self.assertEqual((data["tests"][0]["state"], data["exitCode"]), ("found", 3))

    def test_the_capture_note_is_written_exactly_when_a_capture_was_kept(self):
        kept = {"state": "kept", "reason": "", "file": "tests/t1/capture.png"}
        with self.end_run_adding(self.leak("t1", capture=kept)):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        self.assertEqual(self.results_of(outcome)["notes"].count(report.CAPTURE_NOTE), 1)
        self.cold(log_line(50, APP_PID, request(STAGING)))
        with self.end_run_adding(self.leak("t1")):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        self.assertNotIn(report.CAPTURE_NOTE, self.results_of(outcome)["notes"])

    def test_the_capture_note_is_written_for_a_kept_capture_of_a_test(self):
        def run_test(session, test):
            result = self.fake_test()(session, test)
            result["capture"] = {"state": "kept", "reason": "", "file": "tests/t1/capture.png"}
            return result

        outcome = runner.run(self.run_options(), self.env(run_test=run_test))
        self.assertEqual(self.results_of(outcome)["notes"].count(report.CAPTURE_NOTE), 1)

    def test_a_failing_end_of_run_is_a_strata_error_and_the_run_still_ends(self):
        with mock.patch.object(observe.Observer, "end_run", side_effect=RuntimeError("no end")):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], outcome.exit_code), ("completed", 0))
        self.assertEqual([e["detail"] for e in data["stratErrors"]], ["end of run: RuntimeError: no end"])
        self.assertTrue((outcome.folder / "report.html").exists())

    def test_results_json_is_never_set_back_to_running_after_the_run(self):
        original = runner.recorder.Recorder.__init__

        def init(recording, runlog, given=()):
            original(recording, runlog, given)
            recording.add(RunTest.always_raises)

        with mock.patch.object(runner.recorder.Recorder, "__init__", init):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"]), ("completed", 0))
        self.assertIsNotNone(data["endedAt"])


    # -- round 2: the device is only touched while this run holds its lock ----------------------

    def live_holder(self):
        """Another live run holds the device with a journaled change; returns its journal file and bytes."""
        self.device.settings["system font_scale"] = "1.0"
        journal = Journal(self.device, EMULATOR_SERIAL, self.journal)
        journal.change("font", read="settings get system font_scale", apply="settings put system font_scale 1.5",
                       restore="settings put system font_scale {original}")
        DeviceLock(EMULATOR_SERIAL, "run-x", self.locks, alive=lambda pid: True).acquire()
        self.device.log.clear()
        files = sorted(self.journal.glob("*.json"))
        self.assertEqual(len(files), 1)
        return files[0], files[0].read_bytes()

    def assert_untouched(self, file, before):
        sent = [line for line in self.device.log if "put" in line or "pkill" in line or "force-stop" in line]
        self.assertEqual(sent, [])
        self.assertEqual(file.read_bytes(), before)
        self.assertEqual(len(self.locks_left()), 1)  # the other run's lock is still there

    def test_a_failure_before_the_lock_never_touches_the_device_of_a_live_run(self):
        file, before = self.live_holder()
        with mock.patch.object(results, "app_block", side_effect=RuntimeError("boom")):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test(), alive=lambda pid: True))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["restored"], outcome.exit_code),
                         ("interrupted", 3, True, 3))
        self.assertEqual(data["reason"], "Strata failed: RuntimeError: boom")
        self.assertTrue((outcome.folder / "report.html").exists())
        self.assert_untouched(file, before)

    def test_a_second_ctrl_c_before_the_lock_never_touches_the_device_of_a_live_run(self):
        file, before = self.live_holder()
        with mock.patch.object(results, "app_block", side_effect=KeyboardInterrupt()):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test(), alive=lambda pid: True))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["restored"]), ("stopped", 3, True))
        self.assert_untouched(file, before)

    def test_a_take_device_that_was_interrupted_says_strata_restore_and_exits_4(self):
        for name, error in (("a failure", RuntimeError("boom")), ("a second Ctrl-C", KeyboardInterrupt())):
            with self.subTest(name):
                self.cold(log_line(50, APP_PID, request(STAGING)))
                file, before = self.live_holder()
                with mock.patch.object(prepare, "take_device", side_effect=error):
                    outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test(), alive=lambda pid: True))
                data = self.results_of(outcome)
                self.assertEqual((data["exitCode"], data["restored"], outcome.exit_code), (4, False, 4))
                self.assertIn("strata restore", json.dumps(data["problems"]))
                self.assertEqual(self.event_types(outcome)[-1]["exitCode"], 4)
                self.assert_untouched(file, before)
                for left in self.locks_left():
                    left.unlink()
                file.unlink()

    # -- 7z26: runner cleanup (the home as `~`, unprintable errors, a stop inside `take_device`) ----

    def test_the_home_folder_is_a_tilde_on_windows_too(self):
        cases = (
            ("posix", "posix", "/Users/ahmed", "see /Users/ahmed/x", "see ~/x"),
            ("posix, a longer name", "posix", "/Users/ahmed", "see /Users/ahmedsalem/x", "see /Users/ahmedsalem/x"),
            ("posix, a trailing slash", "posix", "/Users/ahmed/", "see /Users/ahmed/x", "see ~/x"),
            ("posix, a path inside another", "posix", "/Users/ahmed", "see /srv/Users/ahmed/x", "see /srv/Users/ahmed/x"),
            ("posix, nothing", "posix", "/", "see /x", "see /x"),
            ("nt", "nt", "C:\\Users\\Ahmed", "C:\\Users\\Ahmed\\sdk", "~\\sdk"),
            ("nt, other case", "nt", "C:\\Users\\Ahmed", "c:\\users\\ahmed\\sdk", "~\\sdk"),
            ("nt, doubled", "nt", "C:\\Users\\Ahmed", "C:\\\\Users\\\\Ahmed\\\\sdk", "~\\\\sdk"),
            ("nt, forward slashes", "nt", "C:\\Users\\Ahmed", "C:/Users/Ahmed/sdk", "~/sdk"),
            ("nt, a longer name", "nt", "C:\\Users\\Ahmed", "C:\\Users\\Ahmed2\\x", "C:\\Users\\Ahmed2\\x"),
            ("nt, a trailing backslash", "nt", "C:\\Users\\Ahmed\\", "C:\\Users\\Ahmed\\sdk", "~\\sdk"),
            ("nt, a drive root", "nt", "C:\\", "C:\\Windows\\System32\\adb.exe", "C:\\Windows\\System32\\adb.exe"),
            ("nt, a drive root with a slash", "nt", "C:/", "C:\\Windows\\adb.exe", "C:\\Windows\\adb.exe"),
            ("nt, a long path", "nt", "C:\\Users\\Ahmed", "\\\\?\\C:\\Users\\Ahmed\\sdk", "\\\\?\\~\\sdk"),
            ("posix keeps the case", "posix", "/Users/Ahmed", "/users/ahmed/x", "/users/ahmed/x"),
        )
        for name, os_name, home, text, expected in cases:
            with self.subTest(name):
                self.assertEqual(home_as_tilde(text, home=home, os_name=os_name), expected)

    def test_an_error_that_cannot_be_printed_still_ends_the_run(self):
        class Unprintable(Exception):
            def __str__(self):
                raise RuntimeError("no text")

        with mock.patch.object(prepare, "cold_start", side_effect=Unprintable()):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"]), ("interrupted", 3))
        self.assertEqual(data["reason"], "Strata failed: Unprintable: <unprintable>")
        self.assertEqual(self.event_types(outcome)[-1]["reason"], data["reason"])
        self.assertTrue((outcome.folder / "report.html").exists())
        self.assertEqual(self.locks_left(), [])

    def test_a_restore_failure_shows_the_home_as_a_tilde(self):
        home = os.path.expanduser("~")
        if len(home.rstrip("/\\")) <= 1:
            self.skipTest("no home folder to show")

        def cold_start(prepared, *args, **kwargs):
            prepared.journal.restore = mock.Mock(side_effect=OSError(home + "/x locked"))
            raise RuntimeError("boom")

        with mock.patch.object(prepare, "cold_start", cold_start):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["exitCode"], data["restored"]), (4, False))
        actual = data["problems"][0]["actual"]
        self.assertIn("~/x locked", actual)
        self.assertNotIn(home, actual)

    def test_an_interrupt_in_take_device_with_nothing_pending_exits_3(self):
        self.cold(log_line(50, APP_PID, request(STAGING)))
        with mock.patch.object(prepare, "take_device", side_effect=KeyboardInterrupt()):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], data["restored"], outcome.exit_code),
                         ("stopped", 3, True, 3))
        self.assertNotIn("strata restore", json.dumps(data["problems"]))
        self.assertEqual(data["problems"], [])
        self.assertEqual(self.event_types(outcome)[-1]["exitCode"], 3)
        self.assertEqual(self.locks_left(), [])

    def test_a_ctrl_c_in_the_real_take_device_releases_the_lock_and_keeps_the_rest(self):
        self.device.settings["system font_scale"] = "1.0"
        self.device.settings["global animator_duration_scale"] = "1.0"
        left = Journal(self.device, EMULATOR_SERIAL, self.journal)  # what a run that died left, no lock
        left.change("font", read="settings get system font_scale", apply="settings put system font_scale 1.5",
                    restore="settings put system font_scale {original}")
        left.change("animations", read="settings get global animator_duration_scale",
                    apply="settings put global animator_duration_scale 0",
                    restore="settings put global animator_duration_scale {original}")
        first = "settings put global animator_duration_scale 1.0"  # put back first: the last one journaled
        second = "settings put system font_scale 1.0"
        self.device.log.clear()

        def stop():
            raise KeyboardInterrupt()

        self.device.on(second, stop)
        outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["exitCode"], data["restored"], outcome.exit_code), (4, False, 4))
        self.assertIn("strata restore", json.dumps(data["problems"]))
        self.assertEqual(list(self.locks.iterdir()) if self.locks.exists() else [], [])
        pending = Journal(self.device, EMULATOR_SERIAL, self.journal).pending()
        self.assertEqual([entry.key for entry in pending], ["font"])
        self.assertEqual(self.device.log.count(first), 1)
        self.assertEqual(self.device.log.count(second), 1)
        self.assertEqual(self.device.log[-1], second)  # nothing was sent after the Ctrl-C

    def test_a_journal_file_with_an_entry_counts_as_pending_when_memory_is_empty(self):
        """A run that died after `open_device` wrote an entry; a Ctrl-C in `reload` leaves memory empty."""
        self.cold(log_line(50, APP_PID, request(STAGING)))
        self.device.settings["system font_scale"] = "1.0"

        def reload_after_a_late_entry(journal):
            late = Journal(self.device, EMULATOR_SERIAL, self.journal)
            late.change("font", read="settings get system font_scale", apply="settings put system font_scale 1.5",
                        restore="settings put system font_scale {original}")
            raise KeyboardInterrupt()

        with mock.patch.object(Journal, "reload", reload_after_a_late_entry):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["exitCode"], data["restored"], outcome.exit_code), (4, False, 4))
        self.assertIn("strata restore", json.dumps(data["problems"]))
        self.assertEqual(self.locks_left(), [])

    def test_anything_pending_counts_an_error_or_no_device_as_pending(self):
        prepared = mock.Mock()
        prepared.journal.pending.side_effect = RuntimeError("no list")
        self.assertTrue(runner._anything_pending(prepared))
        prepared.journal.pending.side_effect = KeyboardInterrupt()
        self.assertTrue(runner._anything_pending(prepared))
        prepared.journal.pending.side_effect = None
        prepared.journal.pending.return_value = []
        prepared.journal.load.side_effect = RuntimeError("no file")
        self.assertTrue(runner._anything_pending(prepared))
        prepared.journal.load.side_effect = None
        prepared.journal.load.return_value = []
        self.assertFalse(runner._anything_pending(prepared))
        self.assertTrue(runner._anything_pending(None))

    def test_a_pending_list_that_cannot_be_read_exits_4_after_an_interrupt_in_take_device(self):
        self.cold(log_line(50, APP_PID, request(STAGING)))

        def cold_prepared(*args, **kwargs):
            raise KeyboardInterrupt()

        with mock.patch.object(prepare, "take_device", cold_prepared), \
                mock.patch.object(Journal, "pending", side_effect=RuntimeError("no list")):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["exitCode"], data["restored"]), (4, False))
        self.assertIn("strata restore", json.dumps(data["problems"]))

    def test_a_detached_plan_run_keeps_its_plan_name(self):
        _, _, _, tests = runner.tests_for(self.run_options(), self.env())
        for name, given, expected in (("a name", "checkout", "checkout"), ("not a text", 5, None),
                                      ("no key", None, None)):
            with self.subTest(name):
                self.cold(log_line(50, APP_PID, request(STAGING)))
                run_id, folder = runfolder.new_run(
                    self.runs, datetime.datetime(2026, 12, 17, 10, 0, 0) + datetime.timedelta(minutes=len(name)))
                options = self.run_options(from_request=str(folder))
                request_data = runner.options_to_request(options, tests)
                if name != "no key":
                    request_data["plan"] = given
                runfolder.write_json(folder / runfolder.REQUEST, request_data)
                outcome = runner.run(options, self.env(run_test=self.fake_test()), tests=tests)
                data = self.results_of(outcome)
                self.assertEqual(data["status"], "completed")
                self.assertEqual(data["plan"]["name"], expected)

    def test_an_empty_plan_name_in_the_request_is_no_name(self):
        _, _, _, tests = runner.tests_for(self.run_options(), self.env())
        run_id, folder = runfolder.new_run(self.runs, datetime.datetime(2026, 12, 17, 11, 0, 0))
        runfolder.write_json(folder / runfolder.REQUEST, {"schema": "strata/1", "options": {}, "plan": ""})
        self.assertIsNone(runner._given_tests(self.run_options(from_request=str(folder)), tests)["name"])

    def test_given_tests_without_a_readable_request_have_no_plan_name(self):
        _, _, _, tests = runner.tests_for(self.run_options(), self.env())
        self.assertEqual(runner._given_tests(self.run_options(from_request=str(self.tmp / "nowhere")), tests)["name"],
                         None)
        self.assertEqual(runner._given_tests(self.run_options(), tests)["name"], None)

    def test_the_end_of_the_run_happens_once_across_both_end_paths(self):
        """(at) R1: `before_run_ended` ran, then the run failed: `_ended_early` does not end the observer again."""
        def run_plan(session, tests, *args, **kwargs):
            session.runlog.emit("test-started", test="t1", screen="s", recipe="taps")
            session.runlog.emit("test-ended", test="t1", state="passed", reason=None)
            session.before_run_ended()
            raise RuntimeError("boom")

        original = observe.Observer.end_run
        calls = []

        def counted(observer):
            calls.append(1)
            return original(observer)

        with mock.patch.object(observe.Observer, "end_run", counted), \
                self.end_run_adding(self.leak_with_event("t1")), mock.patch.object(engine, "run_plan", run_plan):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        events_seen = self.event_types(outcome)
        found = [e for e in events_seen if (e["type"], e.get("state"), e.get("test")) == ("test-ended", "found", "t1")]
        self.assertEqual(len(found), 1)
        self.assertEqual(len([e for e in events_seen if e["type"] == "finding"]), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual((events_seen[-1]["type"], events_seen[-1]["exitCode"]), ("run-ended", 3))
        self.assertEqual((data["status"], data["exitCode"], outcome.exit_code), ("interrupted", 3, 3))
        self.assertEqual(data["tests"][0]["state"], "found")

    def test_a_second_end_after_an_interrupt_between_done_and_answer_does_not_raise(self):
        """(at) R2: `done` is set before `answer` exists; a second call must still return an answer."""
        ending = {"done": True}
        answer = runner._end_observer(mock.Mock(), mock.Mock(), [], ending)
        self.assertEqual(answer, {"reason": None, "findings": []})

    # -- 7z25: the observer's end of the run comes before `run-ended` ---------------------------

    def test_the_stream_ends_with_the_final_exit_code_after_a_late_leak(self):
        with self.end_run_adding(self.leak_with_event("t1")):
            outcome = runner.run(self.run_options(json=True), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        events_seen = self.event_types(outcome)
        last = events_seen[-1]
        self.assertEqual((last["type"], last["exitCode"], last["status"]), ("run-ended", 1, "completed"))
        self.assertEqual((data["exitCode"], outcome.exit_code), (1, 1))
        kinds = [(e["type"], e.get("state")) for e in events_seen]
        self.assertLess(kinds.index(("finding", None)), len(kinds) - 1)
        self.assertEqual(kinds[-2], ("test-ended", "found"))
        self.assertEqual(events_seen[-2]["test"], "t1")
        printed = json.loads("".join(self.out).strip().splitlines()[-1])
        self.assertEqual((printed["type"], printed["exitCode"]), ("run-ended", 1))

    def test_a_backend_change_left_at_the_end_is_in_run_ended(self):
        pending = [{"kind": "backend", "class": "production", "host": "mab.etisalat.com.eg"}]
        with mock.patch.object(observe.Observer, "end_run", return_value=pending):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        last = self.event_types(outcome)[-1]
        self.assertEqual(last["type"], "run-ended")
        self.assertEqual(last["reason"], "backend changed: mab.etisalat.com.eg")
        self.assertEqual(data["reason"], last["reason"])

    def test_end_run_is_called_once_and_before_run_ended(self):
        original = observe.Observer.end_run
        seen = []

        def end_run(observer):
            text = (observer.runlog.runlog.folder / "events.ndjson").read_text(encoding="utf-8")
            seen.append('"run-ended"' in text)
            return original(observer)

        with mock.patch.object(observe.Observer, "end_run", end_run):
            runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        self.assertEqual(seen, [False])

    def test_a_note_from_the_end_of_the_run_is_written_once(self):
        items = [{"kind": "note", "text": "N"}, {"kind": "note", "text": "N"}, {"kind": "note", "text": 5}]
        with mock.patch.object(observe.Observer, "end_run", return_value=items):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual(data["notes"].count("N"), 1)
        self.assertNotIn(5, data["notes"])
        self.assertEqual(data["stratErrors"], [])

    def test_a_strata_error_during_the_run_is_kept_when_the_run_ends_early(self):
        def run_plan(session, tests, *args, **kwargs):
            session.runlog.emit("strata-error", test="t1", detail="early")
            raise RuntimeError("boom")

        with mock.patch.object(engine, "run_plan", run_plan):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual(data["status"], "interrupted")
        self.assertIn("early", [e["detail"] for e in data["stratErrors"]])

    def test_an_early_end_runs_the_leak_wait_before_run_ended(self):
        def run_plan(session, tests, *args, **kwargs):
            session.runlog.emit("test-started", test="t1", screen="s", recipe="taps")
            session.runlog.emit("test-ended", test="t1", state="passed", reason=None)
            raise RuntimeError("boom")

        with self.end_run_adding(self.leak_with_event("t1")), mock.patch.object(engine, "run_plan", run_plan):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        events_seen = self.event_types(outcome)
        kinds = [(e["type"], e.get("state")) for e in events_seen]
        self.assertEqual(data["tests"][0]["state"], "found")
        self.assertEqual((data["status"], data["exitCode"], outcome.exit_code), ("interrupted", 3, 3))
        self.assertEqual(kinds[-2:], [("test-ended", "found"), ("run-ended", None)])
        self.assertLess(kinds.index(("finding", None)), len(kinds) - 2)
        self.assertEqual(events_seen[-1]["reason"], "Strata failed: RuntimeError: boom")

    # -- round 2: the fallbacks and the guards of the closing -----------------------------------

    def test_a_results_build_that_fails_still_writes_the_tests_and_findings(self):
        with self.end_run_adding(self.leak("t1")), \
                mock.patch.object(results, "build", side_effect=RuntimeError("bad build")):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], outcome.exit_code), ("completed", 1, 1))
        self.assertEqual([t["id"] for t in data["tests"]], ["t1"])
        self.assertEqual(len(data["findings"]), 1)
        self.assertIn("results: RuntimeError: bad build", [e["detail"] for e in data["stratErrors"]])
        self.assertTrue((outcome.folder / "report.html").exists())

    def test_a_results_build_that_fails_with_a_bad_context_writes_a_plain_results(self):
        class Undeepcopyable:
            def __deepcopy__(self, memo):
                raise RuntimeError("no copy")

            def __repr__(self):
                return "{}"

        with mock.patch.object(results, "build", side_effect=RuntimeError("bad build")), \
                mock.patch.object(results, "refused", side_effect=RuntimeError("bad refused")), \
                mock.patch.object(results, "device_block", return_value=Undeepcopyable()):
            outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual((data["status"], data["exitCode"], outcome.exit_code), ("completed", 0, 0))
        self.assertEqual([t["id"] for t in data["tests"]], ["t1"])
        self.assertTrue(data["stratErrors"])
        self.assertEqual(self.locks_left(), [])

    def test_a_ctrl_c_during_the_closing_never_escapes_run(self):
        def findings_read(observer):
            observer.findings.all = mock.Mock(side_effect=KeyboardInterrupt())
            return []

        for name, patcher in (
                ("report.write", mock.patch.object(report, "write", side_effect=KeyboardInterrupt())),
                ("history.update", mock.patch.object(history, "update", side_effect=KeyboardInterrupt())),
                ("the findings read", mock.patch.object(observe.Observer, "end_run", findings_read)),
                ("the writer removal", mock.patch.object(runner, "_drop_writers", side_effect=KeyboardInterrupt()))):
            with self.subTest(name):
                self.cold(log_line(50, APP_PID, request(STAGING)))
                with patcher:
                    outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
                data = self.results_of(outcome)
                self.assertEqual((data["status"], data["exitCode"]), ("completed", 0))
                self.assertEqual([t["id"] for t in data["tests"]], ["t1"])
                self.assertEqual(self.locks_left(), [])

    def test_a_ctrl_c_while_building_the_early_summary_or_the_refusal_never_escapes_run(self):
        production = [log_line(50, APP_PID, request(PRODUCTION))]
        with self.subTest("refusal"):
            self.cold(*production)
            with mock.patch.object(results, "refused", side_effect=KeyboardInterrupt()):
                outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
            data = self.results_of(outcome)
            self.assertEqual((data["status"], data["exitCode"]), ("refused", 2))
        with self.subTest("early summary"):
            self.cold(log_line(50, APP_PID, request(STAGING)))
            with mock.patch.object(prepare, "cold_start", side_effect=RuntimeError("boom")), \
                    mock.patch.object(engine, "blank_result", side_effect=KeyboardInterrupt()):
                outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()))
            data = self.results_of(outcome)
            self.assertEqual((data["status"], data["exitCode"]), ("interrupted", 3))

    def test_an_interrupt_after_tests_ran_keeps_their_results_and_says_stopped_at_once(self):
        with mock.patch.object(engine, "run_plan", side_effect=self.run_then_interrupt):
            outcome = runner.run(self.two_tests(), self.env(run_test=self.fake_test()))
        data = self.results_of(outcome)
        self.assertEqual(data["reason"], "stopped at once")
        self.assertEqual((data["status"], data["exitCode"]), ("stopped", 3))
        self.assertEqual([(t["id"], t["state"]) for t in data["tests"]], [("t1", "passed"), ("t2", "notrun")])
        self.assertEqual(data["tests"][1]["reason"], "not run: stopped")

    def run_then_interrupt(self, session, tests, *args, **kwargs):
        """Runs t1 for real, then lets a `KeyboardInterrupt` escape as one that came late."""
        session.runlog.emit("run-started", runId="run-x", tests=len(tests))
        kwargs["run_test"](session, tests[0])
        raise KeyboardInterrupt

    def test_a_strata_error_line_shows_the_home_folder_as_a_tilde_at_a_path_boundary(self):
        lines = []
        recording = mock.Mock()
        recording.emit = lambda *args, **fields: lines.append(fields)
        with mock.patch.object(os.path, "expanduser", return_value="/home/zed"):
            into = []
            runner._strata_error(recording, into, "report",
                                 OSError("cannot write /home/zed/runs/a.html, not /home/zedx/b or /srv/home/zed/c"))
        self.assertEqual(into[0]["detail"], "report: OSError: cannot write ~/runs/a.html, not /home/zedx/b or /srv/home/zed/c")
        self.assertEqual(lines[0]["detail"], into[0]["detail"])
        with mock.patch.object(os.path, "expanduser", return_value="/"):
            into = []
            runner._strata_error(recording, into, "report", OSError("cannot write /runs/a.html"))
        self.assertIn("/runs/a.html", into[0]["detail"])

    def test_a_strata_error_with_no_message_has_no_trailing_colon(self):
        into = []
        runner._strata_error(mock.Mock(), into, "end of run", KeyboardInterrupt())
        self.assertEqual(into[0]["detail"], "end of run: KeyboardInterrupt")


class GivenRecipesTest(RunCase):
    def given(self, recipe_name="taps", **changes):
        options = self.run_options(recipes=(recipe_name,))
        _, _, _, tests = runner.tests_for(options, self.env())
        tests[0]["recipe"] = dict(tests[0]["recipe"], **changes)
        return tests

    def test_every_shipped_recipe_passes_as_a_given_test(self):
        for name in runner.recipes.BUILT_IN:
            with self.subTest(name):
                tests = self.given(name)
                runner._check_given(tests)
                self.recent(STAGING)
                self.out.clear()
                outcome = runner.dry_run(self.run_options(dry_run=True), self.env(), tests=tests)
                self.assertEqual(outcome.exit_code, 0, "".join(self.err))
                self.cold(log_line(50, APP_PID, request(STAGING)))
                outcome = runner.run(self.run_options(), self.env(run_test=self.fake_test()), tests=tests)
                self.assertEqual(outcome.exit_code, 0, "".join(self.err))
                self.assertEqual(self.results_of(outcome)["status"], "completed")

    def test_a_pace_of_zero_is_allowed_and_the_ranges_of_the_recipe_module_hold(self):
        runner._check_given(self.given(throttleMs=0))
        for name, changes in (("fractional burst", {"burst": 1.5}), ("huge burst", {"burst": 10 ** 9}),
                              ("zero burst", {"burst": 0}), ("negative pace", {"throttleMs": -1}),
                              ("huge pace", {"throttleMs": 10 ** 6}), ("unknown key", {"colour": "red"}),
                              ("text stressor chance", {"stressors": {"rotation": "often"}})):
            with self.subTest(name):
                tests = self.given(**changes)
                with self.assertRaises(Refused) as caught:
                    runner._check_given(tests)
                self.assertIn("t1", str(caught.exception))
                self.assertEqual(self.fake_run.calls, [])
                outcome = runner.run(self.run_options(), self.env(), tests=tests)
                self.assertEqual(outcome, runner.Outcome(2, None, None))
                self.assertEqual(self.fake_run.calls, [])


if __name__ == "__main__":
    unittest.main()
