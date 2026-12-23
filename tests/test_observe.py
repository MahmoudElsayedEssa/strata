import json
import struct
import threading
import time
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata import cuts, detectors, engine, logline, observe, redact
from strata.backend import Backend
from strata.captures import CapturePolicy
from strata.device import AppFacts
from strata.logline import CLOCK_COMMAND
from strata.evidence import OFF_REASON, WHOLE_SECONDS, Evidence
from strata.http import HttpTracker
from strata.journal import STOP_MONKEY, Journal
from strata.observe import UNWATCHED, Observer
from strata.runlog import RunLog
from strata.screens import FRONT_COMMAND, Opened
from tests.fakes import CAT_DUMP, FakeDevice

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written" / "observe"
PACKAGE = "com.etisalat"
MAIN = "com.etisalat.view.MainActivity"
CARD = "com.etisalat.view.pay.CardActivity"
PID = 31687
OTHER = 777
APP_LINE = "com.etisalat.view.Home.onResume(Home.kt:70)"


def front(cls, package=PACKAGE):
    return (f"  topResumedActivity=ActivityRecord{{1a2b3c4 u0 {package}/{cls} t312}}\n"
            f"    ResumedActivity: ActivityRecord{{1a2b3c4 u0 {package}/{cls} t312}}\n")


def raw(width=4, height=3, pixel=(10, 20, 30)):
    return struct.pack("<III", width, height, 1) + bytes(pixel + (255,)) * (width * height)


def line(time, message, tag="App", pid=PID, level="I", tid=None):
    return "12-16 %s %5d %5d %s %s: %s" % (time, pid, tid or pid, level, tag, message)


def crash(time="10:00:03.000", frame=APP_LINE, pid=PID):
    return [line(time, "FATAL EXCEPTION: main", "AndroidRuntime", pid, "E"),
            line(time, "Process: %s, PID: %d" % (PACKAGE, pid), "AndroidRuntime", pid, "E"),
            line(time, "java.lang.IllegalStateException: card list is empty", "AndroidRuntime", pid, "E"),
            line(time, "\tat " + frame, "AndroidRuntime", pid, "E")]


def marker(time, text):
    return line(time, text, "STRATA", 9999)


def fixture(name):
    return [row for row in (WRITTEN / name).read_text(encoding="utf-8").splitlines() if row]


def profile(**changes):
    base = {"http_patterns": dict(redact.DEFAULT_HTTP_PATTERNS), "http_tags": list(redact.HTTP_TAGS),
            "redact_patterns": [], "app_frame_prefixes": ["com.etisalat."],
            "hosts": {"production": ["prod.example.com"], "test": ["staging.example.test"]}}
    base.update(changes)
    return base


class Time:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeLog:
    """The device's log, said by the test: `say` is the moment the lines arrive."""

    def __init__(self, device, start_time, arrived, **_):
        self.started_at, self.last_time, self._arrived = start_time, start_time, arrived
        self.gaps, self.failed, self.stopped, self.restarting = [], None, False, False

    def say(self, *texts):
        for line in filter(None, map(logline.parse, texts)):
            self.last_time = line.time
            self._arrived(line)

    def stop(self):
        self.stopped = True


class Rig:
    def __init__(self, testcase, policy=None, backend=None, shown=None, profile_=None, now="12-16 10:00:00.500000000", since=None):
        tmp = tempfile.TemporaryDirectory()
        testcase.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.time = Time()
        self.logs, self.jobs = [], []  # the logs the observer opened; what it started on threads of their own
        self.device = FakeDevice(answers={CLOCK_COMMAND: now, FRONT_COMMAND: shown or front(MAIN),
                                      CAT_DUMP: "<hierarchy/>"}, binary={"screencap": raw()})
        self.journal = Journal(self.device, "S1", folder=self.tmp / "journal")
        self.runlog = RunLog(self.tmp / "strata-runs" / "run-1", self.time)
        testcase.addCleanup(self.runlog.close)
        self.profile = profile_ or profile()
        self.backend = backend or Backend("test", {"production": [], "test": ["staging.example.test"], "neutral": [],
                                                    "unlisted": []}, [], "")
        self.observer = Observer(self.device, self.profile, AppFacts(PACKAGE, "1.0", 10, True, f"{PACKAGE}/{MAIN}"),
                                 policy or CapturePolicy([], False), self.runlog, self.backend, "run-20261216-100000",
                                 open_log=self.open_log, spawn=self.jobs.append, clock=self.time, sleep=self.time.sleep, since=since)
        self.test = {"id": "t1", "n": 1, "screen": {"id": "Main"}, "recipe": {"name": "mix"}, "seed": 7, "events": 300}
        self.folder = self.runlog.folder / "tests" / "t1"

    def open_log(self, *args, **options):
        self.logs.append(FakeLog(*args, **options))
        return self.logs[-1]

    @property
    def log(self):
        return self.logs[-1]

    def at(self, clock):
        self.device.answers[CLOCK_COMMAND] = "12-16 %s000000" % clock

    def start(self, test_id="t1"):
        self.test = dict(self.test, id=test_id)
        self.observer.test_started(self.test, self.runlog.test_folder(test_id))
        self.observer.opened(test_id, Opened("confirmed", MAIN, ""))

    def burst(self, n, lines=(), pids=(PID,), now=None, test_id="t1"):
        """One burst as bursts.py calls the hooks; returns what `boundary` answered."""
        self.observer.burst_started(test_id, n)
        if self.logs:
            self.log.say(*lines)
        if now:
            self.at(now)
        self.observer.measured(test_id, n, list(pids))
        return self.observer.boundary(test_id, n)

    def end(self, state="passed", bursts=(), **extra):
        result = engine.blank_result(self.test, state, None)
        result["metrics"] = {}
        result["bursts"] = [dict(b) for b in bursts]
        result.update(extra)
        self.observer.test_ended(result)
        return result

    def events(self, kind=None):
        text = (self.runlog.folder / "events.ndjson").read_text(encoding="utf-8")
        found = [json.loads(row) for row in text.splitlines()]
        return [e for e in found if kind is None or e["type"] == kind]

    def evidence_files(self):
        folder = self.folder / "evidence"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


class CrashTest(unittest.TestCase):
    def crash_in_burst_two(self, r):
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        return r.burst(2, [marker("10:00:02.500", "t1b2e15")] + crash("10:00:03.000") + [line("10:00:06.000", "tick")],
                       now="10:00:07.000")

    def test_a_crash_in_the_log_becomes_a_finding_with_its_position(self):
        r = Rig(self)
        found = self.crash_in_burst_two(r)
        finding = r.observer.findings.get("F-0001")
        self.assertEqual(found, [{"kind": "crash", "id": "F-0001", "signature": finding["signature"]}])
        self.assertEqual(finding["kind"], "crash")
        self.assertEqual((finding["first"]["test"], finding["first"]["burst"], finding["first"]["event"]), ("t1", 2, 15))
        self.assertEqual(r.observer.findings.all(), [finding])

    def test_the_returned_dict_starts_a_recovery_also_for_a_repeat(self):
        r = Rig(self)
        first = self.crash_in_burst_two(r)
        again = r.burst(3, crash("10:00:10.000") + [line("10:00:14.000", "tick")], now="10:00:15.000")
        self.assertEqual(again, first)
        self.assertEqual(r.observer.findings.get("F-0001")["count"], 2)

    def test_a_repeat_counts_up_and_takes_no_new_evidence(self):
        r = Rig(self)
        self.crash_in_burst_two(r)
        screens_before = r.device.log.count("exec-out screencap")
        dumps_before = [c for c in r.device.log if c.startswith("uiautomator dump")]
        r.burst(3, crash("10:00:10.000") + [line("10:00:14.000", "tick")], now="10:00:15.000")
        r.end()
        self.assertEqual(r.device.log.count("exec-out screencap") - screens_before, 1)  # the boundary's own picture only
        self.assertEqual([c for c in r.device.log if c.startswith("uiautomator dump")], dumps_before)
        self.assertEqual(len(dumps_before), 1)
        self.assertEqual(r.evidence_files(), ["F-0001.png", "F-0001.ui.xml"])
        self.assertEqual(len(r.events("finding")), 1)

    def test_the_log_is_drained_before_the_screenshot(self):
        r = Rig(self)
        r.start()
        real = Evidence.see

        def noted(evidence, *args):
            r.device.log.append("log-drain")
            return real(evidence, *args)

        with mock.patch.object(Evidence, "see", noted):
            r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        self.assertIn("exec-out screencap", r.device.log)
        self.assertLess(r.device.log.index("log-drain"), r.device.log.index("exec-out screencap"))

    def test_finding_evidence_has_the_screenshot_before_it_and_its_log_window_after_5_s(self):
        r = Rig(self)
        self.crash_in_burst_two(r)
        evidence = r.observer.findings.get("F-0001")["evidence"]
        self.assertEqual(evidence["log"], [])  # the window ends 5 s after the crash: not yet
        r.burst(3, [line("10:00:07.000", "tick-at-seven"), line("10:00:09.500", "tick-at-nine-and-a-half")], now="10:00:10.000")
        evidence = r.observer.findings.get("F-0001")["evidence"]
        self.assertEqual(evidence["capture"]["state"], "kept")
        self.assertEqual(evidence["capture"]["file"], "evidence/F-0001.png")
        self.assertTrue((r.folder / "evidence" / "F-0001.png").is_file())
        self.assertEqual(evidence["capture"]["offsetS"], 1.0)  # taken at 10:00:02, the crash is at 10:00:03
        self.assertEqual(evidence["uiDump"], {"state": "kept", "reason": "", "file": "evidence/F-0001.ui.xml"})
        text = "\n".join(evidence["log"])
        self.assertIn("IllegalStateException", text)
        self.assertIn("tick-at-seven", text)
        self.assertNotIn("tick-at-nine", text)
        self.assertEqual(evidence["logOmitted"], 0)

    def test_a_finding_on_a_no_capture_screen_has_its_capture_withheld(self):
        r = Rig(self, policy=CapturePolicy([CARD], False), shown=front(CARD))
        self.crash_in_burst_two(r)
        r.end()
        evidence = r.observer.findings.get("F-0001")["evidence"]
        self.assertEqual(evidence["capture"]["state"], "withheld")
        self.assertIsNone(evidence["capture"]["file"])
        self.assertEqual(evidence["uiDump"]["state"], "withheld")
        self.assertNotIn("exec-out screencap", r.device.log)
        self.assertEqual(r.evidence_files(), [])

    def test_finding_events_are_written_as_they_are_seen(self):
        r = Rig(self)
        self.crash_in_burst_two(r)  # no test_ended yet
        events = r.events("finding")
        self.assertEqual(len(events), 1)
        shown = events[0]
        self.assertEqual((shown["test"], shown["burst"], shown["finding"], shown["kind"]), ("t1", 2, "F-0001", "crash"))
        self.assertIn("signature", shown)
        self.assertIn("frame", shown)
        self.assertEqual(shown["frame"], r.observer.findings.get("F-0001")["frame"])

    def test_a_crash_in_a_log_that_then_stays_quiet_is_found_in_its_own_burst(self):
        """Only a later line ends a report; on a phone it came one burst later, after another stressor and a second recovery."""
        r = Rig(self)
        r.start()
        rows = [marker("10:00:02.500", "t1b1e1")] + crash("10:00:03.000")
        late = rows.pop()  # the last line of the report is still on its way when the burst ends
        slept = r.time.sleep

        def sleep(seconds):
            slept(seconds)
            if late not in said:
                said.append(late)
                r.log.say(late)

        said = []
        r.observer._sleep = sleep
        self.assertEqual([f["kind"] for f in r.burst(1, rows, now="10:00:04.000")], ["crash"])
        self.assertIn(late.split("AndroidRuntime: ", 1)[1].strip(), " ".join(r.observer.findings.get("F-0001")["stack"]))
        r.observer.on_event({"type": "stressor", "test": "t1", "burst": 1, "label": "process death", "killed": True})
        self.assertEqual(r.burst(2, [line("10:00:09.000", "tick")], now="10:00:10.000"), [])
        finding = r.observer.findings.get("F-0001")
        self.assertEqual((finding["count"], finding["first"]["burst"], finding["first"]["after"]), (1, 1, None))

    def test_a_crash_still_open_at_the_end_is_found_when_the_test_ends(self):
        r = Rig(self)
        r.start()
        self.assertEqual(r.burst(1, now="10:00:02.000"), [])
        r.log.say(*crash("10:00:03.000"))  # after the last boundary, and no later line closes the block
        result = r.end()
        self.assertEqual((result["findingIds"], result["state"]), (["F-0001"], "found"))
        self.assertEqual(r.observer.findings.get("F-0001")["first"]["burst"], 1)


class WindowAndOwnerTest(unittest.TestCase):
    def test_a_finding_early_in_a_long_burst_keeps_its_window_before_the_log_is_trimmed(self):
        r = Rig(self)
        r.start()
        rows = [line("10:00:01.000", "before-the-crash")] + crash("10:00:03.000")
        rows += [line("%02d:%02d:%02d.000" % (10, 0 + t // 60, t % 60), "tick-%d" % t) for t in range(6, 400, 10)]
        found = r.burst(1, rows, now="10:06:40.000")
        self.assertEqual([f["kind"] for f in found], ["crash"])
        evidence = r.observer.findings.get("F-0001")["evidence"]
        text = "\n".join(evidence["log"])
        self.assertIn("IllegalStateException", text)
        self.assertIn("before-the-crash", text)
        self.assertIn("tick-6", text)
        self.assertNotIn("tick-16", text)

    def test_a_repeat_of_a_finding_takes_no_log_window(self):
        r = Rig(self)
        r.start()
        with mock.patch.object(Evidence, "window", autospec=True, side_effect=Evidence.window) as taken:
            r.burst(1, crash("10:00:03.000") + [line("10:00:09.000", "tick")], now="10:00:10.000")
            first = taken.call_count
            r.burst(2, crash("10:00:12.000") + [line("10:00:18.000", "tick")], now="10:00:19.000")
            r.burst(3, crash("10:00:21.000") + [line("10:00:27.000", "tick")], now="10:00:28.000")
        self.assertEqual(first, 1)
        self.assertEqual(taken.call_count, 1)
        self.assertEqual(r.observer.findings.get("F-0001")["count"], 3)

    def test_only_the_markers_of_the_last_two_bursts_are_kept(self):
        r = Rig(self)
        r.start()
        for n in range(1, 6):
            second = "10:00:%02d.000" % (n * 2)
            r.burst(n, [marker(second, "t1b%de1" % n), marker(second, "t1b%de2" % n)], now="10:00:%02d.500" % (n * 2))
        self.assertEqual(sorted({burst for _, burst, _ in r.observer._test.markers}), [4, 5])
        r.burst(6, crash("10:00:13.000") + [line("10:00:20.000", "tick")], now="10:00:21.000")
        self.assertEqual(r.observer.findings.get("F-0001")["first"]["burst"], 5)  # placed by the last marker before it

    def tombstone(self, owner, pid=31905):
        return [line("10:00:03.000", "*** *** *** *** *** ***", "DEBUG", pid, "F"),
                line("10:00:03.000", "pid: %d, tid: %d, name: x  >>> %s <<<" % (PID, PID, owner), "DEBUG", pid, "F"),
                line("10:00:03.000", "signal 11 (SIGSEGV), code 1", "DEBUG", pid, "F")]

    def two_bursts_with(self, rows):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        return r.burst(2, rows + [line("10:00:04.000", "tick", pid=PID + 1)], pids=(PID + 1,), now="10:00:05.000")

    def test_another_apps_tombstone_does_not_excuse_a_process_death(self):
        found = self.two_bursts_with(self.tombstone("com.other.app"))
        self.assertEqual([f["kind"] for f in found], ["process-death"])

    def test_this_apps_tombstone_does_explain_the_death(self):
        for owner in (PACKAGE, PACKAGE + ":sync"):
            with self.subTest(owner=owner):
                found = self.two_bursts_with(self.tombstone(owner))
                self.assertNotIn("process-death", [f["kind"] for f in found])

    def test_an_anr_of_a_package_that_only_starts_like_ours_does_not_excuse_a_death(self):
        for process, excused in ((PACKAGE + ".other", False), (PACKAGE + ":sync", True), (PACKAGE, True)):
            with self.subTest(process=process):
                rows = [line("10:00:03.000", "ANR in %s (x/.A)" % process, "ActivityManager", 1234, "E")]
                found = self.two_bursts_with(rows)
                self.assertEqual("process-death" not in [f["kind"] for f in found], excused)


class WatchTest(unittest.TestCase):
    def test_other_apps_lines_never_reach_the_tracker_or_the_backend_watch(self):
        r = Rig(self)
        r.start()
        own_and_other = fixture("http.txt")[:4]
        self.assertEqual(r.burst(1, own_and_other, now="10:00:03.000"), [])  # the production host is the other app's
        result = r.end()
        self.assertEqual(result["metrics"]["http"]["requests"], 1)  # only the app's own request
        self.assertEqual(result["metrics"]["http"]["errors"], 0)
        self.assertEqual(r.observer.findings.all(), [])

    def test_http_errors_and_loops_become_findings_and_figures(self):
        r = Rig(self)
        r.start()
        rows = [line("10:00:02.%03d" % (i * 50), "--> GET https://staging.example.test/api/items/%d" % (100001 + i),
                     "okhttp.OkHttpClient", level="D") for i in range(9)]
        rows += [line("10:00:03.000", "--> GET https://staging.example.test/api/pay", "okhttp.OkHttpClient", level="D"),
                 line("10:00:03.030", "<-- 503 https://staging.example.test/api/pay (30ms)", "okhttp.OkHttpClient", level="D")]
        found = r.burst(1, rows, now="10:00:04.000")
        self.assertEqual(sorted(f["kind"] for f in found), ["http-error", "http-loop"])
        result = r.end()
        http = result["metrics"]["http"]
        self.assertEqual((http["requests"], http["errors"], http["loops"]), (10, 1, 1))
        self.assertEqual(sorted(result["findingIds"]), ["F-0001", "F-0002"])

    def test_a_production_host_mid_run_returns_a_backend_dict_until_the_test_ends(self):
        r = Rig(self)
        r.start()
        own = fixture("http.txt")[4:]
        stop = [{"kind": "backend", "class": "production", "host": "prod.example.com"}]
        self.assertEqual(r.burst(1, own, now="10:00:03.000"), stop)
        self.assertEqual(r.burst(2, [], now="10:00:05.000"), stop)  # not delivered yet: it is said again
        self.assertEqual(r.observer.findings.all(), [])
        result = r.end("aborted", signal="backend")
        self.assertEqual(result["signal"], "backend")
        r.start("t2")  # delivered: the next test is not told again
        self.assertIsNone(r.observer.burst_started("t2", 1))
        self.assertEqual(r.observer.boundary("t2", 1), [])

    def test_a_production_line_read_only_by_test_ended_ends_the_test_as_backend(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.log.say(*fixture("http.txt")[4:])
        result = r.end("passed")
        self.assertEqual((result["state"], result["signal"]), ("aborted", "backend"))
        self.assertEqual(result["reason"], "backend changed: prod.example.com")

    def test_a_test_that_ended_for_its_own_reason_keeps_its_state_and_the_next_test_never_taps(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.log.say(*fixture("http.txt")[4:])
        result = r.end("error", reason="Strata error: Monkey did not finish")
        self.assertEqual((result["state"], result["reason"]), ("error", "Strata error: Monkey did not finish"))
        r.start("t2")
        self.assertEqual(r.observer.burst_started("t2", 1),
                         {"abort": "backend changed: prod.example.com", "signal": "backend"})
        self.assertEqual(r.end("aborted", signal="backend")["signal"], "backend")
        r.start("t3")
        self.assertIsNone(r.observer.burst_started("t3", 1))

    def test_a_failing_evidence_step_never_loses_the_backend_dict(self):
        own = fixture("http.txt")[4:]
        stop = [{"kind": "backend", "class": "production", "host": "prod.example.com"}]
        for name in ("_complete", "_record"):
            with self.subTest(name=name):
                r = Rig(self)
                r.start()
                with mock.patch.object(r.observer, name, side_effect=RuntimeError("boom")):
                    rows = own + crash("10:00:03.000") + [line("10:00:09.000", "tick")]
                    answers = r.burst(1, rows, now="10:00:10.000")
                self.assertEqual([a for a in answers if a["kind"] == "backend"], stop)
                if name == "_complete":
                    self.assertEqual([a["kind"] for a in answers], ["crash", "backend"])  # the finding is not lost either
                self.assertIn("boom", " ".join(e["detail"] for e in r.events("strata-error")))

    def test_a_failing_findings_add_never_loses_the_backend_dict(self):
        r = Rig(self)
        r.start()
        rows = fixture("http.txt")[4:] + crash("10:00:03.000") + [line("10:00:09.000", "tick")]
        with mock.patch.object(r.observer.findings, "add", side_effect=RuntimeError("boom")):
            self.assertEqual(r.burst(1, rows, now="10:00:05.000"),
                             [{"kind": "backend", "class": "production", "host": "prod.example.com"}])

    def test_a_line_that_breaks_one_step_never_hides_the_production_line_after_it(self):
        stop = [{"kind": "backend", "class": "production", "host": "prod.example.com"}]
        rows = fixture("http.txt")[:1] + [line("10:00:02.050", "a second line")] + fixture("http.txt")[4:]

        def first_only(real):
            calls = []

            def feed(self_or_row, *args):
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("malformed")
                return real(self_or_row, *args)
            return feed

        for name, owner, method in (("tracker", HttpTracker, "feed"), ("scanner", detectors.LogScanner, "feed"),
                                    ("evidence", Evidence, "see")):
            with self.subTest(step=name):
                r = Rig(self)
                r.start()
                with mock.patch.object(owner, method, first_only(getattr(owner, method))):
                    self.assertEqual(r.burst(1, rows, now="10:00:05.000"), stop)
                self.assertEqual(len(r.events("strata-error")), 1)  # one per step kind, not one per line
                self.assertIn("malformed", r.events("strata-error")[0]["detail"])

    def test_a_step_that_fails_on_every_line_is_one_strata_error_per_drain(self):
        r = Rig(self)
        r.start()
        rows = [line("10:00:02.%03d" % i, "--> GET https://staging.example.test/x/%d" % i, "okhttp.OkHttpClient", level="D")
                for i in range(5)] + fixture("http.txt")[4:]
        with mock.patch.object(HttpTracker, "feed", side_effect=RuntimeError("always")):
            self.assertEqual([a["kind"] for a in r.burst(1, rows, now="10:00:05.000")], ["backend"])
        self.assertEqual(len(r.events("strata-error")), 1)

    def test_a_stop_nobody_delivers_is_a_note_on_the_result_and_end_run_says_it(self):
        r = Rig(self)
        r.start()
        self.assertEqual(r.observer.end_run(), [])
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.log.say(*fixture("http.txt")[4:])
        result = r.end("error", reason="Strata error: Monkey did not finish")
        self.assertIn("backend changed: prod.example.com (not delivered by this test)", result["notes"])
        self.assertEqual(r.observer.end_run(), [{"kind": "backend", "class": "production", "host": "prod.example.com"}])

    def test_a_delivered_stop_leaves_no_note_and_nothing_for_end_run(self):
        r = Rig(self)
        r.start()
        r.burst(1, fixture("http.txt")[4:], now="10:00:03.000")
        result = r.end("aborted", signal="backend")
        self.assertNotIn("(not delivered by this test)", " ".join(result.get("notes", [])))
        self.assertEqual(r.observer.end_run(), [])

    def test_the_backend_is_watched_under_any_tag_for_production_but_not_for_test_hosts(self):
        stop = [{"kind": "backend", "class": "production", "host": "mab.etisalat.com.eg"}]
        for name, host, expected in (("production host, other tag", "mab.etisalat.com.eg", stop),
                                     ("test host, other tag", "staging.example.test", [])):
            with self.subTest(name=name):
                r = Rig(self, profile_=profile(hosts={"production": ["mab.etisalat.com.eg"],
                                                      "test": ["staging.example.test"]}))
                r.start()
                row = line("10:00:02.000", "--> GET https://%s/x" % host, "Analytics", level="D")
                self.assertEqual(r.burst(1, [row], now="10:00:03.000"), expected)






class DeathTest(unittest.TestCase):
    def two_bursts(self, r, second=(PID + 1,)):
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], pids=(PID,), now="10:00:02.000")
        return r.burst(2, [line("10:00:03.000", "tick", pid=second[0])], pids=second, now="10:00:04.000")

    def test_process_death_without_a_crash_or_a_killing_stressor_is_a_finding(self):
        r = Rig(self)
        found = self.two_bursts(r)
        self.assertEqual([f["kind"] for f in found], ["process-death"])
        self.assertEqual(r.observer.findings.get("F-0001")["frame"], MAIN)

    def test_no_death_when_the_app_is_not_in_front_or_the_pid_stays(self):
        r = Rig(self, shown=front("com.miui.home.launcher.Launcher", "com.miui.home"))
        self.assertEqual(self.two_bursts(r), [])
        r = Rig(self)
        self.assertEqual(self.two_bursts(r, second=(PID,)), [])

    def test_a_process_killed_by_a_stressor_is_not_a_finding(self):
        for name, effect, expected in (("process_death", "applied", []), ("permission_revoke", "applied", []),
                                       ("process_death", "no-effect", ["process-death"]),
                                       ("rotation", "applied", ["process-death"])):
            with self.subTest(name=name, effect=effect):
                r = Rig(self)
                r.start()
                r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
                r.observer.on_event({"type": "stressor", "test": "t1", "burst": 1, "name": name, "label": "the stressor",
                                     "effect": effect, "detail": "", "values": {}, "killed": not expected})
                found = r.burst(2, [line("10:00:03.000", "tick", pid=PID + 1)], pids=(PID + 1,), now="10:00:04.000")
                self.assertEqual([f["kind"] for f in found], expected)

    def test_a_recovery_kills_the_process_on_purpose_so_the_next_boundary_claims_no_death(self):
        anr = [line("10:00:03.000", "ANR in %s (%s/.view.MainActivity)" % (PACKAGE, PACKAGE), "ActivityManager", 1234, "E"),
               line("10:00:03.000", "PID: %d" % PID, "ActivityManager", 1234, "E"),
               line("10:00:03.000", "Reason: Input dispatching timed out", "ActivityManager", 1234, "E"),
               line("10:00:04.000", "tick")]
        for recovery, expected in (("recovery", []), ("burst", ["process-death"])):
            with self.subTest(event=recovery):
                r = Rig(self)
                r.start()
                r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
                self.assertEqual([f["kind"] for f in r.burst(2, anr, now="10:00:05.000")], ["anr"])  # the pid is still alive
                r.observer.on_event({"type": recovery, "test": "t1", "burst": 2, "detail": "ANR found in the log"})
                found = r.burst(3, [line("10:00:07.000", "tick", pid=PID + 1)], pids=(PID + 1,), now="10:00:08.000")
                self.assertEqual([f["kind"] for f in found], expected)

    def test_the_last_stressor_is_what_a_finding_happened_after(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.observer.on_event({"type": "stressor", "test": "t1", "burst": 1, "name": "display", "label": "Large font",
                             "effect": "applied", "detail": "", "values": {}})
        r.observer.on_event({"type": "stressor", "test": "t1", "burst": 1, "name": "display", "label": "Large font",
                             "effect": "applied", "detail": "undo: font back", "values": {}})
        r.burst(2, crash("10:00:03.000") + [line("10:00:06.000", "tick")], now="10:00:07.000")
        self.assertEqual(r.observer.findings.get("F-0001")["first"]["after"], "Large font")

    def test_the_keeper_is_the_scanners_pids_and_learns_the_measured_pids(self):
        def strict(pid, time):
            head = "StrictMode policy violation; ~duration=234 ms: android.os.strictmode.DiskReadViolation"
            return [line(time, head, "StrictMode", pid, "D"),
                    line(time, "\tat android.os.StrictMode$AndroidBlockGuardPolicy.onReadFromDisk(StrictMode.java:1660)",
                         "StrictMode", pid, "D")]

        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick", pid=4777)], pids=(4777,), now="10:00:02.000")
        found = r.burst(2, strict(888, "10:00:03.000") + [line("10:00:07.000", "tick", pid=4777)], pids=(4777,), now="10:00:08.000")
        self.assertEqual(found, [])  # pid 888 is not the app's, and the lines name no code of the app
        found = r.burst(3, strict(4777, "10:00:09.000") + [line("10:00:13.000", "tick", pid=4777)], pids=(4777,), now="10:00:14.000")
        self.assertEqual([f["kind"] for f in found], ["strictmode"])


class EndTest(unittest.TestCase):
    ESCAPE = {"setting": "global wifi_on", "before": "1", "after": "0", "putBack": True}

    def test_input_escapes_become_findings_at_the_end_of_the_test(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        result = r.end(bursts=[{"n": 1, "escaped": [self.ESCAPE]}])
        self.assertEqual(result["findingIds"], ["F-0001"])
        finding = r.observer.findings.get("F-0001")
        self.assertEqual((finding["kind"], finding["signature"]), ("input-escaped", "input-escaped|global wifi_on"))
        self.assertEqual((finding["first"]["test"], finding["first"]["burst"]), ("t1", 1))
        self.assertEqual(result["state"], "found")

    def test_test_ended_fills_finding_ids_and_marks_the_test_found(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.burst(2, crash("10:00:03.000") + [line("10:00:06.000", "tick")], now="10:00:07.000")
        r.burst(3, crash("10:00:10.000") + [line("10:00:14.000", "tick")], now="10:00:15.000")
        result = r.end()
        self.assertEqual(result["findingIds"], ["F-0001"])  # a repeat lists the id once
        self.assertEqual(result["state"], "found")
        for state in ("aborted", "error"):
            with self.subTest(state=state):
                other = Rig(self)
                other.start()
                other.burst(1, crash("10:00:03.000") + [line("10:00:06.000", "tick")], now="10:00:07.000")
                self.assertEqual(other.end(state)["state"], state)

    def test_an_aborted_test_keeps_its_last_screenshot(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        result = r.end("aborted")
        self.assertEqual((result["capture"]["state"], result["capture"]["file"]), ("kept", "evidence/aborted.png"))
        self.assertTrue((r.folder / "evidence" / "aborted.png").is_file())
        passed = Rig(self)
        passed.start()
        passed.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        self.assertNotIn("capture", passed.end("passed"))
        off = Rig(self, policy=CapturePolicy([], True))
        off.start()
        off.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        shown = off.end("aborted")["capture"]
        self.assertEqual((shown["state"], shown["reason"], shown["file"]), ("off", OFF_REASON, None))
        self.assertNotIn("exec-out screencap", off.device.log)

    def test_one_log_is_followed_from_the_first_test_to_the_end_of_the_run(self):
        r = Rig(self)
        r.start()
        r.end()
        r.at("10:05:00.250")
        r.start("t2")
        r.end()
        self.assertEqual([log.started_at for log in r.logs], ["12-16 10:00:00.500"])
        self.assertFalse(r.log.stopped)
        r.observer.end_run()
        self.assertTrue(r.log.stopped)

    def test_the_gaps_of_the_log_during_a_test_are_noted(self):
        r = Rig(self)
        r.start()
        r.log.gaps.append({"after": "12-16 10:00:01.000", "reason": "adb exited with code 255"})
        self.assertIn("The device log stopped after 12-16 10:00:01.000 and was read on from there (adb exited with code 255).", r.end()["notes"])
        r.start("t2")
        self.assertNotIn("notes", r.end())  # not a gap of this test

    def test_an_unreadable_device_clock_means_no_log_for_this_test(self):
        r = Rig(self, now="")
        r.start()
        self.assertEqual([c for c in r.device.log if c.startswith("stream ")], [])
        self.assertEqual(r.burst(1, now=None), [])
        result = r.end()
        reason = "log not read for this test: device clock unreadable"
        self.assertIn(reason, [e["detail"] for e in r.events("strata-error")])
        self.assertIn(reason, result["notes"])

    def test_a_date_that_prints_a_dot_and_no_digits_counts_as_whole_seconds(self):
        r = Rig(self, now="12-16 10:00:00.")
        r.start()
        self.assertEqual(r.log.started_at, "12-16 10:00:00.000")
        r.device.answers[CLOCK_COMMAND] = "12-16 10:00:02."
        r.burst(1, [line("10:00:01.000", "tick")])
        self.assertIn(WHOLE_SECONDS, r.end()["notes"])

    def test_without_a_log_a_finding_has_the_device_time_not_a_made_up_one(self):
        r = Rig(self, now="")
        r.start()
        r.at("10:00:09.000")
        r.burst(1, [])
        result = r.end(bursts=[{"n": 1, "escaped": [self.ESCAPE]}])
        self.assertEqual(result["findingIds"], ["F-0001"])
        self.assertEqual(r.observer.findings.get("F-0001")["first"]["time"], "12-16 10:00:09.000")

    def test_evidence_notes_reach_the_result(self):
        r = Rig(self, now="12-16 10:00:00")  # a `date` with whole seconds only
        r.start()
        self.assertEqual(r.log.started_at, "12-16 10:00:00.000")
        r.device.answers[CLOCK_COMMAND] = "12-16 10:00:02"
        r.burst(1, [line("10:00:01.000", "tick")])
        result = r.end()
        self.assertIn(WHOLE_SECONDS, result["notes"])
        self.assertEqual(result["notes"].count(WHOLE_SECONDS), 1)

    def test_a_stressor_of_another_test_is_not_this_tests(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.observer.on_event({"type": "stressor", "test": "t9", "burst": 1, "name": "process_death", "label": "x",
                             "effect": "applied", "detail": "", "values": {}})
        found = r.burst(2, [line("10:00:03.000", "tick", pid=PID + 1)], pids=(PID + 1,), now="10:00:04.000")
        self.assertEqual([f["kind"] for f in found], ["process-death"])

    def test_end_run_adds_nothing_in_this_step(self):
        r = Rig(self)
        self.assertEqual(r.observer.end_run(), [])


PIN = "com.etisalat.view.pin.PinActivity"


def started(cls, package=PACKAGE, time="10:00:01.000"):
    return line(time, "START u0 {flg=0x10000000 cmp=%s/%s} with LAUNCH_MULTIPLE from uid 10534" % (package, cls),
                "ActivityTaskManager", 2259)


def displayed(cls, package=PACKAGE, time="10:00:01.500"):
    return line(time, "Displayed %s/%s for user 0: +1s52ms" % (package, cls), "ActivityTaskManager", 2259)








PRODUCTION = line("10:00:03.000", "--> GET https://prod.example.com/v1/me", "okhttp.OkHttpClient")
STOP = {"kind": "backend", "class": "production", "host": "prod.example.com"}


class BetweenTestsTest(unittest.TestCase):
    """The log is followed for the whole run, so nothing the app does between two tests is missed."""

    def two_tests(self, *between, **options):
        r = Rig(self, **options)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.end()
        r.log.say(*between)
        r.at("10:00:10.000")
        r.start("t2")
        return r

    def test_a_production_call_between_two_tests_stops_the_next_one_before_any_input(self):
        r = self.two_tests(PRODUCTION)
        self.assertEqual(r.observer.burst_started("t2", 1), {"abort": "backend changed: prod.example.com", "signal": "backend"})

    def test_a_crash_between_two_tests_is_not_a_finding_of_the_next(self):
        r = self.two_tests(*crash("10:00:05.000"))
        self.assertEqual(r.burst(1, [line("10:00:12.000", "tick")], now="10:00:13.000", test_id="t2"), [])
        self.assertEqual(r.end()["findingIds"], [])

    def test_a_crash_just_before_a_test_is_not_its_finding_on_a_phone_whose_clock_has_whole_seconds(self):
        r = Rig(self, now="12-16 10:00:00.%N")
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")])
        r.end()
        r.log.say(*crash("10:00:10.300"))
        r.device.answers[CLOCK_COMMAND] = "12-16 10:00:10.%N"  # the time of the start: somewhere in that second
        r.start("t2")
        self.assertEqual(r.burst(1, [line("10:00:14.000", "tick")], test_id="t2"), [])  # the lines of the crash are complete by then
        self.assertEqual(r.end()["findingIds"], [])

    def test_a_crash_after_the_clock_was_set_back_is_a_finding(self):  # the end of summer time, another time zone
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.at("09:00:03.000")
        self.assertEqual([f["kind"] for f in r.burst(2, crash("09:00:04.000") + [line("09:00:12.000", "tick")], now="09:00:13.000")], ["crash"])

    def test_a_line_whose_process_was_not_known_when_it_came_is_judged_at_the_boundary(self):
        r = Rig(self)
        r.start()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        r.log.say(PRODUCTION)
        self.assertIsNone(r.observer.burst_cut("t1", 1))  # nobody knew it was the app's
        r.observer.measured("t1", 1, [PID])
        self.assertEqual(r.observer.boundary("t1", 1), [STOP])


class CutTest(unittest.TestCase):
    """What stops the input of a burst while Monkey runs."""

    BLOCKED = line("10:00:03.000", "START u0 {flg=0x10000000 cmp=%s/.view.pay.CardActivity} from uid 10200" % PACKAGE, "ActivityTaskManager", 900)
    OTHER_APP = line("10:00:03.000", "Displayed com.whatsapp/.HomeActivity: +90ms", "ActivityTaskManager", 900)

    def burst_with(self, *lines, **options):
        r = Rig(self, profile_=profile(blocked_screens=[CARD]), **options)
        r.device.answers["ps -A -o PID,RSS,NAME"] = "%d 1000 %s" % (PID, PACKAGE)
        r.start()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        r.log.say(*lines)
        return r

    def test_a_blocked_screen_another_app_and_a_production_call_cut_the_burst(self):
        gesture = line("10:00:03.000", "moveTaskToFront: Task{1a #1 type=home I=com.miui.home/.launcher.Launcher}", "ActivityTaskManager", 900)
        for said, kind, text in ((self.BLOCKED, cuts.BLOCKED, "blocked screen %s opened" % CARD),
                                 (self.OTHER_APP, cuts.LEFT_APP, "input left the app: com.whatsapp/com.whatsapp.HomeActivity came to the front"),
                                 (gesture, cuts.LEFT_APP, "input left the app: com.miui.home/com.miui.home.launcher.Launcher came to the front"),
                                 (PRODUCTION, cuts.BACKEND, "backend changed: prod.example.com")):
            with self.subTest(kind=kind):
                r = self.burst_with(said, line("10:00:03.100", "tick"))
                self.assertEqual(r.observer.burst_cut_seen("t1")[:2], (kind, text))
                self.assertEqual(len(r.jobs), 1)  # what stops Monkey runs on its own, at once
                self.assertEqual(r.observer.burst_cut("t1", 1)[:2], (kind, text))

    def test_what_is_no_reason_to_stop_does_not(self):
        for said in (line("10:00:03.000", "START u0 {cmp=com.whatsapp/.Home} from uid 10200", "ActivityTaskManager", 900),  # `monkey -p` refused it
                     line("10:00:03.000", "Displayed %s/%s: +90ms" % (PACKAGE, MAIN), "ActivityTaskManager", 900),
                     line("10:00:03.000", "moveTaskToFront: Task{1a I=%s/%s}" % (PACKAGE, MAIN), "ActivityTaskManager", 900),
                     line("10:00:03.000", "Displayed com.whatsapp/.Home: +90ms", "SomeApp", 777),
                     line("10:00:00.100", "Displayed com.whatsapp/.Home: +90ms", "ActivityTaskManager", 900)):  # logged before the burst
            r = self.burst_with(said)
            self.assertIsNone(r.observer.burst_cut_seen("t1"), said)
            self.assertIsNone(r.observer.burst_cut("t1", 1))

    def test_a_production_call_at_any_moment_of_the_start_of_a_burst_stops_it(self):
        """The burst is watched before anything else is asked: no line falls between two looks."""
        r = Rig(self)
        r.start()
        r.observer.keeper.see_pids([PID])
        r.device.on(CLOCK_COMMAND, lambda: r.log.say(PRODUCTION))  # it comes while the device is asked for the time
        self.assertEqual(r.observer.burst_started("t1", 1), {"abort": "backend changed: prod.example.com", "signal": "backend"})
        r = Rig(self)
        r.start()
        r.observer.keeper.see_pids([PID])
        with mock.patch.object(r.observer, "_say_if_blind", side_effect=lambda t: r.log.say(PRODUCTION)):  # or after the last question
            self.assertIsNone(r.observer.burst_started("t1", 1))
        self.assertEqual(r.observer.burst_cut_seen("t1").kind, cuts.BACKEND)

    def test_a_production_call_between_the_cold_start_and_the_first_test_stops_the_run(self):
        r = Rig(self, since="12-16 09:59:58.000")
        r.start()
        self.assertEqual(r.log.started_at, "12-16 09:59:58.000")
        r.observer.keeper.see_pids([PID])
        r.log.say(PRODUCTION.replace("10:00:03.000", "09:59:59.000"))
        self.assertEqual(r.observer.burst_started("t1", 1)["signal"], "backend")

    def test_no_step_is_sent_while_the_log_is_being_started_again(self):
        r = self.burst_with()
        r.log.restarting, before = True, r.time.now

        def sleep(seconds):
            r.time.now += seconds
            r.log.restarting = r.time.now < before + 1
        r.observer._sleep = sleep
        self.assertIsNone(r.observer.burst_cut_seen("t1"))
        self.assertGreaterEqual(r.time.now, before + 1)

    def test_nothing_is_judged_outside_a_burst(self):
        r = self.burst_with()
        r.observer.burst_cut("t1", 1)
        r.log.say(self.BLOCKED, self.OTHER_APP)  # Strata's own Back and reopen
        self.assertIsNone(r.observer.burst_cut_seen("t1"))
        self.assertEqual(r.jobs, [])

    def test_monkey_is_stopped_again_and_again_until_the_burst_is_over(self):
        r = self.burst_with(self.BLOCKED)
        stops = []

        def stop():
            stops.append(1)
            if len(stops) == 3:  # the burst ends while the third stop is on its way: `disarm` waits for it, none comes after
                r.observer.cuts._armed = False
        r.device.on(STOP_MONKEY, stop)
        r.jobs[0]()
        self.assertEqual(len(stops), 3)

    def test_a_stop_that_belongs_to_an_earlier_burst_never_hits_the_next_one(self):
        r = self.burst_with(self.BLOCKED)
        r.observer.burst_cut("t1", 1)
        self.assertIsNone(r.observer.burst_started("t1", 2))
        r.jobs[0]()  # it wakes up only now
        self.assertNotIn(STOP_MONKEY, r.device.log)

    def test_the_first_cut_stays_and_a_stop_that_fails_is_a_note(self):
        r = self.burst_with(self.BLOCKED, self.OTHER_APP)
        self.assertEqual(r.observer.burst_cut_seen("t1").kind, cuts.BLOCKED)

        def broken():
            r.observer.cuts._armed = False
            raise OSError("/Users/someone/adb")
        r.device.on(STOP_MONKEY, broken)
        r.jobs[0]()
        self.assertIn("could not stop Monkey after a cut: OSError", r.end()["notes"])


class UnwatchedTest(unittest.TestCase):
    """No input goes to a backend nobody is watching."""

    def assertRefused(self, r, test_id="t1", note=None):
        self.assertEqual(r.observer.burst_started(test_id, 2), {"abort": UNWATCHED, "signal": None})
        result = r.end()
        if note:
            self.assertTrue(any(note in entry for entry in result["notes"]), result["notes"])
            self.assertEqual(len([e for e in r.events("strata-error") if note in e["detail"]]), 1)

    def test_a_clock_that_cannot_be_read(self):
        r = Rig(self, now="date: bad format")
        r.start()
        self.assertEqual(r.logs, [])
        self.assertRefused(r, note="device clock unreadable")

    def test_a_test_whose_start_failed(self):
        r = Rig(self)
        r.device.on("ps -A -o PID,RSS,NAME", mock.Mock(side_effect=OSError("adb")))
        with self.assertRaises(OSError):
            r.start()
        self.assertEqual(r.observer.burst_started("t1", 1), {"abort": UNWATCHED, "signal": None})

    def test_a_log_that_stopped_cuts_the_burst_refuses_the_next_and_is_opened_again_for_the_next_test(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:04.000", "tick")], now="10:00:05.000")
        self.assertIsNone(r.observer.burst_started("t1", 2))
        r.log.failed = "device offline"
        self.assertEqual(r.observer.burst_cut_seen("t1").kind, cuts.UNREADABLE)
        self.assertRefused(r, note="could not be read again")
        r.start("t2")
        self.assertEqual([log.started_at for log in r.logs], ["12-16 10:00:00.500", "12-16 10:00:04.000"])  # where the first one ended
        self.assertIsNone(r.observer.burst_started("t2", 1))
        r.log.say(line("10:00:04.500", "--> GET https://prod.example.com/v1/me", "okhttp.OkHttpClient"))  # logged while nobody read
        self.assertEqual(r.observer.boundary("t2", 1), [STOP])

    def test_a_line_that_cannot_be_judged(self):
        r = Rig(self)
        r.start()
        r.observer.keeper.see_pids([PID])
        self.assertIsNone(r.observer.burst_started("t1", 1))
        with mock.patch.object(r.observer.watch, "see", side_effect=RuntimeError("/Users/someone")):
            r.log.say(line("10:00:01.000", "tick"))
        self.assertEqual(r.observer.burst_cut_seen("t1").kind, cuts.UNREADABLE)
        self.assertRefused(r, note="backend watch failed on a log line: RuntimeError")

    def test_a_line_that_cannot_be_judged_once_its_process_is_known(self):
        r = Rig(self)
        r.start()
        r.log.say(line("10:00:01.000", "tick"))  # nobody knows yet that this process is the app's
        r.observer.keeper.see_pids([PID])
        with mock.patch.object(r.observer.watch, "see", side_effect=RuntimeError("x")):
            self.assertRefused(r, note="backend watch failed on a log line: RuntimeError")


class LeakWaitTest(unittest.TestCase):
    """A LeakCanary analysis that still runs when the last test ends (FR-DT5)."""

    def after_a_heap_dump(self, *later, stopping=None):
        r = Rig(self)
        r.observer._stopping = stopping
        r.start()
        r.observer.keeper.see_pids([PID])
        r.burst(1, [line("10:00:03.000", "Dumping the heap because user", "LeakCanary")], now="10:00:04.000")
        self.assertEqual(r.end()["findingIds"], [])
        rounds = iter(later)

        def sleep(seconds):
            r.time.now += seconds
            r.log.say(*next(rounds, ()))
        r.observer._sleep = sleep
        return r, r.observer.end_run()

    REPORT = [line("10:00:%02d.000" % (20 + i), text, "LeakCanary") for i, text in enumerate((
        "====================================", "HEAP ANALYSIS RESULT", "====================================", "1 APPLICATION LEAKS",
        "2048 bytes retained by leaking objects", "Signature: 81b9b8f5", "├─ com.etisalat.view.Home instance", "│    ↓ Home.binding",
        "╰→ com.etisalat.view.Binding instance", "===================================="))]

    def test_a_leak_reported_after_the_last_test_is_its_finding(self):
        r, answers = self.after_a_heap_dump([], self.REPORT)
        self.assertEqual([a["kind"] for a in answers], ["leak"])
        finding = r.observer.findings.get(answers[0]["id"])
        self.assertEqual((finding["tests"], finding["first"]["approximate"]), (["t1"], True))
        self.assertEqual([(e["test"], e["limitS"]) for e in r.events("leak-wait")], [("t1", observe.LEAK_WAIT_S)])
        self.assertEqual([e["finding"] for e in r.events("finding")], [finding["id"]])
        self.assertTrue(r.log.stopped)

    def test_the_wait_ends_at_its_limit_and_when_a_stop_is_asked_and_says_so(self):
        r, answers = self.after_a_heap_dump()
        self.assertEqual(answers, [{"kind": "note", "text": observe.LEAK_NOTE_LIMIT % ("t1", observe.LEAK_WAIT_S)}])
        self.assertGreaterEqual(r.time.now, 1000 + observe.LEAK_WAIT_S)
        r, answers = self.after_a_heap_dump(stopping=lambda: True)
        self.assertEqual(answers, [{"kind": "note", "text": observe.LEAK_NOTE_STOP % "t1"}])
        self.assertEqual(r.events("leak-wait"), [])  # it never waited

    def test_a_heap_dump_flags_the_figures_of_its_test(self):  # FR-M7
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:03.000", "Dumping the heap because user", "LeakCanary")], now="10:00:04.000")
        self.assertEqual(r.end()["metrics"]["noise"], ["heap-dump"])

    def test_nothing_is_waited_for_without_an_analysis_or_without_a_log(self):
        r = Rig(self)
        r.start()
        r.end()
        self.assertEqual((r.observer.end_run(), r.time.now), ([], 1000.0))
        self.assertEqual(Rig(self).observer.end_run(), [])  # no test ran

    def test_a_pending_backend_stop_comes_first(self):
        r = Rig(self)
        r.start()
        r.observer.keeper.see_pids([PID])
        r.end(state="error")
        r.log.say(PRODUCTION)
        self.assertEqual(r.observer.end_run(), [STOP])


if __name__ == "__main__":
    unittest.main()
