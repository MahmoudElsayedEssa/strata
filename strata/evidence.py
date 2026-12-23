"""Evidence for a finding: the last screenshot before it, the UI tree, the app's log (FR-E1 to E3, FR-S7, FR-S12).

`boundary()` takes one raw screenshot at a burst boundary and holds the last two in memory; a screenshot reaches the disk
only through `capture_for()` for a finding or an aborted test (FR-S12 a). Another app in front is never photographed, nor
is a screen on the profile's no-capture list (b), captures turned off take none at all (c), and a flat black screenshot (a `FLAG_SECURE` screen) is
recorded as blocked, with no image. Times are device times as the log writes them (`MM-DD HH:MM:SS.mmm`).

A screenshot is "before" a finding only when its time is earlier than the finding's, so it is stamped with the device clock
read right after it was taken (an upper bound). The time of the last log line read is only a fallback for a clock that
cannot be read. Take evidence only for a new finding (`Findings.is_new`).

The app's log lines are held as they came, for two minutes, in memory. Only the window of a finding is made into text, and
that is where it is reduced and redacted: nothing else of the log is ever written.
"""
import os
import struct
import zlib
from collections import deque
from dataclasses import dataclass
from typing import Optional

from .captures import WITHHELD
from .files import make_private_folder, write_private
from .logline import elapsed, read_clock, seconds
from .redact import redact_tree
from .screens import _front

SCREENCAP = "screencap"
WHOLE_SECONDS = "device clock has whole seconds only"
HELD_SHOTS = 2
LOG_BEFORE_S = 30.0
LOG_AFTER_S = 5.0
LOG_KEEP_S = 120.0  # a finding is known when its lines end: later than the time it carries when the log is quiet
LOG_MAX_LINES = 20000
LOG_WINDOW_MAX = 300  # lines in one finding's log window; the ones nearest the finding stay
BLOCKED = "screenshot blocked"
NOT_THE_APP = "another app was in front"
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


def _offset(shot_time, finding_time):
    if not shot_time or not finding_time:
        return None
    return round(elapsed(seconds(shot_time), seconds(finding_time)), 1)


class Window:
    """The app's log around one finding, from 30 s before it to 5 s after it (FR-E1). It fills as the log goes on."""

    def __init__(self, time, held):
        self._center = seconds(time)
        self._lines = [line for line in held if -LOG_AFTER_S <= elapsed(line.at, self._center) <= LOG_BEFORE_S]
        self.complete = False

    def see(self, at, kept):
        """The log has come to `at`; `kept` are the lines of the app in this step. False once no more can belong to it."""
        after = elapsed(self._center, at)
        self.complete = after >= LOG_AFTER_S
        if after <= LOG_AFTER_S:
            self._lines.extend(kept)
        return after <= LOG_AFTER_S

    def read(self, text):
        """`(texts, how many were left out)`: at most `LOG_WINDOW_MAX`, the ones nearest the finding, in order."""
        lines, omitted = self._lines, max(0, len(self._lines) - LOG_WINDOW_MAX)
        if omitted:
            nearest = sorted(range(len(lines)), key=lambda i: abs(elapsed(lines[i].at, self._center)))[:LOG_WINDOW_MAX]
            lines = [lines[i] for i in sorted(nearest)]
        return [text(line) for line in lines], omitted


class Evidence:
    """The evidence of one test of the app `package`. `folder` is the test's folder (`.../tests/<tN>`)."""

    def __init__(self, device, package, policy, folder, keeper=None, ui_dump=None, patterns=()):
        self.device = device
        self.package = package
        self.policy = policy
        self.folder = folder
        self.keeper = keeper
        self._ui_dump = ui_dump
        self._patterns = tuple(patterns or ())  # the profile's own, for what is written
        self._shots = deque(maxlen=HELD_SHOTS)
        self._log = deque()
        self._windows = []      # the windows that are not complete yet
        self._last_time = None  # the time of the last line of the log
        self.notes = []  # what the report should say about the evidence of this test, each once

    @property
    def held(self):
        return list(self._shots)

    # -- the log ----------------------------------------------------------------------------------

    def see(self, line, own):
        """One line of the log, in order; `own` is whether it is the app's (`Keeper.owns`)."""
        kept = self.keeper.kept(line, own)
        self._last_time = line.time
        self._log.extend(kept)
        while self._log and (len(self._log) > LOG_MAX_LINES or elapsed(self._log[0].at, line.at) > LOG_KEEP_S):
            self._log.popleft()
        if self._windows:
            self._windows = [window for window in self._windows if window.see(line.at, kept)]

    def window(self, time):
        """The log around a finding at `time`; read it once it is `complete`, or when the test is over."""
        window = Window(time, self._log)
        self._windows.append(window)
        return window

    # -- pictures ---------------------------------------------------------------------------------

    def boundary(self, activity, screen_id=None, time=None, package=None):
        """One raw screenshot at a burst boundary, unless the screen or the run forbids it. `package` is whose `activity` it
        is, when that is known.

        Call it after every log line already read went through `see`. A `time` you pass must have been read after the
        picture; without one the device's clock is read (see the module). After the picture the screen in front is read
        once more: another app, a no-capture screen or one that cannot be read makes the picture `withheld` and its pixels
        are dropped.
        """
        if self.policy.captures_off:
            shot = Shot(activity, screen_id, time or self._last_time, "off", OFF_REASON)
        elif package not in (None, self.package):
            shot = Shot(activity, screen_id, time or self._clock() or self._last_time, "withheld", NOT_THE_APP)
        elif not self.policy.may_take(activity, screen_id):
            shot = Shot(activity, screen_id, time or self._clock() or self._last_time, "withheld", WITHHELD)
        else:
            shot = self._take(activity, screen_id, time)
        self._shots.append(shot)
        return shot

    def _clock(self):
        """The latest the device's time can be now; None when it cannot be read."""
        clock = read_clock(self.device)
        if clock is not None and not clock.fraction and WHOLE_SECONDS not in self.notes:
            self.notes.append(WHOLE_SECONDS)
        return clock.end if clock is not None else None

    def _take(self, activity, screen_id, time):
        try:
            width, height, pixels = parse_screencap(self.device.exec_out(SCREENCAP))
        except Exception as problem:  # best effort: a missing picture never stops the run
            return Shot(activity, screen_id, time or self._clock() or self._last_time, "withheld",
                        "screenshot not taken: %s" % problem)
        time = time or self._clock() or self._last_time
        why_not = self._why_not_shown()
        if why_not:
            return Shot(activity, screen_id, time, "withheld", why_not)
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
            write_private(os.path.join(self.folder, relative), png_bytes(shot.width, shot.height, shot.pixels))
        except OSError as problem:
            return _capture("withheld", "screenshot not written: %s" % problem, None, shot, time)
        return _capture("kept", "", relative, shot, time)

    def _why_not_shown(self):
        """Why the screen in front now may not be in the evidence, or "". A front that cannot be read may be anybody's."""
        try:
            package, activity = _front(self.device)
        except Exception:
            package, activity = None, None
        if package is not None and package != self.package:
            return NOT_THE_APP
        return "" if package is not None and self.policy.may_take(activity, None) else WITHHELD

    def ui_dump_after_finding(self, name, activity, screen_id=None):
        """The UI tree, taken only now that a finding exists and only where a capture is allowed (FR-E2, FR-S12).

        The front is read before the dump and again after it (the dump takes a second or more); another app, a no-capture
        screen or an unknown one at either read gives `withheld` and nothing is written.
        """
        if self.policy.captures_off:
            return {"state": "off", "reason": OFF_REASON, "file": None}
        if self._ui_dump is None or not self.policy.may_take(activity, screen_id):
            reason = WITHHELD if self._ui_dump is not None else "no UI dump is wired"
            return {"state": "withheld", "reason": reason, "file": None}
        try:
            why_not = self._why_not_shown()
            text = self._ui_dump() if not why_not else None
            why_not = why_not or self._why_not_shown()
            if why_not:
                return {"state": "withheld", "reason": why_not, "file": None}
            tree = redact_tree(text, self._patterns)
            if tree is None:
                return {"state": "withheld", "reason": "UI dump not kept: it is not a tree that can be read, so not redacted",
                        "file": None}
            relative = "evidence/%s.ui.xml" % name
            make_private_folder(os.path.join(self.folder, "evidence"))
            write_private(os.path.join(self.folder, relative), tree)
        except Exception as problem:  # best effort
            return {"state": "withheld", "reason": "UI dump not taken: %s" % problem, "file": None}
        return {"state": "kept", "reason": "", "file": relative}

    def end_test(self):
        """A test is over: nothing held in memory is kept (FR-S12 a)."""
        self._shots.clear()
        self._log.clear()
        self._windows = []


def _capture(state, reason, file, shot, time):
    return {"state": state, "reason": reason, "offsetS": _offset(shot.time if shot else None, time),
            "screen": shot.activity if shot else None, "file": file}
