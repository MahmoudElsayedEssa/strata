import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata import engine, logstream, redact
from strata.backend import Backend
from strata.captures import CapturePolicy
from strata.device import AppFacts
from strata.evidence import DATE_COMMAND, OFF_REASON, WHOLE_SECONDS
from strata.journal import Journal
from strata.observe import Observer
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

    def __call__(self, target):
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

    def test_a_production_host_mid_run_returns_a_backend_dict_once(self):
        r = Rig(self)
        r.start()
        own = fixture("http.txt")[4:]
        self.assertEqual(r.burst(1, own, now="10:00:03.000"),
                         [{"kind": "backend", "class": "production", "host": "prod.example.com"}])
        self.assertEqual(r.burst(2, own, now="10:00:05.000"), [])
        self.assertEqual(r.observer.findings.all(), [])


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

    def test_end_run_adds_nothing_in_this_step(self):
        r = Rig(self)
        self.assertEqual(r.observer.end_run(), [])


if __name__ == "__main__":
    unittest.main()
