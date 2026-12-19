"""Launching: detached runs, the child, replays (FR-C5, C6, F3, R9, S14, D7)."""
import dataclasses
import datetime
import json
import os
import random
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from strata import control, engine, launch, lock, replay, runfolder, runner
from strata.detectors import Detection
from strata.errors import Refused
from strata.lock import DeviceLock
from tests.test_prepare import APP_PID, PACKAGE, FakeRun, log_line, request
from tests.test_runner import EMULATOR_SERIAL, FORCE_STOP, PRODUCTION, STAGING, RunCase

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "replay"
RUN_ID = "run-20261210-090000"
RECORDED_SIGNATURE = "java.lang.IllegalStateException: bill"


class FakePopen:
    """`subprocess.Popen` that starts nothing: it records argv and options, and the request the child would read."""

    def __init__(self, pid=4242, error=None):
        self.pid, self.error = pid, error
        self.calls, self.requests, self.order = [], [], []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        self.order.append("popen")
        folder = Path(argv[-1])
        self.requests.append(json.loads((folder / runfolder.REQUEST).read_text(encoding="utf-8")))
        if self.error:
            raise self.error
        return SimpleNamespace(pid=self.pid)


class LaunchCase(RunCase):
    def setUp(self):
        super().setUp()
        self.popen = FakePopen()

    def env(self, run=None, **changes):
        changes.setdefault("popen", self.popen)
        changes.setdefault("executable", "/py/python")
        changes.setdefault("os_name", "posix")
        return super().env(run, **changes)

    def started(self, **changes):
        """Detach a run of one test on the emulator; returns its Outcome."""
        env = self.env(**changes.pop("env", {}))
        return launch.detach(self.run_options(**changes), env)

    def run_folders(self):
        return sorted(path for path in self.runs.iterdir() if path.is_dir()) if self.runs.exists() else []

    def request_of(self, folder):
        return json.loads((Path(folder) / runfolder.REQUEST).read_text(encoding="utf-8"))

    def results_in(self, folder):
        return json.loads((Path(folder) / runfolder.RESULTS).read_text(encoding="utf-8"))


class DetachTest(LaunchCase):
    def test_detach_prints_the_run_id_at_once(self):
        outcome = self.started()
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(self.run_folders(), [outcome.folder])
        self.assertEqual(self.out, ["Run %s started in the background (pid 4242): %s\n" % (outcome.run_id, outcome.folder)])
        self.assertEqual(self.err, [])
        self.assertEqual(len(self.popen.calls), 1)
        argv, options = self.popen.calls[0]
        self.assertEqual(argv, ["/py/python", "-m", "strata", "run", "--from-request", str(outcome.folder.resolve())])
        self.assertIs(options["start_new_session"], True)
        self.assertEqual(runfolder.read_pid(outcome.folder), 4242)  # control.detach wrote it
        self.assertFalse((outcome.folder / runfolder.RESULTS).exists())  # the child writes its own
        self.assertEqual(self.popen.requests[0]["options"]["from_request"], str(outcome.folder.resolve()))
        # it only read the device: the lock is never taken here, nothing is journaled, no app is touched
        self.assertFalse(self.locks.exists())
        self.assertFalse(self.journal.exists())
        self.assertNotIn(FORCE_STOP, self.device.log)
        self.assertFalse([c for c in self.device.log if c.startswith(("am ", "settings put", "monkey", "input"))])

    def test_detach_asks_for_consent_in_the_terminal_before_it_leaves(self):
        self.fake_run = FakeRun()  # a real phone
        asked = []

        def ask(question):
            asked.append(question)
            self.popen.order.append("ask")
            return "y"

        outcome = self.started(env=dict(interactive=True, ask=ask))
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.popen.order, ["ask", "popen"])
        self.assertTrue(any(self.consent.iterdir()))  # a person's yes is remembered...
        self.assertIs(self.popen.requests[0]["options"]["yes"], False)  # ...so the child is not given --yes
        again = self.started(env=dict(interactive=True, ask=ask))  # remembered: no second question
        self.assertEqual(again.exit_code, 0)
        self.assertEqual(len(asked), 1)

    def test_detach_without_a_yes_from_the_person_starts_nothing(self):
        self.fake_run = FakeRun()
        for name, env, options in (("no", dict(interactive=True, ask=lambda question: "n"), {}),
                                   ("no terminal", dict(interactive=False), {}),
                                   ("json", dict(interactive=True), dict(json=True))):
            with self.subTest(name):
                self.out.clear()
                self.err.clear()
                outcome = self.started(env=env, **options)
                self.assertEqual(outcome, runner.Outcome(2, None, None))
                self.assertEqual(self.popen.calls, [])
                self.assertEqual(self.run_folders(), [])
                self.assertFalse(self.consent.exists())
                self.assertTrue(self.err or self.out)

    def test_the_yes_flag_goes_to_the_child_only_when_the_parent_had_it(self):
        self.fake_run = FakeRun()
        outcome = self.started(yes=True)
        self.assertEqual(outcome.exit_code, 0)
        self.assertIs(self.popen.requests[0]["options"]["yes"], True)
        self.assertFalse(self.consent.exists())  # --yes is never remembered

    def test_detach_refuses_when_a_live_run_holds_the_device(self):
        DeviceLock(EMULATOR_SERIAL, "run-x", self.locks, alive=lambda pid: True).acquire()
        before = (self.locks / ("%s.lock" % EMULATOR_SERIAL)).read_text(encoding="utf-8")
        outcome = self.started(env=dict(alive=lambda pid: True))
        self.assertEqual(outcome, runner.Outcome(2, None, None))
        self.assertEqual(self.err, ["strata: Run run-x is using device %s; wait for it or stop it with `strata stop run-x`.\n"
                                    % EMULATOR_SERIAL])
        self.assertFalse(self.runs.exists())
        self.assertEqual(self.popen.calls, [])
        self.assertEqual((self.locks / ("%s.lock" % EMULATOR_SERIAL)).read_text(encoding="utf-8"), before)

    def test_a_live_lock_without_a_run_id_is_named_neutrally(self):
        path = self.locks / ("%s.lock" % EMULATOR_SERIAL)
        path.parent.mkdir(parents=True)
        for name, record in (("no run id", {"pid": 99}), ("a number", {"run_id": 5, "pid": 99}),
                             ("control characters", {"run_id": "run-x\x1b[31m\n", "pid": 99}), ("empty", {"run_id": "", "pid": 99})):
            with self.subTest(name):
                path.write_text(json.dumps(record), encoding="utf-8")
                self.err.clear()
                outcome = self.started(env=dict(alive=lambda pid: True))
                self.assertEqual(outcome.exit_code, 2)
                (line,) = self.err
                self.assertNotIn("None", line)
                self.assertNotIn("\x1b", line)
                self.assertTrue(line.startswith("strata: A run is using device %s;" % EMULATOR_SERIAL), line)
                self.assertEqual(self.popen.calls, [])

    def test_a_request_that_cannot_be_written_leaves_a_refused_folder(self):
        real = runfolder.write_json

        def write_json(path, data, *args, **kwargs):
            if Path(path).name == runfolder.REQUEST:
                raise OSError("disk full")
            return real(path, data, *args, **kwargs)

        with mock.patch.object(runfolder, "write_json", side_effect=write_json):
            outcome = self.started()
        self.assertEqual(outcome.exit_code, 2)
        self.assertEqual(self.popen.calls, [])
        self.assertIn("disk full", self.err[0])
        (folder,) = self.run_folders()
        data = self.results_in(folder)  # never `starting` for ever
        self.assertEqual((data["status"], data["exitCode"]), ("refused", 2))
        self.assertEqual(control.status(self.runs, data["runId"])["status"], "refused")

    def test_a_request_that_is_not_json_leaves_a_refused_folder(self):
        for error in (TypeError("Object of type X is not JSON serializable"), ValueError("Out of range float values")):
            with self.subTest(type(error).__name__):
                self.err.clear()
                real = runfolder.write_json

                def write_json(path, data, *args, **kwargs):
                    if Path(path).name == runfolder.REQUEST:
                        raise error
                    return real(path, data, *args, **kwargs)

                with mock.patch.object(runfolder, "write_json", side_effect=write_json):
                    outcome = self.started()
                self.assertEqual(outcome.exit_code, 2)
                self.assertEqual(self.popen.calls, [])
                folder = self.run_folders()[-1]
                data = self.results_in(folder)
                self.assertEqual((data["status"], data["exitCode"]), ("refused", 2))
                self.assertEqual(control.status(self.runs, data["runId"])["status"], "refused")

    def test_a_request_and_its_refusal_that_both_cannot_be_written_leave_no_folder(self):
        with mock.patch.object(runfolder, "write_json", side_effect=OSError("disk full")):
            outcome = self.started()
        self.assertEqual(outcome.exit_code, 2)
        self.assertEqual(self.run_folders(), [])  # the empty folder is removed
        self.assertEqual(self.popen.calls, [])

    def test_a_dead_or_unreadable_lock_does_not_stop_detach(self):
        path = self.locks / ("%s.lock" % EMULATOR_SERIAL)
        path.parent.mkdir(parents=True)
        cases = (("dead holder", json.dumps({"run_id": "run-x", "pid": 99}), lambda pid: False),
                 ("not json", "{{", lock.pid_alive), ("no pid", json.dumps({"run_id": "run-x"}), lock.pid_alive),
                 ("pid not a number", json.dumps({"run_id": "run-x", "pid": "7"}), lambda pid: True),
                 ("empty", "", lock.pid_alive), ("a list", "[1]", lock.pid_alive))
        for name, text, alive in cases:
            with self.subTest(name):
                path.write_text(text, encoding="utf-8")
                before = len(self.popen.calls)
                outcome = self.started(env=dict(alive=alive))
                self.assertEqual(outcome.exit_code, 0)
                self.assertEqual(len(self.popen.calls), before + 1)
                self.assertEqual(path.read_text(encoding="utf-8"), text)  # never taken, never changed here

    def test_detach_json_prints_one_object(self):
        outcome = self.started(json=True)
        self.assertEqual(len(self.out), 1)
        self.assertTrue(self.out[0].endswith("\n"))
        self.assertEqual(json.loads(self.out[0]), {"runId": outcome.run_id, "folder": str(outcome.folder), "pid": 4242})
        self.assertEqual(self.err, [])

    def test_the_request_carries_the_parents_tests_and_seeds(self):
        options = self.run_options(seed=None)  # no seed given: the parent draws one per test
        env = self.env(rng=random.Random(5))
        outcome = launch.detach(options, env)
        drawn = runner.tests_for(options, self.env(rng=random.Random(5)))[3]
        again = runner.tests_for(options, self.env(rng=random.Random(6)))[3]
        self.assertNotEqual(drawn[0]["seed"], again[0]["seed"])
        request = self.request_of(outcome.folder)
        self.assertEqual(request, self.popen.requests[0])
        self.assertEqual(request["tests"], json.loads(json.dumps(drawn)))
        child_options, tests = runner.options_from_request(request)
        self.assertEqual(tests, json.loads(json.dumps(drawn)))
        self.assertEqual(child_options, dataclasses.replace(  # the parent's device and app are pinned (R2)
            options, detach=False, dry_run=False, from_request=str(outcome.folder.resolve()),
            device=EMULATOR_SERIAL, package=PACKAGE))

    def test_a_plan_detached_without_the_flag_keeps_its_time_limit_and_name(self):
        for name, changes, minutes in (("the plan's own limit", {}, 30), ("the flag wins", {"max_minutes": 3}, 3)):
            with self.subTest(name):
                options = self.options(plan="two-tests", **changes)
                outcome = launch.detach(options, self.env())
                request = self.request_of(outcome.folder)
                self.assertEqual(request["options"]["max_minutes"], minutes)
                self.assertEqual(request["options"]["plan"], "two-tests")
                self.assertEqual(request["plan"], "checkout")  # the plan's name, for the child's results
                self.assertEqual([t["id"] for t in request["tests"]], ["t1", "t2"])
                child_options, _ = runner.options_from_request(request)
                self.assertEqual(child_options.max_minutes, minutes)
        outcome = self.started()  # screens and recipes: no plan, no limit, no name
        request = self.request_of(outcome.folder)
        self.assertIsNone(request["options"]["max_minutes"])
        self.assertNotIn("plan", request)

    def test_the_child_of_a_plan_runs_with_the_plans_time_limit(self):
        outcome = launch.detach(self.options(plan="two-tests"), self.env())
        with mock.patch.object(engine, "run_plan", wraps=engine.run_plan) as spy:
            done = launch.child(outcome.folder, self.env(run_test=self.fake_test()))
        self.assertEqual(done.exit_code, 0)
        self.assertEqual(spy.call_args.kwargs["max_minutes"], 30)

    def test_a_detached_run_that_cannot_start_writes_a_refused_results(self):
        self.popen.error = OSError("no such file")
        outcome = self.started()
        self.assertEqual(outcome.exit_code, 2)
        self.assertEqual(len(self.err), 1)
        self.assertTrue(self.err[0].startswith("strata: The run could not be started: "), self.err)
        (folder,) = self.run_folders()
        data = self.results_in(folder)
        self.assertEqual((data["status"], data["exitCode"], data["folder"]), ("refused", 2, folder.name))
        self.assertTrue(data["reason"].startswith("The run could not be started: "))
        self.assertIn("no such file", data["reason"])
        self.assertIsNone(runfolder.read_pid(folder))
        state = control.status(self.runs, data["runId"])  # never `running` or `starting`
        self.assertEqual((state["status"], state["exitCode"]), ("refused", 2))

    def test_a_child_started_without_its_pid_file_gets_no_refused_results(self):
        said = ("The run started as process 4242, but Strata could not write run.pid: denied. "
                "Stop it with `strata stop run-x`.")
        with mock.patch.object(control, "detach", side_effect=Refused(said)):
            outcome = self.started()
        self.assertEqual(outcome.exit_code, 2)
        self.assertEqual(self.err, ["strata: %s\n" % said])
        (folder,) = self.run_folders()
        self.assertTrue((folder / runfolder.REQUEST).exists())
        self.assertFalse((folder / runfolder.RESULTS).exists())  # a refused one would make `stop` say "already ended"

    def test_a_detached_dry_run_stays_in_the_foreground(self):
        self.recent("https://stg.etisalat.eg/a")
        outcome = self.started(dry_run=True, detach=True)
        self.assertEqual(outcome, runner.Outcome(0, None, None))
        self.assertTrue(self.out[0].startswith("Dry run: 1 tests"), self.out)
        self.assertEqual(self.popen.calls, [])
        self.assertFalse(self.runs.exists())
        self.assertFalse(self.locks.exists())

    def test_a_refusal_in_the_tests_or_the_device_starts_nothing(self):
        for name, options, run in (("recipe", self.run_options(recipes=("nosuch",)), None),
                                   ("no device", self.run_options(), FakeRun("List of devices attached\n\n"))):
            with self.subTest(name):
                self.err.clear()
                outcome = launch.detach(options, self.env(run=run))
                self.assertEqual(outcome, runner.Outcome(2, None, None))
                self.assertEqual(len(self.err), 1)
                self.assertEqual(self.popen.calls, [])
                self.assertFalse(self.runs.exists())

    def test_given_tests_are_checked_like_a_runs(self):
        _, _, _, tests = runner.tests_for(self.run_options(), self.env())
        bad = [dict(tests[0], seed=None)]
        outcome = launch.detach(self.run_options(), self.env(), tests=bad)
        self.assertEqual(outcome, runner.Outcome(2, None, None))
        self.assertEqual(self.fake_run.calls, [])
        self.assertEqual(self.popen.calls, [])


class ChildTest(LaunchCase):
    def test_the_child_runs_from_the_request_and_writes_its_pid(self):
        outcome = self.started()
        folder = outcome.folder
        self.assertEqual(runfolder.read_pid(folder), 4242)
        done = launch.child(folder, self.env(run_test=self.fake_test()))
        self.assertEqual(done.exit_code, 0)
        self.assertEqual((done.run_id, done.folder), (outcome.run_id, folder))
        self.assertIsNone(runfolder.read_pid(folder))  # F3: written at the start, removed after the results
        data = self.results_in(folder)
        self.assertEqual((data["status"], data["exitCode"], data["runId"]), ("completed", 0, outcome.run_id))
        self.assertEqual(self.run_folders(), [folder])  # the same folder, no second run
        self.assertIsNone(runfolder.read_pid(folder))
        self.assertEqual([t["state"] for t in data["tests"]], ["passed"])
        self.assertTrue((folder / "report.html").exists())
        self.assertEqual(control.status(self.runs, outcome.run_id)["status"], "completed")

    def test_a_child_that_refuses_its_request_removes_the_pid_the_parent_wrote(self):
        """F3 R2"""
        folder = self.started().folder
        self.assertEqual(runfolder.read_pid(folder), 4242)
        (folder / runfolder.REQUEST).write_text("not json", encoding="utf-8")
        done = launch.child(folder, self.env())
        self.assertEqual(done.exit_code, 2)
        self.assertEqual(self.results_in(folder)["status"], "refused")
        self.assertFalse(list(self.locks.glob("*.lock")))

    def test_the_child_never_asks_a_question(self):
        self.fake_run = FakeRun()  # a real phone, no consent recorded
        outcome = self.started(yes=False, env=dict(interactive=True, ask=lambda question: "n"))
        self.assertEqual(outcome.exit_code, 2)  # the parent asked, the person said no
        folder = runfolder.new_run(self.runs, datetime.datetime(2026, 12, 16, 10, 0, 0))[1]
        _, _, _, tests = runner.tests_for(self.run_options(), self.env())
        options = self.run_options(from_request=str(folder))
        runfolder.write_json(folder / runfolder.REQUEST, runner.options_to_request(options, tests))
        asked = []

        def ask(question):
            asked.append(question)
            raise AssertionError("a detached child must not ask")

        done = launch.child(folder, self.env(interactive=True, ask=ask, run_test=self.fake_test()))
        self.assertEqual(done.exit_code, 2)
        self.assertIn("--yes", self.results_in(folder)["reason"])
        self.assertEqual(asked, [])
        self.assertFalse(self.consent.exists())

    def test_the_child_gives_the_runner_an_env_without_a_terminal(self):
        outcome = self.started()
        with mock.patch.object(runner, "run", return_value=runner.Outcome(0, outcome.run_id, outcome.folder)) as spy:
            launch.child(outcome.folder, self.env(interactive=True))
        (options, env), kwargs = spy.call_args
        self.assertIs(env.interactive, False)
        self.assertEqual((options.from_request, options.detach), (str(outcome.folder), False))
        self.assertEqual([t["id"] for t in kwargs["tests"]], ["t1"])

    def test_a_child_given_the_yes_of_its_parent_runs_without_a_question(self):
        self.fake_run = FakeRun()
        outcome = self.started(yes=True)
        done = launch.child(outcome.folder, self.env(interactive=True, run_test=self.fake_test(),
                                                     ask=mock.Mock(side_effect=AssertionError("asked"))))
        self.assertEqual(done.exit_code, 0)
        self.assertFalse(self.consent.exists())

    def test_a_child_with_a_bad_request_writes_a_refused_results(self):
        cases = (("not json", "{{"), ("no schema", json.dumps({"options": {}})),
                 ("unknown option", json.dumps({"schema": "strata/1", "options": {"bogus": 1}})),
                 ("tests not a list", json.dumps({"schema": "strata/1", "options": {}, "tests": 5})))
        for name, text in cases:
            with self.subTest(name):
                self.err.clear()
                run_id, folder = runfolder.new_run(self.runs, datetime.datetime(2026, 12, 16, 10, 0, len(name)))
                (folder / runfolder.REQUEST).write_text(text, encoding="utf-8")
                done = launch.child(folder, self.env(run_test=self.fake_test()))
                self.assertEqual(done.exit_code, 2)
                data = self.results_in(folder)
                self.assertEqual((data["status"], data["exitCode"], data["runId"]), ("refused", 2, run_id))
                self.assertIn("request.json", data["reason"])
                self.assertEqual(len(self.err), 1)
                self.assertTrue(self.err[0].startswith("strata: "))
                self.assertIn("request.json", self.err[0])
                self.assertEqual(self.fake_run.calls, [])
                self.assertEqual(control.status(self.runs, run_id)["status"], "refused")


class ReplayCase(LaunchCase):
    def setUp(self):
        super().setUp()
        shutil.copytree(FIXTURE, self.runs)
        self.original = self.runs / "2026-12-10_09-00-00"
        self.recent("https://stg.etisalat.eg/a")

    def replay_options(self, target="F-0001", run=RUN_ID, **changes):
        changes.setdefault("replay", {"target": target, "run": run, "untilFirst": False})
        return self.run_options(**changes)

    def original_finding(self):
        data = json.loads((self.original / runfolder.RESULTS).read_text(encoding="utf-8"))
        return next(f for f in data["findings"] if f["id"] == "F-0001")

    def new_runs(self):
        return [path for path in self.run_folders() if path != self.original]

    def replay_test(self, came_back=True, logged_in=True, seen=None, ran=True, burst_extra=None):
        """A `run_test` that writes the manifest like the real one and, when asked, finds the recorded crash again."""
        def run_test(session, test):
            if seen is not None:
                seen.append(test)
            folder = session.runlog.test_folder(test["id"])
            session.hooks.test_started(test, folder)
            activity = "com.etisalat/.MainActivity" if logged_in else None
            session.hooks.opened(test["id"], SimpleNamespace(activity=activity, state="confirmed"))
            session.runlog.emit("test-started", test=test["id"], screen=test["screen"]["id"],
                                recipe=test["recipe"]["name"])
            state = "passed"
            if came_back:
                found = Detection("crash", RECORDED_SIGNATURE, "com.example.shop.pay.BillActivity.onCreate", [],
                                  "10:00:03.000", None, "")
                finding = session.hooks.parts[0].findings.add(found, test["id"], 1, 3)
                state = "found"
            result = engine.blank_result(test, state, None)
            if ran:
                result["bursts"] = [{"n": 1, "seed": test["seed"], "events": 1, **(burst_extra or {})}]
                result["events"]["sent"] = 1
            else:
                state = result["state"] = "aborted"
                result["reason"], result["signal"] = "logged out", "logged-out"
            if came_back:
                result["findingIds"] = [finding["id"]]
            session.runlog.emit("test-ended", test=test["id"], state=state, reason=None)
            return result
        return run_test


class ReplayTest(ReplayCase):
    def test_replay_runs_one_test_built_from_the_manifest(self):
        seen = []
        outcome = launch.replay(self.replay_options(), self.env(run_test=self.replay_test(False, seen=seen)))
        self.assertEqual(outcome.exit_code, 0)
        (test,) = seen
        self.assertEqual((test["id"], test["screen"]["id"], test["seed"]), ("t1", "PayBill", 7))
        self.assertEqual(test["recipe"]["name"], "fast")
        self.assertEqual(test["replayOf"], {"run": RUN_ID, "target": "F-0001"})
        self.assertEqual(Path(test["replay"]["bursts"][0]["eventsFile"]).parent.parent.name, "t2")
        self.assertEqual(Path(test["replay"]["folder"]), self.original / "tests" / "t2")
        data = self.results_in(outcome.folder)
        self.assertEqual([t["id"] for t in data["tests"]], ["t1"])
        request = self.request_of(outcome.folder)
        self.assertEqual(request["options"]["replay"], self.replay_options().replay)
        self.assertEqual(self.new_runs(), [outcome.folder])

    def test_replay_shows_its_class_before_it_starts(self):
        for mode in ("text", "json"):
            with self.subTest(mode):
                self.out.clear()
                self.device.log.clear()
                self.cold(log_line(50, APP_PID, request(STAGING)))
                at_print = []

                def write(line):
                    if not self.out:
                        at_print.append(FORCE_STOP in self.device.log)
                    self.out.append(line)

                options = self.replay_options(json=mode == "json")
                seen = []
                launch.replay(options, self.env(write=write, run_test=self.replay_test(False, seen=seen)))
                self.assertEqual(at_print, [False])  # said before the app was touched
                if mode == "text":
                    self.assertTrue(self.out[0].startswith("Replay of F-0001 from run %s: " % RUN_ID), self.out[0])
                    first = self.out[0].split(": ", 1)[1].strip()
                    lines = [line.strip() for line in self.out[1:] if "not compared" in line]
                    self.assertTrue(any("start.loggedIn not compared" in line for line in lines), self.out)
                else:
                    shown = json.loads(self.out[0])
                    self.assertEqual(sorted(shown), ["class", "differs", "type"])
                    self.assertEqual(shown["type"], "replay-class")
                    self.assertIn("start.loggedIn not compared", shown["differs"])
                    first = shown["class"]
                self.assertTrue(first)
                self.assertEqual(len(seen), 1)

    def test_replay_records_whether_the_finding_came_back_with_the_new_runs_class(self):
        outcome = launch.replay(self.replay_options(), self.env(run_test=self.replay_test(True)))
        self.assertEqual(outcome.exit_code, 1)
        shown = self.original_finding()["replay"]
        self.assertEqual(shown["reproduced"], {"times": 1, "of": 1})
        self.assertNotIn("start.loggedIn not compared", shown["differs"])  # the new run's own manifest knows it
        self.assertTrue(shown["class"])
        self.assertEqual(self.out[-1], "Came back: yes\n")
        self.out.clear()
        self.cold(log_line(50, APP_PID, request(STAGING)))
        outcome = launch.replay(self.replay_options(json=True), self.env(run_test=self.replay_test(False)))
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(self.original_finding()["replay"]["reproduced"], {"times": 1, "of": 2})
        last = json.loads(self.out[-1])
        self.assertEqual(sorted(last), ["cameBack", "class", "differs", "target", "type"])
        self.assertEqual((last["type"], last["target"], last["cameBack"]), ("replay-recorded", "F-0001", False))
        self.assertEqual(last["class"], self.original_finding()["replay"]["class"])

    def test_a_replay_that_left_out_recorded_taps_is_recorded_best_effort(self):
        """T-005 step 2c: what the run's own bursts say (taps left out) reaches the class recorded in the finding."""
        extra = {"aim": {"dumps": 1, "failed": 0, "leftOut": 2}}
        launch.replay(self.replay_options(), self.env(run_test=self.replay_test(False, burst_extra=extra)))
        shown = self.original_finding()["replay"]
        self.assertEqual(shown["class"], "best-effort")
        self.assertTrue(any("2 recorded taps were left out" in line for line in shown["differs"]), shown["differs"])

    def test_the_class_after_the_run_is_printed_when_it_differs_from_the_one_before(self):
        extra = {"aim": {"dumps": 1, "failed": 0, "leftOut": 2}}
        launch.replay(self.replay_options(), self.env(run_test=self.replay_test(False, burst_extra=extra)))
        text = "".join(self.out)
        self.assertIn("Replay class after the run: best-effort", text)
        self.assertIn("2 recorded taps were left out", text)
        self.out.clear()
        self.cold(log_line(50, APP_PID, request(STAGING)))
        launch.replay(self.replay_options(json=True), self.env(run_test=self.replay_test(False, burst_extra=extra)))
        last = json.loads(self.out[-1])
        self.assertEqual(last["class"], "best-effort")
        self.assertTrue(any("2 recorded taps were left out" in line for line in last["differs"]), last)

    def test_a_replay_whose_run_was_refused_records_nothing(self):
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]  # a production backend: never tapped
        before = (self.original / runfolder.RESULTS).read_bytes()
        outcome = launch.replay(self.replay_options(), self.env(run_test=self.replay_test(True)))
        self.assertEqual(outcome.exit_code, 2)
        self.assertEqual((self.original / runfolder.RESULTS).read_bytes(), before)

    def test_a_refused_replay_exits_2_before_the_device_and_writes_nothing(self):
        before = (self.original / runfolder.RESULTS).read_bytes()
        listing = sorted(str(p.relative_to(self.runs)) for p in self.runs.rglob("*"))

        def edit(change):
            path = self.original / "tests" / "t1" / "manifest.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            change(data)
            path.write_text(json.dumps(data), encoding="utf-8")

        for name, change in (
                ("a Tap under noTap", lambda d: d["recipe"].update(noTap=True, mix={"scroll": 80, "back": 20})),
                ("an events file outside the test folder",
                 lambda d: d["bursts"][0].update(eventsFile="../../../../outside.mks"))):
            with self.subTest(name):
                shutil.copyfile(FIXTURE / "2026-12-10_09-00-00" / "tests" / "t1" / "manifest.json",
                                self.original / "tests" / "t1" / "manifest.json")
                edit(change)
                self.out.clear()
                self.err.clear()
                with mock.patch.object(runner, "run", side_effect=AssertionError("must not run")):
                    outcome = launch.replay(self.replay_options("t1"), self.env())
                self.assertEqual(outcome, runner.Outcome(2, None, None))
                self.assertEqual(self.fake_run.calls, [])
                self.assertEqual(self.device.log, [])
                self.assertEqual(len(self.err), 1)
                self.assertTrue(self.err[0].startswith("strata: "))
                self.assertEqual((self.original / runfolder.RESULTS).read_bytes(), before)
                self.assertEqual(sorted(str(p.relative_to(self.runs)) for p in self.runs.rglob("*")), listing)
                self.assertFalse(self.locks.exists())

    def test_a_replay_of_nothing_is_refused(self):
        for name, replay_option in (("no such finding", {"target": "F-0099", "run": RUN_ID, "untilFirst": False}),
                                    ("no such run", {"target": "F-0001", "run": "run-1", "untilFirst": False}),
                                    ("keys missing", {"target": "F-0001"})):
            with self.subTest(name):
                self.err.clear()
                outcome = launch.replay(self.run_options(replay=replay_option), self.env())
                self.assertEqual(outcome, runner.Outcome(2, None, None))
                self.assertEqual(len(self.err), 1)
                self.assertEqual(self.fake_run.calls, [])

    def test_a_detached_replay_is_recorded_by_the_child(self):
        found = replay.load(str(self.runs), "F-0001", RUN_ID)
        catalogue = runner.profile_for(self.replay_options())[1]
        test = replay.build_test(found, catalogue, False)
        options = self.replay_options(detach=True)
        outcome = launch.detach(options, self.env(), tests=[test])
        self.assertEqual(outcome.exit_code, 0)
        request = self.request_of(outcome.folder)
        self.assertEqual(request["options"]["replay"], options.replay)
        self.assertEqual([t["id"] for t in request["tests"]], ["t1"])
        self.assertEqual(self.original_finding()["replay"]["reproduced"], {"times": 0, "of": 0})  # not yet
        done = launch.child(outcome.folder, self.env(run_test=self.replay_test(True)))
        self.assertEqual(done.exit_code, 1)
        shown = self.original_finding()["replay"]
        self.assertEqual(shown["reproduced"], {"times": 1, "of": 1})
        self.assertNotIn("start.loggedIn not compared", shown["differs"])

    def test_a_detached_replay_of_the_latest_run_pins_the_run_it_resolved(self):
        options = self.replay_options(run="latest", detach=True)
        outcome = launch.replay(options, self.env())
        self.assertEqual(outcome.exit_code, 0)
        request = self.request_of(outcome.folder)
        self.assertEqual(request["options"]["replay"], {"target": "F-0001", "run": RUN_ID, "untilFirst": False})
        done = launch.child(outcome.folder, self.env(run_test=self.replay_test(True)))  # `latest` is now its own folder
        self.assertEqual(done.exit_code, 1)
        self.assertEqual(self.original_finding()["replay"]["reproduced"], {"times": 1, "of": 1})

    def test_replay_with_detach_goes_through_detach_with_its_test(self):
        with mock.patch.object(launch, "detach", return_value=runner.Outcome(0, "run-1", None)) as spy:
            outcome = launch.replay(self.replay_options(detach=True), self.env())
        self.assertEqual(outcome, runner.Outcome(0, "run-1", None))
        (options, env), kwargs = spy.call_args
        self.assertTrue(options.detach)
        self.assertEqual([t["id"] for t in kwargs["tests"]], ["t1"])
        self.assertEqual(kwargs["tests"][0]["replayOf"], {"run": RUN_ID, "target": "F-0001"})
        self.assertEqual(self.fake_run.calls, [])  # the device is read by detach, not twice

    def test_a_child_that_cannot_read_the_new_manifest_records_nothing_and_says_why(self):
        found = replay.load(str(self.runs), "F-0001", RUN_ID)
        test = replay.build_test(found, runner.profile_for(self.replay_options())[1], False)
        outcome = launch.detach(self.replay_options(detach=True), self.env(), tests=[test])

        def run_test(session, test):  # a test that wrote no manifest
            return self.replay_test(True)(session, test)

        real = launch.manifest.read_manifest

        def read_manifest(path):  # the recorded run's manifest reads as before; the new run's is broken
            if outcome.folder.name in str(path):
                raise Refused("the manifest is broken")
            return real(path)

        with mock.patch("strata.launch.manifest.read_manifest", side_effect=read_manifest):
            done = launch.child(outcome.folder, self.env(run_test=run_test))
        self.assertEqual(done.exit_code, 1)  # the exit code stays the run's
        self.assertEqual(self.original_finding()["replay"]["reproduced"], {"times": 0, "of": 0})
        self.assertIn("strata: the manifest is broken\n", self.err)


class ChildReplayTest(ReplayCase):
    """A detached child sends only what its parent could have sent: a hand-edited request never widens a replay."""

    def request_folder(self, options, tests):
        run_id, folder = runfolder.new_run(self.runs, datetime.datetime(2026, 12, 16, 10, 0, 0))
        options = dataclasses.replace(options, from_request=str(folder))
        runfolder.write_json(folder / runfolder.REQUEST, runner.options_to_request(options, tests))
        return run_id, folder

    def built(self, target="t1"):
        found = replay.load(str(self.runs), target, RUN_ID)
        catalogue = runner.profile_for(self.replay_options())[1]
        return replay.build_test(found, catalogue, False)

    def assert_refused_before_the_device(self, folder, run_id, before):
        done = launch.child(folder, self.env(run_test=self.replay_test(False)))
        self.assertEqual(done.exit_code, 2)
        data = self.results_in(folder)
        self.assertEqual((data["status"], data["exitCode"], data["runId"]), ("refused", 2, run_id))
        self.assertEqual(self.fake_run.calls, [])
        self.assertEqual(self.device.log, [])
        self.assertFalse([c for c in self.device.log if "monkey" in c])
        self.assertEqual((self.original / runfolder.RESULTS).read_bytes(), before)
        self.assertEqual(len(self.err), 1)
        self.assertTrue(self.err[0].startswith("strata: "))
        self.assertEqual(control.status(self.runs, run_id)["status"], "refused")
        return data

    def test_a_request_that_swaps_in_an_events_file_with_taps_is_refused_before_the_device(self):
        self.device.cold_lines = [log_line(50, APP_PID, request(PRODUCTION))]  # a production backend, acknowledged
        before = (self.original / runfolder.RESULTS).read_bytes()
        outside = self.tmp / "taps.mks"
        outside.write_text((self.original / "tests" / "t1" / "bursts" / "b001.mks").read_text(encoding="utf-8"),
                           encoding="utf-8")

        def no_tap(test):
            test["recipe"].update(noTap=True, mix={"scroll": 80, "back": 20})

        def other_file(test):
            test["replay"]["bursts"][0]["eventsFile"] = str(outside)

        def other_folder(test):
            test["replay"]["folder"] = str(self.tmp)

        def more_stressors(test):
            test["replay"]["stressors"].append({"burst": 1, "name": "rotation", "values": {"rotation": 90}})

        def another_screen(test):
            test["screen"] = dict(test["screen"], id="MyUsage")

        for name, change in (("noTap with the file's Taps", lambda test: (no_tap(test), other_file(test))),
                             ("another events file", other_file), ("another test folder", other_folder),
                             ("a stressor that was not recorded", more_stressors), ("another screen", another_screen)):
            with self.subTest(name):
                self.err.clear()
                self.device.log.clear()
                test = json.loads(json.dumps(self.built()))
                change(test)
                run_id, folder = self.request_folder(self.replay_options("t1", allow_production_backend=True), [test])
                self.assert_refused_before_the_device(folder, run_id, before)

    def test_a_request_whose_test_is_not_the_replays_is_refused(self):
        before = (self.original / runfolder.RESULTS).read_bytes()
        _, _, _, plain = runner.tests_for(self.run_options(), self.env())
        for name, tests in (("a plain test under a replay", plain), ("two tests", [self.built(), self.built()]),
                            ("no test", [])):
            with self.subTest(name):
                self.err.clear()
                run_id, folder = self.request_folder(self.replay_options("t1"), tests)
                self.assert_refused_before_the_device(folder, run_id, before)

    def test_a_test_with_recorded_input_is_refused_when_the_request_is_not_a_replay(self):
        before = (self.original / runfolder.RESULTS).read_bytes()
        for name, key in (("replay block", "replay"), ("replayOf", "replayOf")):
            with self.subTest(name):
                self.err.clear()
                test = json.loads(json.dumps(self.built()))
                run_id, folder = self.request_folder(self.run_options(), [test])
                data = self.assert_refused_before_the_device(folder, run_id, before)
                self.assertIn("replay", data["reason"])
                test.pop("replay")
                test.pop("replayOf")
                test[key] = {"run": RUN_ID} if key == "replayOf" else {"bursts": []}
                self.err.clear()
                run_id, folder = self.request_folder(self.run_options(), [test])
                self.assert_refused_before_the_device(folder, run_id, before)

    def test_a_recording_that_breaks_the_rules_is_refused_in_the_child_too(self):
        before = (self.original / runfolder.RESULTS).read_bytes()
        test = json.loads(json.dumps(self.built()))
        path = self.original / "tests" / "t1" / "manifest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["recipe"].update(noTap=True, mix={"scroll": 80, "back": 20})  # its files hold Taps
        path.write_text(json.dumps(data), encoding="utf-8")
        run_id, folder = self.request_folder(self.replay_options("t1", allow_production_backend=True), [test])
        self.assert_refused_before_the_device(folder, run_id, before)

    def test_the_child_runs_the_replays_own_test(self):
        seen = []
        test = self.built()
        run_id, folder = self.request_folder(self.replay_options("t1"), [json.loads(json.dumps(test))])
        done = launch.child(folder, self.env(run_test=self.replay_test(False, seen=seen)))
        self.assertEqual(done.exit_code, 0)
        self.assertEqual([json.loads(json.dumps(t)) for t in seen], [json.loads(json.dumps(test))])

    def edit_catalogue(self, change):
        path = self.profile_folder / "catalogue.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        change(next(entry for entry in data["screens"] if entry["id"] == "Home"))
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_a_request_whose_screen_is_not_the_catalogues_is_refused_before_the_device(self):
        before = (self.original / runfolder.RESULTS).read_bytes()
        self.edit_catalogue(lambda entry: entry.update(noCapture=True))
        _, _, _, honest = runner.tests_for(self.run_options(), self.env())
        self.assertIs(honest[0]["screen"]["noCapture"], True)

        def drop_no_capture(test):
            test["screen"].pop("noCapture")

        def change_url(test):
            test["screen"]["open"]["url"] = "https://evil.example/?x=1"

        def change_kind(test):
            test["screen"]["open"] = {"kind": "app"}

        def unknown(test):
            test["screen"] = dict(test["screen"], id="Nowhere")

        for name, change in (("noCapture dropped", drop_no_capture), ("open.url changed", change_url),
                             ("open.kind changed", change_kind), ("a screen not in the catalogue", unknown)):
            with self.subTest(name):
                self.err.clear()
                tests = json.loads(json.dumps(honest))
                change(tests[0])
                run_id, folder = self.request_folder(self.run_options(), tests)
                self.assert_refused_before_the_device(folder, run_id, before)

    def test_an_honest_request_is_not_refused_for_its_screens(self):
        self.edit_catalogue(lambda entry: entry.update(noCapture=True))
        for name, options in (("screens and recipes", self.run_options()), ("a plan", self.options(plan="two-tests"))):
            with self.subTest(name):
                self.cold(log_line(50, APP_PID, request(STAGING)))
                outcome = launch.detach(options, self.env())
                self.assertEqual(outcome.exit_code, 0)
                done = launch.child(outcome.folder, self.env(run_test=self.fake_test()))
                self.assertEqual(done.exit_code, 0)

    def test_a_child_never_makes_a_dry_run_of_a_request(self):
        outcome = self.started()
        with mock.patch.object(runner, "run", return_value=runner.Outcome(0, outcome.run_id, outcome.folder)) as spy:
            data = self.request_of(outcome.folder)
            data["options"]["dry_run"] = True
            runfolder.write_json(outcome.folder / runfolder.REQUEST, data)
            launch.child(outcome.folder, self.env())
        self.assertIs(spy.call_args.args[0].dry_run, False)


class AfterReplayTest(ReplayCase):
    """The answer is recorded only when the replay really sent its bursts (R4)."""

    def finished(self, state="passed", bursts=True, exit_code=0):
        folder = self.tmp / "finished"
        folder.mkdir(exist_ok=True)
        entry = {"id": "t1", "state": state, "bursts": [{"n": 1}] if bursts else []}
        (folder / runfolder.RESULTS).write_text(json.dumps({"findings": [], "tests": [entry]}), encoding="utf-8")
        return runner.Outcome(exit_code, "run-x", folder)

    def test_a_replay_that_did_not_run_its_bursts_records_nothing_and_says_so(self):
        before = (self.original / runfolder.RESULTS).read_bytes()
        cases = (("stopped", self.finished(exit_code=3)), ("refused", self.finished(exit_code=2)),
                 ("not run", self.finished("notrun")), ("blocked", self.finished("blocked")),
                 ("error", self.finished("error")), ("no input sent", self.finished(bursts=False)))
        for name, outcome in cases:
            with self.subTest(name):
                self.err.clear()
                with mock.patch.object(runner, "run", return_value=outcome), \
                        mock.patch.object(replay, "record", side_effect=AssertionError("recorded")):
                    done = launch.replay(self.replay_options(), self.env())
                self.assertEqual(done, outcome)  # the exit code stays the run's
                self.assertEqual(len(self.err), 1)
                self.assertTrue(self.err[0].startswith("strata: "), self.err)
                self.assertIn("not recorded", self.err[0])
                self.assertNotIn("Came back: yes\n", self.out)
                self.assertEqual((self.original / runfolder.RESULTS).read_bytes(), before)

    def test_a_replay_stopped_at_a_login_screen_records_nothing(self):
        before = (self.original / runfolder.RESULTS).read_bytes()
        done = launch.replay(self.replay_options(), self.env(run_test=self.replay_test(False, ran=False)))
        self.assertNotEqual(done.exit_code, 0)
        self.assertEqual((self.original / runfolder.RESULTS).read_bytes(), before)
        self.assertTrue([line for line in self.err if "not recorded" in line])


if __name__ == "__main__":
    unittest.main()
