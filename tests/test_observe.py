import json
import struct
import threading
import time
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata import detectors, engine, logstream, observe, redact
from strata.backend import Backend
from strata.captures import CapturePolicy
from strata.device import AppFacts
from strata.evidence import DATE_COMMAND, OFF_REASON, WHOLE_SECONDS, Evidence
from strata.http import HttpTracker
from strata.journal import STOP_MONKEY, Journal
from strata.observe import UNWATCHED, Observer
from strata.runlog import RunLog
from strata.screens import DUMP_FILE, FRONT_COMMAND, Opened
from tests.fakes import FakeDevice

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


class Feed:
    """A log stream the test fills by hand; the reader runs only when the test says so."""

    def __init__(self):
        self.pending = []
        self.stopped = False

    def lines(self):
        taken, self.pending = self.pending, []
        yield from taken

    def alive(self):
        return not self.stopped

    def reason(self):
        return "the feed ended"

    def stop(self):
        self.stopped = True


class Device(FakeDevice):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.feeds = []

    def stream(self, command):
        self.log.append(f"stream {command}")
        self.feeds.append(Feed())
        return self.feeds[-1]


class Jobs:
    def __init__(self):
        self.jobs = []
        self.watched = []  # the burst watchers (7n-1): the test calls their `step()` itself

    def __call__(self, target):
        owner = getattr(target, "__self__", None)
        if isinstance(owner, observe._Watcher):
            self.watched.append(owner)
        else:
            self.jobs.append(target)

    def run(self):
        while self.jobs:
            self.jobs.pop(0)()


class Rig:
    def __init__(self, testcase, policy=None, backend=None, shown=None, profile_=None, now="12-16 10:00:00.500000000"):
        tmp = tempfile.TemporaryDirectory()
        testcase.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.time = Time()
        self.jobs = Jobs()
        self.device = Device(answers={DATE_COMMAND: now, FRONT_COMMAND: shown or front(MAIN),
                                      f"cat {DUMP_FILE}": "<hierarchy/>"}, binary={"screencap": raw()})
        self.journal = Journal(self.device, "S1", folder=self.tmp / "journal")
        self.runlog = RunLog(self.tmp / "strata-runs" / "run-1", self.time)
        testcase.addCleanup(self.runlog.close)
        self.profile = profile_ or profile()
        self.backend = backend or Backend("test", {"production": [], "test": ["staging.example.test"], "neutral": [],
                                                    "unlisted": []}, [], "")
        self.observer = Observer(self.device, self.journal, self.profile, AppFacts(PACKAGE, "1.0", 10, True, f"{PACKAGE}/{MAIN}"),
                                 policy or CapturePolicy([], False), self.runlog, self.backend, "run-20261216-100000",
                                 spawn=self.jobs, clock=self.time, sleep=self.time.sleep)
        self.test = {"id": "t1", "n": 1, "screen": {"id": "Main"}, "recipe": {"name": "mix"}, "seed": 7, "events": 300}
        self.folder = self.runlog.folder / "tests" / "t1"

    def at(self, clock):
        self.device.answers[DATE_COMMAND] = "12-16 %s000000" % clock

    def start(self, test_id="t1"):
        self.test = dict(self.test, id=test_id)
        self.observer.test_started(self.test, self.runlog.test_folder(test_id))
        self.observer.opened(test_id, Opened("confirmed", MAIN, ""))

    def burst(self, n, lines=(), pids=(PID,), now=None, test_id="t1"):
        """One burst as bursts.py calls the hooks; returns what `boundary` answered."""
        self.observer.burst_started(test_id, n)
        if self.device.feeds:
            self.device.feeds[-1].pending.extend(lines)
        self.jobs.run()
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
        real = logstream.LogStream.lines

        def noted(stream):
            r.device.log.append("log-drain")
            return real(stream)

        with mock.patch.object(logstream.LogStream, "lines", noted):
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

    def test_a_crash_still_open_at_the_end_is_found_when_the_test_ends(self):
        r = Rig(self)
        r.start()
        self.assertEqual(r.burst(1, crash("10:00:03.000"), now="10:00:04.000"), [])  # no later line closed the block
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
        with mock.patch.object(Evidence, "log_window", autospec=True, side_effect=Evidence.log_window) as taken:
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
        r.device.feeds[-1].pending.extend(fixture("http.txt")[4:])
        r.jobs.run()
        result = r.end("passed")
        self.assertEqual((result["state"], result["signal"]), ("aborted", "backend"))
        self.assertEqual(result["reason"], "backend changed: prod.example.com")

    def test_a_test_that_ended_for_its_own_reason_keeps_its_state_and_the_next_test_never_taps(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.device.feeds[-1].pending.extend(fixture("http.txt")[4:])
        r.jobs.run()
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
                                    ("evidence", Evidence, "add_log")):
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
        r.device.feeds[-1].pending.extend(fixture("http.txt")[4:])
        r.jobs.run()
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


class UnwatchedTest(unittest.TestCase):
    ABORT = {"abort": "log not readable: the backend cannot be watched", "signal": None}

    def test_an_unreadable_clock_aborts_the_test_before_its_first_burst(self):
        r = Rig(self, now="")
        r.start()
        self.assertEqual(r.observer.burst_started("t1", 1), self.ABORT)
        result = r.end("aborted")
        self.assertIn("log not read for this test: device clock unreadable", result["notes"])

    def test_a_test_started_that_raises_aborts_the_test_before_its_first_burst(self):
        r = Rig(self)
        with mock.patch("strata.observe.LogStream", side_effect=RuntimeError("no stream")):
            with self.assertRaises(RuntimeError):
                r.observer.test_started(r.test, r.runlog.test_folder("t1"))
        self.assertEqual(r.observer.burst_started("t1", 1), self.ABORT)

    def test_a_log_that_dies_and_cannot_restart_aborts_the_next_burst(self):
        r = Rig(self)
        r.start()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        real = r.device.stream

        def refuse(command):
            raise OSError("adb gone")

        r.device.stream = refuse
        r.device.feeds[-1].pending.append(line("10:00:01.000", "tick"))
        r.jobs.run()  # the reader reads the line, then the feed ends: the next read restarts it
        found = r.observer.boundary("t1", 1)
        self.assertEqual(found, [])
        self.assertEqual(r.observer.burst_started("t1", 2), self.ABORT)
        self.assertEqual(r.observer.burst_started("t1", 3), self.ABORT)  # stays dead: later reads return nothing
        self.assertIn("log stream stopped: OSError", " ".join(e["detail"] for e in r.events("strata-error")))
        result = r.end("aborted")
        self.assertTrue(any("log stream stopped" in note for note in result["notes"]))
        r.device.stream = real
        r.start("t2")  # the log was blind at the end of t1: t2 is refused once, with a fresh stream
        self.assertEqual(r.observer.burst_started("t2", 1), self.ABORT)
        r.end("aborted")
        r.start("t3")
        self.assertIsNone(r.observer.burst_started("t3", 1))

    def test_a_line_that_breaks_the_backend_watch_aborts_the_next_burst(self):
        rows = [line("10:00:01.000", "tick")] + fixture("http.txt")[4:]
        for name, target in (("keep_line", "strata.observe.redact.keep_line"), ("watch.see", None)):
            with self.subTest(step=name):
                r = Rig(self)
                r.start()
                self.assertIsNone(r.observer.burst_started("t1", 1))
                patch = (mock.patch(target, side_effect=RuntimeError("malformed")) if target else
                         mock.patch.object(r.observer.watch, "see", side_effect=RuntimeError("malformed")))
                with patch:
                    r.burst(1, rows, now="10:00:05.000")
                self.assertIn("log backend: RuntimeError", " ".join(e["detail"] for e in r.events("strata-error")))
                self.assertEqual(r.observer.burst_started("t1", 2), self.ABORT)  # fails closed, never taps unwatched
                self.assertEqual(r.observer.burst_started("t1", 3), self.ABORT)

    def refuse_restarts(self, r):
        def refuse(command):
            raise OSError("adb gone")

        real = r.device.stream
        r.device.stream = refuse
        return real

    def test_a_production_line_read_before_a_failed_restart_is_still_seen(self):
        r = Rig(self)
        r.start()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        real = self.refuse_restarts(r)
        r.device.feeds[-1].pending.extend([line("10:00:01.000", "tick")] + fixture("http.txt")[4:])
        r.jobs.run()  # the reader reads the lines, then the feed ends: the next read restarts it and fails
        r.observer.measured("t1", 1, [PID])
        stop = [{"kind": "backend", "class": "production", "host": "prod.example.com"}]
        self.assertEqual(r.observer.boundary("t1", 1), stop)  # the carried batch is read at once, not lost
        self.assertEqual(r.observer.burst_started("t1", 2),
                         {"abort": "backend changed: prod.example.com", "signal": "backend"})
        result = r.end("aborted", reason=UNWATCHED)  # ended for its own reason: the stop stays pending
        self.assertIn("backend changed: prod.example.com (not delivered by this test)", result["notes"])
        self.assertEqual(r.observer.end_run(), stop)
        r.device.stream = real
        r.start("t2")
        self.assertEqual(r.observer.burst_started("t2", 1),
                         {"abort": "backend changed: prod.example.com", "signal": "backend"})

    def test_a_restart_that_fails_in_the_last_drain_still_reads_the_line_before_it(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        real = self.refuse_restarts(r)
        r.device.feeds[-1].pending.extend(fixture("http.txt")[4:])
        r.jobs.run()  # logcat ends during the last burst, after the last boundary
        result = r.end("passed")
        self.assertEqual((result["state"], result["signal"]), ("aborted", "backend"))
        self.assertEqual(r.observer.end_run(), [])
        r.device.stream = real
        r.start("t2")
        self.assertEqual(r.observer.burst_started("t2", 1), self.ABORT)  # the log was blind at the end of t1
        r.end("aborted")
        r.start("t3")
        self.assertIsNone(r.observer.burst_started("t3", 1))

    def test_a_restart_that_fails_in_the_last_drain_of_an_aborted_test_keeps_the_stop_pending(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        real = self.refuse_restarts(r)
        r.device.feeds[-1].pending.extend(fixture("http.txt")[4:])
        r.jobs.run()
        result = r.end("aborted", reason="Strata error: Monkey did not finish")
        self.assertIn("backend changed: prod.example.com (not delivered by this test)", result["notes"])
        r.device.stream = real
        r.start("t2")
        self.assertEqual(r.observer.burst_started("t2", 1),
                         {"abort": "backend changed: prod.example.com", "signal": "backend"})

    def test_a_watch_that_breaks_in_the_last_drain_makes_the_next_test_unwatched_once(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.device.feeds[-1].pending.extend(fixture("http.txt")[4:])
        r.jobs.run()
        with mock.patch("strata.observe.redact.keep_line", side_effect=RuntimeError("malformed")):
            r.end("passed")
        r.start("t2")
        self.assertEqual(r.observer.burst_started("t2", 1), self.ABORT)
        r.end("aborted")
        r.start("t3")
        self.assertIsNone(r.observer.burst_started("t3", 1))

    def test_a_broken_watch_and_a_dead_log_are_both_noted(self):
        r = Rig(self)
        r.start()
        with mock.patch("strata.observe.redact.keep_line", side_effect=RuntimeError("secret line text")):
            r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        self.refuse_restarts(r)
        r.device.feeds[-1].pending.append(line("10:00:03.000", "tick"))
        r.jobs.run()
        r.observer.boundary("t1", 1)
        result = r.end("aborted")
        self.assertIn("backend watch failed on a log line: RuntimeError", result["notes"])
        self.assertTrue(any("log stream stopped" in note for note in result["notes"]))
        self.assertNotIn("secret line text", " ".join(result["notes"]))
        backend = [e["detail"] for e in r.events("strata-error") if e["detail"].startswith("log backend")]
        self.assertEqual(backend, ["log backend: RuntimeError"])  # the type name only, no message

    def test_a_watch_that_broke_mid_test_makes_the_next_test_unwatched_once(self):
        for name, target in (("keep_line", "strata.observe.redact.keep_line"), ("watch.see", None)):
            with self.subTest(step=name):
                r = Rig(self)
                r.start()
                patch = (mock.patch(target, side_effect=RuntimeError("malformed")) if target else
                         mock.patch.object(r.observer.watch, "see", side_effect=RuntimeError("malformed")))
                with patch:
                    r.burst(1, [line("10:00:01.000", "tick")] + fixture("http.txt")[4:], now="10:00:05.000")
                self.assertEqual(r.observer.burst_started("t1", 2), self.ABORT)
                r.end("aborted")
                r.start("t2")
                self.assertEqual(r.observer.burst_started("t2", 1), self.ABORT)
                r.end("aborted")
                r.start("t3")
                self.assertIsNone(r.observer.burst_started("t3", 1))

    def test_a_row_that_breaks_outside_the_steps_leaves_the_test_dead_and_the_next_one_refused_once(self):
        r = Rig(self)
        r.start()
        with mock.patch.object(detectors.LogScanner, "feed", return_value=[object()]):  # not a detection
            r.burst(1, [line("10:00:01.000", "tick"), line("10:00:02.000", "tock")], now="10:00:05.000")
        details = " ".join(e["detail"] for e in r.events("strata-error"))
        self.assertIn("TypeError", details)
        self.assertEqual(r.observer.burst_started("t1", 2), self.ABORT)
        r.end("aborted")
        r.start("t2")
        self.assertEqual(r.observer.burst_started("t2", 1), self.ABORT)
        r.end("aborted")
        r.start("t3")
        self.assertIsNone(r.observer.burst_started("t3", 1))

    def test_one_bad_row_does_not_drop_the_rows_after_it(self):
        real = detectors.LogScanner.feed
        calls = []

        def feed(scanner, row):
            calls.append(row)
            return [object()] if len(calls) == 1 else real(scanner, row)  # not a detection, first row only

        r = Rig(self)
        r.start()
        rows = [line("10:00:01.000", "tick")] + fixture("http.txt")[4:]  # a production request line follows
        with mock.patch.object(detectors.LogScanner, "feed", feed):
            r.burst(1, rows, now="10:00:05.000")
        details = [e["detail"] for e in r.events("strata-error")]
        self.assertEqual(details.count("log rows: TypeError"), 1)  # once per drain
        self.assertFalse([d for d in details if d.startswith("finding")])  # the bad entry did not stay in `found`
        self.assertEqual(r.observer.burst_started("t1", 2),
                         {"abort": "backend changed: prod.example.com", "signal": "backend"})
        result = r.end("aborted")
        self.assertEqual(result["notes"].count("log row failed: TypeError"), 1)
        self.assertFalse([n for n in result["notes"] if n.startswith("backend watch failed")])  # it did not fail

    def test_a_real_detection_of_a_row_survives_a_bad_entry_of_the_same_row(self):
        crash_found = detectors.Detection("crash", "sig-1", APP_LINE, [APP_LINE], "10:00:01.000", PID, "boom")
        r = Rig(self)
        r.start()
        with mock.patch.object(detectors.LogScanner, "feed", return_value=[crash_found]), \
                mock.patch.object(HttpTracker, "feed", return_value=[object()]):
            found = r.burst(1, [line("10:00:01.000", "tick")], now="10:00:05.000")
        self.assertEqual([f["kind"] for f in found], ["crash"])  # recorded as before
        self.assertEqual([f["kind"] for f in r.observer.findings.all()], ["crash"])
        details = [e["detail"] for e in r.events("strata-error")]
        self.assertEqual(details.count("log rows: TypeError"), 1)  # the bad entry is one strata-error
        self.assertFalse([d for d in details if d.startswith("finding")])
        self.assertEqual(r.observer.burst_started("t1", 2), self.ABORT)  # and the test stays fail-closed
        result = r.end("aborted")
        self.assertFalse([n for n in result["notes"] if n.startswith("backend watch failed")])
        self.assertIn("log row failed: TypeError", result["notes"])

    def test_a_result_that_cannot_be_read_keeps_the_real_detections_of_its_row(self):
        crash_found = detectors.Detection("crash", "sig-1", APP_LINE, [APP_LINE], "10:00:01.000", PID, "boom")
        r = Rig(self)
        r.start()
        with mock.patch.object(detectors.LogScanner, "feed", return_value=[crash_found, object()]), \
                mock.patch.object(HttpTracker, "feed", return_value=5):  # true, and not a list
            found = r.burst(1, [line("10:00:01.000", "tick")], now="10:00:05.000")
        self.assertEqual([f["kind"] for f in found], ["crash"])
        self.assertIn(("crash", "sig-1"), r.observer._windowed)  # the real detection got its bookkeeping too
        details = [e["detail"] for e in r.events("strata-error")]
        self.assertEqual(details.count("log rows: TypeError"), 1)
        self.assertFalse([d for d in details if d.startswith("finding")])  # the bad entry did not stay in `found`
        self.assertEqual(r.observer.burst_started("t1", 2), self.ABORT)  # the test stays fail-closed

    def test_a_dead_stream_whose_error_cannot_be_printed_still_fails_closed(self):
        class Unprintable(Exception):
            def __str__(self):
                raise RuntimeError("no text")

        r = Rig(self)
        r.start()
        self.assertIsNone(r.observer.burst_started("t1", 1))

        def broken():
            raise Unprintable()

        r.observer._test.stream.lines = broken
        r.observer.boundary("t1", 1)
        self.assertTrue(r.observer._test.dead)
        self.assertEqual(r.observer.burst_started("t1", 2), self.ABORT)
        result = r.end("aborted")
        self.assertIn("log stream stopped: Unprintable", result["notes"])
        r.start("t2")  # the run is blind: refused once
        self.assertEqual(r.observer.burst_started("t2", 1), self.ABORT)

    def test_errors_in_notes_carry_no_raw_message(self):
        with self.subTest("a stream that cannot start names no path"):
            r = Rig(self)
            r.start()
            self.assertIsNone(r.observer.burst_started("t1", 1))

            def broken():
                raise OSError("/Users/ahmed/sdk/adb not found")

            r.observer._test.stream.lines = broken
            r.observer.boundary("t1", 1)
            result = r.end("aborted")
            shown = " ".join(result["notes"]) + " " + " ".join(e["detail"] for e in r.events("strata-error"))
            self.assertNotIn("/Users/ahmed", shown)
            self.assertIn("log stream stopped: OSError", result["notes"])
        with self.subTest("a leak wait stream"):
            r = Rig(self)
            r.start()
            r.burst(1, [LeakWaitTest.DUMP], now="10:00:02.000")
            r.end()

            def broken():
                raise OSError("/Users/ahmed/sdk/adb not found")

            r.observer._leak.stream.lines = broken
            r.observer.end_run()
            details = " ".join(e["detail"] for e in r.events("strata-error"))
            self.assertIn("leak wait: OSError", details)
            self.assertNotIn("/Users/ahmed", details)
        with self.subTest("a guarded step"):
            r = Rig(self)
            r.start()
            with mock.patch.object(Observer, "_complete", side_effect=ValueError("token=abc123def")):
                r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
            details = " ".join(e["detail"] for e in r.events("strata-error"))
            self.assertIn("log window: ValueError: token=<redacted>", details)
            self.assertNotIn("abc123def", details)
        with self.subTest("a step of the row"):
            r = Rig(self)
            r.start()
            with mock.patch.object(detectors.LogScanner, "feed", side_effect=ValueError("token=abc123def")):
                r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
            details = " ".join(e["detail"] for e in r.events("strata-error"))
            self.assertIn("log scanner: ValueError: token=<redacted>", details)
            self.assertNotIn("abc123def", details)
        with self.subTest("an error that cannot be printed"):
            class Unprintable(Exception):
                def __str__(self):
                    raise RuntimeError("no text")

            r = Rig(self)
            r.start()
            with mock.patch.object(Observer, "_complete", side_effect=Unprintable()):
                r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
            self.assertIn("log window: Unprintable: <unprintable>", " ".join(e["detail"] for e in r.events("strata-error")))

    def test_a_watched_test_is_not_aborted(self):
        r = Rig(self)
        r.start()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        r.end()
        r.start("t2")
        self.assertIsNone(r.observer.burst_started("t2", 1))


class GapTest(unittest.TestCase):
    """7z22: the next test's log starts where the last one stopped; what was logged in between is read, backend first."""

    FIRST = line("10:00:01.000", "tick")
    TICK = line("10:00:06.000", "later tick")
    STOP = {"abort": "backend changed: prod.example.com", "signal": "backend"}

    @staticmethod
    def prod(time="10:00:03.000", pid=PID):
        return line(time, "--> POST https://prod.example.com/api/pay", "okhttp.OkHttpClient", pid=pid, level="D")

    def first_test(self, r):
        r.start()
        r.burst(1, [self.FIRST], now="10:00:02.000")
        return r.end()

    def second_test(self, r, gap, before_burst=True):
        """t2 starts at 10:00:05.000; `gap` is what its stream gives. With `before_burst` the stream has them at once."""
        r.at("10:00:05.000")
        r.start("t2")
        if before_burst:
            r.device.feeds[-1].pending.extend(gap)
            r.jobs.run()

    def streams(self, r):
        return [entry for entry in r.device.log if entry.startswith("stream ")]

    def test_lines_between_two_tests_reach_the_backend_watch(self):
        for name, before_burst in (("read at the first burst_started", True), ("read at the first boundary", False)):
            with self.subTest(name):
                r = Rig(self)
                self.first_test(r)
                self.second_test(r, [self.FIRST, self.prod()], before_burst)
                self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:01.000'")
                if before_burst:
                    self.assertEqual(r.observer.burst_started("t2", 1), self.STOP)
                else:
                    self.assertIsNone(r.observer.burst_started("t2", 1))  # nothing read yet: as at any burst
                    r.device.feeds[-1].pending.extend([self.FIRST, self.prod()])
                    r.jobs.run()
                    r.observer.measured("t2", 1, [PID])
                    self.assertEqual([a["kind"] for a in r.observer.boundary("t2", 1)], ["backend"])
                    self.assertEqual(r.observer.burst_started("t2", 2), self.STOP)
                self.assertEqual(r.end("aborted", signal="backend")["signal"], "backend")

    def test_a_gap_line_of_a_process_started_in_the_gap_is_still_the_apps_own(self):
        r = Rig(self)
        self.first_test(r)
        start = line("10:00:02.500", "Start proc 4242:com.etisalat/u0a234 for activity {com.etisalat/.Main}",
                     "ActivityManager", pid=900)
        self.second_test(r, [start, self.prod("10:00:03.000", pid=4242)])
        self.assertEqual(r.observer.burst_started("t2", 1), self.STOP)

    def test_a_gap_line_of_the_apps_old_process_is_still_the_apps_own(self):
        r = Rig(self)
        self.first_test(r)  # t1 saw PID at its boundary: the new test's keeper has not seen any process yet
        self.second_test(r, [self.prod("10:00:03.000", pid=PID)])
        self.assertEqual(r.observer.burst_started("t2", 1), self.STOP)

    def test_lines_between_two_tests_are_not_findings_of_the_next_test(self):
        gap = crash("10:00:03.000") + [line("10:00:03.500", "gap tick")]
        with self.subTest("read at the first burst_started"):
            r = Rig(self)
            self.first_test(r)
            self.second_test(r, gap)
            self.assertIsNone(r.observer.burst_started("t2", 1))
            found = r.burst(1, [self.TICK], now="10:00:07.000", test_id="t2")
            self.assertEqual(found, [])
        with self.subTest("read at the first boundary"):
            r = Rig(self)
            self.first_test(r)
            self.second_test(r, gap, before_burst=False)
            found = r.burst(1, gap + [self.TICK], now="10:00:07.000", test_id="t2")
            self.assertEqual(found, [])
        result = r.end()
        self.assertEqual(result["findingIds"], [])
        self.assertEqual(result["state"], "passed")
        self.assertEqual(r.observer.findings.all(), [])

    def test_a_crash_after_the_next_tests_start_is_still_its_finding(self):
        r = Rig(self)
        self.first_test(r)
        self.second_test(r, [crash("10:00:03.000")[0], line("10:00:03.100", "gap")])  # a gap line that is not a crash
        r.observer.burst_started("t2", 1)
        found = r.burst(1, crash("10:00:06.000") + [line("10:00:12.000", "tick")], now="10:00:13.000", test_id="t2")
        self.assertEqual([f["kind"] for f in found], ["crash"])

    def test_the_gap_ends_at_the_first_line_at_or_after_the_start(self):
        r = Rig(self)
        self.first_test(r)
        self.second_test(r, [line("10:00:04.999", "gap"), line("10:00:05.000", "at the start")])
        r.observer.burst_started("t2", 1)
        self.assertEqual(r.observer._test.last_time, "12-16 10:00:04.999")  # that read stops at the line of the test itself
        self.assertEqual(r.observer._test.gap_until, "12-16 10:00:05.000")
        r.observer.boundary("t2", 1)
        self.assertIsNone(r.observer._test.gap_until)
        self.assertEqual(r.observer._test.last_time, "12-16 10:00:05.000")

    def test_an_unparsed_row_in_the_gap_is_skipped(self):
        r = Rig(self)
        self.first_test(r)
        self.second_test(r, ["--------- beginning of main", line("10:00:03.000", "gap")])
        self.assertIsNone(r.observer.burst_started("t2", 1))
        self.assertEqual(r.observer._test.gap_until, "12-16 10:00:05.000")  # still no line at or after the start
        self.assertEqual(r.observer._test.last_time, "12-16 10:00:03.000")

    def test_no_resume_after_a_dead_test(self):
        for name in ("a step of the backend watch failed", "the stream stopped"):
            with self.subTest(name):
                r = Rig(self)
                r.start()
                if name.startswith("a step"):
                    with mock.patch.object(r.observer.watch, "see", side_effect=RuntimeError("boom")):
                        r.burst(1, [self.FIRST], now="10:00:02.000")
                else:
                    r.observer.burst_started("t1", 1)
                    r.observer._stream_stopped(r.observer._test, OSError("gone"), False)
                self.assertTrue(r.observer._test.dead)
                r.end("aborted")
                self.second_test(r, [], before_burst=False)
                self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:05.000'")  # as before
                self.assertIsNone(getattr(r.observer._test, "gap_until", None))

    def test_a_resume_later_than_the_start_is_dropped(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:06.000", "tick")], now="10:00:07.000")
        r.end()
        r.at("10:00:05.000")  # the device clock went back between the tests
        r.start("t2")
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:05.000'")
        self.assertIsNone(r.observer._test.gap_until)

    def test_a_resume_is_dropped_across_the_year_change(self):
        r = Rig(self)
        r.start()
        r.burst(1, ["12-31 23:59:59.000 %5d %5d I App: tick" % (PID, PID)], now="23:59:59.500")
        r.end()
        r.device.answers[DATE_COMMAND] = "01-01 00:00:02.000000000"
        r.start("t2")
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '01-01 00:00:02.000'")
        self.assertIsNone(r.observer._test.gap_until)

    def test_a_resume_is_never_used_across_a_year_change_in_either_direction(self):
        for last, start in (("01-02", "11-30"), ("02-20", "12-17"), ("01-05", "10-01"), ("12-30", "01-02")):
            with self.subTest(last=last, start=start):
                r = Rig(self)
                r.start()
                r.burst(1, ["%s 10:00:06.000 %5d %5d I App: tick" % (last, PID, PID)], now="10:00:07.000")
                r.end()
                r.device.answers[DATE_COMMAND] = "%s 10:00:08.000000000" % start
                r.start("t2")
                self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '%s 10:00:08.000'" % start)
                self.assertIsNone(r.observer._test.gap_until)

    def test_a_resume_at_the_start_or_the_day_before_is_used(self):
        for last, start in (("12-16 10:00:05.000", "12-16 10:00:05"), ("12-15 23:59:58.000", "12-16 00:00:01"),
                            ("12-31 23:59:58.000", "12-31 23:59:59")):
            with self.subTest(last=last, start=start):
                r = Rig(self)
                r.start()
                r.burst(1, ["%s %5d %5d I App: tick" % (last, PID, PID)], now="10:00:07.000")
                r.end()
                r.device.answers[DATE_COMMAND] = "%s.000000000" % start if "." not in start else start
                r.start("t2")
                self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '%s'" % last)
                self.assertIsNotNone(r.observer._test.gap_until)

    def test_a_final_drain_that_failed_hands_nothing_on(self):
        r = Rig(self)
        r.start()
        r.burst(1, [self.FIRST], now="10:00:02.000")
        with mock.patch.object(r.observer, "_buffered", side_effect=RuntimeError("boom")):
            r.end()
        r.at("10:00:05.000")
        r.start("t2")
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:05.000'")
        self.assertIsNone(r.observer._test.gap_until)

    def test_rows_still_held_back_hand_nothing_on(self):
        r = Rig(self)
        self.first_test(r)
        self.second_test(r, [line("10:00:05.500", "own")])
        r.observer.burst_started("t2", 1)  # the row of t2 itself is kept back in `held`
        self.assertTrue(r.observer._test.held)
        r.observer._test.drained = True  # even a test that says it drained must not hand on rows it never read
        r.observer._drop_test()
        r.at("10:00:09.000")
        r.start("t3")
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:09.000'")

    def test_the_carried_pids_are_the_apps_only_during_the_gap(self):
        r = Rig(self)
        self.first_test(r)
        self.second_test(r, [self.FIRST])
        self.assertIsNone(r.observer.burst_started("t2", 1))
        self.assertNotIn(PID, r.observer._test.keeper.pids)  # never in the test's own keeper
        r.device.feeds[-1].pending.extend([line("10:00:06.000", "tick"), self.prod("10:00:07.000")])
        r.jobs.run()
        self.assertEqual(r.observer.boundary("t2", 1), [])  # no `measured`: PID is not the app's now
        self.assertIsNone(r.observer._test.gap_until)
        self.assertEqual(r.observer._test.gap_pids, set())

    def test_a_process_started_in_the_gap_stays_out_of_the_tests_keeper(self):
        r = Rig(self)
        self.first_test(r)
        start = line("10:00:02.500", "Start proc 4242:com.etisalat/u0a234 for activity {com.etisalat/.Main}",
                     "ActivityManager", pid=900)
        self.second_test(r, [start])
        r.observer.burst_started("t2", 1)
        self.assertNotIn(4242, r.observer._test.keeper.pids)

    def test_a_clock_without_fractions_leaves_its_whole_second_in_the_gap(self):
        r = Rig(self)
        self.first_test(r)
        r.device.answers[DATE_COMMAND] = "12-16 10:00:05"
        r.start("t2")
        r.device.feeds[-1].pending.extend([self.prod("10:00:05.400")])
        r.jobs.run()
        self.assertEqual(r.observer.burst_started("t2", 1), self.STOP)  # in the second the clock could not tell apart
        self.assertEqual(r.observer._test.gap_until, "12-16 10:00:05.000")

    def test_a_resume_is_kept_for_the_test_after_one_that_had_no_clock(self):
        r = Rig(self)
        self.first_test(r)
        r.device.answers[DATE_COMMAND] = ""
        r.start("t2")  # no stream at all
        r.end("aborted")
        r.at("10:00:09.000")
        r.start("t3")
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:01.000'")

    def test_a_resume_is_kept_when_the_stream_cannot_be_made(self):
        r = Rig(self)
        self.first_test(r)
        r.at("10:00:05.000")
        with mock.patch("strata.observe.LogStream", side_effect=OSError("adb gone")):
            with self.assertRaises(OSError):
                r.observer.test_started(dict(r.test, id="t2"), r.runlog.test_folder("t2"))
        r.start("t3")
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:01.000'")

    def test_the_resume_is_used_up_by_the_next_test(self):
        r = Rig(self)
        self.first_test(r)
        r.at("10:00:05.000")
        r.start("t2")  # resumes from t1
        r.observer.burst_started("t2", 1)
        r.device.feeds[-1].pending.append(self.TICK)
        r.jobs.run()
        r.observer.measured("t2", 1, [PID])
        r.observer.boundary("t2", 1)
        r.end()
        r.at("10:00:09.000")
        r.start("t3")  # resumes from the last line t2 read, not from t1's
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:06.000'")

    def test_a_test_that_read_nothing_hands_on_the_position_it_started_from(self):
        r = Rig(self)
        self.first_test(r)
        r.at("10:00:05.000")
        r.start("t2")  # no line at all
        r.end()
        r.at("10:00:09.000")
        r.start("t3")
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:01.000'")

    def test_the_kept_leak_stream_hands_on_its_position(self):
        r = Rig(self)
        r.start()
        r.burst(1, [LeakWaitTest.DUMP], now="10:00:02.000")  # the analysis is still running: t1's stream is kept
        r.end()
        r.at("10:00:05.000")
        r.start("t2")
        self.assertEqual(self.streams(r)[-1], "stream logcat -v threadtime -T '12-16 10:00:01.000'")
        self.assertEqual(r.observer._test.gap_until, "12-16 10:00:05.000")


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
                                     "effect": effect, "detail": "", "values": {}})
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

    def test_the_log_stream_starts_from_the_device_time_per_test_and_stops_at_the_end(self):
        r = Rig(self)
        r.start()
        self.assertEqual(r.device.log.count("stream logcat -v threadtime -T '12-16 10:00:00.500'"), 1)
        r.end()
        self.assertTrue(r.device.feeds[0].stopped)
        r.at("10:05:00.250")
        r.start("t2")
        self.assertEqual([c for c in r.device.log if c.startswith("stream ")],
                         ["stream logcat -v threadtime -T '12-16 10:00:00.500'",
                          "stream logcat -v threadtime -T '12-16 10:05:00.250'"])
        r.end()
        self.assertTrue(r.device.feeds[1].stopped)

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
        self.assertIn("stream logcat -v threadtime -T '12-16 10:00:00.000'", r.device.log)
        r.device.answers[DATE_COMMAND] = "12-16 10:00:02."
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
        self.assertIn("stream logcat -v threadtime -T '12-16 10:00:00.000'", r.device.log)
        r.device.answers[DATE_COMMAND] = "12-16 10:00:02"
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

    def test_socket_closed_at_event_1_after_a_killing_stressor_is_not_a_finding_but_later_is(self):
        def failed(time, tid):
            return [line(time, "--> GET https://staging.example.test/api/a", "okhttp.OkHttpClient", level="D", tid=tid),
                    line(time, "<-- HTTP FAILED: java.net.SocketException: Socket closed", "okhttp.OkHttpClient", level="D", tid=tid)]
        for kill, late, expected, killed in ((True, False, [], 1), (True, True, ["http-error"], 0),
                                             (False, False, ["http-error"], 0)):
            with self.subTest(kill=kill, late=late):
                r = Rig(self)
                r.start()
                r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
                if kill:
                    r.observer.on_event({"type": "stressor", "test": "t1", "burst": 2, "name": "process_death",
                                         "label": "x", "effect": "applied", "detail": "", "values": {}})
                rows = [marker("10:00:03.000", "t1b2e1")] + (failed("10:00:03.100", 7) if not late else [])
                if late:
                    rows += [marker("10:00:03.200", "t1b2e2")] + failed("10:00:03.300", 7)
                found = r.burst(2, rows, pids=(PID + 1,), now="10:00:04.000")
                self.assertEqual([f["kind"] for f in found if f["kind"] == "http-error"], expected)
                self.assertEqual(r.end()["metrics"]["http"]["killedByStress"], killed)

    def socket_closed(self, time, tid=7, pid=PID):
        return [line(time, "--> GET https://staging.example.test/api/a", "okhttp.OkHttpClient", level="D", tid=tid, pid=pid),
                line(time, "<-- HTTP FAILED: java.net.SocketException: Socket closed", "okhttp.OkHttpClient", level="D", tid=tid, pid=pid)]

    def test_socket_closed_at_event_1_after_a_recovery_is_counted_not_a_finding(self):  # F1 R1
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.observer.on_event({"type": "recovery", "test": "t1", "burst": 1, "detail": "force-stop"})
        found = r.burst(2, [marker("10:00:03.000", "t1b2e1")] + self.socket_closed("10:00:03.100"), pids=(PID + 1,), now="10:00:04.000")
        self.assertEqual([f["kind"] for f in found if f["kind"] == "http-error"], [])
        self.assertEqual(r.end()["metrics"]["http"]["killedByStress"], 1)

    def test_a_kill_does_not_carry_over_into_the_burst_after_next(self):  # F1 R1
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.observer.on_event({"type": "stressor", "test": "t1", "burst": 2, "name": "process_death", "label": "x",
                             "effect": "applied", "detail": "", "values": {}})
        r.burst(2, [marker("10:00:03.000", "t1b2e1")], pids=(PID + 1,), now="10:00:04.000")
        found = r.burst(3, [marker("10:00:05.000", "t1b3e1")] + self.socket_closed("10:00:05.100", pid=PID + 1), pids=(PID + 1,), now="10:00:06.000")
        self.assertEqual([f["kind"] for f in found if f["kind"] == "http-error"], ["http-error"])
        self.assertEqual(r.end()["metrics"]["http"]["killedByStress"], 0)

    def test_event_11_is_not_event_1_in_the_real_marker_shape(self):  # F1 R2
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.observer.on_event({"type": "stressor", "test": "t1", "burst": 2, "name": "process_death", "label": "x",
                             "effect": "applied", "detail": "", "values": {}})
        rows = [marker("10:00:03.000", "t1b2e1"), marker("10:00:03.100", "t1b2e11")] + self.socket_closed("10:00:03.200")
        found = r.burst(2, rows, pids=(PID + 1,), now="10:00:04.000")
        self.assertEqual([f["kind"] for f in found if f["kind"] == "http-error"], ["http-error"])

    def test_end_run_adds_nothing_in_this_step(self):
        r = Rig(self)
        self.assertEqual(r.observer.end_run(), [])


PIN = "com.etisalat.view.pin.PinActivity"


def started(cls, package=PACKAGE, time="10:00:01.000"):
    return line(time, "START u0 {flg=0x10000000 cmp=%s/%s} with LAUNCH_MULTIPLE from uid 10534" % (package, cls),
                "ActivityTaskManager", 2259)


def displayed(cls, package=PACKAGE, time="10:00:01.500"):
    return line(time, "Displayed %s/%s for user 0: +1s52ms" % (package, cls), "ActivityTaskManager", 2259)


class GapWatcherTest(unittest.TestCase):
    """7z22 with a burst watcher: the lines the first `burst_started` read and kept back still reach the boundary."""

    def test_the_lines_kept_back_by_the_gap_read_reach_the_boundary_before_the_watchers(self):
        r = Rig(self, profile_=profile(blocked_screens=[PIN]))
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.end()
        r.at("10:00:05.000")
        r.start("t2")
        seen = []
        r.observer._test.evidence.add_log = seen.append
        gap, own, later = line("10:00:03.000", "gap"), line("10:00:05.500", "own"), line("10:00:06.000", "later")
        r.device.feeds[-1].pending.extend([gap, own])
        r.jobs.run()
        self.assertIsNone(r.observer.burst_started("t2", 1))  # reads the gap line, keeps `own` back, starts the watcher
        self.assertEqual(seen, [])
        watcher = r.jobs.watched[-1]
        r.device.feeds[-1].pending.append(later)
        r.jobs.run()
        watcher.step()
        r.observer.burst_cut("t2", 1)
        r.observer.measured("t2", 1, [PID])
        r.observer.boundary("t2", 1)
        self.assertEqual(seen, [own, later])  # in order, the gap line never evidence
        self.assertIsNone(r.observer._test.gap_until)

    def test_a_production_line_in_the_gap_stops_the_test_before_its_watcher_starts(self):
        r = Rig(self, profile_=profile(blocked_screens=[PIN]))
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.end()
        r.at("10:00:05.000")
        r.start("t2")
        made = len(r.jobs.watched)
        r.device.feeds[-1].pending.append(GapTest.prod())
        r.jobs.run()
        self.assertEqual(r.observer.burst_started("t2", 1), GapTest.STOP)
        self.assertEqual(len(r.jobs.watched), made)  # none for t2


class WatcherTest(unittest.TestCase):
    """7n-1 (FR-S9): a blocked screen that opens in the middle of a burst stops Monkey; nothing else is sent."""

    def rig(self, blocked=(PIN,), **kwargs):
        r = Rig(self, profile_=profile(blocked_screens=list(blocked)), **kwargs)
        r.start()
        return r

    def watching(self, r, *rows, n=1):
        """Start burst `n` (the observer makes the watcher's first, buffer-only read before it returns), then let the
        reader read `rows` and give the watcher its next step, which judges them."""
        self.assertIsNone(r.observer.burst_started("t1", n))
        watcher = r.jobs.watched[-1]
        r.device.feeds[-1].pending.extend(rows)
        r.jobs.run()
        watcher.step()
        return watcher

    def test_lines_queued_before_the_burst_are_not_judged_but_still_reach_the_boundary_once(self):
        r = self.rig()
        seen = []
        r.observer._test.evidence.add_log = seen.append
        old = displayed(PIN, time="10:00:00.900")  # the blocked screen of the burst before: Back leaves it
        r.device.feeds[-1].pending.append(old)
        r.jobs.run()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        watcher = r.jobs.watched[-1]
        self.assertEqual(watcher.buffer, [old])  # read by `burst_started` itself, judged by nothing
        watcher.step()
        self.assertNotIn(STOP_MONKEY, r.device.log)
        self.assertIsNone(r.observer.burst_cut("t1", 1))
        r.observer.measured("t1", 1, [PID])
        r.observer.boundary("t1", 1)
        self.assertEqual(seen, [old])

    def test_a_blocked_line_after_the_first_read_sends_one_stop_per_read(self):
        r = self.rig()
        old = displayed(PIN, time="10:00:00.900")
        r.device.feeds[-1].pending.append(old)
        r.jobs.run()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        watcher = r.jobs.watched[-1]
        r.device.feeds[-1].pending.extend([started(PIN, time="10:00:02.000"), displayed(PIN, time="10:00:02.500")])
        r.jobs.run()
        watcher.step()  # two blocked lines in one read: one stop
        self.assertEqual(r.device.log.count(STOP_MONKEY), 1)
        watcher.step()  # a read after the cut stops Monkey again, whatever it reads
        self.assertEqual(r.device.log.count(STOP_MONKEY), 2)
        self.assertEqual(r.observer.burst_cut("t1", 1), "blocked screen %s opened" % PIN)

    def test_cut_seen_does_not_end_the_watcher(self):
        r = self.rig()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        self.assertIsNone(r.observer.burst_cut_seen("t1"))
        watcher = r.jobs.watched[-1]
        r.device.feeds[-1].pending.append(started(PIN))
        r.jobs.run()
        watcher.step()
        text = "blocked screen %s opened" % PIN
        self.assertEqual(r.observer.burst_cut_seen("t1"), text)
        self.assertEqual(r.observer.burst_cut_seen("t1"), text)  # asking does not consume it
        self.assertIsNone(r.observer.burst_cut_seen("other"))
        self.assertEqual(r.observer.burst_cut("t1", 1), text)  # `burst_cut` behaves as today
        self.assertIsNone(r.observer.burst_cut_seen("t1"))  # the watcher is gone after it

    def test_a_blocked_screen_opening_mid_burst_stops_monkey(self):
        cases = {"START": (started(PIN), PIN), "Displayed": (displayed(PIN), PIN),
                 "relative": (started(".view.pin.PinActivity"), PIN)}
        for name, (row, cls) in cases.items():
            with self.subTest(name):
                r = self.rig()
                self.watching(r, row)
                self.assertEqual(r.device.log.count(STOP_MONKEY), 1)
                self.assertEqual(r.observer.burst_cut("t1", 1), "blocked screen %s opened" % cls)

    def test_a_read_that_fails_after_a_cut_keeps_stopping_monkey_until_the_burst_ends(self):
        r = self.rig()
        watcher = self.watching(r, started(PIN))
        self.assertEqual(r.device.log.count(STOP_MONKEY), 1)
        reads = []

        def broken():
            reads.append(1)
            raise OSError("adb gone")

        r.observer._test.stream.lines = broken
        watcher.step()
        self.assertIsInstance(watcher.failed, OSError)
        self.assertFalse(watcher.stopping)  # a Monkey that starts after the failure must still be stopped
        self.assertEqual(r.device.log.count(STOP_MONKEY), 2)
        watcher.step()
        watcher.step()  # two more iterations before the burst ends: one stop each, and no read of the stream
        self.assertEqual(r.device.log.count(STOP_MONKEY), 4)
        self.assertEqual(len(reads), 1)
        watcher.stopping = True  # the observer: the burst is over
        watcher.step()
        self.assertEqual(r.device.log.count(STOP_MONKEY), 4)
        self.assertEqual(len(reads), 1)

    def test_a_watcher_thread_whose_read_failed_after_a_cut_stops_monkey_until_told_to_stop(self):
        r = self.rig()
        watcher = self.watching(r, started(PIN))

        def broken():
            raise OSError("adb gone")

        r.observer._test.stream.lines = broken
        watcher.sleep = lambda seconds: time.sleep(0.005)
        thread = threading.Thread(target=watcher.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while r.device.log.count(STOP_MONKEY) < 5 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertGreaterEqual(r.device.log.count(STOP_MONKEY), 5)
        self.assertTrue(thread.is_alive())  # it is not done: the burst is not over
        self.assertEqual(r.observer.burst_cut("t1", 1), "blocked screen %s opened" % PIN)  # stops it and joins it
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(watcher.done.is_set())
        sent = r.device.log.count(STOP_MONKEY)
        time.sleep(0.05)
        self.assertEqual(r.device.log.count(STOP_MONKEY), sent)  # none after `stopping`
        r.observer.measured("t1", 1, [PID])
        r.observer.boundary("t1", 1)
        self.assertEqual(r.observer.burst_started("t1", 2), {"abort": UNWATCHED, "signal": None})  # still failed closed

    def test_a_stop_error_that_cannot_be_printed_does_not_end_the_watcher(self):
        class Unprintable(Exception):
            def __str__(self):
                raise RuntimeError("no text")

        def broken():
            raise Unprintable()

        r = self.rig()
        r.device.on(STOP_MONKEY, broken)
        watcher = self.watching(r, started(PIN))  # the stop fails; `step` does not raise
        watcher.step()
        self.assertIn("could not stop Monkey after a cut: Unprintable", watcher.notes)
        r.observer._test.stream.lines = lambda: (_ for _ in ()).throw(OSError("adb gone"))
        watcher.step()  # the forced path fails to print too
        self.assertIsInstance(watcher.failed, OSError)

    def test_a_burst_that_ends_without_burst_cut_leaves_no_stop_after_stopping(self):
        for name in ("test ended", "next burst"):
            with self.subTest(name):
                r = self.rig()
                watcher = self.watching(r, started(PIN))
                self.assertEqual(r.device.log.count(STOP_MONKEY), 1)
                if name == "test ended":
                    r.end("aborted")  # no `burst_cut`, no boundary: the burst loop returned early
                else:
                    r.observer.burst_started("t1", 2)
                self.assertTrue(watcher.stopping)
                watcher.step()
                watcher.step()
                self.assertEqual(r.device.log.count(STOP_MONKEY), 1)

    def test_a_read_that_fails_after_the_burst_is_over_sends_no_stop(self):
        r = self.rig()
        watcher = self.watching(r, started(PIN))
        watcher.stopping = True  # the observer ended the burst; Monkey of the next burst may exist

        def broken():
            raise OSError("adb gone")

        r.observer._test.stream.lines = broken
        watcher.step()
        self.assertEqual(r.device.log.count(STOP_MONKEY), 1)

    def test_a_read_that_fails_without_a_cut_sends_no_stop(self):
        r = self.rig()
        watcher = self.watching(r, started("com.etisalat.view.SettingsActivity"))

        def broken():
            raise OSError("adb gone")

        r.observer._test.stream.lines = broken
        watcher.step()
        self.assertIsInstance(watcher.failed, OSError)
        self.assertNotIn(STOP_MONKEY, r.device.log)

    def test_a_screen_not_on_the_list_does_not_stop_the_burst(self):
        r = self.rig()
        self.watching(r, started("com.etisalat.view.SettingsActivity"), displayed("com.etisalat.view.SettingsActivity"))
        self.assertNotIn(STOP_MONKEY, r.device.log)
        self.assertIsNone(r.observer.burst_cut("t1", 1))

    def test_a_start_of_another_app_alone_is_a_start_monkey_refused_not_an_escape(self):
        r = self.rig()
        self.watching(r, started("com.android.chrome.Main", package="com.android.chrome"))
        self.assertNotIn(STOP_MONKEY, r.device.log)
        self.assertIsNone(r.observer.burst_cut("t1", 1))

    def test_another_apps_lines_queued_before_the_burst_are_not_judged(self):
        r = self.rig()
        seen = []
        r.observer._test.evidence.add_log = seen.append
        old = displayed(".launcher.Launcher", package="com.miui.home", time="10:00:00.900")
        r.device.feeds[-1].pending.append(old)
        r.jobs.run()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        r.jobs.watched[-1].step()
        self.assertNotIn(STOP_MONKEY, r.device.log)
        self.assertIsNone(r.observer.burst_cut("t1", 1))
        r.observer.measured("t1", 1, [PID])
        r.observer.boundary("t1", 1)
        self.assertEqual(seen, [old])

    def test_another_apps_activity_of_the_same_name_is_not_a_blocked_screen_but_input_that_left_the_app(self):
        r = self.rig(blocked=["PinActivity"])
        self.watching(r, started("com.other.PinActivity", package="com.other"),
                      displayed("com.other.PinActivity", package="com.other"))
        self.assertEqual(r.device.log.count(STOP_MONKEY), 1)
        self.assertEqual(r.observer.burst_cut("t1", 1), "input left the app: com.other/com.other.PinActivity came to the front")

    def test_input_that_leaves_the_app_mid_burst_stops_monkey_at_once(self):
        home = "com.miui.home/.launcher.Launcher"
        moved = line("10:00:01.000", "moveTaskToFront: Task{ffba1d0 #9255 type=home I=%s} caller trace:x" % home,
                     "ActivityTaskManager", 2259)
        cases = {"Displayed": displayed(".launcher.Launcher", package="com.miui.home"), "moveTaskToFront": moved}
        for name, row in cases.items():
            for blocked in ([PIN], [], None):
                with self.subTest(name, blocked=blocked):
                    r = Rig(self, profile_=profile(blocked_screens=blocked))
                    r.start()
                    self.watching(r, row)
                    self.assertEqual(r.device.log.count(STOP_MONKEY), 1)
                    self.assertEqual(r.observer.burst_cut("t1", 1),
                                     "input left the app: com.miui.home/com.miui.home.launcher.Launcher came to the front")

    def test_the_apps_own_task_moving_to_the_front_is_not_an_escape(self):
        r = self.rig()
        self.watching(r, line("10:00:01.000", "moveTaskToFront: Task{1 #9 type=standard I=%s/%s} caller trace:x" % (PACKAGE, MAIN),
                              "ActivityTaskManager", 2259))
        self.assertNotIn(STOP_MONKEY, r.device.log)
        self.assertIsNone(r.observer.burst_cut("t1", 1))

    def test_lines_read_during_the_burst_reach_the_boundary_once_and_in_order(self):
        r = self.rig()
        seen = []
        r.observer._test.evidence.add_log = seen.append
        first, second, third = (line("10:00:0%d.000" % i, "tick %d" % i) for i in (1, 2, 3))
        watcher = self.watching(r, first)
        r.device.feeds[-1].pending.append(second)
        r.jobs.run()
        watcher.step()
        r.device.feeds[-1].pending.append(third)
        r.jobs.run()  # read by the stream, not yet by the watcher: the boundary reads it from the stream
        self.assertIsNone(r.observer.burst_cut("t1", 1))
        r.observer.measured("t1", 1, [PID])
        r.observer.boundary("t1", 1)
        self.assertEqual(seen, [first, second, third])
        r.observer.boundary("t1", 1)
        self.assertEqual(seen, [first, second, third])  # nothing is read twice

    def test_the_watcher_sends_nothing_but_one_stop_per_read(self):
        r = self.rig()
        mark = len(r.device.log)
        watcher = self.watching(r, started(PIN), displayed(PIN))
        r.device.feeds[-1].pending.append(started(PIN, time="10:00:02.000"))
        r.jobs.run()
        watcher.step()
        sent = [command for command in r.device.log[mark:] if not command.startswith("stream ")]  # the log's own restarts
        self.assertEqual(sent, [STOP_MONKEY, STOP_MONKEY])  # two blocked lines in one read: one; the next read: one more

    def test_a_cut_judged_before_monkey_starts_still_stops_monkey(self):
        r = self.rig(blocked=(PIN, "com.etisalat.view.other.OtherBlocked"))
        r.device.on(STOP_MONKEY, lambda: None)  # Monkey does not exist yet: the stop does nothing
        watcher = self.watching(r, started(PIN))
        self.assertEqual(r.device.log.count(STOP_MONKEY), 1)
        watcher.step()
        watcher.step()
        self.assertEqual(r.device.log.count(STOP_MONKEY), 3)  # every read until the burst ends stops it again
        r.device.feeds[-1].pending.append(started("com.etisalat.view.other.OtherBlocked", time="10:00:03.000"))
        r.jobs.run()
        watcher.step()
        self.assertEqual(r.device.log.count(STOP_MONKEY), 4)
        self.assertEqual(r.observer.burst_cut("t1", 1), "blocked screen %s opened" % PIN)  # the first class
        watcher.step()  # the burst is over: Monkey is gone, the next burst's Monkey must not be hit
        self.assertEqual(r.device.log.count(STOP_MONKEY), 4)

    def test_a_failing_stop_is_a_note_and_never_raised(self):
        r = self.rig()

        def broken():
            raise OSError("adb gone")

        r.device.on(STOP_MONKEY, broken)
        self.watching(r, started(PIN))
        self.assertEqual(r.observer.burst_cut("t1", 1), "blocked screen %s opened" % PIN)
        result = r.end()
        self.assertIn("could not stop Monkey after a cut: OSError", result.get("notes", []))
        self.assertNotIn("adb gone", " ".join(result.get("notes", [])))

    def test_a_watcher_runs_without_blocked_screens_too(self):
        for blocked in ((), None):
            with self.subTest(blocked=blocked):
                r = Rig(self, profile_=profile(blocked_screens=blocked))
                r.start()
                self.assertIsNone(r.observer.burst_started("t1", 1))
                self.assertEqual(len(r.jobs.watched), 1)  # it watches for input that leaves the app
                self.assertIsNone(r.observer.burst_cut("t1", 1))

    def test_no_watcher_for_a_test_that_is_refused(self):
        r = self.rig(now="")
        self.assertIsNotNone(r.observer.burst_started("t1", 1))
        self.assertEqual(r.jobs.watched, [])

    def test_the_watcher_loop_ends_when_the_burst_is_cut(self):
        r = Rig(self, profile_=profile(blocked_screens=[PIN]))
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 2:
                r.jobs.watched[-1].stopping = True

        def inline(target):
            owner = getattr(target, "__self__", None)
            if isinstance(owner, observe._Watcher):
                r.jobs.watched.append(owner)
                target()
            else:
                r.jobs.jobs.append(target)

        r.observer._spawn, r.observer._sleep = inline, sleep
        r.start()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        watcher = r.jobs.watched[-1]
        self.assertEqual(sleeps, [observe.WATCH_STEP_S, observe.WATCH_STEP_S])
        self.assertTrue(watcher.done.is_set())
        self.assertTrue(watcher.started)
        with mock.patch.object(watcher.done, "wait") as wait:
            self.assertIsNone(r.observer.burst_cut("t1", 1))
        wait.assert_not_called()
        self.assertEqual(r.events("strata-error"), [])

    # -- a watcher that fails or hangs fails closed (7n-1 round 2) ------------------------------

    def stuck(self, r):
        """A real watcher thread that is stuck inside `stream.lines()` while it holds its lock; released at cleanup."""
        entered, release = threading.Event(), threading.Event()
        main_calls = []

        def lines():
            if threading.current_thread() is threading.main_thread():
                main_calls.append(1)  # the stream is not thread-safe: the boundary must leave it to the stuck watcher
                return []
            entered.set()
            release.wait(10)
            return []

        threads = []

        def spawn(target):
            if isinstance(getattr(target, "__self__", None), observe._Watcher):
                thread = threading.Thread(target=target, daemon=True)
                threads.append(thread)
                thread.start()
            else:
                r.jobs.jobs.append(target)

        self.addCleanup(lambda: [thread.join(5) for thread in threads])
        self.addCleanup(release.set)
        r.observer._test.stream.lines = lines
        r.observer._spawn = spawn
        patches = (mock.patch.object(observe, "WATCH_JOIN_S", 0.05), mock.patch.object(observe, "WATCH_TAKE_S", 0.05))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return entered, main_calls

    def test_a_watcher_whose_stream_restart_fails_leaves_the_test_unwatched(self):
        r = self.rig()
        seen = []
        r.observer._test.evidence.add_log = seen.append
        self.assertIsNone(r.observer.burst_started("t1", 1))
        real = r.device.stream

        def refuse(command):
            raise OSError("adb gone")

        r.device.stream = refuse
        row = line("10:00:01.000", "tick")
        r.device.feeds[-1].pending.append(row)
        r.jobs.run()  # the reader reads the line and the feed ends: the watcher's next read restarts it, and fails
        watcher = r.jobs.watched[-1]
        watcher.step()
        self.assertIsInstance(watcher.failed, OSError)
        self.assertIsNone(r.observer.burst_cut("t1", 1))
        r.observer.measured("t1", 1, [PID])
        self.assertEqual(r.observer.boundary("t1", 1), [])
        self.assertEqual(seen, [row])  # the line the failed read carried still reaches the boundary, once
        abort = {"abort": UNWATCHED, "signal": None}
        self.assertEqual(r.observer.burst_started("t1", 2), abort)
        self.assertEqual(r.observer.burst_started("t1", 3), abort)
        stopped = [e for e in r.events("strata-error") if "log stream stopped" in e["detail"]]
        self.assertEqual(len(stopped), 1)
        self.assertEqual(stopped[0]["detail"], "log stream stopped: OSError")
        result = r.end("aborted")
        self.assertTrue(any("log stream stopped" in note for note in result["notes"]))
        r.device.stream = real
        r.start("t2")  # the run is blind: t2 is refused once, with a fresh stream
        self.assertEqual(r.observer.burst_started("t2", 1), abort)
        r.end("aborted")
        r.start("t3")
        self.assertIsNone(r.observer.burst_started("t3", 1))

    def test_a_watcher_that_fails_in_the_last_burst_leaves_the_run_blind_once(self):
        r = self.rig()
        self.assertIsNone(r.observer.burst_started("t1", 1))

        def refuse(command):
            raise OSError("adb gone")

        r.device.stream = refuse
        r.device.feeds[-1].pending.append(line("10:00:01.000", "tick"))
        r.jobs.run()
        r.jobs.watched[-1].step()
        r.end("passed")  # no `burst_cut`, no boundary: only the last drain sees the failed watcher
        r.device.stream = Device.stream.__get__(r.device)
        r.start("t2")
        self.assertEqual(r.observer.burst_started("t2", 1), {"abort": UNWATCHED, "signal": None})
        r.end("aborted")
        r.start("t3")
        self.assertIsNone(r.observer.burst_started("t3", 1))

    def test_a_production_line_read_by_the_watcher_is_still_a_backend_stop(self):
        r = self.rig()
        self.watching(r, *fixture("http.txt")[4:])
        self.assertIsNone(r.observer.burst_cut("t1", 1))
        r.at("10:00:03.000")
        r.observer.measured("t1", 1, [PID])
        stop = [{"kind": "backend", "class": "production", "host": "prod.example.com"}]
        self.assertEqual(r.observer.boundary("t1", 1), stop)
        self.assertEqual(r.observer.burst_started("t1", 2),
                         {"abort": "backend changed: prod.example.com", "signal": "backend"})

    def test_a_test_that_ends_without_burst_cut_still_reads_what_its_watcher_read(self):
        r = self.rig()
        seen = []
        r.observer._test.evidence.add_log = seen.append
        row = line("10:00:01.000", "tick")
        watcher = self.watching(r, row)
        r.end("aborted")
        self.assertEqual(seen, [row])
        self.assertTrue(watcher.stopping)

    def test_a_watcher_that_was_never_cut_is_not_lost_when_the_next_burst_starts(self):
        r = self.rig()
        seen = []
        r.observer._test.evidence.add_log = seen.append
        row = line("10:00:01.000", "tick")
        first = self.watching(r, row)
        self.assertIsNone(r.observer.burst_started("t1", 2))  # burst 1 was never cut
        self.assertTrue(first.stopping)
        self.assertIsNot(r.jobs.watched[-1], first)
        self.assertIsNone(r.observer.burst_cut("t1", 2))
        r.observer.measured("t1", 2, [PID])
        r.observer.boundary("t1", 2)
        self.assertEqual(seen, [row])

    def test_a_watcher_that_hangs_makes_the_test_fail_closed_and_never_blocks_the_boundary(self):
        r = self.rig()
        entered, main_calls = self.stuck(r)
        self.assertIsNone(r.observer.burst_started("t1", 1))  # its first read is the main thread's, before the thread
        self.assertTrue(entered.wait(5))
        first = len(main_calls)
        began = time.monotonic()
        self.assertIsNone(r.observer.burst_cut("t1", 1))  # waits WATCH_JOIN_S, then gives up
        r.observer.measured("t1", 1, [PID])
        r.observer.boundary("t1", 1)  # its buffer is locked by the stuck read: no waiting for it
        self.assertLess(time.monotonic() - began, 2.0)
        self.assertEqual(len(main_calls), first)  # a hung watcher holds the stream: the main thread does not read it
        self.assertTrue(any(e["detail"] == "log stream stopped: TimeoutError" for e in r.events("strata-error")))
        self.assertEqual(r.observer.burst_started("t1", 2), {"abort": UNWATCHED, "signal": None})
        result = r.end("aborted")
        self.assertTrue(any("log stream stopped" in note for note in result["notes"]))
        r.start("t2")  # blind: refused once
        self.assertEqual(r.observer.burst_started("t2", 1), {"abort": UNWATCHED, "signal": None})

    def test_a_watcher_still_running_when_the_test_ends_without_burst_cut_leaves_the_run_blind(self):
        r = self.rig()
        entered, main_calls = self.stuck(r)
        self.assertIsNone(r.observer.burst_started("t1", 1))
        self.assertTrue(entered.wait(5))
        first = len(main_calls)
        result = r.end("aborted")
        self.assertTrue(any("log stream stopped" in note for note in result["notes"]))
        self.assertEqual(len(main_calls), first)
        r.start("t2")
        self.assertEqual(r.observer.burst_started("t2", 1), {"abort": UNWATCHED, "signal": None})

    def test_the_first_read_is_made_before_burst_started_returns(self):
        r = self.rig()
        reads = []
        real = r.observer._test.stream.lines
        r.observer._test.stream.lines = lambda: reads.append(1) or real()
        old = displayed(PIN, time="10:00:00.900")
        r.device.feeds[-1].pending.append(old)
        r.jobs.run()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        self.assertEqual(len(reads), 1)  # before any thread runs: the spawn only records
        watcher = r.jobs.watched[-1]
        self.assertFalse(watcher.started)
        self.assertEqual(watcher.buffer, [old])
        self.assertNotIn(STOP_MONKEY, r.device.log)
        self.assertIsNone(watcher.cut)
        r.device.feeds[-1].pending.append(started(PIN, time="10:00:02.000"))
        r.jobs.run()
        watcher.step()
        self.assertEqual(r.device.log.count(STOP_MONKEY), 1)
        self.assertEqual(r.observer.burst_cut("t1", 1), "blocked screen %s opened" % PIN)

    def test_a_first_read_that_fails_sends_no_input(self):
        r = self.rig()

        def broken():
            raise OSError("adb gone")

        r.observer._test.stream.lines = broken
        abort = {"abort": UNWATCHED, "signal": None}
        self.assertEqual(r.observer.burst_started("t1", 1), abort)
        self.assertEqual(r.jobs.watched, [])  # nothing was spawned
        self.assertEqual(r.observer.burst_started("t1", 2), abort)
        stopped = [e for e in r.events("strata-error") if "log stream stopped" in e["detail"]]
        self.assertEqual(len(stopped), 1)
        self.assertEqual(stopped[0]["detail"], "log stream stopped: OSError")

    def test_a_watcher_left_running_is_joined_before_the_boundary_reads_the_stream(self):
        r = self.rig()
        inside, most, guard = [0], [0], threading.Lock()

        def lines():
            with guard:
                inside[0] += 1
                most[0] = max(most[0], inside[0])
            time.sleep(0.01)
            with guard:
                inside[0] -= 1
            return []

        threads = []

        def spawn(target):
            if isinstance(getattr(target, "__self__", None), observe._Watcher):
                thread = threading.Thread(target=target, daemon=True)
                threads.append(thread)
                thread.start()
            else:
                r.jobs.jobs.append(target)

        self.addCleanup(lambda: [thread.join(5) for thread in threads])
        r.observer._test.stream.lines = lines
        r.observer._spawn = spawn
        self.assertIsNone(r.observer.burst_started("t1", 1))
        first = r.observer._test.watcher
        self.assertIsNone(r.observer.burst_started("t1", 2))  # burst 1 was never cut
        self.assertTrue(first.done.is_set())
        second = r.observer._test.watcher
        r.observer.measured("t1", 2, [PID])
        r.observer.boundary("t1", 2)  # no `burst_cut` either
        self.assertTrue(second.done.is_set())
        self.assertEqual(most[0], 1)  # nobody was inside the stream at the same time as another

    def test_a_started_watcher_that_is_not_done_holds_the_stream(self):
        r = self.rig()
        entered, main_calls = self.stuck(r)
        self.assertIsNone(r.observer.burst_started("t1", 1))
        self.assertTrue(entered.wait(5))
        first = len(main_calls)
        t = r.observer._test
        self.assertTrue(r.observer._stream_held(t))  # started, not done, not given up on yet
        r.observer.measured("t1", 1, [PID])
        r.observer.boundary("t1", 1)  # no `burst_cut`: the drain joins it for WATCH_JOIN_S, then gives up
        self.assertEqual(len(main_calls), first)
        self.assertTrue(t.dead)
        self.assertEqual(r.observer.burst_started("t1", 2), {"abort": UNWATCHED, "signal": None})

    def test_a_watcher_thread_that_ends_with_a_base_exception_fails_closed_once(self):
        r = self.rig()

        def lines():
            if threading.current_thread() is threading.main_thread():
                return []  # the first read is the observer's own, on the calling thread
            raise SystemExit("gone")

        r.observer._test.stream.lines = lines
        threads = []

        def spawn(target):
            if isinstance(getattr(target, "__self__", None), observe._Watcher):
                thread = threading.Thread(target=target, daemon=True)
                threads.append(thread)
                thread.start()
            else:
                r.jobs.jobs.append(target)

        r.observer._spawn = spawn
        self.assertIsNone(r.observer.burst_started("t1", 1))
        threads[0].join(5)
        r.observer._test.stream.lines = lambda: []
        self.assertIsNone(r.observer.burst_cut("t1", 1))
        r.observer.measured("t1", 1, [PID])
        r.observer.boundary("t1", 1)
        r.observer.boundary("t1", 1)
        stopped = [e for e in r.events("strata-error") if "log stream stopped" in e["detail"]]
        self.assertEqual(len(stopped), 1)
        self.assertIn("SystemExit", stopped[0]["detail"])
        self.assertNotIn("gone", stopped[0]["detail"])  # the type name only
        self.assertEqual(r.observer.burst_started("t1", 2), {"abort": UNWATCHED, "signal": None})

    def test_a_watcher_that_was_told_to_stop_sends_no_stop(self):
        r = self.rig()
        self.assertIsNone(r.observer.burst_started("t1", 1))
        watcher = r.jobs.watched[-1]
        watcher.stopping = True
        r.device.feeds[-1].pending.append(started(PIN))
        r.jobs.run()
        watcher.step()
        self.assertNotIn(STOP_MONKEY, r.device.log)
        self.assertIsNone(r.observer.burst_cut("t1", 1))

    def test_the_notes_of_a_watcher_reach_the_result_even_without_burst_cut(self):
        r = self.rig()

        def broken():
            raise OSError("adb gone")

        r.device.on(STOP_MONKEY, broken)
        self.watching(r, started(PIN))
        r.observer.measured("t1", 1, [PID])
        r.observer.boundary("t1", 1)
        result = r.end()
        self.assertIn("could not stop Monkey after a cut: OSError", result.get("notes", []))
        self.assertNotIn("adb gone", " ".join(result.get("notes", [])))

    def test_a_route_inside_one_activity_is_not_seen(self):
        """FR-S9's limit: only a new activity is seen; a fragment or a route inside the app's own activity is not."""
        r = self.rig(blocked=["PinFragment"])
        self.watching(r, line("10:00:01.000", "Displayed fragment PinFragment", "FragmentManager", PID))
        self.assertNotIn(STOP_MONKEY, r.device.log)
        self.assertIsNone(r.observer.burst_cut("t1", 1))


class LeakWaitTest(unittest.TestCase):
    """7n-2 (FR-DT5): at the end of a run the observer waits, bounded, for a LeakCanary analysis that is still running."""

    DUMP = "12-16 10:00:01.000 31687 31740 D LeakCanary: Dumping the heap because 5 retained objects"

    @staticmethod
    def note(text):
        return {"kind": "note", "text": text}

    def leak_lines(self):
        path = Path(__file__).parent / "fixtures" / "device" / "written" / "detectors" / "leakcanary.txt"
        return [row for row in path.read_text(encoding="utf-8").splitlines() if row][1:]

    def supply(self, r, rows):
        """Lines the device logs after the last test ended: the reader (the Jobs queue) takes them in."""
        r.device.feeds[-1].pending.extend(rows)
        r.jobs.run()

    def running(self, r, test_id="t1"):
        """A test whose burst saw LeakCanary dump the heap, ended; its stream is the last feed."""
        r.start(test_id)
        r.burst(1, [self.DUMP], now="10:00:02.000", test_id=test_id)
        return r.end()

    def test_a_leak_analysis_running_at_the_end_is_waited_for(self):
        r = Rig(self)
        self.running(r)
        self.assertFalse(r.device.feeds[-1].stopped)  # kept for the end of the run
        self.supply(r, self.leak_lines())
        before = r.time.now
        answers = r.observer.end_run()
        self.assertEqual([(a["kind"], a["id"]) for a in answers], [("leak", "F-0001")])
        self.assertEqual(r.time.now - before, observe.LEAK_STEP_S)
        finding = r.observer.findings.get("F-0001")
        self.assertTrue(finding["first"]["approximate"])
        self.assertEqual(finding["tests"], ["t1"])
        self.assertEqual(finding["first"]["burst"], 1)
        shown = r.events("finding")
        self.assertEqual([(e["test"], e["burst"], e["finding"], e["kind"]) for e in shown], [("t1", 1, "F-0001", "leak")])
        self.assertEqual(answers[0]["signature"], finding["signature"])
        self.assertTrue(r.device.feeds[-1].stopped)
        self.assertEqual(r.observer.end_run(), [])  # nothing kept any more: no second wait, no second finding

    def test_the_leak_wait_ends_at_its_limit_with_a_note(self):
        r = Rig(self)
        self.running(r)
        before = r.time.now
        sleeps = []
        real = r.time.sleep
        r.observer._sleep = lambda seconds: (sleeps.append(seconds), real(seconds))
        self.assertEqual(r.observer.end_run(), [self.note(observe.LEAK_NOTE_LIMIT % ("t1", observe.LEAK_WAIT_S))])
        self.assertEqual(sleeps, [observe.LEAK_STEP_S] * 60)
        self.assertEqual(r.time.now - before, observe.LEAK_WAIT_S)
        self.assertEqual([e for e in r.events("strata-error") if e.get("test") == "t1"], [])
        self.assertTrue(r.device.feeds[-1].stopped)

    def test_no_wait_when_no_analysis_is_running(self):
        r = Rig(self)
        r.start()
        r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
        r.end()
        self.assertTrue(r.device.feeds[-1].stopped)
        before = r.time.now
        self.assertEqual(r.observer.end_run(), [])
        self.assertEqual(r.time.now, before)

    def test_a_finished_analysis_is_not_waited_for(self):
        r = Rig(self)
        r.start()
        r.burst(1, [self.DUMP] + self.leak_lines(), now="10:00:02.000")
        result = r.end()
        self.assertEqual(result["findingIds"], ["F-0001"])  # found by the last drain, as before
        self.assertTrue(r.device.feeds[-1].stopped)
        before = r.time.now
        self.assertEqual(r.observer.end_run(), [])
        self.assertEqual(r.time.now, before)

    def test_end_run_keeps_the_pending_backend_dict_first_and_appends_leaks(self):
        r = Rig(self)
        r.start()
        r.burst(1, [self.DUMP], now="10:00:02.000")
        r.device.feeds[-1].pending.extend(fixture("http.txt")[4:])
        r.jobs.run()
        r.end("error", reason="Strata error: Monkey did not finish")  # the stop stays pending
        self.supply(r, self.leak_lines())
        answers = r.observer.end_run()
        self.assertEqual([a["kind"] for a in answers], ["backend", "leak"])
        self.assertEqual(answers[0], {"kind": "backend", "class": "production", "host": "prod.example.com"})

    def test_a_new_test_stops_the_previous_tests_leak_stream(self):
        r = Rig(self)
        self.running(r)
        first = r.device.feeds[-1]
        self.assertFalse(first.stopped)
        r.start("t2")
        self.assertTrue(first.stopped)  # its analysis is not waited for
        self.assertIsNot(r.device.feeds[-1], first)
        first.pending.extend(self.leak_lines())
        r.burst(1, [line("10:00:03.000", "tick")], now="10:00:04.000", test_id="t2")
        r.end()
        before = r.time.now
        self.assertEqual(r.observer.end_run(), [])
        self.assertEqual(r.time.now, before)
        self.assertEqual(r.observer.findings.all(), [])

    def test_a_stream_that_raises_ends_the_wait_with_a_strata_error(self):
        r = Rig(self)
        self.running(r)
        feed = r.device.feeds[-1]

        def broken():
            raise OSError("adb gone")
            yield  # pragma: no cover

        r.observer._leak.stream.lines = broken
        before = r.time.now
        self.assertEqual(r.observer.end_run(), [])
        self.assertEqual(r.time.now - before, observe.LEAK_STEP_S)
        details = [e["detail"] for e in r.events("strata-error")]
        self.assertEqual(len(details), 1)
        self.assertIn("OSError", details[0])
        self.assertTrue(feed.stopped)

    def test_a_dead_log_keeps_nothing_for_the_end(self):
        r = Rig(self)
        r.start()
        r.burst(1, [self.DUMP], now="10:00:02.000")

        def refuse(command):
            raise OSError("adb gone")

        r.device.stream = refuse
        r.jobs.run()  # the reader ends: the last drain tries to restart the log and cannot
        r.end()
        self.assertIsNone(r.observer._leak)
        self.assertTrue(r.device.feeds[-1].stopped)
        before = r.time.now
        self.assertEqual(r.observer.end_run(), [])
        self.assertEqual(r.time.now, before)

    def stop_pending(self, r):
        """A test that ended with a production line unanswered (the stop stays pending) while LeakCanary is analysing."""
        r.start()
        r.burst(1, [self.DUMP], now="10:00:02.000")
        r.device.feeds[-1].pending.extend(fixture("http.txt")[4:])
        r.jobs.run()
        r.end("error", reason="Strata error: Monkey did not finish")
        return {"kind": "backend", "class": "production", "host": "prod.example.com"}

    def test_a_ctrl_c_in_the_sleep_keeps_the_backend_dict_and_the_findings_so_far(self):
        r = Rig(self)
        stop = self.stop_pending(r)
        self.supply(r, crash("10:00:03.000"))
        calls = []
        real = r.time.sleep

        def interrupted(seconds):
            calls.append(seconds)
            if len(calls) == 3:
                raise KeyboardInterrupt
            real(seconds)

        r.observer._sleep = interrupted
        answers = r.observer.end_run()  # no re-raise: the Ctrl-C has done its job
        self.assertEqual(len(calls), 3)
        self.assertEqual(answers[0], stop)
        self.assertEqual([a["kind"] for a in answers], ["backend", "crash", "note"])
        self.assertEqual(answers[-1], self.note(observe.LEAK_NOTE_AT_ONCE % "t1"))
        self.assertEqual([f["kind"] for f in r.observer.findings.all()], ["crash"])
        self.assertTrue(r.device.feeds[-1].stopped)
        self.assertEqual(r.events("strata-error"), [])
        self.assertEqual(r.observer.end_run(), [stop])

    def test_a_ctrl_c_in_the_stream_read_keeps_the_backend_dict_and_the_findings_so_far(self):
        r = Rig(self)
        stop = self.stop_pending(r)
        stream = r.observer._leak.stream
        reads = []

        def lines():
            reads.append(1)
            if len(reads) == 2:
                raise KeyboardInterrupt
            return crash("10:00:03.000")

        stream.lines = lines
        answers = r.observer.end_run()
        self.assertEqual([a["kind"] for a in answers], ["backend", "crash", "note"])
        self.assertEqual(answers[0], stop)
        self.assertEqual([f["kind"] for f in r.observer.findings.all()], ["crash"])
        self.assertTrue(r.device.feeds[-1].stopped)

    def two_crashes(self):
        return crash("10:00:03.000", frame="com.etisalat.view.A.a(A.kt:1)") + crash("10:00:04.000", frame="com.etisalat.view.B.b(B.kt:2)")

    def test_a_ctrl_c_while_the_findings_are_added_stops_the_adding_and_keeps_the_backend_dict(self):
        r = Rig(self)
        stop = self.stop_pending(r)
        self.supply(r, self.two_crashes())
        real = r.observer.findings.add
        calls = []

        def add(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(*args, **kwargs)

        with mock.patch.object(r.observer.findings, "add", add):
            answers = r.observer.end_run()
        self.assertEqual([a["kind"] for a in answers], ["backend", "crash", "note", "note"])  # the limit, then the Ctrl-C
        self.assertEqual(answers[-1], self.note(observe.LEAK_NOTE_AT_ONCE % "t1"))
        self.assertEqual(answers[0], stop)
        self.assertEqual(len(r.events("finding")), 1)  # the first has its event; the loop stopped at the second
        self.assertTrue(r.device.feeds[-1].stopped)

    def test_a_ctrl_c_between_a_finding_and_its_event_still_gives_the_answer_and_the_event(self):
        r = Rig(self)
        stop = self.stop_pending(r)
        self.supply(r, self.two_crashes())
        with mock.patch.object(r.observer.findings, "is_new", side_effect=[KeyboardInterrupt, True]):
            answers = r.observer.end_run()
        self.assertEqual([a["kind"] for a in answers], ["backend", "crash", "note", "note"])  # the loop stopped after the first
        self.assertEqual(answers[0], stop)
        self.assertEqual([e["finding"] for e in r.events("finding")], [answers[1]["id"]])
        self.assertEqual(len(r.observer.findings.all()), 1)

    def test_a_second_ctrl_c_inside_the_finding_event_sends_no_duplicate(self):
        r = Rig(self)
        stop = self.stop_pending(r)
        self.supply(r, crash("10:00:03.000"))
        real = r.observer._emit
        calls = []

        def emit(event, **fields):
            real(event, **fields)
            if event == "finding":
                calls.append(1)
                raise KeyboardInterrupt  # after the line was written

        r.observer._emit = emit
        answers = r.observer.end_run()
        self.assertEqual([a["kind"] for a in answers], ["backend", "crash", "note", "note"])  # the limit, then the Ctrl-C
        self.assertEqual(answers[0], stop)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(r.events("finding")), 1)

    def test_a_failure_while_finishing_a_late_finding_is_a_strata_error(self):
        """R11: a Ctrl-C between `add` and its event, then a failure in the finish: one `leak finding` strata-error."""
        r = Rig(self)
        self.stop_pending(r)
        self.supply(r, crash("10:00:03.000"))
        with mock.patch.object(r.observer.findings, "is_new", side_effect=[KeyboardInterrupt, RuntimeError("no")]):
            answers = r.observer.end_run()
        self.assertEqual([e["detail"] for e in r.events("strata-error")], ["leak finding: RuntimeError: no"])
        self.assertEqual(answers[-1], self.note(observe.LEAK_NOTE_AT_ONCE % "t1"))
        with self.subTest("a Ctrl-C inside the finish is passed"):
            r = Rig(self)
            self.stop_pending(r)
            self.supply(r, crash("10:00:03.000"))
            with mock.patch.object(r.observer.findings, "is_new", side_effect=[KeyboardInterrupt, KeyboardInterrupt]):
                answers = r.observer.end_run()
            self.assertEqual(r.events("strata-error"), [])
            self.assertEqual([a["kind"] for a in answers], ["backend", "note", "note"])  # the limit, then the Ctrl-C
            self.assertEqual(answers[-1], self.note(observe.LEAK_NOTE_AT_ONCE % "t1"))

    def test_a_finding_event_is_never_sent_twice_after_a_ctrl_c(self):
        """R10: the recorder writes the `finding` line, then a Ctrl-C lands inside its emit: one event, the answer given."""
        r = Rig(self)
        stop = self.stop_pending(r)
        self.supply(r, crash("10:00:03.000"))
        real = r.runlog.emit
        written = []

        def emit(event, **fields):
            record = real(event, **fields)
            if event == "finding":
                written.append(record)
                raise KeyboardInterrupt
            return record

        with mock.patch.object(r.runlog, "emit", emit):
            answers = r.observer.end_run()
        self.assertEqual(len(written), 1)
        self.assertEqual(len(r.events("finding")), 1)
        self.assertEqual([a["kind"] for a in answers], ["backend", "crash", "note", "note"])
        self.assertEqual(answers[-1], self.note(observe.LEAK_NOTE_AT_ONCE % "t1"))
        self.assertEqual(answers[0], stop)

    def test_a_stop_request_in_the_leak_wait_is_a_run_note(self):
        """FR-K4, decision (2): a requested stop ends the wait; it is a note of the run, not a failure of Strata."""
        r = Rig(self)
        asked = []

        def stopping():
            asked.append(1)
            return len(asked) > 2

        r.observer._stopping = stopping
        self.running(r)
        answers = r.observer.end_run()
        self.assertEqual(answers[-1], self.note(observe.LEAK_NOTE_STOP % "t1"))
        self.assertEqual(r.events("strata-error"), [])

    def test_a_ctrl_c_in_the_leak_wait_is_one_run_note(self):
        """FR-K4: one Ctrl-C anywhere in the wait is exactly one note, no strata-error, and the findings so far stay."""
        def in_sleep(r):
            calls = []
            real = r.time.sleep

            def interrupted(seconds):
                calls.append(seconds)
                if len(calls) == 2:
                    raise KeyboardInterrupt
                real(seconds)
            self.supply(r, crash("10:00:03.000"))
            return mock.patch.object(r.observer, "_sleep", interrupted)

        def in_read(r):
            reads = []

            def lines():
                reads.append(1)
                if len(reads) == 2:
                    raise KeyboardInterrupt
                return crash("10:00:03.000")
            return mock.patch.object(r.observer._leak.stream, "lines", lines)

        def in_adding(r):
            self.supply(r, self.two_crashes())
            real = r.observer.findings.add
            calls = []

            def add(*args, **kwargs):
                calls.append(1)
                if len(calls) == 2:
                    raise KeyboardInterrupt
                return real(*args, **kwargs)
            return mock.patch.object(r.observer.findings, "add", add)

        def in_flush(r):
            self.supply(r, self.leak_lines())
            return mock.patch.object(r.observer._leak.scanner, "flush", side_effect=KeyboardInterrupt)

        for name, setup, kept in (("the sleep", in_sleep, ["crash"]), ("the stream read", in_read, ["crash"]),
                                  ("the adding loop", in_adding, ["crash"]), ("flush", in_flush, ["leak"])):
            with self.subTest(name):
                r = Rig(self)
                stop = self.stop_pending(r)
                with setup(r):
                    answers = r.observer.end_run()
                notes = [a for a in answers if a["kind"] == "note"]
                at_once = self.note(observe.LEAK_NOTE_AT_ONCE % "t1")
                self.assertEqual(notes.count(at_once), 1)  # (the adding loop's wait had also run to its limit: a second note)
                self.assertEqual(notes[-1], at_once)
                self.assertEqual(answers[0], stop)
                self.assertEqual([a["kind"] for a in answers if a["kind"] != "note"][1:], kept)
                self.assertEqual(r.events("strata-error"), [])
                self.assertEqual([f["kind"] for f in r.observer.findings.all()], kept)
                self.assertTrue(r.device.feeds[-1].stopped)

    def test_the_leak_wait_is_announced_once_before_its_first_sleep(self):
        """FR-DT5: one `leak-wait` event, before the first sleep; none when no analysis runs or a stop was asked."""
        r = Rig(self)
        asked = []
        r.observer._stopping = lambda: (asked.append(1), len(asked) > 3)[1]  # three sleeps, then out
        self.running(r)
        seen = []
        real = r.time.sleep
        r.observer._sleep = lambda seconds: (seen.append(len(r.events("leak-wait"))), real(seconds))
        r.observer.end_run()
        self.assertEqual(seen, [1, 1, 1])
        shown = r.events("leak-wait")
        self.assertEqual([(e["test"], e["limitS"]) for e in shown], [("t1", 120)])
        with self.subTest("no analysis running"):
            r = Rig(self)
            r.start()
            r.burst(1, [line("10:00:01.000", "tick")], now="10:00:02.000")
            r.end()
            r.observer.end_run()
            self.assertEqual(r.events("leak-wait"), [])
        with self.subTest("a stop was already requested"):
            r = Rig(self)
            r.observer._stopping = lambda: True
            self.running(r)
            r.observer.end_run()
            self.assertEqual(r.events("leak-wait"), [])

    def test_the_wait_ends_when_a_stop_is_requested(self):
        r = Rig(self)
        asked = []

        def stopping():
            asked.append(1)
            return len(asked) > 2

        r.observer._stopping = stopping
        self.running(r)
        before = r.time.now
        self.assertEqual(r.observer.end_run(), [self.note(observe.LEAK_NOTE_STOP % "t1")])
        self.assertEqual(r.time.now - before, 2 * observe.LEAK_STEP_S)  # asked before each sleep: two sleeps, then out
        self.assertEqual(r.events("strata-error"), [])
        self.assertTrue(r.device.feeds[-1].stopped)

    def test_a_stop_already_requested_ends_the_wait_before_the_first_sleep(self):
        r = Rig(self)
        r.observer._stopping = lambda: True
        self.running(r)
        before = r.time.now
        self.assertEqual(r.observer.end_run(), [self.note(observe.LEAK_NOTE_STOP % "t1")])
        self.assertEqual(r.time.now, before)
        self.assertTrue(r.device.feeds[-1].stopped)

    def test_the_observer_takes_a_stopping_check_as_a_keyword(self):
        r = Rig(self)
        stopping = lambda: False
        observer = Observer(r.device, r.journal, r.profile, AppFacts(PACKAGE, "1.0", 10, True, f"{PACKAGE}/{MAIN}"),
                            CapturePolicy([], False), r.runlog, r.backend, "run-1", spawn=r.jobs, clock=r.time,
                            sleep=r.time.sleep, stopping=stopping)
        self.assertIs(observer._stopping, stopping)
        self.assertIsNone(r.observer._stopping)

    def test_a_stopping_check_that_raises_does_not_end_the_wait_early_or_lose_answers(self):
        r = Rig(self)
        r.observer._stopping = mock.Mock(side_effect=RuntimeError("source gone"))
        self.running(r)
        before = r.time.now
        self.assertEqual(r.observer.end_run(), [self.note(observe.LEAK_NOTE_LIMIT % ("t1", observe.LEAK_WAIT_S))])
        self.assertEqual(r.time.now - before, observe.LEAK_WAIT_S)  # still bounded by its limit

    def test_a_dead_or_held_stream_is_not_waited_for(self):
        for how in ("dead", "held"):
            with self.subTest(how):
                r = Rig(self)
                self.running(r)
                t = r.observer._leak
                if how == "dead":
                    t.dead = True
                else:
                    t.lingering = [mock.Mock(started=True, done=threading.Event())]  # a watcher still inside the stream
                before = r.time.now
                reads = mock.Mock(side_effect=AssertionError("the stream is not read"))
                t.stream.lines = reads
                self.assertEqual(r.observer.end_run(), [])
                self.assertEqual(r.time.now, before)
                reads.assert_not_called()
                self.assertTrue(r.device.feeds[-1].stopped)

if __name__ == "__main__":
    unittest.main()
