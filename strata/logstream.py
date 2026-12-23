"""Following the device's log, and which of its lines belong to the app (FR-S7, spec 5.6)."""
import functools
import re
import threading
import time
from collections import Counter

from strata import redact
from strata.logline import Line, elapsed, parse

ANR_KEPT_PREFIXES = ("PID:", "Reason:", "Parent:", "Subject:", "Load:")
TOMBSTONE_HOLD = 20
BLOCK_GAP_S = 2.0       # a block of lines (a crash, a tombstone) is over when the next line comes later than this
REASON_WAIT_S = 2.0
REASON_STEP_S = 0.1
RESTART_WAIT_S = 0.5
EMPTY_STARTS = 3        # starts in a row that gave no line: the log cannot be read any more
ENDED = "the log command ended without an error"

ANR_HEADER = re.compile(r"^ANR in (?P<process>[^\s(]+)")
_START_PROC = re.compile(r"^Start proc (?P<pid>\d+):(?P<process>[^/\s]+)/")
TOMBSTONE_OWNER = re.compile(r">>>\s*(?P<process>\S+)\s*<<<")


def in_a_daemon_thread(target):
    threading.Thread(target=target, daemon=True).start()


class LogStream:
    """The device's log from a time on: `arrived(line)` is called for every new line, in order, on a thread of its own.

    A read can hang until the device lets go, so nothing here ever waits for it. When `logcat` ends (the buffer overran,
    the cable moved) it is started again from the last line seen: no line is lost or given twice, and `gaps` says when.
    `failed` is why the log cannot be followed any more; `arrived` must not raise.
    """

    def __init__(self, device, start_time, arrived, spawn=in_a_daemon_thread, sleep=time.sleep, clock=time.monotonic):
        self._device, self._arrived, self._sleep, self._clock = device, arrived, sleep, clock
        self._stream = None
        self._stopped = False
        self._given = Counter()  # the lines given at `last_time`: `logcat -T` starts with them again
        self.last_time = start_time
        self.gaps = []           # [{"after": time, "reason": text}]
        self.failed = None
        self.restarting = False  # one `logcat` ended and the next one did not start yet: nobody sees what the app does
        spawn(self._follow)

    def _follow(self):
        empty = 0
        while not self._stopped:
            seen, reason = False, None
            try:
                stream = self._stream = self._device.stream("logcat -v threadtime -T '%s'" % self.last_time)
                if self._stopped:  # `stop()` came while this one was being made and did not see it
                    stream.stop()
                    return
                self.restarting = False
                repeats = Counter(self._given)
                for text in stream.lines():
                    line = parse(text)
                    if line is not None and self._is_new(line, repeats):
                        seen = True
                        self._arrived(line)
                self.restarting = True
                reason = self._reason_of(stream)
            except Exception as error:
                self.restarting = True
                reason = "%s: %s" % (type(error).__name__, error)
            if self._stopped:
                return
            if not self.gaps or self.gaps[-1]["after"] != self.last_time:
                self.gaps.append({"after": self.last_time, "reason": reason or ENDED})
            empty = 0 if seen else empty + 1
            if empty == EMPTY_STARTS:
                self.failed, self.restarting = reason or ENDED, False
                return
            self._sleep(RESTART_WAIT_S)

    def _is_new(self, line, repeats):
        """False for a line at exactly the time of the restart that was given before."""
        if line.time == self.last_time and repeats[line.text] > 0:
            repeats[line.text] -= 1
            return False
        if line.time != self.last_time:
            self.last_time = line.time
            self._given = Counter()
            repeats.clear()
        self._given[line.text] += 1
        return True

    def _reason_of(self, stream):
        """The real stream knows its reason only when its process is reaped: ask again, a little while."""
        deadline = self._clock() + REASON_WAIT_S
        reason = stream.reason()
        while reason is None and not self._stopped and self._clock() < deadline:
            self._sleep(REASON_STEP_S)
            reason = stream.reason()
        return reason

    def stop(self):
        self._stopped = True
        if self._stream is not None:
            try:
                self._stream.stop()
            except Exception:
                pass  # its process ends with Strata


class _Tombstone:
    def __init__(self, at):
        self.last = at
        self.held = []
        self.ours = None


class Keeper:
    """Which log lines are the app's, and what may be stored of them. Other apps' lines are never stored.

    It is told of every line as it arrives (`learn`, on the log's thread) and of the process ids each boundary reads
    (`see_pids`, on the run's); the rest is asked by the run alone.
    """

    def __init__(self, package, profile):
        self.package = package
        self._patterns = dict(redact.DEFAULT_HTTP_PATTERNS)
        self._patterns.update(profile.get("http_patterns") or {})
        self._http_tags = tuple(profile.get("http_tags") or redact.HTTP_TAGS)
        self._extra = tuple(profile.get("redact_patterns") or ())
        self._is_http = functools.lru_cache(maxsize=1024)(lambda tag: redact.is_http_tag(tag, self._http_tags))
        self._logs_calls = set()  # tags that logged a call
        self._lock = threading.Lock()
        self._read = self._read_before = self._started = frozenset()
        self.pids = frozenset()
        self._anr = None         # (pid, seconds of its last line) of an ANR of the app that is being logged
        self._tombstones = {}

    def __contains__(self, pid):
        return pid in self.pids

    def is_ours(self, process):
        return process == self.package or process.startswith(self.package + ":")

    def see_pids(self, pids):
        """The app's process ids read at a burst boundary; the ones from the boundary before stay one more round."""
        with self._lock:
            self._read_before, self._read, self._started = self._read | self._started, frozenset(map(int, pids)), frozenset()
            self.pids = self._read | self._read_before

    def learn(self, line: Line):
        """A process the app starts says so in the log before it writes anything itself."""
        started = _START_PROC.match(line.msg) if line.tag == "ActivityManager" else None
        if started and self.is_ours(started["process"]):
            with self._lock:
                self._started |= {int(started["pid"])}
                self.pids |= self._started

    def owns(self, line: Line) -> bool:
        """The app's own lines, and the system's that name the app."""
        return redact.keep_line(line, self.pids, self.package)

    def kept(self, line: Line, own: bool):
        """The lines to store now: none, this one, or several when the held beginning of a tombstone is released."""
        if line.tag == "DEBUG":
            tombstone = self._tombstone(line)
            if tombstone is not None:
                return tombstone
        follows = self._is_anr_follow_up(line)
        if not (own or follows):
            return []
        if line.tag in redact.SYSTEM_TAGS:
            return [line]
        if redact.reduce_http(line, self._patterns) is not None:
            self._logs_calls.add(line.tag)
            return [line]
        # what else such a tag logs is the headers and the body of a call: never stored, whatever the client is called
        return [] if line.tag in self._logs_calls or self._is_http(line.tag) else [line]

    def text(self, line: Line):
        """What a report may show of a kept line: a reduced HTTP call or the redacted text."""
        return redact.evidence_text(line, self._patterns, self._extra, self._http_tags)

    def _is_anr_follow_up(self, line):
        if line.tag != "ActivityManager":
            return False
        header = ANR_HEADER.match(line.msg)
        if header:
            self._anr = (line.pid, line.at) if self.is_ours(header["process"]) else None
            return False
        if self._anr is None or line.pid != self._anr[0]:
            return False
        if elapsed(self._anr[1], line.at) > BLOCK_GAP_S:
            self._anr = None
            return False
        self._anr = (line.pid, line.at)
        return line.msg.strip().startswith(ANR_KEPT_PREFIXES)

    def _tombstone(self, line):
        """The lines to store for a tombstone line, or None when the line is not part of a tombstone."""
        owner = TOMBSTONE_OWNER.search(line.msg)
        if line.msg.startswith("*** ***"):
            self._tombstones[line.pid] = _Tombstone(line.at)
        state = self._tombstones.get(line.pid)
        if state is not None and elapsed(state.last, line.at) > BLOCK_GAP_S:
            del self._tombstones[line.pid]
            state = None
        if state is None:
            if not owner or not self.is_ours(owner["process"]):
                return None
            state = self._tombstones[line.pid] = _Tombstone(line.at)
        state.last = line.at
        if state.ours is None:
            state.held.append(line)
            if owner:
                state.ours = self.is_ours(owner["process"])
            elif len(state.held) > TOMBSTONE_HOLD:
                state.ours = False
            if state.ours is None:
                return []
            released, state.held = state.held, []
            return released if state.ours else []
        return [line] if state.ours else []
