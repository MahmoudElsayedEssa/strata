"""The observer: what the log, the HTTP lines, the process list and the settings say about a test (FR-DT1 to DT8, E1 to E3, F1, F2).

`Observer` is one hook part (`test_started`, `opened`, `burst_started`, `measured`, `boundary`, `test_ended`) and a
recorder listener (`on_event`). It never talks to the device while Monkey runs: the log is read from a stream that a
reader thread fills, and everything else happens at a burst boundary, in this order: drain the log, read the front
activity once, look for a process that went away, record the findings (a picture and a UI dump for a new one),
take the boundary's own picture, then complete the log windows that have had their 5 seconds.

Only the app's own lines (`redact.keep_line`: the app's process ids, and the system's lines that name the app) reach
the HTTP tracker and the backend watch; the scanner and the evidence log take every line and decide for themselves.
A failure of one evidence step costs that step: a finding is always returned, so the recovery still starts.

A production or unlisted host in the app's own lines is a STOP that stays pending until a test has ended with it: it is
said at every `boundary`, read again by `test_ended` (which then ends a test that was still running as `aborted`, signal
`backend`), and the next test is refused at `burst_started`. A test whose log cannot be read cannot be watched, so it
is refused at `burst_started` too: no input is sent to a backend nobody is watching (answers: `{"abort", "signal"}`).
The log counts as unreadable also once `LogStream.lines()` has raised (its restart failed: the stream is dead for the
rest of the test), or when a line broke the backend watch itself. A test that sent no input on a production backend
may still be marked `aborted` while a stop is pending: conservative on purpose. A stop that no later test delivers is
said in a result note and by `end_run()`.

A test that ended unwatched leaves the run blind: the next test is refused once at `burst_started` (so it ends), and the
test after it starts clean. The refused test does not read the lines the blind one lost, and the test after it starts
its log at "now": a production line lost in the gap is not read again.

7m: `Observer` must come BEFORE `ManifestWriter` (and any part that answers `burst_started`) in `Hooks`: the manifest
must see the notes and `findingIds`, and `Hooks` gives the first answer that is not None.
"""
import re
import time
from pathlib import Path

from strata import detectors, redact, screens
from strata.backend import BackendWatch
from strata.evidence import _CLOCK, DATE_COMMAND, LOG_AFTER_S, Evidence
from strata.findings import Findings
from strata.http import HttpTracker
from strata.logstream import _ANR_HEADER, _TOMBSTONE_OWNER, Keeper, LogStream

CLOCK_UNREADABLE = "log not read for this test: device clock unreadable"
UNWATCHED = "log not readable: the backend cannot be watched"
KILLING_STRESSORS = ("process_death", "permission_revoke")
CRASH_KINDS = ("crash", "native-crash", "anr")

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
        self.markers = []              # (seconds, burst, event) of the STRATA marker lines of the last 2 bursts
        self.previous, self.pids = set(), set()
        self.last_time = None          # time of the last log line read
        self.crash_seen = False        # a crash or an ANR of the app began in the log since the last boundary
        self.tombstones = set()        # process ids of the debuggerd that began a tombstone whose owner is not read yet
        self.label = None              # the stressor applied last (a finding happened after it)
        self.killed = False            # the process was taken away on purpose (a stressor, or a recovery's force-stop)
        self.activity = None           # the activity in front at the last boundary (or when the screen opened)
        self.pending = []              # findings whose log window is not complete: (id, time, capture, ui dump, window)
        self.windows = {}              # id(detection) -> (detection, log window, omitted) taken while the log was read
        self.ids = []
        self.dead = False              # the log cannot be trusted: its stream died or a line broke the watch
        self.stream_failed = False     # `stream.lines()` raised (its restart failed)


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
        self._stop = None              # the backend dict, pending until a test has ended with it
        self._unwatched = None         # the id of a test whose log is not read: it must not send input
        self._blind = False            # the last drain of a test could not watch: the next test is refused once
        self._windowed = set()         # (kind, signature) of the findings whose log window was taken: repeats take none

    # -- hooks ----------------------------------------------------------------------------------

    def test_started(self, test, folder):
        self._unwatched = test.get("id")  # cleared only once the log of this test is really being read
        blind, self._blind = self._blind, False  # a test after a blind end is refused (so it ends); the next is clean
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
        try:
            if start is not None:
                options = {} if self._spawn is None else {"spawn": self._spawn}
                stream = LogStream(device, start, sleep=self._sleep, clock=self._clock, **options)
            current = _Test(test, Path(folder), keeper, scanner, HttpTracker(patterns), evidence, stream, start)
        except Exception:
            if stream is not None:
                stream.stop()
            raise
        if start is None:
            current.notes.append(CLOCK_UNREADABLE)
            self._emit("strata-error", test=current.id, detail=CLOCK_UNREADABLE)
        self._test = current
        if stream is not None and not blind:
            self._unwatched = None

    def opened(self, test_id, opened):
        current = self._of(test_id)
        if current is not None and getattr(opened, "activity", None):
            current.activity = opened.activity

    def burst_started(self, test_id, n):
        """None, or `{"abort", "signal"}`: the test must end now, before this burst sends any input."""
        current = self._of(test_id)
        if current is not None:
            current.burst = n
        if self._stop is not None:
            return {"abort": "backend changed: %s" % self._stop["host"], "signal": "backend"}
        if (self._unwatched is not None and self._unwatched == test_id) or (current is not None and current.dead):
            return {"abort": UNWATCHED, "signal": None}
        return None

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
            return self._stopped()
        t.burst = n
        found = []
        self._guard(t, "log", lambda: self._drain(t, found))
        package, activity = self._front()
        if activity:
            t.activity = activity
        death = self._guard(t, "process death", lambda: detectors.process_death(
            t.previous, t.pids, package == self.package, t.killed, t.crash_seen, self._time_of(t), activity))
        t.crash_seen = t.killed = False
        if death is not None:
            found.append(death)
        answers = []
        for detection in found:
            answer = self._guard(t, "finding", lambda detection=detection: self._record(t, detection, n))
            if answer is not None:
                answers.append(answer)
        t.windows.clear()
        self._guard(t, "screenshot", lambda: t.evidence.boundary(t.activity, t.screen_id))
        self._guard(t, "log window", lambda: self._complete(t, final=False))
        t.markers = [marker for marker in t.markers if marker[1] >= n - 1]  # the last 2 bursts place a finding
        return answers + self._stopped()

    def test_ended(self, result):
        t = self._test
        if t is None or t.id != result.get("id"):
            self._end_backend(result)
            return
        try:
            found = []
            self._guard(t, "log", lambda: self._drain(t, found, final=True))
            self._end_backend(result)  # before anything that can fail
            self._guard(t, "log", lambda: found.extend(t.scanner.flush()))
            for detection in found:
                self._guard(t, "finding", lambda detection=detection: self._record(t, detection, t.burst))
            for burst in result.get("bursts") or []:
                for escape in burst.get("escaped") or []:
                    self._guard(t, "finding", lambda burst=burst, escape=escape: self._escape(t, burst, escape))
            t.windows.clear()
            self._guard(t, "log window", lambda: self._complete(t, final=True))
            result["findingIds"] = list(t.ids)
            if t.ids and result.get("state") == "passed":
                result["state"] = "found"
            if isinstance(result.get("metrics"), dict):
                result["metrics"]["http"] = t.tracker.stats()
            if result.get("state") == "aborted":
                result["capture"] = self._safely(lambda: t.evidence.capture_for("aborted", "aborted"),
                                                 lambda problem: _withheld("screenshot", problem))
        finally:
            self._blind = self._blind or t.dead  # an unwatched test leaves the run blind: the next one is refused once
            notes = result.setdefault("notes", [])
            for note in t.notes + t.evidence.notes:
                if note not in notes:
                    notes.append(note)
            if not notes:
                del result["notes"]
            self._drop_test()

    def end_run(self):
        """A backend dict while a stop is still pending (no later test delivered it), else nothing."""
        return self._stopped()

    # -- the recorder's listener ----------------------------------------------------------------

    def on_event(self, record):
        t = self._test
        if not isinstance(record, dict) or t is None or record.get("test") != t.id:
            return
        if record.get("type") == "recovery":  # its force-stop takes the process away: the next boundary expects it
            t.killed = True
            return
        if record.get("type") != "stressor":
            return
        if str(record.get("detail") or "").startswith("undo:"):  # taking a stressor back is not a new one
            return
        t.label = record.get("label")
        t.killed = t.killed or (record.get("name") in KILLING_STRESSORS and record.get("effect") == "applied")

    # -- the backend ----------------------------------------------------------------------------

    def _stopped(self):
        return [dict(self._stop)] if self._stop is not None else []

    def _end_backend(self, result):
        """A test that ends while the stop is pending ends as `aborted`, signal `backend`, unless it ended for its own
        reason (the stop then stays pending: the next test is refused at `burst_started`)."""
        if self._stop is None:
            return
        if result.get("signal") != "backend":
            if result.get("state") in ("aborted", "error"):
                note = "backend changed: %s (not delivered by this test)" % self._stop["host"]
                notes = result.setdefault("notes", [])
                if note not in notes:
                    notes.append(note)
                return
            result["state"] = "aborted"
            result["reason"] = "backend changed: %s" % self._stop["host"]
            result["signal"] = "backend"
        self._stop = None

    # -- the boundary ---------------------------------------------------------------------------

    def _drain(self, t, found, final=False):
        """Read the log stream: detections in line order are added to `found`; a backend stop is held in `self._stop`.

        Each step of each line has its own `try`: a failure costs that step for that line (one `strata-error` per step
        kind per drain), and the backend watch reads the line first, so a line that breaks a later step is still seen.
        A failed backend step or a dead log leaves the test unwatched (`t.dead`); in the `final` drain of a test, which
        cannot be retried, it also leaves the run blind: the next test is refused once.
        """
        failed = set()

        def step(kind, call):
            try:
                return call()
            except Exception as error:
                if kind not in failed:
                    failed.add(kind)
                    shown = type(error).__name__ if kind == "backend" else "%s: %s" % (type(error).__name__, error)
                    self._emit("strata-error", test=t.id, detail="log %s: %s" % (kind, shown))  # backend: no message
                if kind == "backend":  # a line the backend watch never saw: fail closed, the next burst does not tap
                    t.dead = True
                    self._blind = self._blind or final
                    note = "backend watch failed on a log line: %s" % type(error).__name__
                    if note not in t.notes:
                        t.notes.append(note)
                return None

        try:
            rows = t.stream.lines() if t.stream is not None else []
        except Exception as error:  # the restart of a dead log failed: nothing more will be read for this test
            if not t.stream_failed:
                note = "log stream stopped: %s: %s" % (type(error).__name__, error)
                t.stream_failed = True
                t.notes.append(note)
                self._emit("strata-error", test=t.id, detail=note)
            t.dead = True
            self._blind = self._blind or final
            try:  # the lines read before the failure are held by the stream: read them now, nothing stays only there
                rows = t.stream.lines()
            except Exception:
                rows = []
        queued = []  # detections whose log window has not been taken yet
        try:
            for row in rows:
                # the app's own lines only
                own = step("backend", lambda: redact.keep_line(row, t.keeper.pids, self.package))
                if own and step("backend", lambda: self.watch.see(row)) == "stop" and self._stop is None:
                    self._stop = {"kind": "backend", "class": "production", "host": self.watch.trigger[0]}
                parsed = step("parse", lambda: detectors.parse_line(row))
                if parsed is not None:
                    # before add_log trims
                    step("window", lambda: self._take_windows(t, queued, parsed.time, strict=True))
                step("evidence", lambda: t.evidence.add_log(row))
                if parsed is None:
                    continue
                t.last_time = parsed.time
                if parsed.tag == "STRATA":
                    step("marker", lambda: self._marker(t, parsed))
                if step("crash", lambda: self._begins_a_crash(t, parsed)):
                    t.crash_seen = True
                mark = len(found)
                found += step("scanner", lambda: t.scanner.feed(row)) or []
                if own:
                    found += step("http", lambda: t.tracker.feed(row)) or []
                if any(detection.kind in CRASH_KINDS for detection in found[mark:]):
                    t.crash_seen = True
                for detection in found[mark:]:
                    key = (detection.kind, detection.signature)
                    if key not in self._windowed:  # a repeat of a finding takes no window: the first one is kept
                        self._windowed.add(key)
                        queued.append(detection)
                step("window", lambda: self._take_windows(t, queued, parsed.time, strict=False))
        except Exception as error:  # a row broke something outside the steps: the rest is lost, fail closed
            t.dead = True
            self._blind = self._blind or final
            note = "backend watch failed on a log line: %s" % type(error).__name__
            if note not in t.notes:
                t.notes.append(note)
            self._emit("strata-error", test=t.id, detail="log rows: %s" % type(error).__name__)

    def _take_windows(self, t, queued, now, strict):
        """Take the log window of a detection once 5 s of log after it are read: a long burst would trim it away."""
        at = detectors.seconds(now)
        for detection in list(queued):
            after = detectors.elapsed(detectors.seconds(detection.time), at)
            if after > LOG_AFTER_S or (after == LOG_AFTER_S and not strict):
                queued.remove(detection)
                t.windows[id(detection)] = (detection, t.evidence.log_window(detection.time),
                                            t.evidence.log_omitted(detection.time))

    def _marker(self, t, parsed):
        found = _MARKER.match(parsed.msg.strip())
        if found and found.group("test") == t.id:
            t.markers.append((detectors.seconds(parsed.time), int(found.group("burst")), int(found.group("event"))))

    def _ours(self, process):
        return process == self.package or process.startswith(self.package + ":")

    def _begins_a_crash(self, t, parsed):
        message = parsed.msg
        if parsed.tag == "AndroidRuntime" and message.startswith("FATAL EXCEPTION"):
            return parsed.pid in t.keeper.pids
        if parsed.tag == "DEBUG":  # a tombstone names its owner on a later line
            if message.startswith("*** ***"):
                t.tombstones.add(parsed.pid)
                return False
            owner = _TOMBSTONE_OWNER.search(message)
            if owner and parsed.pid in t.tombstones:
                t.tombstones.discard(parsed.pid)
                return self._ours(owner["process"])
            return False
        header = _ANR_HEADER.match(message)
        return header is not None and self._ours(header["process"])

    def _front(self):
        try:
            return screens._front(self.device)
        except Exception:  # unreadable: the app is not known to be in front, so no death is claimed
            return None, None

    def _time_of(self, t):
        """The time of a finding that the log does not date: the last line read, the start, or the device clock now."""
        return t.last_time or t.start or self._device_time()

    def _position(self, t, time_text, n):
        """`(burst, event)` of the last marker at or before `time_text`; the burst being read, no event, when none."""
        position = (n, None)
        if not time_text:
            return position
        at = detectors.seconds(time_text)
        for marked, burst, event in t.markers:
            if detectors.elapsed(marked, at) >= 0:
                position = (burst, event)
        return position

    # -- findings -------------------------------------------------------------------------------

    def _escape(self, t, burst, escape):
        detection = detectors.escaped(escape.get("setting"), escape.get("before"), escape.get("after"), self._time_of(t))
        if detection is not None:
            self._record(t, detection, burst.get("n", t.burst))

    def _record(self, t, detection, n):
        window = t.windows.pop(id(detection), None)
        burst, event = self._position(t, detection.time, n)
        finding = self.findings.add(detection, t.id, burst, event, after=t.label)
        if finding["id"] not in t.ids:
            t.ids.append(finding["id"])
        if self.findings.is_new(finding["id"]):
            capture = self._safely(lambda: t.evidence.capture_for(finding["id"], "finding", time=detection.time),
                                   lambda problem: _withheld("screenshot", problem))
            ui = self._safely(lambda: t.evidence.ui_dump_after_finding(finding["id"], t.activity, t.screen_id),
                              lambda problem: _withheld("UI dump", problem))
            t.pending.append((finding["id"], detection.time, capture, ui, window))
            self._emit("finding", test=t.id, burst=burst, finding=finding["id"], kind=finding["kind"],
                       signature=finding["signature"], frame=finding["frame"])
        return {"kind": finding["kind"], "id": finding["id"], "signature": finding["signature"]}

    def _complete(self, t, final):
        """Give each finding its log window once 5 s of log after it were read (all of them when the test ends)."""
        waiting = []
        for entry in t.pending:
            at = entry[1]
            ready = final or (at is not None and t.last_time is not None and
                              detectors.elapsed(detectors.seconds(at), detectors.seconds(t.last_time)) >= LOG_AFTER_S)
            if not ready:
                waiting.append(entry)
                continue
            self._guard(t, "log window", lambda entry=entry: self._set_evidence(t, entry))
        t.pending = waiting

    def _set_evidence(self, t, entry):
        identifier, at, capture, ui, window = entry
        if window is not None:
            log, omitted = window[1], window[2]
        elif at is None:
            log, omitted = [], 0
        else:
            log, omitted = t.evidence.log_window(at), t.evidence.log_omitted(at)
        self.findings.set_evidence(identifier, capture=capture, log=log, logOmitted=omitted, uiDump=ui)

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

    def _guard(self, t, what, call):
        """Run one step of the observer; a failure is a `strata-error` and costs that step, never the answers."""
        try:
            return call()
        except Exception as error:
            self._emit("strata-error", test=t.id, detail="%s: %s: %s" % (what, type(error).__name__, error))
            return None

    def _safely(self, call, fallback):
        try:
            return call()
        except Exception as error:  # best effort: evidence that fails costs that evidence, not the finding
            return fallback("%s: %s" % (type(error).__name__, error))
