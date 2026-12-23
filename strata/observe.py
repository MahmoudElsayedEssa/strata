"""The observer: what the log, the HTTP lines, the process list and the settings say about a test (FR-DT1 to DT8, E1 to E3, F1, F2).

`Observer` is one part of the run's hooks and a listener of its events (`on_event`). It follows the device's log once, for
the whole run. Each line is looked at twice:

- as it arrives, on the log's own thread (`_arrived`): does it have to stop the input? A call to a production or unlisted
  host, another app or a blocked screen that opens, a line that cannot be judged. That does not wait for the end of the
  burst, and it holds between two tests too.
- at the next burst boundary, on the run's thread (`_read_log`): what it says about the test. Detections, HTTP figures,
  the evidence. Nothing is asked of the device while Monkey runs, except `STOP_MONKEY`.

The rules it keeps:
- No input goes to a backend nobody is watching: a test whose log cannot be followed ends at `burst_started`.
- A backend that is no longer a test backend stays a pending stop until a test has ended with it: `boundary` says it, the
  next `burst_started` refuses, and `end_run` says it when no test was left.
- One failing step costs that step for that line, never the finding, the recovery or the answer.

In `Hooks` the observer comes before `ManifestWriter`: the manifest must see its notes and `findingIds`.
"""
import collections
import dataclasses
import re
import threading
import time

from strata import activities, cuts, detectors, measure, redact, runfolder, screens
from strata.backend import BackendWatch
from strata.engine import settle
from strata.evidence import Evidence
from strata.findings import Findings
from strata.http import HttpTracker
from strata.journal import STOP_MONKEY
from strata.logline import elapsed, read_clock, seconds
from strata.logstream import ANR_HEADER, TOMBSTONE_OWNER, Keeper, LogStream, in_a_daemon_thread

BACKEND_CHANGED = "backend changed"  # the start of the reason of a test that ended because the backend changed
UNWATCHED = "log not readable: the backend cannot be watched"
CLOCK_UNREADABLE = "log not read for this test: device clock unreadable"
STOP_STEP_S = 0.2    # after a cut Monkey is stopped this often until the burst is over
STOP_TIMEOUT_S = 5
FAILURE_STEP_S, FAILURE_TRIES = 0.25, 12  # a report that did not grow for one step is complete
LEAK_WAIT_S = 120    # at the end of a run, wait this long (at most) for a LeakCanary analysis that is still running
LEAK_STEP_S = 2.0
LEAK_NOTE_STOP = "LeakCanary analysis of %s not waited for: a stop was requested; a leak it reports later is not in this run."
LEAK_NOTE_LIMIT = "LeakCanary analysis of %s still running after %d s; a leak it reports later is not in this run."

_STARTED = re.compile(r"START u\d+ \{[^}]*?\bcmp=(?P<package>[^/\s}]+)/(?P<cls>[^\s}]+)")
_DISPLAYED = re.compile(r"Displayed (?P<package>[^/\s]+)/(?P<cls>[^\s:]+)")
_MOVED = re.compile(r"moveTaskToFront: Task\{[^}]*?\bI=(?P<package>[^/\s}]+)/(?P<cls>[^\s}]+)")  # a gesture home shows only this
_MARKER = re.compile(r"^(?P<test>[A-Za-z0-9_-]+?)b(?P<burst>[0-9]+)e(?P<event>[0-9]+)$")


class CutWatch:
    """Stops Monkey during a burst when input must not go on (FR-S8, FR-S9), from the lines of the log as they arrive.

    Only a new activity is seen, not a route inside one. The device's own log tells: the app's `START` or `Displayed` line
    names a blocked screen; another app's `Displayed` or `moveTaskToFront` line shows it in front (its `START` alone is a
    start that `monkey -p` refused).
    """

    def __init__(self, device, package, blocked, spawn, sleep):
        self._device, self._package, self._blocked, self._spawn, self._sleep = device, package, blocked, spawn, sleep
        self._lock = threading.Lock()  # held while a stop is sent, so that none is on its way when a burst is over
        self._armed = False
        self._since = None
        self.seen = None
        self.notes = []

    def arm(self, since):
        """A burst begins. A line logged before `since` (device seconds; None when unknown) belongs to what came before."""
        self.seen, self._since, self._armed = None, since, True

    def disarm(self):
        """The burst is over: its cut, or None. Returns when no stop can hit the next burst's Monkey any more."""
        with self._lock:
            self._armed = False
        return self.seen

    def see(self, line):
        if self._armed and self.seen is None and (self._since is None or elapsed(self._since, line.at) >= 0):
            self.cut(self._judge(line))

    def cut(self, cut):
        """Stop the burst for this reason; the first one stays. Monkey may not have started yet, so it is stopped again and
        again until the burst is over, on a thread of its own: the log goes on."""
        if cut is not None and self._armed and self.seen is None:
            self.seen = cut
            self._spawn(lambda: self._keep_stopping(cut))

    def _keep_stopping(self, cut):
        while True:
            with self._lock:
                if not self._armed or self.seen is not cut:
                    return
                try:
                    self._device.shell(STOP_MONKEY, timeout=STOP_TIMEOUT_S)
                except Exception as error:
                    note = "could not stop Monkey after a cut: %s" % type(error).__name__
                    if note not in self.notes:
                        self.notes.append(note)
            self._sleep(STOP_STEP_S)

    def _judge(self, line):
        if line.tag not in ("ActivityTaskManager", "ActivityManager"):
            return None
        start = _STARTED.search(line.msg)
        found = start or _DISPLAYED.match(line.msg) or _MOVED.search(line.msg)
        if not found:
            return None
        package, cls = found["package"], found["cls"]
        cls = package + cls if cls.startswith(".") else cls
        if package != self._package:
            return None if start else cuts.left_app(package, cls)
        return cuts.blocked(cls, opened=True) if activities.listed(self._blocked, cls) else None


class _Test:
    """What the observer holds for one test."""

    def __init__(self, test, clock, scanner, tracker, evidence, gaps):
        self.id = test["id"]
        self.screen_id = (test.get("screen") or {}).get("id")
        self.start = clock.start if clock is not None else None  # the device's time when the test began (None: unknown)
        self.before = seconds(clock.end) if clock is not None else None  # until a line of this time came: what the log says is older
        self.scanner, self.tracker, self.evidence = scanner, tracker, evidence
        self.gaps = gaps               # how many gaps the log had before this test
        self.notes = []
        self.found = []                # detections not yet recorded as findings
        self.burst = 0
        self.markers = []              # (seconds, burst, event) of the STRATA marker lines of the last 2 bursts
        self.previous, self.pids = set(), set()
        self.last_time = None          # time of the last log line read
        self.crash_seen = False        # a crash or an ANR of the app began in the log since the last boundary
        self.tombstones = set()        # process ids of the debuggerd that began a tombstone whose owner is not read yet
        self.label = None              # the stressor applied last (a finding happened after it)
        self.killed = False            # the process was taken away on purpose (a stressor, or a recovery's force-stop)
        self.activity = None           # the activity in front at the last boundary (or when the screen opened)
        self.windows = {}              # id(detection) -> the log window opened when it was found
        self.pending = []              # findings whose log window is not complete: (id, capture, ui dump, window)
        self.ids = []


class Observer:
    def __init__(self, device, profile, app, policy, runlog, backend, run_id, open_log=LogStream, spawn=in_a_daemon_thread,
                 clock=time.monotonic, sleep=time.sleep, stopping=None, runs=runfolder.DEFAULT_RUNS, since=None):
        self.device, self.profile, self.package = device, profile or {}, app.package
        self.policy, self.runlog = policy, runlog
        self.findings = Findings(run_id, redact_patterns=self.profile.get("redact_patterns") or (), runs=runs)
        self.keeper = Keeper(self.package, self.profile)
        self.watch = BackendWatch(backend, self.profile)
        self.cuts = CutWatch(device, self.package, self.profile.get("blocked_screens") or [], spawn, sleep)
        self._open_log, self._spawn, self._clock, self._sleep = open_log, spawn, clock, sleep
        self._stopping = stopping      # None, or a callable: True once a stop was requested (it ends the leak wait)
        self._since = since            # the device's time up to which the log was judged already (by the cold start)
        self._log = None               # followed from where the cold start stopped to the end of the run
        self._lines = collections.deque()  # (line, whether it is the app's): arrived and not read for the test yet
        self._broken = None            # the error of a line that could not be judged as it arrived
        self._stop = None              # the backend dict, pending until a test has ended with it
        self._test = self._last = None  # the test that runs, and the one that ended last
        self._windowed = set()         # (kind, signature) of the findings whose log window was opened: repeats take none

    # -- the log, as it arrives -----------------------------------------------------------------

    def _arrived(self, line):
        """One line of the log, on the log's own thread. Whatever must stop the input is decided here."""
        own = False
        try:
            self.keeper.learn(line)
            own = self.keeper.owns(line)
            if own:
                self._watch_backend(line)
            self.cuts.see(line)
        except Exception as error:  # nobody can say what this line meant: fail closed
            self._broken = error
            self.cuts.cut(cuts.Cut(cuts.UNREADABLE, UNWATCHED))
        self._lines.append((line, own))

    def _watch_backend(self, line):
        if self.watch.see(line) == "stop":
            self._stop = {"kind": "backend", "class": "production", "host": self.watch.trigger[0]}
            self.cuts.cut(cuts.Cut(cuts.BACKEND, "%s: %s" % (BACKEND_CHANGED, self._stop["host"])))

    def _follow_the_log(self, clock):
        """Follow the log from now on, or again after it failed, from the last line that was seen."""
        self._broken = None
        if self._log is not None and self._log.failed is None:
            return
        since = self._log.last_time if self._log is not None else self._since or (clock.start if clock is not None else None)
        if since is not None:
            self._log = self._open_log(self.device, since, self._arrived, spawn=self._spawn, sleep=self._sleep, clock=self._clock)

    def _blind(self):
        """Why the log is not being watched now, or None. The type of an error only: a message can hold a path or a name."""
        if self._log is None:
            return CLOCK_UNREADABLE
        if self._log.failed is not None:
            return "the device log stopped and could not be read again"
        if self._broken is not None:
            return "backend watch failed on a log line: %s" % type(self._broken).__name__
        return None

    def _say_if_blind(self, t) -> bool:
        why = self._blind()
        if why is not None and why not in t.notes:
            t.notes.append(why)
            self._emit("strata-error", test=t.id, detail=why)
        return why is not None

    # -- hooks ----------------------------------------------------------------------------------

    def test_started(self, test, folder):
        self._test = None  # until the test is watched: a failure below leaves it refused at `burst_started`
        clock = read_clock(self.device)
        self._follow_the_log(clock)
        self.keeper.see_pids(measure.app_pids(self.device, self.package))  # a process that already runs is not announced
        if clock is None:
            self._lines.clear()  # no time to tell this test's lines by: it owns the ones that come from now on
        patterns = dict(redact.DEFAULT_HTTP_PATTERNS)
        patterns.update(self.profile.get("http_patterns") or {})
        device = self.device
        self._test = _Test(
            test, clock,
            detectors.LogScanner(self.package, self.profile.get("app_frame_prefixes") or (), pids=self.keeper), HttpTracker(patterns),
            Evidence(device, self.package, self.policy, folder, keeper=self.keeper, ui_dump=lambda: screens.read_dump(device),
                     patterns=self.profile.get("redact_patterns")),
            len(self._log.gaps) if self._log is not None else 0)

    def opened(self, test_id, opened):
        t = self._of(test_id)
        if t is not None and getattr(opened, "activity", None):
            t.activity = opened.activity

    def burst_started(self, test_id, n):
        """None, or `{"abort", "signal"}`: the test must end now, before this burst sends any input."""
        clock = read_clock(self.device)
        self.cuts.arm(seconds(clock.start) if clock is not None else None)  # first: a line that comes from here on cuts the burst
        t = self._of(test_id)
        if t is not None:
            t.burst = n
            self._guard(t, "log", lambda: self._read_log(t))
        refused = None
        if self._stop is not None:
            refused = {"abort": "%s: %s" % (BACKEND_CHANGED, self._stop["host"]), "signal": "backend"}
        elif t is None or self._say_if_blind(t):
            refused = {"abort": UNWATCHED, "signal": None}
        if refused is not None:
            self.cuts.disarm()
        return refused

    def burst_cut_seen(self, test_id):
        """The cut so far, or None; asked between the steps of a burst. While the log is being started again nobody watches, so
        the burst waits for it here: it is back, or given up, within seconds."""
        if self._of(test_id) is None:
            return None
        while self._log is not None and self._log.restarting and self.cuts.seen is None:
            self._sleep(STOP_STEP_S)
        return self.cuts.seen or (cuts.Cut(cuts.UNREADABLE, UNWATCHED) if self._blind() is not None else None)

    def burst_cut(self, test_id, n):
        """The burst sends nothing more: its cut, or None. What the device does from here on is Strata's own doing."""
        return self.cuts.disarm() if self._of(test_id) is not None else None

    def measured(self, test_id, n, pids):
        t = self._of(test_id)
        if t is not None:
            self.keeper.see_pids(pids)
            t.burst = n
            t.previous, t.pids = t.pids, set(int(pid) for pid in pids)

    def boundary(self, test_id, n):
        """The findings of the burst (`{"kind", "id", "signature"}`), then the backend dict while a stop is pending."""
        t = self._of(test_id)
        if t is None:
            return self._stopped()
        t.burst = n
        self.cuts.disarm()
        self._guard(t, "log", lambda: self._read_log(t))  # before the picture: it is evidence for what comes after it
        self._guard(t, "log", lambda: self._end_failure(t))
        package, activity = self._front()
        if activity:
            t.activity = activity
        death = self._guard(t, "process death", lambda: detectors.process_death(
            t.previous, t.pids, package == self.package, t.killed, t.crash_seen, self._time_of(t), activity))
        t.crash_seen = t.killed = False
        answers = self._record_found(t, n, [death] if death is not None else [])
        self._guard(t, "screenshot", lambda: t.evidence.boundary(t.activity, t.screen_id, package=package))
        self._guard(t, "log window", lambda: self._complete(t, final=False))
        t.markers = [marker for marker in t.markers if marker[1] >= n - 1]  # the last 2 bursts place a finding
        return answers + self._stopped()

    def test_ended(self, result):
        t = self._test
        if t is None or t.id != result.get("id"):
            self._end_backend(result)
            return
        self.cuts.disarm()
        try:
            self._guard(t, "log", lambda: self._read_log(t))
            self._end_backend(result)  # before anything that can fail
            self._guard(t, "log", lambda: self._found(t, t.scanner.flush()))
            self._record_found(t, t.burst)
            for burst in result.get("bursts") or []:
                for escape in burst.get("escaped") or []:
                    self._guard(t, "finding", lambda burst=burst, escape=escape: self._escape(t, burst, escape))
            self._guard(t, "log window", lambda: self._complete(t, final=True))
            result["findingIds"] = list(t.ids)
            settle(result)
            if isinstance(result.get("metrics"), dict):
                result["metrics"]["http"] = t.tracker.stats()
                if t.scanner.heap_dumped:
                    result["metrics"].setdefault("noise", []).append("heap-dump")  # FR-M7: LeakCanary stopped the app to write it
            if result.get("state") == "aborted":
                result["capture"] = self._safely(lambda: t.evidence.capture_for("aborted", "aborted"),
                                                 lambda problem: _withheld("screenshot", problem))
        finally:
            self._say_if_blind(t)
            gaps = ["The device log stopped after %(after)s and was read on from there (%(reason)s)." % gap
                    for gap in (self._log.gaps[t.gaps:] if self._log is not None else [])]
            notes = list(result.get("notes") or [])
            notes += [note for note in t.notes + t.evidence.notes + self.cuts.notes + gaps if note not in notes]
            if notes:
                result["notes"] = notes
            t.evidence.end_test()
            self._test, self._last = None, t

    def end_run(self):
        """The end of the run: the log is followed no longer. A backend dict while a stop is still pending (no later test
        delivered it) comes first, then the leaks that a LeakCanary analysis still running at the end of the last test
        reported (FR-DT5); `{"kind": "note", "text": ...}` says when that analysis was not waited for to its end."""
        answers = self._stopped()
        try:
            if self._last is not None and self._blind() is None:
                self._wait_for_leaks(self._last, answers)
        except Exception as error:
            self._emit("strata-error", test=self._last.id, detail="leak wait: %s" % type(error).__name__)
        finally:
            if self._log is not None:
                self._log.stop()
        return answers

    # -- the recorder's listener ----------------------------------------------------------------

    def on_event(self, record):
        t = self._test
        if not isinstance(record, dict) or t is None or record.get("test") != t.id:
            return
        if record.get("type") == "recovery":  # its force-stop takes the process away: the next boundary expects it
            t.killed = True
        elif record.get("type") == "stressor" and not str(record.get("detail") or "").startswith("undo:"):
            t.label = record.get("label")  # taking a stressor back is not a new one
            if record.get("killed"):
                t.killed = True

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
                notes = result.setdefault("notes", [])
                note = "backend changed: %s (not delivered by this test)" % self._stop["host"]
                if note not in notes:
                    notes.append(note)
                return
            result.update(state="aborted", reason="%s: %s" % (BACKEND_CHANGED, self._stop["host"]), signal="backend")
        self._stop = None

    # -- the log, for the test ------------------------------------------------------------------

    def _read_log(self, t):
        """Take the lines that arrived, in order. A step that fails costs that step for that line, and is said once a drain."""
        failed = set()
        for _ in range(len(self._lines)):
            line, own = self._lines.popleft()
            if not own and self.keeper.owns(line):  # its process was not known yet when it arrived; it is now
                own = True
                try:
                    self._watch_backend(line)
                except Exception as error:  # as in `_arrived`: no input until a line can be judged again
                    self._broken = error
            if t.before is not None:
                if elapsed(t.before, line.at) < 0:
                    continue  # logged before this test began: watched as it arrived, not evidence of this test
                t.before = None  # everything after it is, also when the clock is set back meanwhile
            t.last_time = line.time
            for name, step in self._STEPS:
                try:
                    step(self, t, line, own)
                except Exception as error:
                    if name not in failed:
                        failed.add(name)
                        self._emit("strata-error", test=t.id, detail="log %s: %s: %s" % (name, type(error).__name__, self._said(error)))

    def _end_failure(self, t):
        """Take a crash at the end of its own burst. The log of an app that died can be quiet, and the line that would end the
        report came one burst later on a phone: the app was then recovered twice, and the wrong stressor was named."""
        size = t.scanner.failure_lines()
        for _ in range(FAILURE_TRIES):
            if not size:
                return
            self._sleep(FAILURE_STEP_S)
            self._read_log(t)
            before, size = size, t.scanner.failure_lines()
            if size == before:
                break
        self._found(t, t.scanner.end_failure())

    def _keep(self, t, line, own):
        t.evidence.see(line, own)

    def _place(self, t, line, own):
        found = _MARKER.match(line.msg.strip()) if line.tag == "STRATA" else None
        if found and found["test"] == t.id:
            burst, event = int(found["burst"]), int(found["event"])
            t.markers.append((line.at, burst, event))

    def _notice_a_crash(self, t, line, own):
        if self._begins_a_crash(t, line):
            t.crash_seen = True

    def _scan(self, t, line, own):
        self._found(t, t.scanner.feed(line))

    def _track(self, t, line, own):
        if own:
            self._found(t, t.tracker.feed(line))

    _STEPS = (("evidence", _keep), ("marker", _place), ("crash", _notice_a_crash), ("scanner", _scan), ("http", _track))

    def _found(self, t, detections):
        """Hold the detections for the boundary; the log window of a new one is opened now, while its lines are held."""
        for detection in detections:
            t.found.append(detection)
            if detection.kind in detectors.FAILURES:
                t.crash_seen = True
            key = (detection.kind, detection.signature)
            if key not in self._windowed:
                self._windowed.add(key)
                t.windows[id(detection)] = t.evidence.window(detection.time)

    def _begins_a_crash(self, t, line):
        if line.tag == "AndroidRuntime" and line.msg.startswith("FATAL EXCEPTION"):
            return line.pid in self.keeper
        if line.tag == "DEBUG":  # a tombstone names its owner on a later line
            if line.msg.startswith("*** ***"):
                t.tombstones.add(line.pid)
                return False
            owner = TOMBSTONE_OWNER.search(line.msg) if line.pid in t.tombstones else None
            if owner:
                t.tombstones.discard(line.pid)
            return owner is not None and self.keeper.is_ours(owner["process"])
        header = ANR_HEADER.match(line.msg)
        return header is not None and self.keeper.is_ours(header["process"])

    # -- findings -------------------------------------------------------------------------------

    def _record_found(self, t, n, more=()):
        """The findings of what was found so far, as `boundary` answers them."""
        found, t.found = t.found + list(more), []
        answers = [self._guard(t, "finding", lambda detection=detection: self._record(t, detection, n)) for detection in found]
        t.windows.clear()
        return [answer for answer in answers if answer is not None]

    def _record(self, t, detection, n):
        window = t.windows.pop(id(detection), None)
        burst, event = self._position(t, detection.time, n)
        finding = self.findings.add(detection, t.id, burst, event, after=t.label)
        if finding["id"] not in t.ids:
            t.ids.append(finding["id"])
        if self.findings.is_new(finding["id"]):
            if window is None and detection.time:
                window = t.evidence.window(detection.time)
            capture = self._safely(lambda: t.evidence.capture_for(finding["id"], "finding", time=detection.time),
                                   lambda problem: _withheld("screenshot", problem))
            ui = self._safely(lambda: t.evidence.ui_dump_after_finding(finding["id"], t.activity, t.screen_id),
                              lambda problem: _withheld("UI dump", problem))
            t.pending.append((finding["id"], capture, ui, window))
            self._say_finding(t, finding, burst)
        return {"kind": finding["kind"], "id": finding["id"], "signature": finding["signature"]}

    def _say_finding(self, t, finding, burst):
        self._emit("finding", test=t.id, burst=burst, finding=finding["id"], kind=finding["kind"],
                   signature=finding["signature"], frame=finding["frame"])

    def _escape(self, t, burst, escape):
        detection = detectors.escaped(escape.get("setting"), escape.get("before"), escape.get("after"), self._time_of(t))
        if detection is not None:
            self._record(t, detection, burst.get("n", t.burst))

    def _complete(self, t, final):
        """Give each finding its evidence once its log window is complete (all of them when the test ends)."""
        waiting = []
        for entry in t.pending:
            identifier, capture, ui, window = entry
            if window is not None and not window.complete and not final:
                waiting.append(entry)
                continue
            log, omitted = window.read(self.keeper.text) if window is not None else ([], 0)
            self.findings.set_evidence(identifier, capture=capture, log=log, logOmitted=omitted, uiDump=ui)
        t.pending = waiting

    def _position(self, t, time_text, n):
        """`(burst, event)` of the last marker at or before `time_text`; the burst being read, no event, when none."""
        position = (n, None)
        if time_text:
            at = seconds(time_text)
            for marked, burst, event in t.markers:
                if elapsed(marked, at) >= 0:
                    position = (burst, event)
        return position

    def _time_of(self, t):
        """The time of a finding that the log does not date: the last line read, the start, or the device clock now."""
        clock = None if t.last_time or t.start else read_clock(self.device)
        return t.last_time or t.start or (clock.start if clock is not None else None)

    # -- the leak wait --------------------------------------------------------------------------

    def _wait_for_leaks(self, t, answers):
        """Wait, bounded, for the analysis that runs; what it reports are findings of the last test, marked approximate."""
        began, said, note = self._clock(), False, None
        while t.scanner.analysis_running and note is None and self._blind() is None:
            if self._asked_to_stop():
                note = LEAK_NOTE_STOP % t.id
            elif self._clock() - began >= LEAK_WAIT_S:
                note = LEAK_NOTE_LIMIT % (t.id, LEAK_WAIT_S)
            else:
                if not said:
                    said = True
                    self._emit("leak-wait", test=t.id, limitS=LEAK_WAIT_S)
                self._sleep(LEAK_STEP_S)
                for _ in range(len(self._lines)):
                    t.found += t.scanner.feed(self._lines.popleft()[0])
        found, t.found = t.found + t.scanner.flush(), []
        for detection in found:
            finding = self.findings.add(dataclasses.replace(detection, approximate=True), t.id, t.burst, None, after=t.label)
            answers.append({"kind": finding["kind"], "id": finding["id"], "signature": finding["signature"]})
            if self.findings.is_new(finding["id"]):
                self._say_finding(t, finding, t.burst)
        if note is not None:
            answers.append({"kind": "note", "text": note})

    def _asked_to_stop(self):
        try:
            return bool(self._stopping is not None and self._stopping())
        except Exception:  # a check that fails does not end the wait: its limit still does
            return False

    # -- plumbing -------------------------------------------------------------------------------

    def _of(self, test_id):
        return self._test if self._test is not None and self._test.id == test_id else None

    def _front(self):
        try:
            return screens._front(self.device)
        except Exception:  # unreadable: the app is not known to be in front, so no death is claimed
            return None, None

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
            self._emit("strata-error", test=t.id, detail="%s: %s: %s" % (what, type(error).__name__, self._said(error)))
            return None

    def _said(self, error):
        """The message of an error for an event: redacted, and `<unprintable>` when it cannot be printed."""
        try:
            return redact.redact(str(error), self.profile.get("redact_patterns") or ())
        except Exception:
            return "<unprintable>"

    @staticmethod
    def _safely(call, fallback):
        try:
            return call()
        except Exception as error:  # best effort: evidence that fails costs that evidence, not the finding
            return fallback("%s: %s" % (type(error).__name__, error))


def _withheld(what, problem):
    return {"state": "withheld", "reason": "%s not taken: %s" % (what, problem), "file": None}
