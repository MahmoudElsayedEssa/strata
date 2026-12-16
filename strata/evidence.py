"""Evidence for a finding: the last screenshot before it, the UI tree, the app's log (FR-E1 to E3, FR-S7, FR-S12).

Nothing here reads the device on its own. `boundary()` takes one raw screenshot at a burst boundary and holds
the last two in memory; a screenshot reaches the disk only through `capture_for()` for a finding or an aborted
test (FR-S12 a). A screen on the profile's no-capture list is never photographed (b), captures turned off take
none at all (c), and a flat black screenshot (a `FLAG_SECURE` screen) is recorded as blocked, with no image.
Times are device times as the log writes them (`MM-DD HH:MM:SS.mmm`).

Order for the engine at a burst boundary: drain the log stream into `add_log` first, then call `boundary(...)`.
A screenshot is "before" a finding only when its time is earlier than the finding's. `boundary()` therefore
stamps the picture with the device clock read right after the screencap (an upper bound of when it was taken); a
crash line still in flight can carry a time before that stamp, and then the picture is not offered as "before"
it. The time of the last log line read is only a fallback for a clock that cannot be read (a lower bound, so a
picture taken after a late crash line may then be offered for it). Take evidence only for a new finding
(`Findings.is_new`).
"""
import os
import re
import struct
import zlib
from collections import deque
from dataclasses import dataclass
from typing import Optional

from .captures import WITHHELD, make_private_folder
from .detectors import elapsed, parse_line, seconds
from .screens import top_activity

SCREENCAP = "screencap"
DATE_COMMAND = "date '+%m-%d %H:%M:%S.%N'"  # the device clock in the log's time format (toybox date; %N is nanoseconds)
_CLOCK = re.compile(r"^([0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]*|%N))?$")  # %N or nothing after the dot: a date that cannot print fractions
WHOLE_SECONDS = "device clock has whole seconds only"
HELD_SHOTS = 2
LOG_BEFORE_S = 30.0
LOG_AFTER_S = 5.0
LOG_KEEP_S = 120.0
LOG_MAX_LINES = 20000
LOG_WINDOW_MAX = 300  # lines in one finding's log window; the ones nearest the finding stay
BLOCKED = "screenshot blocked"
OFF_REASON = "captures were turned off for this run (--no-captures)"
_PIXEL_FORMATS = (1, 2)  # RGBA_8888, RGBX_8888
_HEADERS = (12, 16)  # width, height, format; newer Android adds a colour-space field
_LIMIT = 20000


@dataclass
class Shot:
    activity: Optional[str]
    screen_id: Optional[str]
    time: Optional[str]
    state: str  # kept | withheld | blocked | off
    reason: str = ""
    width: int = 0
    height: int = 0
    pixels: Optional[bytes] = None


def parse_screencap(data):
    """(width, height, RGBA pixels) from raw `screencap` output; ValueError when it is not one."""
    if len(data) < 12:
        raise ValueError("screencap output is too short")
    width, height, pixel_format = struct.unpack("<III", data[:12])
    if not (0 < width <= _LIMIT and 0 < height <= _LIMIT):
        raise ValueError("screencap header gives a size of %dx%d" % (width, height))
    if pixel_format not in _PIXEL_FORMATS:
        raise ValueError("screencap pixel format %d is not read" % pixel_format)
    header = len(data) - width * height * 4
    if header not in _HEADERS:
        raise ValueError("screencap output has %d bytes, not %dx%d pixels" % (len(data), width, height))
    return width, height, bytes(data[header:])


def is_black(pixels):
    """True when every pixel is black; the alpha byte is not looked at."""
    return not (pixels[0::4].strip(b"\x00") or pixels[1::4].strip(b"\x00") or pixels[2::4].strip(b"\x00"))


def _chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def png_bytes(width, height, pixels):
    """A PNG (8-bit RGB) from RGBA pixels, with `zlib` and `struct` only."""
    flat = bytearray(width * height * 3)
    flat[0::3], flat[1::3], flat[2::3] = pixels[0::4], pixels[1::4], pixels[2::4]
    stride = width * 3
    rows = b"".join(b"\x00" + bytes(flat[i * stride:(i + 1) * stride]) for i in range(height))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows, 6)) + _chunk(b"IEND", b""))


def _write_private(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)


def _offset(shot_time, finding_time):
    if not shot_time or not finding_time:
        return None
    return round(elapsed(seconds(shot_time), seconds(finding_time)), 1)


class Evidence:
    """The evidence of one test. `folder` is the test's folder (`.../tests/<tN>`)."""

    def __init__(self, device, policy, folder, keeper=None, ui_dump=None):
        self.device = device
        self.policy = policy
        self.folder = folder
        self.keeper = keeper
        self._ui_dump = ui_dump
        self._shots = deque(maxlen=HELD_SHOTS)
        self._log = deque()
        self._last_time = None  # the time of the last log line held in `add_log`
        self.notes = []  # what the lead should say about the evidence of this test, each once

    @property
    def held(self):
        return list(self._shots)

    def boundary(self, activity, screen_id=None, time=None):
        """One raw screenshot at a burst boundary, unless the screen or the run forbids it.

        Call it after every log line already read went through `add_log`. Without `time`, the picture is stamped
        with the device clock read right after the screencap (so the stamp is not before the picture was taken);
        when the clock cannot be read the time of the last log line is used, and None when none was read.
        A picture that is withheld or not taken is stamped the same way (a stamp from the last log line alone is a
        lower bound: a crash line still in flight could be older than the shot). A `time`
        you pass is used as it is: it must have been read after the picture, never the time of a line already read.
        After the picture the screen in front is read once more: a no-capture screen (or an unreadable one while
        screens are listed) that came up meanwhile makes the picture `withheld` and its pixels are dropped.
        """
        if self.policy.captures_off:
            shot = Shot(activity, screen_id, time or self._last_time, "off", OFF_REASON)
        elif not self.policy.may_take(activity, screen_id):
            shot = Shot(activity, screen_id, time or self._clock() or self._last_time, "withheld", WITHHELD)
        else:
            shot = self._take(activity, screen_id, time)
        self._shots.append(shot)
        return shot

    def _clock(self):
        """The device time now as `MM-DD HH:MM:SS.mmm`; None when it cannot be read. Whole seconds mean the end of it."""
        try:
            found = _CLOCK.match(str(self.device.shell(DATE_COMMAND)).strip())
        except Exception:  # best effort
            return None
        if not found:
            return None
        fraction = found.group(2)
        if not fraction or fraction == "%N":  # no fraction digits: the picture was taken within that second
            fraction = "999"
            if WHOLE_SECONDS not in self.notes:
                self.notes.append(WHOLE_SECONDS)
        return "%s.%s" % (found.group(1), (fraction + "000")[:3])

    def _take(self, activity, screen_id, time):
        try:
            width, height, pixels = parse_screencap(self.device.exec_out(SCREENCAP))
        except Exception as problem:  # best effort: a missing picture never stops the run
            return Shot(activity, screen_id, time or self._clock() or self._last_time, "withheld",
                        "screenshot not taken: %s" % problem)
        time = time or self._clock() or self._last_time
        if not self._front_allowed():
            return Shot(activity, screen_id, time, "withheld", WITHHELD)
        if is_black(pixels):
            return Shot(activity, screen_id, time, "blocked", BLOCKED)
        return Shot(activity, screen_id, time, "kept", "", width, height, pixels)

    def _before(self, time):
        """The last held screenshot taken before `time` (the last one when a time is not known)."""
        if time is None:
            return self._shots[-1] if self._shots else None
        found = None
        for shot in self._shots:
            if shot.time is None or elapsed(seconds(shot.time), seconds(time)) > 0:
                found = shot
        return found

    def capture_for(self, name, outcome, time=None):
        """What evidence says about the picture: `{state, reason, offsetS, screen, file}`.

        The image is written to `evidence/<name>.png` only when it is kept and `outcome` is `finding` or `aborted`.
        """
        shot = self._before(time)
        if self.policy.captures_off:
            return _capture("off", OFF_REASON, None, shot, time)
        if shot is None:
            return _capture("withheld", "no screenshot was taken before this", None, None, time)
        if shot.state != "kept":
            return _capture(shot.state, shot.reason, None, shot, time)
        if not self.policy.keep(outcome):
            return _capture("withheld", "captures are kept only for a finding or an aborted test", None, shot, time)
        relative = "evidence/%s.png" % name
        try:
            make_private_folder(os.path.join(self.folder, "evidence"))
            _write_private(os.path.join(self.folder, relative), png_bytes(shot.width, shot.height, shot.pixels))
        except OSError as problem:
            return _capture("withheld", "screenshot not written: %s" % problem, None, shot, time)
        return _capture("kept", "", relative, shot, time)

    def _front_allowed(self):
        """False when the activity in front now is on the no-capture list or cannot be read while a list exists."""
        try:
            activity = top_activity(self.device)
        except Exception:  # best effort: an unreadable front is treated as unknown
            activity = None
        return self.policy.may_take(activity, None)

    def ui_dump_after_finding(self, name, activity, screen_id=None):
        """The UI tree, taken only now that a finding exists and only where a capture is allowed (FR-E2, FR-S12).

        The front is read before the dump and again after it (the dump takes a second or more); a no-capture or
        unknown screen at either read gives `withheld` and nothing is written.
        """
        if self.policy.captures_off:
            return {"state": "off", "reason": OFF_REASON, "file": None}
        if self._ui_dump is None or not self.policy.may_take(activity, screen_id):
            reason = WITHHELD if self._ui_dump is not None else "no UI dump is wired"
            return {"state": "withheld", "reason": reason, "file": None}
        try:
            if not self._front_allowed():
                return {"state": "withheld", "reason": WITHHELD, "file": None}
            text = self._ui_dump()
            if not self._front_allowed():
                return {"state": "withheld", "reason": WITHHELD, "file": None}
            relative = "evidence/%s.ui.xml" % name
            make_private_folder(os.path.join(self.folder, "evidence"))
            _write_private(os.path.join(self.folder, relative), (text or "").encode("utf-8"))
        except Exception as problem:  # best effort
            return {"state": "withheld", "reason": "UI dump not taken: %s" % problem, "file": None}
        return {"state": "kept", "reason": "", "file": relative}

    def add_log(self, line):
        """Offer one raw log line; only what the keeper allows is held, redacted, for the log window.

        Returns the text stored for the line (several lines joined by a newline) or "" when nothing was kept.
        This is the only caller of `keeper.store` per line: a second one would break the keeper's HTTP state.
        """
        if self.keeper is None:
            return ""
        parsed = parse_line(line)
        stored = self.keeper.store(line) if parsed else None
        if not stored:
            return ""
        self._last_time = parsed.time
        at = seconds(parsed.time)
        for text in stored.split("\n"):
            self._log.append((at, text))
        while self._log and (len(self._log) > LOG_MAX_LINES or elapsed(self._log[0][0], at) > LOG_KEEP_S):
            self._log.popleft()
        return stored

    def _window(self, time):
        center = seconds(time)
        return center, [(at, text) for at, text in self._log if -LOG_AFTER_S <= elapsed(at, center) <= LOG_BEFORE_S]

    def log_window(self, time):
        """The stored lines from 30 s before `time` to 5 s after it (FR-E1), every entry a real log line.

        At most `LOG_WINDOW_MAX` lines: when the window holds more, the ones nearest `time` stay, in order.
        `log_omitted(time)` says how many were left out; store it as `evidence.logOmitted`.
        """
        center, window = self._window(time)
        if len(window) <= LOG_WINDOW_MAX:
            return [text for _, text in window]
        nearest = sorted(range(len(window)), key=lambda i: abs(elapsed(window[i][0], center)))[:LOG_WINDOW_MAX]
        return [window[i][1] for i in sorted(nearest)]

    def log_omitted(self, time):
        """How many lines of the window around `time` `log_window` leaves out (0 when it fits)."""
        return max(0, len(self._window(time)[1]) - LOG_WINDOW_MAX)

    def end_test(self):
        """A test is over: nothing held in memory is kept (FR-S12 a)."""
        self._shots.clear()
        self._log.clear()


def _capture(state, reason, file, shot, time):
    return {"state": state, "reason": reason, "offsetS": _offset(shot.time if shot else None, time),
            "screen": shot.activity if shot else None, "file": file}
