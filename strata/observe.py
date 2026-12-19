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

A test that ended watched hands its log position on (7z22): the next test's stream starts where the last one stopped
(`LogStream.position()`, `skip=`), so the lines logged between the last drain and the next `test_started` are read, and
none is read twice. The lines before the new test's start (`_Test.gap_until`) go through the backend watch only (the
process ids the last test knew count as the app's, for the gap only): a production line there stops the next test at its first
`burst_started`, which reads what the stream has at that moment (the later lines wait for the boundary's drain). They
are not evidence, findings or HTTP figures of the new test. Nothing is handed on from a dead or failed log, from a test
whose final drain did not finish or left rows behind, to a test whose device clock is before the resume (it went back) or
more than half a year after it (no resume is used across a year change, either way: the year of an `MM-DD` time is not
proven); that test starts at its own start. A clock that prints no fractions leaves its whole second in the gap.
Accepted gap: a clock that went back by a few seconds, still after the resume, ends the gap early (its first rows are
read as the test's own). Accepted risk: a gap line that reaches the stream after the first `burst_started` read waits
for the boundary's drain, at most one burst. A resume that was not used (no clock, no stream) waits
for the next test.

A LeakCanary analysis that is still running when the last test ends (FR-DT5): `test_ended` keeps that test (and its
log stream, unless the log is dead) as `self._leak`; `end_run()` waits for the analysis, at most `LEAK_WAIT_S`, reads the
stream every `LEAK_STEP_S` and APPENDS what it finds to the pending backend dict (which stays first). A finding found
late is attached to that test and marked approximate. The next `test_started` stops a kept stream without waiting. The
wait only scans: the run is over, no input is sent after it, so the backend watch has nothing left to guard.
The wait says what it does: the event `leak-wait` (`test`, `limitS`) once, right before its first sleep (never when no
analysis runs or a stop was already requested), and a stop request, a Ctrl-C or the limit is a `{"kind": "note",
"text": ...}` answer of `end_run()` (a note of the run, `LEAK_NOTE_*`), not a `strata-error`: a leak that the
analysis reports later is not in this run. A stop that came while the last test ran is seen at the first check, so the
wait is skipped and its note says so. What stays a `strata-error`: a stream that fails, a failing `flush` or stop of
the stream, a detection that cannot be added or finished.

A blocked screen that opens, or input that leaves the app, in the middle of a burst (FR-S9, FR-S8): `burst_started`
starts a `_Watcher` for every watched burst. It reads the log stream while Monkey runs, and sends `STOP_MONKEY` (nothing
else) when the app's own `START`/`Displayed` line names a listed activity, or when another app's `Displayed` or
`moveTaskToFront` line shows it came to the front (a START of another app alone is a start `monkey -p` refused), and again at every read from then until the burst
ends (once per read: Monkey may not exist yet when the line is judged). `burst_cut` stops the watcher and answers the cut text;
the lines it read wait in a buffer that the boundary's drain takes first. Only a new activity is seen, not a route
inside one. The first read of each watcher judges nothing (see `_Watcher`). A watcher that fails, hangs or ends
by itself leaves the test unwatched (fail closed): one boundary can then take up to `WATCH_JOIN_S` plus `WATCH_TAKE_S`
for each such watcher, and the main thread never reads the stream while a hung watcher is inside it. A `STOP_MONKEY`
shell call that a hung watcher has sent can still land (up to the command's 30 s) on the next test's Monkey: that
fails safe, the input stops.

7m: `Observer` must come BEFORE `ManifestWriter` (and any part that answers `burst_started`) in `Hooks`: the manifest
must see the notes and `findingIds`, and `Hooks` gives the first answer that is not None.
"""
import dataclasses
import re
import threading
import time
from pathlib import Path

from strata import detectors, journal as journal_module, logstream, redact, screens
from strata.boundary import _listed
from strata.backend import BackendWatch
from strata.evidence import _CLOCK, DATE_COMMAND, LOG_AFTER_S, Evidence
from strata.findings import Findings
from strata.http import HttpTracker
from strata.logstream import _ANR_HEADER, _TOMBSTONE_OWNER, Keeper, LogStream

BACKEND_CHANGED = "backend changed"  # the start of the reason of a test that ended because the backend changed

CLOCK_UNREADABLE = "log not read for this test: device clock unreadable"
UNWATCHED = "log not readable: the backend cannot be watched"
WATCH_STEP_S = 0.2   # the watcher reads the log stream this often while Monkey runs
WATCH_JOIN_S = 2.0   # `burst_cut` waits this long for the watcher to stop
WATCH_TAKE_S = 0.5   # the boundary waits this long for a watcher's buffer; a watcher stuck in a read never gives it
LEAK_WAIT_S = 120   # at the end of a run, wait this long (at most) for a LeakCanary analysis that is still running
LEAK_STEP_S = 2.0   # the leak wait reads the kept log stream this often
LEAK_NOTE_STOP = "LeakCanary analysis of %s not waited for: a stop was requested; a leak it reports later is not in this run."
LEAK_NOTE_AT_ONCE = "LeakCanary analysis of %s not waited for: stopped at once; a leak it reports later is not in this run."
LEAK_NOTE_LIMIT = "LeakCanary analysis of %s still running after %d s; a leak it reports later is not in this run."
KILLING_STRESSORS = ("process_death", "permission_revoke")
CRASH_KINDS = ("crash", "native-crash", "anr")

_STARTED = re.compile(r"START u\d+ \{[^}]*?\bcmp=(?P<package>[^/\s}]+)/(?P<cls>[^\s}]+)")
_DISPLAYED = re.compile(r"Displayed (?P<package>[^/\s]+)/(?P<cls>[^\s:]+)")
_MOVED = re.compile(r"moveTaskToFront: Task\{[^}]*?\bI=(?P<package>[^/\s}]+)/(?P<cls>[^\s}]+)")  # a gesture home shows only this
ESCAPED = "input left the app: %s/%s came to the front"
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


class _Watcher:
    """Reads the log stream while Monkey runs (FR-S9) and stops Monkey when a blocked screen of the app opens.

    It is the only thing that talks to the device during a burst, and it sends nothing but `STOP_MONKEY`: from the
    first blocked line until the burst ends (`stopping`), once per step (one read, or no read after a failed one). The lines
    it reads wait in `buffer` until the boundary's drain takes them first, so none is lost, read twice or reordered.
    Another app's activity is never a blocked screen; another app in front (Displayed, moveTaskToFront) is an escape cut.
    The first read after the watcher is made is buffer only: the lines already in the stream (the Back press of the last
    boundary, a stressor, a relaunch, a late `Displayed` of the screen the last burst ended on) belong to no burst, and
    judging them would cut a burst that has no Monkey yet. The boundary still scans them. A blocked screen already in
    front when a burst starts is left by the burst loop after `burst_started`, before Monkey (bursts `_leave_blocked`);
    the first read is made by the observer in `burst_started`, before Monkey starts, so every line Monkey causes is judged.
    A read that raises is kept in `failed`: the observer then treats the test as it treats a dead log stream (unwatched,
    and the run blind after the test). With no cut the watcher ends. When the read fails with a cut set, the watcher stays alive
    without reading the stream again and sends `STOP_MONKEY` on every step until the observer sets `stopping`, so a Monkey
    that starts after the failure (the cut was set while the burst loop left the blocked screen) is stopped too: a dead
    stream fails closed within the burst. `abandoned`: the observer gave up waiting for it.
    """

    def __init__(self, stream, device, package, blocked, sleep):
        self.stream, self.device, self.package, self.blocked, self.sleep = stream, device, package, blocked, sleep
        self.stopping = False
        self.started = False
        self.done = threading.Event()
        self.cut = None
        self.failed = None
        self.judging = False   # the first read after creation is buffer only: what was queued before the burst is not its
        self.abandoned = False
        self.notes = []
        self.buffer = []
        self.lock = threading.Lock()

    def run(self):
        self.started = True
        try:
            while not self.stopping:
                self.step()
                if not self.stopping:
                    self.sleep(WATCH_STEP_S)
        except BaseException as error:  # not an `Exception` of the read (step keeps those): the thread is ending
            self.failed = error
            raise
        finally:
            self.done.set()

    def step(self):
        if self.failed is not None:  # the read failed before: never read again, only keep Monkey stopped after a cut
            if self.cut is not None:
                self._stop_monkey()
            return
        with self.lock:  # held across the read, so the boundary never takes the buffer between a read and its append
            judge, self.judging = self.judging, True
            try:
                lines = list(self.stream.lines())
            except Exception as error:  # the lines it read are carried by the stream; the observer reads `failed`
                self.failed = error
                if self.cut is None:
                    self.stopping = True  # nothing to keep stopping: the thread ends
                lines = None
            else:
                self.buffer.extend(lines)
        if lines is None:
            if self.cut is not None:
                self._stop_monkey()  # a cut burst: Monkey is stopped now and, until `stopping`, on every step
            return
        if not judge or self.stopping:
            return
        if self.cut is None:
            for row in lines:
                cut = self._judge(row)
                if cut is not None:
                    self.cut = cut  # set first (the first cut stays): a failing stop is still a cut
                    break
            else:
                return
        self._stop_monkey()  # every read from the first blocked line until the burst ends: Monkey may not exist yet

    def take(self):
        """The buffered lines, or None when the lock is not got in `WATCH_TAKE_S`: a read is stuck, never wait for it."""
        if not self.lock.acquire(timeout=WATCH_TAKE_S):
            return None
        try:
            taken, self.buffer = self.buffer, []
        finally:
            self.lock.release()
        return taken

    def _judge(self, row):
        """The cut text for a line, or None: another app's activity came to the front (input left the app), or one of
        the app's own blocked screens opened."""
        try:
            parsed = detectors.parse_line(row)
            if parsed is None or parsed.tag not in ("ActivityTaskManager", "ActivityManager"):
                return None
            start = _STARTED.search(parsed.msg)
            found = start or _DISPLAYED.match(parsed.msg) or _MOVED.search(parsed.msg)
            if not found:
                return None
            package, cls = found["package"], found["cls"]
            cls = package + cls if cls.startswith(".") else cls
            if package != self.package:  # a START of another app is logged even when `monkey -p` refuses it: not an escape
                return None if start else ESCAPED % (package, cls)
            return "blocked screen %s opened" % cls if _listed(self.blocked, cls) else None
        except Exception:
            return None

    def _stop_monkey(self):
        if self.stopping:  # the burst is over: Monkey is gone, and the next burst's Monkey must not be hit
            return
        try:
            self.device.shell(journal_module.STOP_MONKEY)
        except Exception as error:
            note = "could not stop Monkey after a cut: %s" % type(error).__name__  # the type only: never `str(error)`
            if note not in self.notes:
                self.notes.append(note)


class _Test:
    """What the observer holds for the test that is running."""

    def __init__(self, test, folder, keeper, scanner, tracker, evidence, stream, start):
        self.id = test["id"]
        self.screen_id = (test.get("screen") or {}).get("id")
        self.folder = folder
        self.keeper, self.scanner, self.tracker, self.evidence, self.stream = keeper, scanner, tracker, evidence, stream
        self.start = start             # the device time the test began (None: the log is not read)
        self.gap_until = None          # set when the stream began earlier than `start`: rows before it are backend only
        self.gap_slack = 0.0           # 1 when the device clock had no fractions: its whole second stays in the gap
        self.gap_pids = set()          # the process ids of the last test and those started in the gap: the app's, in the gap only
        self.drained = False           # the final drain of the test ran to its end
        self.held = []                 # rows the first `burst_started` read that are at or after `start`: the next drain's
        self.notes = []
        self.burst = 0
        self.markers = []              # (seconds, burst, event) of the STRATA marker lines of the last 2 bursts
        self.previous, self.pids = set(), set()
        self.last_time = None          # time of the last log line read
        self.crash_seen = False        # a crash or an ANR of the app began in the log since the last boundary
        self.tombstones = set()        # process ids of the debuggerd that began a tombstone whose owner is not read yet
        self.label = None              # the stressor applied last (a finding happened after it)
        self.kill_burst = None         # the burst a kill was recorded in; event 2 of it or later ends the first-event window
        self.past_first = False        # a marker of event 2 or later has been read since the kill
        self.killed = False            # the process was taken away on purpose (a stressor, or a recovery's force-stop)
        self.activity = None           # the activity in front at the last boundary (or when the screen opened)
        self.pending = []              # findings whose log window is not complete: (id, time, capture, ui dump, window)
        self.windows = {}              # id(detection) -> (detection, log window, omitted) taken while the log was read
        self.ids = []
        self.dead = False              # the log cannot be trusted: its stream died or a line broke the watch
        self.stream_failed = False     # `stream.lines()` raised (its restart failed)
        self.watcher = None            # the watcher of the burst that is running (7n-1)
        self.lingering = []            # watchers that did not stop in time: their buffers are still drained


class Observer:
    def __init__(self, device, journal, profile, app, policy, runlog, backend, run_id, spawn=None,
                 clock=time.monotonic, sleep=time.sleep, stopping=None):
        self.device, self.journal, self.profile, self.app = device, journal, profile or {}, app
        self.policy, self.runlog = policy, runlog
        self.package = app.package
        self.watch = BackendWatch(backend, self.profile)
        self.findings = Findings(run_id, redact_patterns=self.profile.get("redact_patterns") or ())
        self._spawn, self._clock, self._sleep = spawn, clock, sleep
        self._stopping = stopping      # None, or a callable: True once a stop was requested (it ends the leak wait)
        self._test = None
        self._stop = None              # the backend dict, pending until a test has ended with it
        self._unwatched = None         # the id of a test whose log is not read: it must not send input
        self._blind = False            # the last drain of a test could not watch: the next test is refused once
        self._leak = None              # the last test, kept for the leak wait of `end_run` (its stream is still open)
        self._resume = None            # `(time, counts)`: where the last test's log stopped; the next test starts there
        self._resume_pids = ()         # the process ids that test knew: they are the app's own in the gap
        self._windowed = set()         # (kind, signature) of the findings whose log window was taken: repeats take none

    # -- hooks ----------------------------------------------------------------------------------

    def test_started(self, test, folder):
        self._unwatched = test.get("id")  # cleared only once the log of this test is really being read
        self._release_leak()  # the analysis of the test before is not waited for: this test reads its own log
        self._drop_test()  # first: a watcher that hangs there leaves the run blind for this test
        # the flag is used up when the next test starts, so a test refused before its first `burst_started` still clears it
        blind, self._blind = self._blind, False
        saved = (self._resume, self._resume_pids)
        resume, pids, self._resume, self._resume_pids = self._resume, self._resume_pids, None, ()  # used up by a test with a stream
        keeper = Keeper(self.package, self.profile)
        scanner = detectors.LogScanner(self.package, self.profile.get("app_frame_prefixes") or (), pids=keeper)
        patterns = dict(redact.DEFAULT_HTTP_PATTERNS)
        patterns.update(self.profile.get("http_patterns") or {})
        device = self.device
        evidence = Evidence(device, self.policy, folder, keeper=keeper,
                            ui_dump=lambda: screens._read_dump(device, self.journal))
        start, whole = self._clock_read()
        if start is None or (resume is not None and not self._resumable(resume[0], start)):
            resume = None  # no clock: no log to resume; a clock gone back or over the year: start at its own start
        stream = None
        try:
            if start is not None:
                options = {} if self._spawn is None else {"spawn": self._spawn}
                if resume is not None:  # begin where the last test stopped; the lines it gave are not given again
                    stream = LogStream(device, resume[0], sleep=self._sleep, clock=self._clock, skip=resume, **options)
                else:
                    stream = LogStream(device, start, sleep=self._sleep, clock=self._clock, **options)
            current = _Test(test, Path(folder), keeper, scanner, HttpTracker(patterns), evidence, stream, start)
            if resume is not None:
                current.gap_until = start
                current.gap_slack = 1.0 if whole else 0.0
                current.gap_pids = set(pids)
        except Exception:
            self._resume, self._resume_pids = saved  # no stream was made: the next test still resumes
            if stream is not None:
                stream.stop()
            raise
        if stream is None:
            self._resume, self._resume_pids = saved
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
            if current.gap_until is not None and current.stream is not None and not current.dead:
                # the lines logged since the last test stopped are read now, before any input: a production line in them stops this test
                self._guard(current, "log", lambda: self._drain(current, [], gap_only=True))
        if self._stop is not None:
            return {"abort": "%s: %s" % (BACKEND_CHANGED, self._stop["host"]), "signal": "backend"}
        if (self._unwatched is not None and self._unwatched == test_id) or (current is not None and current.dead):
            return {"abort": UNWATCHED, "signal": None}
        if current is not None and current.stream is not None and not current.dead:  # always: input can leave the app
            self._watch(current)
            if current.dead:  # its first read failed: no input to a log nobody reads
                return {"abort": UNWATCHED, "signal": None}
        return None

    def burst_cut_seen(self, test_id):
        """The cut text so far, or None; the watcher goes on (the burst loop asks between steps, `burst_cut` ends it)."""
        t = self._of(test_id)
        watcher = t.watcher if t is not None else None
        return watcher.cut if watcher is not None else None

    def burst_cut(self, test_id, n):
        """The text of a cut (a blocked screen opened and Monkey was stopped), or None. Called right after Monkey ends."""
        t = self._of(test_id)
        watcher = t.watcher if t is not None else None
        if watcher is None:
            return None
        t.watcher = None
        t.lingering.append(watcher)  # its buffer is drained at the boundary, then it is dropped (once it is done)
        watcher.stopping = True
        self._join(t, watcher, final=False)
        self._copy_notes(t, watcher)
        return watcher.cut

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
            self._halt_watchers(t, join=True)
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
            self._drop_test(keep=not t.dead and t.stream is not None and t.scanner.analysis_running)

    def end_run(self):
        """A backend dict while a stop is still pending (no later test delivered it) first, then the leaks that a
        LeakCanary analysis still running at the end of the last test reported (FR-DT5). A Ctrl-C or a failure in the
        wait ends the wait only: what was found so far is added and the answers, the backend dict first, are returned.
        A stop request, a Ctrl-C and the wait's limit are `{"kind": "note", "text": ...}` answers (at most once each),
        the failures of Strata are `strata-error` events. The wait says itself with one `leak-wait` event."""
        answers = self._stopped()
        t, self._leak = self._leak, None
        if t is None:
            return answers
        try:
            if not t.dead and not self._stream_held(t):  # a hung watcher may still be inside the stream: read nothing
                self._wait_for_leaks(t, answers)
        except Exception as error:
            self._emit("strata-error", test=t.id, detail="leak wait stopped: %s" % type(error).__name__)
        except KeyboardInterrupt:
            self._note(answers, LEAK_NOTE_AT_ONCE % t.id)
        finally:
            try:
                self._stop_stream(t)
            except Exception as error:
                self._emit("strata-error", test=t.id, detail="leak wait stopped: %s" % type(error).__name__)
            except KeyboardInterrupt:
                self._note(answers, LEAK_NOTE_AT_ONCE % t.id)
        return answers

    @staticmethod
    def _note(answers, text):
        """A note of the run, once: the same dict is not added twice."""
        note = {"kind": "note", "text": text}
        if note not in answers:
            answers.append(note)

    # -- the recorder's listener ----------------------------------------------------------------

    def on_event(self, record):
        t = self._test
        if not isinstance(record, dict) or t is None or record.get("test") != t.id:
            return
        if record.get("type") == "recovery":  # its force-stop takes the process away: the next boundary expects it
            self._kill(t, record)
            return
        if record.get("type") != "stressor":
            return
        if str(record.get("detail") or "").startswith("undo:"):  # taking a stressor back is not a new one
            return
        t.label = record.get("label")
        if record.get("name") in KILLING_STRESSORS and record.get("effect") == "applied":
            self._kill(t, record)

    @staticmethod
    def _kill(t, record):
        t.killed = True
        t.past_first = False
        burst = record.get("burst")
        t.kill_burst = burst if isinstance(burst, int) else t.burst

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
            result["reason"] = "%s: %s" % (BACKEND_CHANGED, self._stop["host"])
            result["signal"] = "backend"
        self._stop = None

    # -- the boundary ---------------------------------------------------------------------------

    def _drain(self, t, found, final=False, gap_only=False):
        """Read the log stream: detections in line order are added to `found`; a backend stop is held in `self._stop`.

        While `t.gap_until` is set (the stream began before the test did, 7z22) a row before it goes through the
        backend watch only and sets `t.last_time`: no evidence, scanner, HTTP, marker, crash or window. The first row at
        or after it ends the gap. With `gap_only` (the first `burst_started`) the reading stops at that row: it and the
        rows after it wait in `t.held` for the next drain, which takes them first.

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
                    shown = type(error).__name__ if kind == "backend" else "%s: %s" % (type(error).__name__, self._said(error))
                    self._emit("strata-error", test=t.id, detail="log %s: %s" % (kind, shown))  # backend: no message
                if kind == "backend":  # a line the backend watch never saw: fail closed, the next burst does not tap
                    t.dead = True
                    self._blind = self._blind or final
                    note = "backend watch failed on a log line: %s" % type(error).__name__
                    if note not in t.notes:
                        t.notes.append(note)
                return None

        self._halt_watchers(t, join=True, final=final)  # a watcher that is still reading is waited for first
        earlier, t.held = t.held, []  # rows an earlier gap read kept back are the oldest
        buffered = earlier + self._buffered(t, final)  # what the watchers read during the burst comes next
        held = self._stream_held(t)  # a hung watcher is inside the stream: it is not thread-safe, read nothing from it
        try:
            rows = buffered + (list(t.stream.lines()) if t.stream is not None and not held else [])
        except Exception as error:  # the restart of a dead log failed: nothing more will be read for this test
            self._stream_stopped(t, error, final)
            try:  # the lines read before the failure are held by the stream: read them now, nothing stays only there
                rows = buffered + ([] if held else list(t.stream.lines()))
            except Exception:
                rows = buffered
        queued = []  # detections whose log window has not been taken yet

        def read(row):
            # the app's own lines only
            own = step("backend", lambda: redact.keep_line(row, t.keeper.pids | t.gap_pids, self.package))
            if own and step("backend", lambda: self.watch.see(row)) == "stop" and self._stop is None:
                self._stop = {"kind": "backend", "class": "production", "host": self.watch.trigger[0]}
            parsed = step("parse", lambda: detectors.parse_line(row))
            if t.gap_until is not None:  # 7z22: the lines before this test began belong to the backend watch alone
                if parsed is None:
                    return
                if self._before(t, parsed):
                    t.last_time = parsed.time
                    started = step("backend", lambda: t.keeper.started_pid(parsed))  # a process started in the gap
                    if started is not None:
                        t.gap_pids.add(started)
                    return
                t.gap_until, t.gap_pids = None, set()
            if parsed is not None:
                # before add_log trims
                step("window", lambda: self._take_windows(t, queued, parsed.time, strict=True))
            step("evidence", lambda: t.evidence.add_log(row))
            if parsed is None:
                return
            t.last_time = parsed.time
            if parsed.tag == "STRATA":
                step("marker", lambda: self._marker(t, parsed))
            if step("crash", lambda: self._begins_a_crash(t, parsed)):
                t.crash_seen = True
            mark = len(found)
            unusable = []  # what a step gave that cannot be read as a list of detections

            def collect(result):
                try:  # a result that raises while it is read (a generator, a non-list) costs the entries after it
                    found.extend(result or [])
                except Exception as error:
                    unusable.append(error)

            collect(step("scanner", lambda: t.scanner.feed(row)))
            if own:
                t.tracker.killed_by_stress = t.killed and not t.past_first  # F1: the window runs from the kill (a killing stressor applied, or a recovery's force-stop) until the second marker
                # (event 2 or later) of that burst or the burst's boundary, whichever comes first; it never reaches the next burst
                collect(step("http", lambda: t.tracker.feed(row)))
            added = found[mark:]
            good = [detection for detection in added if isinstance(detection, detectors.Detection)]
            found[mark:] = good  # a bad entry never stays in `found`; the real detections of the row do
            if any(detection.kind in CRASH_KINDS for detection in good):
                t.crash_seen = True
            for detection in good:
                key = (detection.kind, detection.signature)
                if key not in self._windowed:  # a repeat of a finding takes no window: the first one is kept
                    self._windowed.add(key)
                    queued.append(detection)
            step("window", lambda: self._take_windows(t, queued, parsed.time, strict=False))
            if unusable:  # after the row's real detections are kept: the test is still unwatched
                raise unusable[0]
            if len(good) != len(added):
                bad = next(entry for entry in added if not isinstance(entry, detectors.Detection))
                raise TypeError("not a detection: %s" % type(bad).__name__)

        broken = False
        for index, row in enumerate(rows):
            if gap_only and t.gap_until is not None and self._ends_the_gap(t, row):
                t.held = rows[index:]  # the test's own lines: the boundary's drain reads them, not this one
                break
            try:  # one row that breaks something outside the steps costs that row only: the rows after it are read
                read(row)
            except Exception as error:
                t.dead = True
                self._blind = self._blind or final
                note = "log row failed: %s" % type(error).__name__
                if note not in t.notes:
                    t.notes.append(note)
                if not broken:
                    broken = True
                    self._emit("strata-error", test=t.id, detail="log rows: %s" % type(error).__name__)
        if final:
            t.drained = True  # every row of the last drain was handed to `read`: what the stream gave is accounted for

    @staticmethod
    def _before(t, parsed):
        """True when the parsed line is timed before the start of the test (its whole second when the clock had no fractions)."""
        return detectors.elapsed(detectors.seconds(parsed.time), detectors.seconds(t.gap_until)) + t.gap_slack > 0

    @staticmethod
    def _resumable(resume_time, start):
        """A resume is used only when it is not after the start (a clock that went back would drop every new line) and
        less than half a year before it. The two times are compared as they are, with no wrap over the new year: a
        resume across a year change is never used, because how logcat gives a year to an `MM-DD` time is unproven
        (T7-18) and a stream begun in a year the device does not have would give no line at all."""
        gap = detectors.seconds(start) - detectors.seconds(resume_time)
        return 0 <= gap < detectors.YEAR_S / 2

    def _ends_the_gap(self, t, row):
        try:
            parsed = detectors.parse_line(row)
            return parsed is not None and not self._before(t, parsed)
        except Exception:
            return False  # `read` meets the same row next and fails it in its own place

    def _watch(self, t):
        """Start the watcher of this burst (FR-S9). Without it the burst is simply not watched for a blocked screen."""
        self._halt_watchers(t, join=True, final=False)  # a watcher still in the stream is waited for, never read around
        if t.watcher is not None:  # the last burst was never cut: its buffer is still taken, from `lingering`
            t.lingering.append(t.watcher)
            t.watcher = None
        if t.dead:
            return
        watcher = _Watcher(t.stream, self.device, self.package, self.profile.get("blocked_screens") or [], self._sleep)
        watcher.step()  # the first read, here: buffer only, over before Monkey starts
        if watcher.failed is not None:
            t.lingering.append(watcher)  # its buffer (and the lines the failed read carried) is still drained
            self._stream_stopped(t, watcher.failed, False)
            return
        try:
            (self._spawn or logstream._in_a_daemon_thread)(watcher.run)
        except Exception as error:
            self._emit("strata-error", test=t.id, detail="log watcher: %s: %s" % (type(error).__name__, self._said(error)))
            return
        t.watcher = watcher

    def _halt_watchers(self, t, join=False, final=True):
        """Tell every watcher to stop; with `join`, wait for each (at most `WATCH_JOIN_S`) and fail closed on a hung one."""
        for watcher in t.lingering + ([t.watcher] if t.watcher is not None else []):
            watcher.stopping = True
            if join:
                self._join(t, watcher, final)

    def _join(self, t, watcher, final):
        """Wait up to `WATCH_JOIN_S` for a watcher to end. One that does not leaves the test unwatched (fail closed)."""
        if watcher.abandoned or not watcher.started or watcher.done.is_set() or watcher.done.wait(WATCH_JOIN_S):
            return
        watcher.abandoned = True
        self._stream_stopped(t, TimeoutError("log watcher did not stop within 2 s"), final)

    def _stream_held(self, t):
        """True while a watcher thread may be inside the stream (it began and has not ended): the main thread never
        calls `t.stream.lines()` then, because `LogStream` is not thread-safe."""
        return any(w.started and not w.done.is_set() for w in t.lingering + ([t.watcher] if t.watcher else []))

    def _copy_notes(self, t, watcher):
        for note in watcher.notes:
            if note not in t.notes:
                t.notes.append(note)

    def _stream_stopped(self, t, error, final):
        """The log cannot be read for the rest of this test (its stream died, or a watcher failed or hung): fail closed.
        The flags are set before any message is made; the note and the `strata-error` come once per test."""
        first = not t.stream_failed
        t.stream_failed = True
        t.dead = True
        self._blind = self._blind or final
        if first:
            note = "log stream stopped: " + type(error).__name__  # the type only: a message can hold a path or a user name
            t.notes.append(note)
            self._emit("strata-error", test=t.id, detail=note)

    def _buffered(self, t, final=False):
        """The lines the watchers hold, oldest watcher first; their notes are copied. A watcher that failed, or whose
        buffer cannot be got without waiting, leaves the test unwatched. A watcher that is done or never began is
        dropped once emptied; one that is still running stays, so the lines it reads later are still taken."""
        rows, kept = [], []
        for watcher in t.lingering + ([t.watcher] if t.watcher is not None else []):
            finished = not watcher.started or watcher.done.is_set()  # read before the take: a done watcher adds no more
            taken = watcher.take()
            if taken is None:
                self._stream_stopped(t, TimeoutError("log watcher holds its buffer"), final)
            else:
                rows += taken
            failure = watcher.failed
            if failure is None and watcher.done.is_set() and not watcher.stopping:  # it ended and nobody told it to
                failure = RuntimeError("log watcher ended unexpectedly")
            if failure is not None:
                self._stream_stopped(t, failure, final)
            self._copy_notes(t, watcher)
            if not finished and watcher is not t.watcher:
                kept.append(watcher)
        t.lingering = kept
        return rows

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
            if t.killed and int(found.group("event")) >= 2 and int(found.group("burst")) >= (t.kill_burst or 0):
                t.past_first = True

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
        return self._clock_read()[0]

    def _clock_read(self):
        """`(time, whole)`: the device time as a log time (None when unreadable) and whether the clock had no fractions."""
        try:
            text = str(self.device.shell(DATE_COMMAND)).strip()
            found = _CLOCK.match(text)
            return _log_start(text), bool(found) and found.group(2) in (None, "", "%N")
        except Exception:
            return None, False

    def _drop_test(self, keep=False):
        """End the running test's evidence and stream; with `keep` the stream stays open for the leak wait."""
        t, self._test = self._test, None
        if t is not None:
            try:
                self._halt_watchers(t, join=True)
                t.evidence.end_test()
            finally:
                if keep:
                    self._leak = t
                else:
                    self._remember(t)
                    self._stop_stream(t)

    def _stop_stream(self, t):
        if t.stream is not None:
            t.stream.stop()

    def _remember(self, t):
        """Where the next test's log starts (7z22): where this test's stream stopped, with the process ids it knew. Nothing
        when its log cannot be trusted (`dead`, `stream_failed`), its final drain did not finish, rows it was given are
        still held back or in a watcher's buffer (the position would pass lines nobody read), or it was given no line at
        all: the next test then starts at its own start, as before. A test with no stream leaves an earlier hand-over."""
        if t.stream is None:
            return  # a test with no stream read nothing: what an earlier test handed on (if any) still waits
        position, pids = None, ()
        left = t.held or any(w.buffer for w in t.lingering + ([t.watcher] if t.watcher is not None else []))
        if not t.dead and not t.stream_failed and t.drained and not left:
            try:
                position = t.stream.position()
                pids = tuple(t.keeper.pids | t.gap_pids)
            except Exception:
                position = None
        self._resume, self._resume_pids = position, pids

    def _release_leak(self):
        t, self._leak = self._leak, None
        if t is not None:
            self._remember(t)
            self._stop_stream(t)

    def _asked_to_stop(self):
        try:
            return bool(self._stopping is not None and self._stopping())
        except Exception:  # a check that fails does not end the wait: its limit still does
            return False

    def _wait_for_leaks(self, t, answers):
        """Wait, bounded, for the analysis of the kept test; the detections are findings of that test (approximate).
        Each answer is appended to `answers` as it is made, so a Ctrl-C leaves what was found so far there; the notes
        of the wait (`notes`, one per text) are appended last."""
        wait = detectors.LeakWait(self._clock, LEAK_WAIT_S)
        found, notes, announced = [], [], False
        try:
            while wait.waiting(t.scanner.analysis_running):
                if self._asked_to_stop():
                    self._note(notes, LEAK_NOTE_STOP % t.id)
                    break
                if not announced:
                    announced = True
                    self._emit("leak-wait", test=t.id, limitS=LEAK_WAIT_S)
                self._sleep(LEAK_STEP_S)
                for row in list(t.stream.lines()):
                    found += t.scanner.feed(row)
            if wait.timed_out:
                self._note(notes, LEAK_NOTE_LIMIT % (t.id, LEAK_WAIT_S))
        except Exception as error:  # the stream died: what was read still counts, the wait ends
            self._emit("strata-error", test=t.id, detail="leak wait: %s" % type(error).__name__)  # the type only: a message can hold a path or a user name
        except KeyboardInterrupt:  # the Ctrl-C has done its job here: what was found so far still counts
            self._note(notes, LEAK_NOTE_AT_ONCE % t.id)
        try:
            found += t.scanner.flush()
        except Exception as error:
            self._emit("strata-error", test=t.id, detail="leak wait stopped: %s" % type(error).__name__)
        except KeyboardInterrupt:
            self._note(notes, LEAK_NOTE_AT_ONCE % t.id)
        try:
            self._add_late(t, found, answers, notes)
        finally:
            for note in notes:  # the notes come after the leaks, in the order they were made
                self._note(answers, note["text"])

    def _add_late(self, t, found, answers, notes):
        for detection in found:
            finding, said, new, sent = None, False, None, False
            try:
                if detection.kind == "leak":
                    detection = dataclasses.replace(detection, approximate=True)
                finding = self.findings.add(detection, t.id, t.burst, None, after=t.label)
                new = self.findings.is_new(finding["id"])
                answers.append({"kind": finding["kind"], "id": finding["id"], "signature": finding["signature"]})
                said = True
                if new:
                    sent = True  # before the call: a Ctrl-C inside it may come after the line was written
                    self._emit("finding", test=t.id, burst=t.burst, finding=finding["id"], kind=finding["kind"],
                               signature=finding["signature"], frame=finding["frame"])
            except Exception as error:  # one detection that fails costs that detection
                self._emit("strata-error", test=t.id, detail="leak finding: %s: %s" % (type(error).__name__, self._said(error)))
            except KeyboardInterrupt:  # a finding that was added is still answered and said; the loop ends
                if finding is not None:
                    self._finish_late(t, finding, answers, said, new, sent)
                self._note(notes, LEAK_NOTE_AT_ONCE % t.id)
                break

    def _finish_late(self, t, finding, answers, said, new, sent=False):
        """After a Ctrl-C between `findings.add` and its event: give the finding its answer and its event.
        `sent`: the event's `_emit` was begun: a second Ctrl-C inside it must not send the event again. The price: a
        Ctrl-C inside `runlog.emit` before the line is written loses the console and `--json` line of that finding;
        results.json still has it (`results.py` dedups ids)."""
        try:
            if new is None:
                new = self.findings.is_new(finding["id"])
            if not said:
                answers.append({"kind": finding["kind"], "id": finding["id"], "signature": finding["signature"]})
            if new and not sent:
                self._emit("finding", test=t.id, burst=t.burst, finding=finding["id"], kind=finding["kind"],
                           signature=finding["signature"], frame=finding["frame"])
        except Exception as error:  # the last word: said once, and never a second failure
            try:
                self._emit("strata-error", test=t.id, detail="leak finding: %s: %s" % (type(error).__name__, self._said(error)))
            except (Exception, KeyboardInterrupt):
                pass
        except KeyboardInterrupt:  # the Ctrl-C note of the wait covers it
            pass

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
        """The message of an error for a note or an event: redacted, and `<unprintable>` when it cannot be printed."""
        try:
            return redact.redact(str(error), self.profile.get("redact_patterns") or ())
        except Exception:
            return "<unprintable>"

    def _safely(self, call, fallback):
        try:
            return call()
        except Exception as error:  # best effort: evidence that fails costs that evidence, not the finding
            return fallback("%s: %s" % (type(error).__name__, error))
