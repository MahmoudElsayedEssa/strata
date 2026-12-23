import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from strata import engine, ready, rules
from strata.adb import DeviceTimeout
from strata.device import AppFacts, DeviceFacts, read_app
from strata.errors import Refused
from strata.journal import STOP_MONKEY, Journal
from strata.runlog import RunLog
from tests.fakes import FakeDevice

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written"
LOCKED, UNLOCKED = "mKeyguardShowing=true", "mKeyguardShowing=false"
RAISE = "settings put system screen_off_timeout 1800000"
PUT_BACK = "settings put system screen_off_timeout 60000"
LAUNCHER_QUERY = "cmd package query-activities --brief -a android.intent.action.MAIN -c android.intent.category.LAUNCHER {}"
STATES = {"passed", "found", "aborted", "error", "notrun"}


def fixture(name):
    return (WRITTEN / name).read_text(encoding="utf-8").strip()


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def make_tests(count, no_tap=(), **aim):
    return [{"id": f"t{n}", "n": n, "screen": {"id": f"s{n}", "name": "Screen"},
             "recipe": {"name": "mix", "noTap": n in no_tap, **aim}, "seed": 10 + n, "events": 100}
            for n in range(1, count + 1)]


def result_for(test, state="passed", reason=None, **more):
    result = {"id": test["id"], "n": test["n"], "screen": {"id": test["screen"]["id"], "confirmed": "confirmed"},
              "recipe": {"name": test["recipe"]["name"], "noTap": test["recipe"].get("noTap") is True},
              "seed": test["seed"], "events": {"planned": test["events"], "sent": test["events"]},
              "state": state, "reason": reason, "findingIds": [], "findings": [], "metrics": None, "bursts": [],
              "stressors": [], "recoveries": [], "reopens": 0, "signal": None}
    result.update(more)
    return result


class FakeRunTest:
    """Stands in for bursts.run_test: calls an action per test id, then ends the test like 5g does."""

    def __init__(self, rig, actions=None):
        self.rig, self.actions, self.calls = rig, actions or {}, []

    def __call__(self, session, test):
        self.calls.append(dict(test))
        action = self.actions.get(test["id"])
        more = (action(session, test) if action else None) or {}
        result = result_for(test, **more)
        session.runlog.emit("test-ended", test=test["id"], state=result["state"], reason=result["reason"])
        return result


class Rig:
    def __init__(self, tests=None, profile=None, extra=None, app=None):
        tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(tmp.name)
        self._tmp = tmp
        self.clock = Clock()
        answers = {ready.LOCK_COMMAND: UNLOCKED, engine.BOOT_ID: "boot-1"}
        answers.update(extra or {})
        self.device = FakeDevice(settings={"system screen_off_timeout": "60000"}, answers=answers)
        self.journal = Journal(self.device, "S1", folder=self.tmp / "journal")
        self.runlog = RunLog(self.tmp / "strata-runs" / "run-1", self.clock)
        self.tests = tests if tests is not None else make_tests(2)
        app = app or AppFacts("com.example", "1.0", 10, True, "com.example/.Main")
        self.session = engine.Session(
            device=self.device, journal=self.journal, profile=profile if profile is not None else {}, app=app,
            facts=DeviceFacts(serial="S1", emulator=True), policy=None, runlog=self.runlog, stressors={},
            clock=self.clock, sleep=self.clock.sleep)
        self.script = FakeRunTest(self)

    def close(self):
        self.runlog.close()
        self._tmp.cleanup()

    def run(self, actions=None, backend_class="test", **kwargs):
        self.script.actions = actions or {}
        return engine.run_plan(self.session, self.tests, backend_class, run_test=self.script, **kwargs)

    def events(self):
        text = (self.runlog.folder / "events.ndjson").read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines()]

    def states(self, run):
        return {t["id"]: (t["state"], t["reason"]) for t in run["tests"]}


def rig(testcase, **kwargs):
    made = Rig(**kwargs)
    testcase.addCleanup(made.close)
    return made


def etisalat_app():
    reader = FakeDevice(answers={"dumpsys package com.etisalat": fixture("dumpsys-package-com.etisalat.txt"),
                                 LAUNCHER_QUERY.format("com.etisalat"): fixture("launcher-query-com.etisalat.txt")})
    return read_app(reader, "com.etisalat")


class Connected:
    """`connected()` answering a fixed list, then True."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def __call__(self):
        self.calls += 1
        return self.answers.pop(0) if self.answers else True


class RefusalTest(unittest.TestCase):
    def test_tap_recipe_on_production_is_refused_before_the_device_is_touched(self):
        for cls in ("production", "unknown"):
            with self.subTest(cls=cls):
                r = rig(self, tests=make_tests(2, no_tap=(2,)))
                with self.assertRaises(Refused):
                    r.run(backend_class=cls, acknowledged=True)
                self.assertEqual(r.device.log, [])
                self.assertEqual(r.script.calls, [])
        r = rig(self, tests=make_tests(1, no_tap=(1,)))
        with self.assertRaises(Refused):  # not acknowledged
            r.run(backend_class="production")
        self.assertEqual(r.device.log, [])

    def test_an_empty_plan_is_refused_before_the_device_is_touched(self):
        r = rig(self, tests=[])
        with self.assertRaises(Refused) as caught:
            r.run()
        self.assertIn("no tests", str(caught.exception))
        self.assertEqual(r.device.log, [])
        self.assertEqual(r.script.calls, [])

    def test_a_lock_read_that_fails_is_a_refusal(self):
        for name, error in (("timeout", DeviceTimeout("no answer")), ("ctrl-c", KeyboardInterrupt())):
            with self.subTest(name):
                r = rig(self)

                def fail(error=error):
                    raise error
                r.device.on(ready.LOCK_COMMAND, fail)
                with self.assertRaises(Refused) as caught:
                    r.run()
                self.assertTrue(str(caught.exception))
                self.assertEqual(r.device.log, [ready.LOCK_COMMAND])
                self.assertEqual(r.script.calls, [])
                self.assertFalse((r.runlog.folder / "events.ndjson").exists() and r.events())

    def test_refused_tests_are_ended_right_after_run_started(self):
        r = rig(self, tests=make_tests(3, no_tap=(2,)))
        seen = []
        r.device.on(engine.BOOT_ID, lambda: seen.append([(e["type"], e.get("test")) for e in r.events()]))
        run = r.run(backend_class="production", acknowledged=True, skip_refused=True)
        self.assertEqual(seen[0], [("run-started", None), ("test-ended", "t1"), ("test-ended", "t3")])
        ended = [e for e in r.events() if e["type"] == "test-ended" and e["test"] == "t1"]
        self.assertEqual((ended[0]["state"], ended[0]["reason"]), ("notrun", rules.NOT_ALLOWED))
        self.assertEqual(r.states(run)["t1"], ("notrun", rules.NOT_ALLOWED))

    def test_skip_refused_marks_tap_tests_not_run(self):
        r = rig(self, tests=make_tests(3, no_tap=(2,)))
        run = r.run(backend_class="production", acknowledged=True, skip_refused=True)
        self.assertEqual([c["id"] for c in r.script.calls], ["t2"])
        self.assertEqual(r.states(run), {"t1": ("notrun", rules.NOT_ALLOWED), "t2": ("passed", None),
                                         "t3": ("notrun", rules.NOT_ALLOWED)})
        self.assertEqual([t["id"] for t in run["tests"]], ["t1", "t2", "t3"])
        ended = [e for e in r.events() if e["type"] == "test-ended" and e["test"] == "t1"]
        self.assertEqual(ended[0]["state"], "notrun")
        self.assertEqual(run["exitCode"], 3)

    def test_locked_screen_before_the_run_is_refused(self):
        r = rig(self, extra={ready.LOCK_COMMAND: LOCKED})
        with self.assertRaises(Refused):
            r.run()
        self.assertEqual(r.script.calls, [])
        self.assertEqual(r.device.log, [ready.LOCK_COMMAND])
        self.assertEqual(r.journal.pending(), [])


class ScreenTest(unittest.TestCase):
    def test_screen_timeout_is_raised_before_the_first_test_and_again_after_each_restore(self):
        r = rig(self, tests=make_tests(3))
        seen = []

        def look(session, test):
            seen.append((r.device.log.count(RAISE), r.device.log.count(PUT_BACK)))
        r.run({"t1": look, "t2": look, "t3": look})
        self.assertEqual(seen, [(1, 0), (2, 1), (3, 2)])
        self.assertLess(r.device.log.index(ready.LOCK_COMMAND), r.device.log.index(RAISE))
        self.assertLess(r.device.log.index(engine.BOOT_ID), r.device.log.index(RAISE))

    def test_device_settings_are_put_back_after_every_test(self):
        r = rig(self)
        before_second = []

        def change(session, test):
            session.journal.change("system font_scale", read="settings get system font_scale",
                                   apply="settings put system font_scale 1.3", restore="settings put system font_scale {original}")

        def look(session, test):
            before_second.append(dict(r.device.settings))
        r.device.settings["system font_scale"] = "1.0"
        run = r.run({"t1": change, "t2": look})
        self.assertEqual(before_second[0]["system font_scale"], "1.0")
        self.assertEqual(r.device.settings["system screen_off_timeout"], "60000")
        self.assertEqual(r.journal.pending(), [])
        self.assertTrue(run["restored"])
        self.assertEqual(run["problems"], [])

    def test_lock_before_a_test_waits_and_goes_on_after_unlock(self):
        r = rig(self)
        asked = []

        def lock_now(session, test):
            r.device.answers[ready.LOCK_COMMAND] = LOCKED

            def unlock_after_three_questions():
                asked.append(1)
                if len(asked) >= 3:
                    r.device.answers[ready.LOCK_COMMAND] = UNLOCKED
            r.device.on(ready.LOCK_COMMAND, unlock_after_three_questions)
        started = r.clock.now
        run = r.run({"t1": lock_now})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1", "t2"])
        self.assertEqual(r.states(run), {"t1": ("passed", None), "t2": ("passed", None)})
        self.assertGreaterEqual(r.clock.now - started, ready.UNLOCK_INTERVAL_S)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["exitCode"], 0)

    def test_lock_not_lifted_in_60_seconds_interrupts_the_run(self):
        r = rig(self, tests=make_tests(3))
        started = r.clock.now
        run = r.run({"t1": lambda s, t: r.device.answers.update({ready.LOCK_COMMAND: LOCKED})})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1"])
        self.assertEqual(r.states(run), {"t1": ("passed", None), "t2": ("notrun", "not run: screen locked"),
                                         "t3": ("notrun", "not run: screen locked")})
        self.assertEqual((run["status"], run["exitCode"]), ("interrupted", 3))
        self.assertIn("locked", run["reason"])
        self.assertGreaterEqual(r.clock.now - started, 60)
        self.assertEqual(r.events()[-1]["type"], "run-ended")
        self.assertTrue(run["restored"])

    def test_a_stop_at_once_during_the_lock_wait_returns_the_summary(self):
        r = rig(self, tests=make_tests(3))

        def interrupted_sleep(seconds):
            raise KeyboardInterrupt

        def lock(session, test):
            r.device.answers[ready.LOCK_COMMAND] = LOCKED
            session.sleep = interrupted_sleep
        run = r.run({"t1": lock})
        self.assertEqual(r.states(run), {"t1": ("passed", None), "t2": ("notrun", "not run: stopped"),
                                         "t3": ("notrun", "not run: stopped")})
        self.assertEqual((run["status"], run["reason"], run["exitCode"]), ("stopped", "stopped at once", 3))
        self.assertTrue(run["restored"])
        self.assertEqual(r.events()[-1]["type"], "run-ended")

    def test_a_stop_request_during_the_lock_wait_ends_the_wait(self):
        r = rig(self, tests=make_tests(3))
        asked = []

        def stop():
            asked.append(1)
            return 0 if len(asked) <= 2 else 1
        r.session.stop = stop
        started = r.clock.now
        run = r.run({"t1": lambda s, t: r.device.answers.update({ready.LOCK_COMMAND: LOCKED})})
        self.assertLess(r.clock.now - started, ready.UNLOCK_INTERVAL_S)
        self.assertEqual([c["id"] for c in r.script.calls], ["t1"])
        self.assertEqual(r.states(run), {"t1": ("passed", None), "t2": ("notrun", "not run: stopped"),
                                         "t3": ("notrun", "not run: stopped")})
        self.assertEqual((run["status"], run["reason"], run["exitCode"]), ("stopped", "stopped on request", 3))


class LogoutTest(unittest.TestCase):
    def logged_out(self, r):
        return lambda session, test: {"state": "aborted", "reason": "logged out", "signal": "logged-out"}

    def app_from_device(self):
        return etisalat_app()

    def test_logged_out_with_a_snapshot_goes_on_and_raises_the_screen_timeout_again(self):
        app = self.app_from_device()
        self.assertIsNotNone(app.last_update_time)
        r = rig(self, tests=make_tests(3), app=app, profile={"snapshot": "clean"},
                extra={"dumpsys package com.etisalat": fixture("dumpsys-package-com.etisalat.txt")})
        run = r.run({"t1": self.logged_out(r)})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1", "t2", "t3"])
        self.assertEqual(r.states(run)["t1"], ("aborted", "logged out"))
        self.assertEqual(r.states(run)["t2"], ("passed", None))
        log = r.device.log
        loaded = log.index("emu avd snapshot load clean")
        self.assertLess(log.index(PUT_BACK), loaded)
        self.assertEqual(log.count(RAISE), 3)  # run start, after the first test, after the second
        self.assertIn(RAISE, log[loaded:])
        self.assertEqual(run["status"], "completed")

    def test_logged_out_without_a_snapshot_marks_the_rest_not_run(self):
        r = rig(self, tests=make_tests(3), profile={})
        run = r.run({"t1": self.logged_out(r)})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1"])
        self.assertEqual(r.states(run), {"t1": ("aborted", "logged out"), "t2": ("notrun", ready.NOT_RUN),
                                         "t3": ("notrun", ready.NOT_RUN)})
        self.assertEqual((run["status"], run["exitCode"]), ("interrupted", 3))
        self.assertEqual(run["reason"], ready.NOT_RUN)
        self.assertNotIn("emu avd snapshot load clean", r.device.log)

    def test_a_snapshot_with_another_build_interrupts_the_run_with_its_reason(self):
        app = self.app_from_device()
        text = fixture("dumpsys-package-com.etisalat.txt").replace("versionCode=888", "versionCode=1")
        r = rig(self, app=app, profile={"snapshot": "clean"}, extra={"dumpsys package com.etisalat": text})
        run = r.run({"t1": self.logged_out(r)})
        self.assertEqual(run["status"], "interrupted")
        self.assertIn("different build", run["tests"][1]["reason"])
        self.assertEqual(run["tests"][1]["state"], "notrun")


class DeviceTest(unittest.TestCase):
    def test_device_back_within_60_seconds_goes_on(self):
        r = rig(self, tests=make_tests(3))
        r.session.connected = Connected()
        started = r.clock.now

        def unplug(session, test):
            session.connected = Connected(False, False, False)
        run = r.run({"t1": unplug})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1", "t2", "t3"])
        self.assertEqual(r.states(run)["t1"], ("aborted", "device disconnected"))
        self.assertEqual(r.states(run)["t2"], ("passed", None))
        self.assertGreaterEqual(r.clock.now - started, 6)
        self.assertEqual((run["status"], run["exitCode"]), ("completed", 3))
        last = [e for e in r.events() if e["type"] == "test-ended" and e["test"] == "t1"][-1]
        self.assertEqual((last["state"], last["reason"]), ("aborted", "device disconnected"))

    def test_device_gone_for_60_seconds_marks_the_rest_not_run_and_still_ends_the_log(self):
        r = rig(self, tests=make_tests(3))
        started = r.clock.now

        def unplug(session, test):
            session.connected = lambda: False
        run = r.run({"t1": unplug})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1"])
        self.assertEqual(r.states(run), {"t1": ("aborted", "device disconnected"), "t2": ("notrun", "not run: device lost"),
                                         "t3": ("notrun", "not run: device lost")})
        self.assertEqual((run["status"], run["exitCode"]), ("interrupted", 3))
        self.assertGreaterEqual(r.clock.now - started, engine.WAIT_DEVICE_S)
        self.assertLess(r.clock.now - started, engine.WAIT_DEVICE_S + 10)
        events = r.events()
        self.assertEqual(events[-1]["type"], "run-ended")
        self.assertEqual(events[-1]["status"], "interrupted")
        self.assertEqual({e["test"] for e in events if e["type"] == "test-ended"}, {"t1", "t2", "t3"})
        self.assertEqual([e["state"] for e in events if e["type"] == "test-ended" and e["test"] == "t1"], ["passed", "aborted"])

    def test_device_restart_restores_and_aborts_the_running_test(self):
        r = rig(self, tests=make_tests(3))

        def restart(session, test):
            session.connected = Connected(False, True)
            r.device.answers[engine.BOOT_ID] = "boot-2"
            r.device.settings["system screen_off_timeout"] = "60000"  # a restart can drop a change
        run = r.run({"t1": restart})
        self.assertEqual(r.states(run)["t1"], ("aborted", "device restarted"))
        self.assertEqual([c["id"] for c in r.script.calls], ["t1", "t2", "t3"])
        log = r.device.log
        after = log[log.index(engine.BOOT_ID, log.index(engine.BOOT_ID) + 1):]
        self.assertIn(STOP_MONKEY, after)
        self.assertIn(PUT_BACK, after)
        self.assertLess(after.index(PUT_BACK), after.index(RAISE))
        self.assertTrue(run["restored"])
        self.assertEqual(r.states(run)["t3"], ("passed", None))

    def test_a_second_restart_is_told_from_the_new_boot_id(self):
        r = rig(self, tests=make_tests(3))

        def restart_once(boot):
            def act(session, test):
                session.connected = Connected(False, True)
                r.device.answers[engine.BOOT_ID] = boot
            return act
        run = r.run({"t1": restart_once("boot-2"), "t2": restart_once("boot-2")})
        self.assertEqual(r.states(run)["t1"], ("aborted", "device restarted"))
        self.assertEqual(r.states(run)["t2"], ("aborted", "device disconnected"))

    def test_a_stop_at_once_during_the_device_wait_returns_the_summary(self):
        r = rig(self, tests=make_tests(3))

        def interrupted_sleep(seconds):
            raise KeyboardInterrupt

        def unplug(session, test):
            session.connected = lambda: False
            session.sleep = interrupted_sleep
            return {"metrics": {"launchMs": 900}}
        run = r.run({"t1": unplug})
        self.assertEqual(run["tests"][0]["metrics"], {"launchMs": 900})
        self.assertEqual(r.states(run), {"t1": ("aborted", "device disconnected"), "t2": ("notrun", "not run: stopped"),
                                         "t3": ("notrun", "not run: stopped")})
        self.assertEqual((run["status"], run["reason"], run["exitCode"]), ("stopped", "stopped at once", 3))
        self.assertEqual(r.events()[-1]["type"], "run-ended")
        self.assertEqual([c["id"] for c in r.script.calls], ["t1"])

    def test_a_stop_request_during_the_device_wait_ends_the_wait(self):
        r = rig(self, tests=make_tests(3))

        def unplug(session, test):
            session.connected = lambda: False
            session.stop = lambda: 1
        started = r.clock.now
        run = r.run({"t1": unplug})
        self.assertLess(r.clock.now - started, engine.POLL_S)
        self.assertEqual(r.states(run), {"t1": ("aborted", "device disconnected"), "t2": ("notrun", "not run: stopped"),
                                         "t3": ("notrun", "not run: stopped")})
        self.assertEqual((run["status"], run["reason"], run["exitCode"]), ("stopped", "stopped on request", 3))


class KeepGoingTest(unittest.TestCase):
    def test_strata_error_in_a_test_never_stops_the_plan(self):
        r = rig(self, tests=make_tests(3))
        asked = Connected()
        r.session.connected = asked

        def boom(session, test):
            raise RuntimeError("detector broke")
        run = r.run({"t2": boom})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1", "t2", "t3"])
        state, reason = r.states(run)["t2"]
        self.assertEqual(state, "error")
        self.assertIn("detector broke", reason)
        self.assertEqual(r.states(run)["t3"], ("passed", None))
        errors = [e for e in r.events() if e["type"] == "strata-error"]
        self.assertEqual([e["test"] for e in errors], ["t2"])
        self.assertIn("detector broke", errors[0]["detail"])
        self.assertGreaterEqual(asked.calls, 3)  # asked after every test, the failed one included
        self.assertEqual((run["status"], run["exitCode"]), ("completed", 3))

    def test_stop_request_marks_the_rest_not_run_and_restores(self):
        r = rig(self, tests=make_tests(4))
        flag = [0]
        r.session.stop = lambda: flag[0]
        run = r.run({"t2": lambda s, t: flag.__setitem__(0, 1)})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1", "t2"])
        self.assertEqual(r.states(run), {"t1": ("passed", None), "t2": ("passed", None),
                                         "t3": ("notrun", "not run: stopped"), "t4": ("notrun", "not run: stopped")})
        self.assertEqual((run["status"], run["exitCode"]), ("stopped", 3))
        self.assertTrue(run["restored"])
        self.assertEqual(r.journal.pending(), [])

    def test_the_stopped_signal_of_a_test_ends_the_plan_too(self):
        r = rig(self, tests=make_tests(3))
        run = r.run({"t1": lambda s, t: {"state": "aborted", "reason": "stopped on request", "signal": "stopped"}})
        self.assertEqual(r.states(run)["t2"], ("notrun", "not run: stopped"))
        self.assertEqual(run["status"], "stopped")

    def test_second_stop_request_stops_at_once_and_still_restores(self):
        r = rig(self, tests=make_tests(3))
        marks = []

        def interrupt(session, test):
            marks.append(len(r.device.log))
            raise KeyboardInterrupt
        run = r.run({"t1": interrupt})
        self.assertEqual(r.device.log[marks[0]], STOP_MONKEY)
        self.assertEqual(r.states(run), {"t1": ("aborted", "stopped at once"), "t2": ("notrun", "not run: stopped"),
                                         "t3": ("notrun", "not run: stopped")})
        self.assertEqual(run["status"], "stopped")
        self.assertTrue(run["restored"])
        self.assertEqual(r.device.settings["system screen_off_timeout"], "60000")
        self.assertEqual(r.events()[-1]["type"], "run-ended")

    def test_plan_time_limit_stops_the_run(self):
        r = rig(self, tests=make_tests(3))
        r.tests[0]["recipe"]["maxMinutes"] = 0.5
        run = r.run({"t1": lambda s, t: setattr(r.clock, "now", r.clock.now + 40),
                     "t2": lambda s, t: setattr(r.clock, "now", r.clock.now + 40)}, max_minutes=1)
        self.assertEqual([c.get("maxSeconds") for c in r.script.calls], [30, 20])
        self.assertEqual(r.states(run)["t3"], ("notrun", "not run: time limit"))
        self.assertEqual((run["status"], run["exitCode"]), ("stopped", 3))
        self.assertIn("time limit", run["reason"])
        self.assertNotIn("maxSeconds", r.tests[0])  # the caller's plan is not edited

    def test_no_limit_means_no_max_seconds(self):
        r = rig(self, tests=make_tests(1))
        r.run()
        self.assertNotIn("maxSeconds", r.script.calls[0])

    def test_production_host_mid_run_makes_the_rest_no_tap(self):
        r = rig(self, tests=make_tests(4, no_tap=(4,)))
        run = r.run({"t1": lambda s, t: {"state": "aborted", "reason": "backend changed: api.example.com", "signal": "backend"}})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1", "t4"])
        self.assertEqual(r.states(run)["t2"], ("notrun", rules.NOT_ALLOWED))
        self.assertEqual(r.states(run)["t3"], ("notrun", rules.NOT_ALLOWED))
        self.assertEqual(r.states(run)["t4"], ("passed", None))
        self.assertEqual(run["status"], "completed")

    def test_production_host_mid_run_with_only_tap_tests_left_runs_nothing_more(self):
        r = rig(self, tests=make_tests(3))
        run = r.run({"t1": lambda s, t: {"state": "aborted", "reason": "backend changed", "signal": "backend"}})
        self.assertEqual([c["id"] for c in r.script.calls], ["t1"])
        self.assertEqual(r.states(run)["t2"], ("notrun", rules.NOT_ALLOWED))
        self.assertEqual(r.states(run)["t3"], ("notrun", rules.NOT_ALLOWED))
        self.assertEqual((run["status"], run["exitCode"]), ("interrupted", 3))  # FR-R9
        self.assertTrue(run["reason"])
        self.assertEqual(r.events()[-1]["status"], "interrupted")

    def test_tap_tests_continue_after_a_switch_to_production_only_with_both_flags(self):
        ready = {"blocked_screens": ["a.B"], "login_activities": ["a.L"]}
        switch = {"t1": lambda s, t: {"state": "aborted", "reason": "backend changed", "signal": "backend"}}
        both = ["t1", "t2", "t3", "t4"]
        cases = [(dict(acknowledged=True, taps=True), ready, both),
                 (dict(acknowledged=True, taps=False), ready, ["t1", "t4"]),
                 (dict(acknowledged=False, taps=True), ready, ["t1", "t4"]),
                 (dict(acknowledged=True, taps="false"), ready, ["t1", "t4"]),
                 (dict(acknowledged=True, taps=1), ready, ["t1", "t4"]),
                 (dict(acknowledged=1, taps=True), ready, ["t1", "t4"]),
                 (dict(acknowledged=True, taps=True), {"login_activities": ["a.L"]}, ["t1", "t4"])]
        for kwargs, profile, called in cases:
            with self.subTest(kwargs=kwargs, profile=profile):
                r = rig(self, tests=make_tests(4, no_tap=(4,), aim="elements"), profile=profile)
                r.run(switch, **kwargs)
                self.assertEqual([c["id"] for c in r.script.calls], called)

    def test_a_typing_recipe_on_production_is_refused_or_marked_with_both_flags(self):
        ready = {"blocked_screens": ["a.B"], "login_activities": ["a.L"]}
        tests = make_tests(2, aim="elements")
        tests[1]["recipe"] = {"name": "typer", "noTap": False, "mix": {"tap": 1, "text": 1}}
        r = rig(self, tests=tests, profile=ready)
        with self.assertRaises(Refused) as caught:
            r.run(backend_class="production", acknowledged=True, taps=True)
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertIn("typer", str(caught.exception))
        run = r.run(backend_class="production", acknowledged=True, taps=True, skip_refused=True)
        self.assertEqual(r.states(run)["t2"], ("notrun", rules.NO_TYPING))
        self.assertEqual(r.states(run)["t1"][0], "passed")

    def test_every_test_ends_in_exactly_one_state(self):
        r = rig(self, tests=make_tests(6))

        def boom(session, test):
            raise ValueError("bad")
        run = r.run({"t2": boom, "t3": lambda s, t: {"state": "found", "reason": "crash"},
                     "t4": lambda s, t: {"state": "aborted", "reason": "stopped on request", "signal": "stopped"}})
        self.assertEqual([t["id"] for t in run["tests"]], [f"t{n}" for n in range(1, 7)])
        self.assertEqual([t["state"] for t in run["tests"]], ["passed", "error", "found", "aborted", "notrun", "notrun"])
        self.assertTrue(all(t["state"] in STATES for t in run["tests"]))
        for t in run["tests"]:
            if t["state"] != "passed":
                self.assertTrue(t["reason"], t["id"])
            ended = [e for e in r.events() if e["type"] == "test-ended" and e["test"] == t["id"]]
            self.assertTrue(ended, t["id"])
            self.assertEqual(ended[-1]["state"], t["state"], t["id"])
        for key in ("id", "n", "screen", "recipe", "seed", "events", "state", "reason", "findingIds", "findings", "metrics",
                    "bursts", "stressors", "recoveries", "reopens", "signal", "flow"):
            self.assertIn(key, run["tests"][5])
        self.assertEqual(run["tests"][5]["events"], {"planned": 100, "sent": 0})
        self.assertEqual(run["tests"][5]["recipe"], {"name": "mix", "noTap": False})
        self.assertEqual(run["tests"][5]["screen"]["id"], "s6")

    def test_a_blank_result_has_an_empty_flow(self):
        blank = engine.blank_result({"id": "t1", "n": 1, "screen": {"id": "S"}, "recipe": {"name": "taps"}, "seed": 1, "events": 10},
                                    "notrun", "x")
        self.assertEqual(blank["flow"], {"screens": [], "moves": [], "maxLevel": 0})

    def test_the_session_holds_a_catalogue_list(self):
        r = rig(self, tests=make_tests(1))
        self.assertEqual(r.session.catalogue, [])

    def test_an_engine_failure_still_restores_ends_the_log_and_returns_the_summary(self):
        r = rig(self, tests=make_tests(3))
        calls = []

        def stop():
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("engine broke")
            return 0
        r.session.stop = stop
        run = r.run()
        self.assertEqual((run["status"], run["exitCode"]), ("interrupted", 3))
        self.assertIn("engine broke", run["reason"])
        self.assertEqual(r.states(run), {"t1": ("passed", None), "t2": ("notrun", "not run: Strata failed"),
                                         "t3": ("notrun", "not run: Strata failed")})
        events = r.events()
        self.assertEqual(events[-1]["type"], "run-ended")
        self.assertEqual(events[-1]["status"], "interrupted")
        self.assertEqual(r.journal.pending(), [])
        self.assertEqual(r.device.settings["system screen_off_timeout"], "60000")
        ended = {e["test"] for e in events if e["type"] == "test-ended"}
        self.assertEqual(ended, {"t1", "t2", "t3"})  # the ones that never ran got their end too

    def test_a_stop_at_once_outside_a_test_returns_the_summary(self):
        r = rig(self, tests=make_tests(3))
        calls = []

        def stop():
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return 0
        r.session.stop = stop
        run = r.run()
        self.assertEqual((run["status"], run["reason"], run["exitCode"]), ("stopped", "stopped at once", 3))
        self.assertEqual(r.states(run), {"t1": ("passed", None), "t2": ("notrun", "not run: stopped"),
                                         "t3": ("notrun", "not run: stopped")})
        events = r.events()
        self.assertEqual((events[-1]["type"], events[-1]["status"]), ("run-ended", "stopped"))
        self.assertEqual(r.journal.pending(), [])
        self.assertEqual(r.device.settings["system screen_off_timeout"], "60000")
        self.assertEqual({e["test"] for e in events if e["type"] == "test-ended"}, {"t1", "t2", "t3"})

    def test_a_stop_at_once_while_the_stopped_test_is_put_back_still_ends_that_test(self):
        r = rig(self, tests=make_tests(3))
        real, asked = r.journal.restore, []

        def restore():
            asked.append(1)
            if len(asked) == 1:
                raise KeyboardInterrupt
            return real()
        r.journal.restore = restore

        def interrupt(session, test):
            raise KeyboardInterrupt
        run = r.run({"t1": interrupt})
        self.assertEqual(r.states(run), {"t1": ("aborted", "stopped at once"), "t2": ("notrun", "not run: stopped"),
                                         "t3": ("notrun", "not run: stopped")})
        self.assertEqual(run["tests"][0]["signal"], "stopped")
        self.assertIsNone(run["tests"][0]["screen"]["confirmed"])
        self.assertEqual([t["id"] for t in run["tests"]], ["t1", "t2", "t3"])
        last = [e for e in r.events() if e["type"] == "test-ended" and e["test"] == "t1"][-1]
        self.assertEqual(last["state"], "aborted")
        self.assertTrue(run["restored"])
        self.assertEqual(run["status"], "stopped")

    def test_a_stop_at_once_skips_the_device_wait_and_the_second_restore(self):
        r = rig(self, tests=make_tests(3))
        marks = []

        def interrupt(session, test):
            session.connected = lambda: False
            marks.append(len(r.device.log))
            raise KeyboardInterrupt
        started = r.clock.now
        r.run({"t1": interrupt})
        self.assertEqual(r.clock.now - started, 0)
        self.assertEqual(r.device.log.count(engine.BOOT_ID), 1)
        self.assertEqual(r.device.log[marks[0]:].count(STOP_MONKEY), 2)

    def test_run_started_names_the_run_and_the_test_count(self):
        r = rig(self)
        run = r.run(run_id="run-20261216-1000")
        first = r.events()[0]
        self.assertEqual((first["type"], first["runId"], first["tests"]), ("run-started", "run-20261216-1000", 2))
        self.assertEqual(run["runId"], "run-20261216-1000")
        self.assertEqual(r.events()[-1], {**r.events()[-1], "type": "run-ended", "status": "completed", "exitCode": 0})


class FailingLog:
    """A run log whose disk fills up: `emit` raises OSError after `after` lines."""

    def __init__(self, inner, after):
        self.inner, self.after, self.count = inner, after, 0

    def emit(self, kind, **fields):
        self.count += 1
        if self.count > self.after:
            raise OSError("No space left on device")
        self.inner.emit(kind, **fields)

    def test_folder(self, test_id):
        return self.inner.test_folder(test_id)

    def close(self):
        self.inner.close()


class ClosingLog(FailingLog):
    """A run log that raises a Ctrl-C on `run-ended`, as a stop at once while closing does."""

    def emit(self, kind, **fields):
        if kind == "run-ended":
            raise KeyboardInterrupt()
        super().emit(kind, **fields)  # after `after` lines FailingLog raises its OSError


class LogFailureTest(unittest.TestCase):
    def change_font(self, session, test):
        session.journal.change("system font_scale", read="settings get system font_scale",
                               apply="settings put system font_scale 1.3", restore="settings put system font_scale {original}")

    def test_a_full_disk_never_skips_the_restore(self):
        for after in range(0, 14):
            with self.subTest(lines_before_the_failure=after):
                r = rig(self, tests=make_tests(3))
                r.device.settings["system font_scale"] = "1.0"
                r.session.runlog = FailingLog(r.runlog, after)
                run = r.run({"t1": self.change_font, "t2": lambda s, t: {"state": "found", "reason": "crash"},
                             "t3": lambda s, t: {"state": "aborted", "reason": "x", "signal": "stopped"}})
                self.assertEqual(r.journal.pending(), [])
                self.assertEqual(r.device.settings["system screen_off_timeout"], "60000")
                self.assertEqual(r.device.settings["system font_scale"], "1.0")
                self.assertTrue(run["restored"])
                self.assertEqual([t["id"] for t in run["tests"]], ["t1", "t2", "t3"])
                if r.session.runlog.count > after:  # the log did fail, and the run says so
                    self.assertIn("run log", [p["key"] for p in run["problems"]])

    def test_a_full_disk_does_not_hide_the_original_error(self):
        r = rig(self, tests=make_tests(3))
        r.session.runlog = FailingLog(r.runlog, 1)
        calls = []

        def stop():
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("engine broke")
            return 0
        r.session.stop = stop
        run = r.run()
        self.assertEqual(run["status"], "interrupted")
        self.assertIn("engine broke", run["reason"])
        self.assertEqual(r.journal.pending(), [])
        self.assertEqual(r.device.settings["system screen_off_timeout"], "60000")

    def test_a_full_disk_while_the_device_goes_away_still_restores(self):
        r = rig(self, tests=make_tests(2))
        r.session.runlog = FailingLog(r.runlog, 2)

        def unplug(session, test):
            session.connected = lambda: False
        run = r.run({"t1": unplug})
        self.assertEqual(run["status"], "interrupted")
        self.assertEqual(r.journal.pending(), [])
        self.assertEqual(r.device.settings["system screen_off_timeout"], "60000")

    def test_a_run_log_failure_is_a_problem_but_leaves_the_exit_code_to_fr_r8(self):
        r = rig(self, tests=make_tests(2))
        r.session.runlog = FailingLog(r.runlog, 3)
        run = r.run()
        self.assertEqual((run["status"], run["exitCode"]), ("completed", 0))
        self.assertIn("run log", [p["key"] for p in run["problems"]])


class LateFailureTest(unittest.TestCase):
    def test_a_strata_error_result_survives_a_failing_log(self):
        def broken(session, test):
            raise RuntimeError("engine bug")

        class Interrupting(FailingLog):
            def emit(self, kind, **fields):
                if kind == "strata-error":
                    raise KeyboardInterrupt()
                self.inner.emit(kind, **fields)
        for name, make in (("disk full", lambda r: FailingLog(r.runlog, 1)),
                           ("ctrl-c in the emit", lambda r: Interrupting(r.runlog, 99))):
            with self.subTest(name):
                r = rig(self, tests=make_tests(1))
                r.session.runlog = make(r)
                run = r.run({"t1": broken})
                self.assertEqual([t["id"] for t in run["tests"]], ["t1"])
                self.assertEqual(run["tests"][0]["state"], "error")
                self.assertIn("engine bug", run["tests"][0]["reason"])

    def test_a_third_stop_while_the_log_is_closed_still_returns_the_summary(self):
        r = rig(self, tests=make_tests(3))
        r.session.runlog = ClosingLog(r.runlog, 99)
        calls = []

        def stop():
            calls.append(1)
            return 1 if len(calls) >= 2 else 0  # t1 runs, then a stop request: t2 and t3 are not run
        r.session.stop = stop
        run = r.run()
        self.assertEqual([t["id"] for t in run["tests"]], ["t1", "t2", "t3"])
        self.assertEqual([t["state"] for t in run["tests"]], ["passed", "notrun", "notrun"])
        self.assertEqual(run["status"], "stopped")

    def test_a_stop_at_once_while_closing_is_a_problem(self):
        """FR-K4: the log went quiet while closing, so the run says run-ended was not written."""
        r = rig(self)
        r.session.runlog = ClosingLog(r.runlog, 99)
        run = r.run()
        self.assertIn({"key": "run log", "expected": "written",
                       "actual": "stopped at once while closing; run-ended not written"}, run["problems"])
        self.assertEqual(sum(1 for p in run["problems"] if p["key"] == "run log"), 1)
        plain = rig(self).run()  # the same rig with a plain run log: the Ctrl-C at run-ended changes neither
        self.assertEqual((run["status"], run["exitCode"]), (plain["status"], plain["exitCode"]))

    def test_a_stop_at_once_while_closing_keeps_the_first_log_problem(self):
        """An earlier write error stays the one `run log` problem; the Ctrl-C does not replace it."""
        r = rig(self)
        failing = ClosingLog(r.runlog, 1)  # the second line raises OSError, then run-ended raises Ctrl-C
        r.session.runlog = failing
        run = r.run()
        got = [p for p in run["problems"] if p["key"] == "run log"]
        self.assertEqual(got, [{"key": "run log", "expected": "written",
                                "actual": "OSError: No space left on device"}])


class BootIdTest(unittest.TestCase):
    def test_a_failed_boot_id_read_at_the_start_still_writes_the_log_and_runs(self):
        r = rig(self)
        asked = []

        def once():
            asked.append(1)
            if len(asked) == 1:
                raise OSError("adb hiccup")
        r.device.on(engine.BOOT_ID, once)
        run = r.run()
        self.assertEqual(r.events()[0]["type"], "run-started")
        self.assertEqual(r.events()[-1]["type"], "run-ended")
        self.assertEqual(r.states(run), {"t1": ("passed", None), "t2": ("passed", None)})
        self.assertEqual(run["status"], "completed")

    def test_a_restart_that_finished_inside_the_test_is_seen_after_it(self):
        r = rig(self, tests=make_tests(3))

        def reboot_inside(session, test):
            r.device.answers[engine.BOOT_ID] = "boot-2"  # connected() never said False
        run = r.run({"t1": reboot_inside})
        self.assertEqual(r.states(run)["t1"], ("aborted", "device restarted"))
        self.assertEqual(r.states(run)["t2"], ("passed", None))
        self.assertEqual(r.states(run)["t3"], ("passed", None))
        last = [e for e in r.events() if e["type"] == "test-ended" and e["test"] == "t1"][-1]
        self.assertEqual((last["state"], last["reason"]), ("aborted", "device restarted"))
        self.assertEqual(r.device.log.count(engine.BOOT_ID), 4)  # start, and once after each test

    def test_loading_a_snapshot_does_not_make_the_next_test_a_restart(self):
        app = etisalat_app()
        r = rig(self, tests=make_tests(3), app=app, profile={"snapshot": "clean"},
                extra={"dumpsys package com.etisalat": fixture("dumpsys-package-com.etisalat.txt")})
        r.device.on("dumpsys package com.etisalat", lambda: r.device.answers.update({engine.BOOT_ID: "boot-snapshot"}))
        run = r.run({"t1": lambda s, t: {"state": "aborted", "reason": "logged out", "signal": "logged-out"}})
        self.assertEqual(r.states(run)["t2"], ("passed", None))
        self.assertEqual(r.states(run)["t3"], ("passed", None))

    def test_a_failing_screen_timeout_at_the_start_still_starts_and_ends_the_log(self):
        r = rig(self, tests=make_tests(3))
        with mock.patch.object(engine.ready, "hold_settings", side_effect=OSError("adb gone")):
            run = r.run()
        events = r.events()
        self.assertEqual(events[0]["type"], "run-started")
        self.assertEqual((events[-1]["type"], events[-1]["status"]), ("run-ended", "interrupted"))
        self.assertEqual(r.states(run), {t["id"]: ("notrun", "not run: Strata failed") for t in r.tests})
        self.assertEqual(r.script.calls, [])
        self.assertEqual(run["status"], "interrupted")


class PlanTest(unittest.TestCase):
    def test_duplicate_test_ids_are_refused_before_the_device_is_touched(self):
        tests = make_tests(3)
        tests[2]["id"] = "t1"
        r = rig(self, tests=tests)
        with self.assertRaises(Refused) as caught:
            r.run()
        self.assertIn("t1", str(caught.exception))
        self.assertEqual(r.device.log, [])
        self.assertEqual(r.script.calls, [])


class RestoreProblemTest(unittest.TestCase):
    def stuck_font(self, session, test):
        session.journal.change("system font_scale", read="settings get system font_scale",
                               apply="settings put system font_scale 1.3", restore="settings put system font_scale {original}")
        session.device.refuse.add("system font_scale")

    def test_a_restore_problem_after_a_test_is_kept_with_the_test_id_and_logged(self):
        r = rig(self, tests=make_tests(3))
        r.device.settings["system font_scale"] = "1.0"
        run = r.run({"t1": self.stuck_font, "t2": lambda s, t: s.device.refuse.discard("system font_scale")})
        mine = [p for p in run["problems"] if p.get("test") == "t1"]
        self.assertEqual(len(mine), 1)
        self.assertEqual((mine[0]["key"], mine[0]["expected"], mine[0]["actual"]), ("system font_scale", "1.0", "1.3"))
        errors = [e for e in r.events() if e["type"] == "strata-error" and e["test"] == "t1"]
        self.assertEqual(len(errors), 1)
        self.assertIn("system font_scale", errors[0]["detail"])
        self.assertEqual(r.states(run)["t3"], ("passed", None))

    def test_a_restore_that_never_worked_is_not_restored(self):
        r = rig(self, tests=make_tests(2))
        r.device.settings["system font_scale"] = "1.0"
        run = r.run({"t1": self.stuck_font})
        self.assertFalse(run["restored"])
        self.assertEqual(run["exitCode"], 4)
        self.assertTrue({"t1", "t2"} <= {p.get("test") for p in run["problems"]})

    def test_a_final_restore_that_raises_is_not_restored_even_with_an_empty_journal(self):
        r = rig(self, tests=make_tests(1))
        asked = []

        def second_time():
            asked.append(1)
            if len(asked) >= 2:
                raise OSError("adb gone")
        r.device.on(STOP_MONKEY, second_time)
        run = r.run()
        self.assertEqual(r.journal.pending(), [])
        self.assertFalse(run["restored"])
        self.assertEqual(run["exitCode"], 4)
        self.assertTrue(run["problems"])

    def test_a_restore_that_could_not_save_the_journal_is_still_restored(self):
        """FR-S5: the device was put back, only the journal file was not saved: restored, with a problem."""
        r = rig(self, tests=make_tests(1))

        def restore():
            r.journal.entries = []  # everything went back; only the file write failed
            raise Refused("The device was put back, but the journal file could not be saved: x (OSError: disk full).")
        r.journal.restore = restore
        run = r.run()
        self.assertEqual(r.journal.pending(), [])
        self.assertTrue(run["restored"])
        self.assertNotEqual(run["exitCode"], 4)
        mine = [p for p in run["problems"] if p["key"] == "journal" and "test" not in p]  # the final restore's
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["expected"], "saved")
        self.assertTrue(mine[0]["actual"].startswith("journal file not saved: Refused: The device was put back"))

    def test_a_stop_at_once_during_the_final_restore_still_ends_the_log(self):
        r = rig(self, tests=make_tests(2))
        real, asked = r.journal.restore, []

        def restore():
            asked.append(1)
            if len(asked) == 3:
                raise KeyboardInterrupt
            return real()
        r.journal.restore = restore
        run = r.run()
        self.assertEqual((run["status"], run["exitCode"], run["restored"]), ("completed", 4, False))
        mine = [p for p in run["problems"] if p["key"] == "journal"]
        self.assertEqual([p["actual"] for p in mine], ["restore stopped at once"])
        self.assertEqual(r.events()[-1]["type"], "run-ended")
        self.assertEqual(r.events()[-1]["exitCode"], 4)


class ResultShapeTest(unittest.TestCase):
    def test_a_result_the_engine_replaced_after_the_screen_opened_does_not_claim_not_opened(self):
        r = rig(self, tests=make_tests(3))

        def boom(session, test):
            raise ValueError("bad")
        run = r.run({"t1": boom, "t2": lambda s, t: (_ for _ in ()).throw(KeyboardInterrupt)})
        by = {t["id"]: t for t in run["tests"]}
        self.assertIsNone(by["t1"]["screen"]["confirmed"])
        self.assertIsNone(by["t2"]["screen"]["confirmed"])
        self.assertEqual(by["t3"]["screen"]["confirmed"], "not-opened")
        self.assertEqual(by["t3"]["state"], "notrun")


class OutcomeTest(unittest.TestCase):
    def test_status_and_exit_code(self):
        def states(*names):
            return [{"state": n} for n in names]
        cases = [
            (states("passed", "passed"), True, False, False, ("completed", 0)),
            (states("passed", "found"), True, False, False, ("completed", 1)),
            (states("found", "aborted"), True, False, False, ("completed", 3)),
            (states("passed", "error"), True, False, False, ("completed", 3)),
            (states("passed", "notrun"), True, False, False, ("completed", 3)),
            (states("passed", "notrun"), True, True, False, ("stopped", 3)),
            (states("found", "notrun"), True, False, True, ("interrupted", 3)),
            (states("found"), False, False, False, ("completed", 4)),
            (states("passed", "notrun"), False, True, False, ("stopped", 4)),
            (states("passed", "notrun"), False, False, True, ("interrupted", 4)),
            (states("passed", "notrun"), True, True, True, ("interrupted", 3)),
            ([], True, False, False, ("completed", 0)),
        ]
        for results, restored, stopped, interrupted, expected in cases:
            with self.subTest(states=[r["state"] for r in results], restored=restored, stopped=stopped, interrupted=interrupted):
                self.assertEqual(engine.outcome(results, restored, stopped, interrupted), expected)

    def test_a_run_with_a_finding_exits_1(self):
        r = rig(self)
        run = r.run({"t2": lambda s, t: {"state": "found", "reason": "crash"}})
        self.assertEqual((run["status"], run["exitCode"], run["reason"]), ("completed", 1, None))
        self.assertEqual(r.events()[-1]["exitCode"], 1)

    def test_unconfirmed_restore_gives_exit_code_4(self):
        r = rig(self)
        run = r.run({"t2": lambda s, t: r.device.refuse.add("system screen_off_timeout")})
        self.assertFalse(run["restored"])
        self.assertEqual(run["exitCode"], 4)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["problems"][0]["key"], "settings system screen_off_timeout")
        self.assertEqual(run["problems"][0]["expected"], "60000")
        self.assertNotEqual(r.journal.pending(), [])
        self.assertEqual(r.events()[-1]["exitCode"], 4)

    def test_a_restore_that_raises_is_a_failed_restore_not_a_crash(self):
        r = rig(self)

        def gone(session, test):
            def broken(command, timeout=30):
                raise OSError("adb gone")
            r.device.shell = broken
        run = r.run({"t2": gone})
        self.assertFalse(run["restored"])
        self.assertEqual(run["exitCode"], 4)
        self.assertTrue(run["problems"])
        self.assertEqual(r.events()[-1]["type"], "run-ended")


class BeforeRunEndedTest(unittest.TestCase):
    """7z25: `Session.before_run_ended` runs after the device is put back and before `run-ended` (FR-C4, DT5, S2)."""

    def last_kinds(self, r, count):
        return [(e["type"], e.get("test"), e.get("state")) for e in r.events()][-count:]

    def test_a_late_finding_from_the_hook_is_in_the_final_run_ended(self):
        r = rig(self, tests=make_tests(1))
        r.session.before_run_ended = lambda: {"reason": None, "findings": [{"id": "F-0001", "tests": ["t1"]}]}
        run = r.run()
        self.assertEqual((run["tests"][0]["state"], run["tests"][0]["findingIds"]), ("found", ["F-0001"]))
        self.assertEqual((run["status"], run["exitCode"]), ("completed", 1))
        last = r.events()[-1]
        self.assertEqual((last["type"], last["status"], last["exitCode"]), ("run-ended", "completed", 1))
        self.assertEqual(self.last_kinds(r, 2), [("test-ended", "t1", "found"), ("run-ended", None, None)])

    def test_the_hook_runs_after_the_device_is_put_back(self):
        r = rig(self, tests=make_tests(1))
        r.device.settings["system font_scale"] = "1.0"
        seen = {}

        def change(session, test):
            session.journal.change("system font_scale", read="settings get system font_scale",
                                   apply="settings put system font_scale 1.3",
                                   restore="settings put system font_scale {original}")

        def hook():
            seen["pending"] = r.journal.pending()
            seen["mark"] = len(r.device.log)
            seen["kinds"] = [e["type"] for e in r.events()]
            return None
        r.session.before_run_ended = hook
        r.run({"t1": change})
        self.assertEqual(seen["pending"], [])
        restore = "settings put system font_scale 1.0"
        self.assertIn(restore, r.device.log[:seen["mark"]])
        self.assertNotIn("run-ended", seen["kinds"])

    def test_a_backend_change_left_at_the_end_is_the_reason_in_run_ended(self):
        with self.subTest("completed"):
            r = rig(self)
            r.session.before_run_ended = lambda: {"reason": "backend changed: h", "findings": []}
            run = r.run()
            self.assertEqual((run["status"], run["exitCode"], run["reason"]), ("completed", 0, "backend changed: h"))
            self.assertEqual(r.events()[-1]["reason"], "backend changed: h")
        with self.subTest("stopped keeps its own reason"):
            r = rig(self)
            r.session.stop = lambda: 1
            r.session.before_run_ended = lambda: {"reason": "backend changed: h", "findings": []}
            run = r.run()
            self.assertEqual(run["status"], "stopped")
            self.assertEqual(run["reason"], "stopped on request")
            self.assertEqual(r.events()[-1]["reason"], "stopped on request")
        with self.subTest("no hook"):
            r = rig(self)
            run = r.run()
            self.assertIn("reason", r.events()[-1])
            self.assertIsNone(r.events()[-1]["reason"])
            self.assertIsNone(run["reason"])

    def test_a_failing_hook_is_a_strata_error_and_the_run_still_ends(self):
        plain = rig(self).run()
        for error, detail in ((RuntimeError("x"), "end of run: RuntimeError: x"),
                              (KeyboardInterrupt(), "end of run: KeyboardInterrupt")):
            with self.subTest(type(error).__name__):
                r = rig(self)

                def hook(error=error):
                    raise error
                r.session.before_run_ended = hook
                run = r.run()
                kinds = [e["type"] for e in r.events()]
                errors = [e for e in r.events() if e["type"] == "strata-error"]
                self.assertEqual(len(errors), 1)
                self.assertIsNone(errors[0]["test"])
                self.assertEqual(errors[0]["detail"], detail)
                self.assertLess(kinds.index("strata-error"), kinds.index("run-ended"))
                self.assertEqual((run["status"], run["exitCode"]), (plain["status"], plain["exitCode"]))

    def test_an_unprintable_error_from_the_hook_still_ends_the_run(self):
        class Unprintable(Exception):
            def __str__(self):
                raise ValueError("no text")
        plain = rig(self).run()
        r = rig(self)

        def hook():
            raise Unprintable()
        r.session.before_run_ended = hook
        run = r.run()
        errors = [e["detail"] for e in r.events() if e["type"] == "strata-error"]
        self.assertEqual(errors, ["end of run: Unprintable: <unprintable>"])
        self.assertEqual(r.events()[-1]["type"], "run-ended")
        self.assertEqual((run["status"], run["exitCode"]), (plain["status"], plain["exitCode"]))

    def test_an_error_text_shows_the_home_folder_as_a_tilde(self):
        r = rig(self)

        def hook():
            raise RuntimeError("cannot read /home/zed/x, not /home/zedx/y")
        r.session.before_run_ended = hook
        with mock.patch.object(os.path, "expanduser", return_value="/home/zed"):
            r.run()
        errors = [e["detail"] for e in r.events() if e["type"] == "strata-error"]
        self.assertEqual(errors, ["end of run: RuntimeError: cannot read ~/x, not /home/zedx/y"])

    def test_a_stop_at_once_while_joining_late_findings_is_a_strata_error_and_the_run_ends(self):
        class Stopping(list):
            def __iter__(self):
                raise KeyboardInterrupt()
        plain = rig(self).run()
        r = rig(self)
        r.session.before_run_ended = lambda: {"reason": None, "findings": Stopping([{"id": "F-1", "tests": ["t1"]}])}
        run = r.run()
        errors = [e for e in r.events() if e["type"] == "strata-error"]
        self.assertEqual([e["detail"] for e in errors], ["end of run: KeyboardInterrupt"])
        self.assertEqual(r.events()[-1]["type"], "run-ended")
        self.assertEqual((run["status"], run["exitCode"]), (plain["status"], plain["exitCode"]))

    def test_late_findings_skip_results_without_a_findingIds_list(self):
        tests = make_tests(3)
        odd = result_for(tests[0])
        del odd["findingIds"]
        wrong = result_for(tests[1])
        wrong["findingIds"] = "F-0"
        good = result_for(tests[2])
        changed = engine.late_findings([odd, "not a dict", None, wrong, good],
                                       [{"id": "F-1", "tests": ["t1", "t2", "t3"]}, {"id": "F-2", "tests": ["t3"]}])
        self.assertEqual(changed, [good])
        self.assertEqual((odd["state"], "findingIds" in odd), ("passed", False))
        self.assertEqual((wrong["state"], wrong["findingIds"]), ("passed", "F-0"))
        self.assertEqual((good["state"], good["findingIds"]), ("found", ["F-1", "F-2"]))

    def test_late_findings_keep_worse_states_and_skip_what_is_not_a_finding(self):
        tests = make_tests(2)
        aborted = result_for(tests[0], "aborted", "device disconnected")
        passed = result_for(tests[1])
        changed = engine.late_findings([aborted, passed], [
            {"id": "F-0001", "tests": ["t1", "t2"]}, {"id": "F-0002", "tests": ["t9"]}, "not a dict",
            {"id": "F-0003", "tests": "t2"}, {"id": 5, "tests": ["t2"]}, {"tests": ["t2"]}])
        self.assertEqual(changed, [passed])
        self.assertEqual((aborted["state"], aborted["findingIds"]), ("aborted", ["F-0001"]))
        self.assertEqual((passed["state"], passed["findingIds"]), ("found", ["F-0001"]))
        again = engine.late_findings([aborted, passed], [{"id": "F-0001", "tests": ["t1", "t2"]}])
        self.assertEqual(again, [])
        self.assertEqual(passed["findingIds"], ["F-0001"])

    def test_late_findings_keep_the_changes_made_before_a_result_without_a_state(self):
        tests = make_tests(2)
        first = result_for(tests[0])
        odd = result_for(tests[1])
        del odd["state"]
        changed = engine.late_findings([first, odd], [{"id": "F-1", "tests": ["t1", "t2"]}])
        self.assertEqual(changed, [first])
        self.assertEqual((first["state"], first["findingIds"]), ("found", ["F-1"]))
        self.assertNotIn("state", odd)

    def test_the_hook_is_called_once(self):
        def counted(r):
            calls = []
            r.session.before_run_ended = lambda: calls.append(1)
            return calls
        with self.subTest("completed"):
            r = rig(self)
            calls = counted(r)
            r.run()
            self.assertEqual(len(calls), 1)
        with self.subTest("stopped"):
            r = rig(self)
            r.session.stop = lambda: 1
            calls = counted(r)
            r.run()
            self.assertEqual(len(calls), 1)
        with self.subTest("stopped at once"):
            r = rig(self)
            calls = counted(r)

            def interrupt(session, test):
                raise KeyboardInterrupt
            r.run({"t1": interrupt})
            self.assertEqual(len(calls), 1)


class SessionTest(unittest.TestCase):
    def test_defaults(self):
        fake = types.ModuleType("strata.stress_app")
        fake.STRESSORS = {"offline": {"name": "offline"}}
        with mock.patch.dict(sys.modules, {"strata.stress_app": fake}):
            session = engine.Session(device=None, journal=None, profile={}, app=None, facts=None, policy=None, runlog=None)
        self.assertEqual(session.stop(), 0)
        self.assertTrue(session.connected())
        self.assertIn("offline", session.stressors)
        self.assertIn("rotation", session.stressors)
        self.assertEqual(session.skipped, set())
        self.assertIsNone(getattr(session.hooks, "boundary", None))  # no hook: nothing to call
        other = engine.Session(device=None, journal=None, profile={}, app=None, facts=None, policy=None, runlog=None, stressors={})
        self.assertEqual(other.stressors, {})
        self.assertIsNot(other.skipped, session.skipped)


if __name__ == "__main__":
    unittest.main()
