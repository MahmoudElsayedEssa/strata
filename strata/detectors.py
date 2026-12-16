"""What counts as broken, read from device log lines (FR-DT1 to DT6, DT8).

A block of lines (a crash, a tombstone, an ANR, a StrictMode violation) is reported when
it ends: when its header comes again, when the log is more than `BLOCK_GAP_S` seconds past
its last line (device time), or at `flush()`. An ANR is reported at its `Reason:` line.
The stack of a detection is a list of message texts and is not redacted yet.
"""
import re
from collections import namedtuple
from dataclasses import dataclass
from typing import List, Optional

MAX_STACK = 40
BLOCK_GAP_S = 2.0

LogLine = namedtuple("LogLine", "time pid tid level tag msg")

_THREADTIME = re.compile(
    r"^(?P<time>\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\s+(?P<pid>\d+)\s+(?P<tid>\d+)\s+(?P<level>[VDIWEF])\s+"
    r"(?P<tag>[^:]+?)\s*:\s?(?P<msg>.*)$")
_TIME = re.compile(r"^(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)\.(\d+)$")
_PROCESS = re.compile(r"^Process:\s*(?P<process>[^,\s]+),\s*PID:\s*(?P<pid>\d+)")
_EXCEPTION_TYPE = re.compile(r"^(?:Caused by:\s*)?(?P<type>[\w.$]+)")
_NATIVE_HEADER = re.compile(r"\bpid:\s*(?P<pid>\d+),\s*tid:\s*\d+,.*>>>\s*(?P<process>\S+)\s*<<<")
_SIGNAL = re.compile(r"^signal \d+ \((?P<name>\w+)\)")
_BACKTRACE_FRAME = re.compile(r"^#\d+\s+pc\s+[0-9a-fA-F]+\s+(?P<path>\S+)(?:\s+\((?P<symbol>[^)]*)\))?")
_ANR_HEADER = re.compile(r"^ANR in (?P<process>[^\s(]+)(?: \((?P<component>[^)]*)\))?")
_STRICT_HEADER = re.compile(r"^StrictMode \w*[Pp]olicy violation")
_STRICT_CLASS = re.compile(r"(?P<name>[\w.$]+(?:Violation|Exception))\s*$")
_STRICT_CLASS_LINE = re.compile(r"^(?P<name>[\w.$]*(?:Violation|Exception))\b")
_STRICT_MIDDLE = re.compile(r"[\w.$]+Violation")
_HEAP_DUMP = re.compile(r"^Dumping (?:the )?heap\b", re.I)
_LEAK_SECTION = re.compile(r"^(?:\d+ )?[A-Z][A-Z ]*[A-Z]$")
_LEAK_BYTES = re.compile(r"^\d+ bytes? retained\b")
_LEAK_UNDERLINE = re.compile(r"^│?\s*~+$")
_LEAK_OBJECT = re.compile(r"^╰→\s*(?P<name>.*?)(?:\s+instance)?$")


@dataclass
class Detection:
    kind: str
    signature: str
    frame: str
    stack: List[str]
    time: str
    pid: Optional[int]
    detail: str
    approximate: bool = False


def parse_line(line) -> Optional[LogLine]:
    """One `logcat -v threadtime` line, or None for any other text."""
    found = _THREADTIME.match(line)
    if not found:
        return None
    return LogLine(found["time"], int(found["pid"]), int(found["tid"]), found["level"], found["tag"], found["msg"])


# February is counted as 29 days: the log has no year, so a leap year is assumed
_DAYS_BEFORE = (0, 31, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335)
YEAR_S = 366 * 86400.0


def seconds(time):
    """Seconds since 1 January of an unknown year. Compare two of them with `elapsed`, not by subtraction."""
    found = _TIME.match(time)
    if not found:
        return 0.0
    month, day, hour, minute, second, fraction = found.groups()
    days = _DAYS_BEFORE[min(max(int(month), 1), 12) - 1] + int(day)
    return ((days * 24 + int(hour)) * 60 + int(minute)) * 60 + int(second) + int(fraction) / 10 ** len(fraction)


def elapsed(since, now):
    """Seconds from one `seconds()` value to a later one; a log that passes 31 December goes on in January."""
    delta = now - since
    return delta + YEAR_S if delta < -YEAR_S / 2 else delta


class _Open:
    def __init__(self, line):
        self.pid = line.pid
        self.time = line.time
        self.last = seconds(line.time)
        self.lines = []
        self.component = None
        self.violation = None
        self.application = True
        self.leak = None
        self.preamble = None

    def add(self, line):
        self.last = seconds(line.time)
        self.lines.append(line.msg.strip())


def _without_parentheses(text):
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\([^()]*\)", "", text)
    return text


def _reason_without_numbers(reason):
    return " ".join(re.sub(r"\d+", "", _without_parentheses(reason)).split())


def _without_line_number(frame):
    return re.sub(r":\d+\)", ")", frame)


def _exception_sections(lines):
    sections = []
    for text in lines:
        if _PROCESS.match(text):
            continue
        if text.startswith("at "):
            if sections:
                sections[-1][1].append(text[3:].strip())
        elif text.startswith("Suppressed:") or text.startswith("Caused by:") or not sections:
            sections.append([text, []])
    return [section for section in sections if not section[0].startswith("Suppressed:")]


def _native_frame(found):
    name = found["path"].rsplit("/", 1)[-1]
    symbol = re.sub(r"\+\d+$", "", found["symbol"] or "")
    if symbol.startswith(("BuildId", "offset")):
        symbol = ""
    return name + (" (%s)" % symbol if symbol else "")


class _Leak:
    def __init__(self, signature, time, lines):
        self.signature = signature
        self.time = time
        self.lines = lines


def _leak_frame(lines):
    """The reference LeakCanary underlines with `~~~` (the likely cause), else the leaking object at `╰→`."""
    for index, text in enumerate(lines):
        if _LEAK_UNDERLINE.match(text) and index:
            reference = re.sub(r"^[│\s↓]+", "", lines[index - 1])
            if reference:
                return reference
    for text in lines:
        found = _LEAK_OBJECT.match(text)
        if found:
            return found["name"]
    return ""


class LogScanner:
    """Feed log lines one at a time; each call returns the detections that just ended.

    `pids` is an optional collection of the app's process ids, anything that supports `in` (a `Keeper`): lines of a leak or a StrictMode
    violation carry no package name, so they count as the app's when their pid is in it or their text
    names one of its code prefixes.
    """

    def __init__(self, package, app_frame_prefixes=(), pids=None):
        self.package = package
        self.prefixes = tuple(app_frame_prefixes) or (package + ".",)
        self.pids = pids
        self.heap_dumped = False
        self.analysis_running = False
        self._open = {}

    def reset_heap_dumped(self):
        self.heap_dumped = False

    def feed(self, line) -> List[Detection]:
        parsed = parse_line(line)
        if parsed is None:
            return []
        found = self._expire(parsed)
        handler = self._READERS.get(parsed.tag)
        if handler:
            found += handler(self, parsed)
        return found

    def flush(self) -> List[Detection]:
        found = []
        for key in list(self._open):
            found += self._close(key)
        return found

    def _expire(self, line):
        found = []
        now = seconds(line.time)
        for key, block in list(self._open.items()):
            if elapsed(block.last, now) > BLOCK_GAP_S:
                found += self._close(key)
        return found

    def _close(self, key):
        block = self._open.pop(key, None)
        finish = self._FINISHERS.get(key[0])
        detection = finish(self, block) if block and finish else None
        return [detection] if detection else []

    def _start(self, key, line):
        found = self._close(key)
        self._open[key] = _Open(line)
        return found

    def _is_ours(self, process):
        return process == self.package or process.startswith(self.package + ":")

    def _mine(self, pid, text):
        if self.pids is not None and pid in self.pids:
            return True
        return any(prefix in text for prefix in self.prefixes)

    def _first_app_frame(self, frames):
        return next((frame for frame in frames if frame.startswith(self.prefixes)), None)

    def _java_crash_line(self, line):
        key = ("crash", line.pid)
        if line.msg.startswith("FATAL EXCEPTION"):
            return self._start(key, line)
        if key in self._open:
            self._open[key].add(line)
        return []

    def _finish_java_crash(self, block):
        header = next((m for m in map(_PROCESS.match, block.lines) if m), None)
        if not header or not self._is_ours(header["process"]):
            return None
        sections = _exception_sections(block.lines)
        root_title, root_frames = sections[-1] if sections else ("unknown", [])
        every_frame = root_frames + [frame for _, frames in sections for frame in frames]
        frame = self._first_app_frame(every_frame) or (every_frame[0] if every_frame else "")
        kind = _EXCEPTION_TYPE.match(root_title)
        detail = re.sub(r"^Caused by:\s*", "", root_title)
        return Detection("crash", "%s|%s" % (kind["type"] if kind else "unknown", _without_line_number(frame)),
                         _without_line_number(frame), block.lines[:MAX_STACK], block.time, int(header["pid"]), detail)

    def _tombstone_line(self, line):
        key = ("native-crash", line.pid)
        if line.msg.startswith("*** ***"):
            return self._start(key, line)
        if key in self._open:
            self._open[key].add(line)
        return []

    def _finish_native_crash(self, block):
        header = next((m for m in map(_NATIVE_HEADER.search, block.lines) if m), None)
        if not header or not self._is_ours(header["process"]):
            return None
        signal = next((m for m in map(_SIGNAL.match, block.lines) if m), None)
        frames = [(m["path"], _native_frame(m)) for m in map(_BACKTRACE_FRAME.match, block.lines) if m]
        owned = ("/%s-" % self.package, "/%s/" % self.package)
        frame = next((text for path, text in frames if any(mark in path for mark in owned)), frames[0][1] if frames else "")
        name = signal["name"] if signal else "unknown"
        detail = next((text for text in block.lines if _SIGNAL.match(text)), "")
        return Detection("native-crash", "%s|%s" % (name, frame), frame, block.lines[:MAX_STACK], block.time, int(header["pid"]), detail)

    def _anr_line(self, line):
        key = ("anr", line.pid)
        header = _ANR_HEADER.match(line.msg)
        if header:
            found = self._close(key)
            if self._is_ours(header["process"]):
                block = _Open(line)
                block.component = header["component"] or header["process"]
                block.add(line)
                self._open[key] = block
            return found
        block = self._open.get(key)
        if not block:
            return []
        block.add(line)
        return self._close(key) if line.msg.startswith("Reason:") else []

    def _finish_anr(self, block):
        reason = next((text[len("Reason:"):].strip() for text in block.lines if text.startswith("Reason:")), "")
        pid = next((int(m["pid"]) for m in map(re.compile(r"^PID:\s*(?P<pid>\d+)").match, block.lines) if m), None)
        return Detection("anr", "%s|%s" % (block.component, _reason_without_numbers(reason)), block.component,
                         block.lines[:MAX_STACK], block.time, pid, reason)

    def _strictmode_line(self, line):
        key = ("strictmode", line.pid)
        if _STRICT_HEADER.match(line.msg):
            found = self._start(key, line)
            block = self._open[key]
            block.add(line)
            named = _STRICT_MIDDLE.search(line.msg) or _STRICT_CLASS.search(line.msg)
            block.violation = named.group(0) if named else None
            return found
        block = self._open.get(key)
        if block:
            block.add(line)
            named = _STRICT_CLASS_LINE.match(line.msg.strip())
            if named and not block.violation:
                block.violation = named["name"]
        return []

    def _finish_strictmode(self, block):
        text = "\n".join(block.lines)
        if not self._mine(block.pid, text):
            return None
        frames = [text[3:].strip() for text in block.lines if text.startswith("at ")]
        frame = _without_line_number(self._first_app_frame(frames) or (frames[0] if frames else ""))
        violation = block.violation or "unknown-violation"
        return Detection("strictmode", "%s|%s" % (violation, frame), frame, block.lines[:MAX_STACK], block.time, block.pid,
                         block.lines[0] if block.lines else "")

    def _leakcanary_line(self, line):
        key = ("leak", line.pid)
        message = line.msg.strip()
        if _HEAP_DUMP.match(message):
            if self.pids is None or self._mine(line.pid, message):  # without pids every dump is taken as the app's
                self.heap_dumped = True
                self.analysis_running = True
            return []
        if "HEAP ANALYSIS" in message:
            self.analysis_running = False
            found = self._close(key)
            if "RESULT" in message:
                self._open[key] = _Open(line)
            return found
        block = self._open.get(key)
        if not block:
            return []
        block.last = seconds(line.time)
        if not message:
            return []
        if set(message) <= {"="}:
            block.preamble = None
            return self._end_leak(block)
        if _LEAK_SECTION.match(message):
            found = self._end_leak(block)
            block.application = "APPLICATION" in message
            return found
        if _LEAK_BYTES.match(message):
            found = self._end_leak(block)
            block.preamble = (line.time, message)
            return found
        if message.startswith("Signature:"):
            found = self._end_leak(block)
            first, block.preamble = block.preamble or (line.time, None), None
            if block.application:
                block.leak = _Leak(message[len("Signature:"):].strip(), first[0], [first[1]] if first[1] else [])
            return found
        if block.leak:
            block.leak.lines.append(message)
        return []

    def _end_leak(self, block):
        leak, block.leak = block.leak, None
        if leak is None or not leak.signature or not self._mine(block.pid, "\n".join(leak.lines)):
            return []
        return [Detection("leak", leak.signature, _leak_frame(leak.lines), leak.lines[:MAX_STACK], leak.time, block.pid,
                          "LeakCanary reported an application leak", approximate=True)]

    def _finish_leak(self, block):
        found = self._end_leak(block)
        return found[0] if found else None

    _READERS = {
        "AndroidRuntime": _java_crash_line,
        "DEBUG": _tombstone_line,
        "ActivityManager": _anr_line,
        "StrictMode": _strictmode_line,
        "LeakCanary": _leakcanary_line,
    }
    _FINISHERS = {
        "crash": _finish_java_crash,
        "native-crash": _finish_native_crash,
        "anr": _finish_anr,
        "strictmode": _finish_strictmode,
        "leak": _finish_leak,
    }


def process_death(old_pids, new_pids, app_in_front, killed_by_stressor, crash_seen, time, activity) -> Optional[Detection]:
    """The app's process id went away while it was in front, with no crash line and no stressor to explain it."""
    gone = sorted(set(old_pids) - set(new_pids))
    if not gone or not app_in_front or killed_by_stressor or crash_seen:
        return None
    now = ", ".join(str(pid) for pid in sorted(new_pids)) or "none"
    return Detection("process-death", "process-death|%s" % activity, activity, [], time, gone[0],
                     "process %d ended without a crash line; process ids now: %s" % (gone[0], now))


def escaped(setting, before, after, time) -> Optional[Detection]:
    """A guarded setting changed that Strata did not change (FR-S8 c)."""
    if before == after:
        return None
    return Detection("input-escaped", "input-escaped|%s" % setting, setting, [], time, None,
                     "%s was %s and is now %s; Strata put it back" % (setting, before, after))


class LeakWait:
    """At the end of a run: keep waiting while a LeakCanary analysis runs, but not past the limit."""

    def __init__(self, clock, limit_s):
        self._clock = clock
        self._limit = limit_s
        self._started = clock()
        self.timed_out = False

    def waiting(self, analysis_running) -> bool:
        if not analysis_running:
            return False
        if self._clock() - self._started >= self._limit:
            self.timed_out = True
            return False
        return True
