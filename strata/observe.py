"""The observer: what the log, the HTTP lines, the process list and the settings say about a test (FR-DT1 to DT8, E1 to E3, F1, F2).

`Observer` is one hook part (`test_started`, `opened`, `burst_started`, `measured`, `boundary`, `test_ended`) and a
recorder listener (`on_event`). It never talks to the device while Monkey runs: the log is read from a stream that a
reader thread fills, and everything else happens at a burst boundary, in this order: drain the log, read the front
activity once, look for a process that went away, record the findings (a picture and a UI dump for a new one),
take the boundary's own picture, then complete the log windows that have had their 5 seconds.

Only the app's own lines (`redact.keep_line`: the app's process ids, and the system's lines that name the app) reach
the HTTP tracker and the backend watch; the scanner and the evidence log take every line and decide for themselves.
A failure of one evidence step costs that step: a finding is always returned, so the recovery still starts.
"""
import re
import time
from pathlib import Path

from strata import detectors, redact, screens
from strata.backend import BackendWatch
from strata.evidence import DATE_COMMAND, LOG_AFTER_S, Evidence
from strata.findings import Findings
from strata.http import HttpTracker
from strata.logstream import Keeper, LogStream

CLOCK_UNREADABLE = "log not read for this test: device clock unreadable"
KILLING_STRESSORS = ("process_death", "permission_revoke")
CRASH_KINDS = ("crash", "native-crash", "anr")

_CLOCK = re.compile(r"^([0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]*|%N))?$")
_MARKER = re.compile(r"^(?P<test>[A-Za-z0-9_-]+?)b(?P<burst>[0-9]+)e(?P<event>[0-9]+)$")


def _log_start(text):
    """`MM-DD HH:MM:SS.mmm` from the device's `date` answer; whole seconds mean the start of that second; None if unreadable."""
    found = _CLOCK.match(str(text).strip())
    if not found:
        return None
    fraction = found.group(2)
    fraction = "" if fraction in (None, "%N") else fraction
    return "%s.%s" % (found.group(1), (fraction + "000")[:3])


def _withheld(what, problem):
    return {"state": "withheld", "reason": "%s not taken: %s" % (what, problem), "file": None}


class _Test:
    """What the observer holds for the test that is running."""

    def __init__(self, test, folder, keeper, scanner, tracker, evidence, stream, start):
        self.id = test["id"]
        self.screen_id = (test.get("screen") or {}).get("id")
        self.folder = folder
        self.keeper, self.scanner, self.tracker, self.evidence, self.stream = keeper, scanner, tracker, evidence, stream
        self.start = start             # the device time the log is read from (None: the log is not read)
        self.notes = []
        self.burst = 0
        self.markers = []              # (seconds, burst, event) of every STRATA marker line seen
        self.previous, self.pids = set(), set()
        self.last_time = None          # time of the last log line read
        self.crash_seen = False        # a crash or an ANR of the app began in the log since the last boundary
        self.label = None              # the stressor applied last (a finding happened after it)
        self.killed = False            # that stressor takes the process away on purpose
        self.activity = None           # the activity in front at the last boundary (or when the screen opened)
        self.pending = []              # findings whose log window is not complete: (id, time, capture, ui dump)
        self.ids = []


class Observer:
    def __init__(self, device, journal, profile, app, policy, runlog, backend, run_id, spawn=None,
                 clock=time.monotonic, sleep=time.sleep):
        self.device, self.journal, self.profile, self.app = device, journal, profile or {}, app
        self.policy, self.runlog = policy, runlog
        self.package = app.package
        self.watch = BackendWatch(backend, self.profile)
        self.findings = Findings(run_id, redact_patterns=self.profile.get("redact_patterns") or ())
        self._spawn, self._clock, self._sleep = spawn, clock, sleep
        self._test = None

    # -- hooks ----------------------------------------------------------------------------------

    def test_started(self, test, folder):
        self._drop_test()
        keeper = Keeper(self.package, self.profile)
        scanner = detectors.LogScanner(self.package, self.profile.get("app_frame_prefixes") or (), pids=keeper)
        patterns = dict(redact.DEFAULT_HTTP_PATTERNS)
        patterns.update(self.profile.get("http_patterns") or {})
        device = self.device
        evidence = Evidence(device, self.policy, folder, keeper=keeper,
                            ui_dump=lambda: screens._read_dump(device, self.journal))
        start = self._device_time()
        stream = None
        if start is not None:
            options = {} if self._spawn is None else {"spawn": self._spawn}
            stream = LogStream(device, start, sleep=self._sleep, clock=self._clock, **options)
        current = _Test(test, Path(folder), keeper, scanner, HttpTracker(patterns), evidence, stream, start)
        if start is None:
            current.notes.append(CLOCK_UNREADABLE)
            self._emit("strata-error", test=current.id, detail=CLOCK_UNREADABLE)
        self._test = current

    def opened(self, test_id, opened):
        current = self._of(test_id)
        if current is not None and getattr(opened, "activity", None):
            current.activity = opened.activity

    def burst_started(self, test_id, n):
        current = self._of(test_id)
        if current is not None:
            current.burst = n

    def measured(self, test_id, n, pids):
        current = self._of(test_id)
        if current is None:
            return
        current.burst = n
        current.keeper.see_pids(pids)
        current.previous, current.pids = current.pids, set(int(pid) for pid in pids)

    def boundary(self, test_id, n):
        t = self._of(test_id)
        if t is None:
            return []
        t.burst = n
        found, backend = self._drain(t, n)
        package, activity = self._front()
        if activity:
            t.activity = activity
        death = detectors.process_death(t.previous, t.pids, package == self.package, t.killed, t.crash_seen,
                                        t.last_time or t.start or "01-01 00:00:00.000", activity)
        t.crash_seen = t.killed = False
        if death is not None:
            found.append(death)
        answers = [self._record(t, detection, n, None) for detection in found]
        try:
            t.evidence.boundary(t.activity, t.screen_id)
        except Exception as error:  # a picture that cannot be taken costs the picture
            self._emit("strata-error", test=t.id, detail="screenshot: %s: %s" % (type(error).__name__, error))
        self._complete(t, final=False)
        if backend is not None:
            answers.append(backend)
        return answers

    def test_ended(self, result):
        t = self._test
        if t is None or t.id != result.get("id"):
            return
        try:
            found, _ = self._drain(t, t.burst)
            found += t.scanner.flush()
            for detection in found:
                self._record(t, detection, t.burst, None)
            for burst in result.get("bursts") or []:
                for escape in burst.get("escaped") or []:
                    detection = detectors.escaped(escape.get("setting"), escape.get("before"), escape.get("after"),
                                                  t.last_time or t.start or "01-01 00:00:00.000")
                    if detection is not None:
                        self._record(t, detection, burst.get("n", t.burst), None)
            self._complete(t, final=True)
            result["findingIds"] = list(t.ids)
            if t.ids and result.get("state") == "passed":
                result["state"] = "found"
            if isinstance(result.get("metrics"), dict):
                result["metrics"]["http"] = t.tracker.stats()
            if result.get("state") == "aborted":
                result["capture"] = self._safely(lambda: t.evidence.capture_for("aborted", "aborted"),
                                                 lambda problem: _withheld("screenshot", problem))
        finally:
            notes = result.setdefault("notes", [])
            for note in t.notes + t.evidence.notes:
                if note not in notes:
                    notes.append(note)
            if not notes:
                del result["notes"]
            self._drop_test()

    def end_run(self):
        return []

    # -- the recorder's listener ----------------------------------------------------------------

    def on_event(self, record):
        t = self._test
        if not isinstance(record, dict) or record.get("type") != "stressor" or t is None or record.get("test") != t.id:
            return
        if str(record.get("detail") or "").startswith("undo:"):  # taking a stressor back is not a new one
            return
        t.label = record.get("label")
        t.killed = record.get("name") in KILLING_STRESSORS and record.get("effect") == "applied"

    # -- the boundary ---------------------------------------------------------------------------

    def _drain(self, t, n):
        """Read the log stream; `(detections in line order, the backend dict or None)`."""
        found, backend = [], None
        for row in (t.stream.lines() if t.stream is not None else []):
            t.evidence.add_log(row)
            parsed = detectors.parse_line(row)
            if parsed is None:
                continue
            t.last_time = parsed.time
            if parsed.tag == "STRATA":
                self._marker(t, parsed)
            if self._begins_a_crash(t, parsed):
                t.crash_seen = True
            found += t.scanner.feed(row)
            if redact.keep_line(row, t.keeper.pids, self.package):  # the app's own lines only
                found += t.tracker.feed(row)
                if self.watch.see(row) == "stop" and backend is None:
                    backend = {"kind": "backend", "class": "production", "host": self.watch.trigger[0]}
        if any(detection.kind in CRASH_KINDS for detection in found):
            t.crash_seen = True
        return found, backend

    def _marker(self, t, parsed):
        found = _MARKER.match(parsed.msg.strip())
        if found and found.group("test") == t.id:
            t.markers.append((detectors.seconds(parsed.time), int(found.group("burst")), int(found.group("event"))))

    def _begins_a_crash(self, t, parsed):
        message = parsed.msg
        if parsed.tag == "AndroidRuntime" and message.startswith("FATAL EXCEPTION"):
            return parsed.pid in t.keeper.pids
        if parsed.tag == "DEBUG" and message.startswith("*** ***"):
            return True
        return message.startswith("ANR in ") and self.package in message

    def _front(self):
        try:
            return screens._front(self.device)
        except Exception:  # unreadable: the app is not known to be in front, so no death is claimed
            return None, None

    def _position(self, t, time_text, n):
        """`(burst, event)` of the last marker at or before `time_text`; the burst being read, no event, when none."""
        at = detectors.seconds(time_text)
        position = (n, None)
        for marked, burst, event in t.markers:
            if detectors.elapsed(marked, at) >= 0:
                position = (burst, event)
        return position

    # -- findings -------------------------------------------------------------------------------

    def _record(self, t, detection, n, position):
        burst, event = position or self._position(t, detection.time, n)
        finding = self.findings.add(detection, t.id, burst, event, after=t.label)
        if finding["id"] not in t.ids:
            t.ids.append(finding["id"])
        if self.findings.is_new(finding["id"]):
            capture = self._safely(lambda: t.evidence.capture_for(finding["id"], "finding", time=detection.time),
                                   lambda problem: _withheld("screenshot", problem))
            ui = self._safely(lambda: t.evidence.ui_dump_after_finding(finding["id"], t.activity, t.screen_id),
                              lambda problem: _withheld("UI dump", problem))
            t.pending.append((finding["id"], detection.time, capture, ui))
            self._emit("finding", test=t.id, burst=burst, finding=finding["id"], kind=finding["kind"],
                       signature=finding["signature"], frame=finding["frame"])
        return {"kind": finding["kind"], "id": finding["id"], "signature": finding["signature"]}

    def _complete(self, t, final):
        """Give each finding its log window once 5 s of log after it were read (all of them when the test ends)."""
        waiting = []
        for entry in t.pending:
            identifier, at, capture, ui = entry
            ready = final or (t.last_time is not None and
                              detectors.elapsed(detectors.seconds(at), detectors.seconds(t.last_time)) >= LOG_AFTER_S)
            if not ready:
                waiting.append(entry)
                continue
            self.findings.set_evidence(identifier, capture=capture, log=t.evidence.log_window(at),
                                       logOmitted=t.evidence.log_omitted(at), uiDump=ui)
        t.pending = waiting

    # -- plumbing -------------------------------------------------------------------------------

    def _of(self, test_id):
        t = self._test
        return t if t is not None and t.id == test_id else None

    def _device_time(self):
        try:
            return _log_start(self.device.shell(DATE_COMMAND))
        except Exception:
            return None

    def _drop_test(self):
        t, self._test = self._test, None
        if t is not None:
            try:
                t.evidence.end_test()
            finally:
                if t.stream is not None:
                    t.stream.stop()

    def _emit(self, event, **fields):
        try:
            self.runlog.emit(event, **fields)
        except Exception:  # a log that cannot be written never stops a test
            pass

    def _safely(self, call, fallback):
        try:
            return call()
        except Exception as error:  # best effort: evidence that fails costs that evidence, not the finding
            return fallback("%s: %s" % (type(error).__name__, error))
