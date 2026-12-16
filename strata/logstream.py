"""The device log as lines, and which of them may be stored (FR-S7, spec 5.6).

A stuck read must never block the run (3e-2 review R11): the adb stream's `lines()` can stay
blocked until every holder of the pipe lets go. So each stream is read on its own daemon
thread that only puts lines in a queue, and `LogStream.lines()` hands over what is queued
and returns at once. The reader thread is also the only place that asks the stream why it
ended (`reason()`, which is meaningful only once `lines()` has returned at the real end of
output); it passes the answer through the queue. A reader that stays stuck is not abandoned
or restarted (its lines come when the pipe lets go); a reader that ends is restarted, and the
generation number makes the late lines of the replaced one stale and ignored.
"""
import queue
import re
import threading
import time
from collections import Counter

from strata import redact
from strata.detectors import BLOCK_GAP_S, elapsed, parse_line, seconds

ANR_KEPT_PREFIXES = ("PID:", "Reason:", "Parent:", "Subject:", "Load:")
TOMBSTONE_HOLD = 20
REASON_WAIT_S = 2.0
REASON_STEP_S = 0.1
GENERIC_REASON = "the log command ended without an error"

_ANR_HEADER = re.compile(r"^ANR in (?P<process>[^\s(]+)")
_START_PROC = re.compile(r"^Start proc (?P<pid>\d+):(?P<process>[^/\s]+)/")
_TOMBSTONE_OWNER = re.compile(r">>>\s*(?P<process>\S+)\s*<<<")


def _in_a_daemon_thread(target):
    threading.Thread(target=target, daemon=True).start()


class _Ended:
    def __init__(self, reason):
        self.reason = reason


class LogStream:
    """`logcat -v threadtime` from a device time on, restarted from the last line when it dies.

    `skip` is `(time, counts)` as `position()` of an earlier stream answers it: this stream then starts at `time`
    (the caller passes it as `start_time`) and drops, once each, the lines of that time the earlier stream gave, as
    after a restart. So the next test's log starts where the last one stopped and no line between them is lost.
    """

    def __init__(self, device, start_time, spawn=_in_a_daemon_thread, sleep=time.sleep, clock=time.monotonic,
                 skip=None):
        self._device = device
        self._spawn = spawn
        self._sleep = sleep
        self._clock = clock
        self._start_time = start_time
        self._queue = queue.Queue()
        self._generation = 0
        self._stream = None
        self._stopped = False
        self._ended = None
        self._last_time = None
        self._given_at_last = Counter()
        self._skip_time = None
        self._skip = Counter()
        if skip is not None:
            # what the earlier stream gave counts as given by this one: its position stays true if no line comes
            self._skip_time, self._skip = skip[0], Counter(skip[1])
            self._last_time, self._given_at_last = skip[0], Counter(skip[1])
        self.gaps = []
        self._carry = []  # lines read before a restart failed: the next `lines()` gives them first
        self._old_streams = []  # replaced streams not yet stopped: `stop()` stops them too
        self._begin(start_time)

    def _begin(self, from_time):
        self._generation += 1
        generation = self._generation
        stream = self._device.stream("logcat -v threadtime -T '%s'" % from_time)
        self._stream = stream
        if self._stopped:  # `stop()` ran while this one was being made and did not see it: stop it now
            try:
                stream.stop()
            except Exception:
                pass  # best effort, as in `stop()`
            return
        self._spawn(lambda: self._read(stream, generation))

    def _read(self, stream, generation):
        reason = "the log reader stopped unexpectedly"
        try:
            for line in stream.lines():
                self._queue.put((generation, line))
            reason = self._reason_of(stream)
        except Exception as error:
            reason = "reading the log failed: %s" % error
        finally:
            self._queue.put((generation, _Ended(reason)))

    def _reason_of(self, stream):
        """The real stream answers None until its process is reaped: ask again, a little while, on the reader's thread."""
        deadline = self._clock() + REASON_WAIT_S
        reason = stream.reason()
        while reason is None and not self._stopped and self._clock() < deadline:
            self._sleep(REASON_STEP_S)
            reason = stream.reason()
        return reason

    def _restart(self):
        reason = self._ended.reason or GENERIC_REASON
        after = self._last_time or self._start_time
        if self.gaps and self.gaps[-1]["after"] == after:
            if self.gaps[-1]["reason"] == GENERIC_REASON and reason != GENERIC_REASON:
                self.gaps[-1]["reason"] = reason
        else:
            self.gaps.append({"after": after, "reason": reason})
        self._ended = None
        self._skip_time, self._skip = self._last_time, Counter(self._given_at_last)
        old = self._stream
        if old is not None:
            self._old_streams.append(old)  # before `_begin`, which can raise and leave the old one running
        self._begin(after)
        if old is not None:
            try:
                self._spawn(old.stop)  # stopping can block on the pipe: never on the caller's thread
                self._old_streams.remove(old)
            except Exception:
                pass  # best effort: the new stream is running, the old reader's lines are stale anyway; `stop()` retries

    def position(self):
        """`(time, counts)` of the last line given (counts: how many of each line at that time), or None before any
        line. A stream made with `skip=position` starts there and repeats nothing. The counts are a copy."""
        if self._last_time is None:
            return None
        return self._last_time, Counter(self._given_at_last)

    def lines(self):
        """The lines that arrived since the last call. Never waits for the device.

        When the restart of a dead log raises, the lines already read in this call are kept: the restarted stream
        begins at the device's 'now', so they would never be read again. The next call gives them first.
        """
        given, self._carry = self._carry, []
        if self._stopped:
            return []
        try:
            return self._collect(given)
        except Exception:
            if self._stopped:  # `stop()` ran meanwhile: nothing more is read, nothing is kept
                return []
            self._carry = given
            raise

    def _collect(self, given):
        restarted = False
        if self._ended is not None:
            self._restart()
            restarted = True
        while True:
            try:
                generation, item = self._queue.get_nowait()
            except queue.Empty:
                return given
            if generation != self._generation:
                continue
            if isinstance(item, _Ended):
                self._ended = item
                if restarted:
                    return given
                self._restart()
                restarted = True
            elif self._fresh(item):
                given.append(item)

    def _fresh(self, line):
        parsed = parse_line(line)
        if parsed is None:
            return False
        if self._skip_time is not None:
            # `logcat -T` starts at the skip time: only lines at exactly that time can be repeats.
            if parsed.time == self._skip_time and self._skip[line] > 0:
                self._skip[line] -= 1
                return False
            if parsed.time != self._skip_time:
                self._skip_time = None
        if parsed.time != self._last_time:
            self._last_time = parsed.time
            self._given_at_last = Counter()
        self._given_at_last[line] += 1
        return True

    def stop(self):
        self._stopped = True
        self._carry = []
        streams = ([self._stream] if self._stream is not None else []) + self._old_streams
        self._old_streams = []
        for stream in streams:
            try:
                stream.stop()
            except Exception:
                pass  # one stream that cannot be stopped never keeps the others running


class _Window:
    def __init__(self, line):
        self.pid = line.pid
        self.last = seconds(line.time)


class _Tombstone:
    def __init__(self, line):
        self.last = seconds(line.time)
        self.held = []
        self.ours = None


class Keeper:
    """Which log lines may be stored, and in what form. Other apps' lines are never stored.

    `store_lines(line)` answers with the lines to store: none, one, or several when the
    held beginning of a tombstone is released. `store(line)` joins them with a newline.
    """

    def __init__(self, package, profile):
        self.package = package
        self._patterns = dict(redact.DEFAULT_HTTP_PATTERNS)
        self._patterns.update(profile.get("http_patterns") or {})
        self._http_tags = tuple(profile.get("http_tags") or redact.HTTP_TAGS)
        self._extra = tuple(profile.get("redact_patterns") or ())
        self._boundary_pids = set()
        self._previous_pids = set()
        self._started_pids = set()
        self._anr = None
        self._tombstones = {}

    @property
    def pids(self):
        return self._boundary_pids | self._previous_pids | self._started_pids

    def __contains__(self, pid):
        return pid in self.pids

    def see_pids(self, pids):
        """The app's process ids read at a burst boundary; the ones from the boundary before stay one more round."""
        self._previous_pids = self._boundary_pids | self._started_pids
        self._boundary_pids = {int(pid) for pid in pids}
        self._started_pids = set()

    def started_pid(self, parsed):
        """The process id a `Start proc` line of the app names, or None. Nothing is learned: the caller decides."""
        started = _START_PROC.match(parsed.msg) if parsed.tag == "ActivityManager" else None
        return int(started["pid"]) if started and self._is_ours(started["process"]) else None

    def store(self, line):
        stored = self.store_lines(line)
        return "\n".join(stored) if stored else None

    def store_lines(self, line):
        parsed = parse_line(line)
        if parsed is None:
            return []
        self._learn_pids(parsed)
        if parsed.tag == "DEBUG":
            tombstone = self._tombstone(line, parsed)
            if tombstone is not None:
                return tombstone
        extra_pid = parsed.pid if self._is_anr_follow_up(parsed) else None
        return self._evidence([line], extra_pid)

    def _is_ours(self, process):
        return process == self.package or process.startswith(self.package + ":")

    def _learn_pids(self, line):
        started = _START_PROC.match(line.msg) if line.tag == "ActivityManager" else None
        if started and self._is_ours(started["process"]):
            self._started_pids.add(int(started["pid"]))

    def _is_anr_follow_up(self, line):
        if line.tag != "ActivityManager":
            return False
        header = _ANR_HEADER.match(line.msg)
        if header:
            self._anr = _Window(line) if self._is_ours(header["process"]) else None
            return False
        window = self._anr
        if window is None or line.pid != window.pid:
            return False
        if elapsed(window.last, seconds(line.time)) > BLOCK_GAP_S:
            self._anr = None
            return False
        window.last = seconds(line.time)
        return line.msg.strip().startswith(ANR_KEPT_PREFIXES)

    def _tombstone(self, line, parsed):
        """The lines to store for a tombstone line, or None when the line is not part of a tombstone."""
        owner = _TOMBSTONE_OWNER.search(parsed.msg)
        if parsed.msg.startswith("*** ***"):
            self._tombstones[parsed.pid] = _Tombstone(parsed)
        state = self._tombstones.get(parsed.pid)
        if state is not None and elapsed(state.last, seconds(parsed.time)) > BLOCK_GAP_S:
            del self._tombstones[parsed.pid]
            state = None
        if state is None:
            if owner and self._is_ours(owner["process"]):
                state = self._tombstones[parsed.pid] = _Tombstone(parsed)
            else:
                return None
        state.last = seconds(parsed.time)
        if state.ours is None:
            state.held.append(line)
            if owner:
                state.ours = self._is_ours(owner["process"])
            elif len(state.held) > TOMBSTONE_HOLD:
                state.ours = False
            if state.ours:
                released, state.held = state.held, []
                return self._evidence(released, parsed.pid)
            if state.ours is False:
                state.held = []
            return []
        return self._evidence([line], parsed.pid) if state.ours else []

    def _evidence(self, lines, extra_pid=None):
        pids = self.pids | ({extra_pid} if extra_pid is not None else set())
        stored = (redact.evidence_line(line, pids, self.package, self._patterns, self._extra, self._http_tags)
                  for line in lines)
        return [text for text in stored if text is not None]
