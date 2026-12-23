"""One line of `logcat -v threadtime`, parsed once: everything that looks at the log takes a `Line`."""
import functools
import re
from typing import NamedTuple, Optional

# February is counted as 29 days: the log has no year, so a leap year is assumed
_DAYS_BEFORE = (0, 31, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335)
YEAR_S = 366 * 86400.0

_THREADTIME = re.compile(
    r"^(?P<time>\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\s+(?P<pid>\d+)\s+(?P<tid>\d+)\s+(?P<level>[VDIWEF])\s+"
    r"(?P<tag>[^:]+?)\s*:\s?(?P<msg>.*)$")
_TIME = re.compile(r"^(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)\.(\d+)$")


class Line(NamedTuple):
    time: str    # as the log writes it: MM-DD HH:MM:SS.mmm
    pid: int
    tid: int
    level: str
    tag: str
    msg: str
    text: str    # the whole line
    at: float    # `seconds(time)`


def parse(text) -> Optional[Line]:
    """The line, or None for any other text. A `Line` comes back as it is."""
    if isinstance(text, Line):
        return text
    found = _THREADTIME.match(text)
    if not found:
        return None
    time, pid, tid, level, tag, msg = found.groups()
    return Line(time, int(pid), int(tid), level, tag, msg, text, seconds(time))


@functools.lru_cache(maxsize=256)
def seconds(time) -> float:
    """Seconds since 1 January of an unknown year. Compare two of them with `elapsed`, not by subtraction."""
    found = _TIME.match(time)
    if not found:
        return 0.0
    month, day, hour, minute, second, fraction = found.groups()
    days = _DAYS_BEFORE[min(max(int(month), 1), 12) - 1] + int(day)
    return ((days * 24 + int(hour)) * 60 + int(minute)) * 60 + int(second) + int(fraction) / 10 ** len(fraction)


def elapsed(since: float, now: float) -> float:
    """Seconds from one `seconds()` value to a later one; a log that passes 31 December goes on in January."""
    delta = now - since
    return delta + YEAR_S if delta < -YEAR_S / 2 else delta


CLOCK_COMMAND = "date '+%m-%d %H:%M:%S.%N'"  # the device's clock in the log's form; %N is nanoseconds
_CLOCK = re.compile(r"^([0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]*|%N))?$")  # %N or nothing after the dot: a `date` that cannot print fractions


class Clock(NamedTuple):
    second: str      # MM-DD HH:MM:SS
    fraction: str    # three digits, or "" when this device's `date` prints none

    @property
    def start(self) -> str:
        """The earliest time it can be: the start of the second when there is no fraction."""
        return "%s.%s" % (self.second, self.fraction or "000")

    @property
    def end(self) -> str:
        """The latest time it can be."""
        return "%s.%s" % (self.second, self.fraction or "999")


def read_clock(device) -> Optional[Clock]:
    """The device's clock now, or None when it cannot be read."""
    try:
        found = _CLOCK.match(str(device.shell(CLOCK_COMMAND)).strip())
    except Exception:  # best effort: what needs the time says what it does without it
        return None
    if not found:
        return None
    digits = found.group(2) or ""
    return Clock(found.group(1), (digits + "000")[:3] if digits.isdigit() else "")
