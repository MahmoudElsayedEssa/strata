"""Event lists for Monkey's script runner, the safe screen area, and the stressor draw (FR-I1 to I3, I7, S8, F3).

Everything here is a pure function of its inputs and a seed: the same seed gives the same list byte for byte.
"""
import hashlib
import random
import re
import string
from collections import namedtuple
from typing import Iterable, List, Optional, Tuple

from strata import recipes

Area = namedtuple("Area", "left top right bottom")

AREA_COMMAND = (
    "wm size; echo ---strata---; dumpsys window | grep -E "
    "'mCurrentRotation|InsetsSource.*(statusBars|navigationBars|systemGestures|mandatorySystemGestures)'"
)
HEADER = "type= raw events\ncount= 1\nspeed= 1.0\nstart data >>\n"
FALLBACK_NOTE = "edge zones not readable; fixed margins used"
SIZE_NOTE = "screen size not readable; 1080x1920 assumed"
DEFAULT_MARKER_EVERY = 10
HOLD_MS = 800
KINDS = ("tap", "doubleTap", "longPress", "scroll", "fling", "pinch", "back", "text")

_SIZE = re.compile(r"(\d+)x(\d+)")
_ROTATION = re.compile(r"mCurrentRotation=(ROTATION_)?(\d+)")
_INSET = re.compile(
    r"type=(?:statusBars|navigationBars|systemGestures|mandatorySystemGestures)\s+frame=\[(\d+),(\d+)\]\[(\d+),(\d+)\]"
    r"(?P<rest>.*)"
)
_SIDE_HINT = re.compile(r"sideHint=(\w+)")
_COSTS = {"Tap": 2, "PressAndHold": 3, "DispatchPress": 2, "RunCmd": 1, "UserWait": 1, "DispatchString": 1}
_NOT_INPUT = ("RunCmd", "UserWait")
_TEXT_CHARS = string.ascii_lowercase + string.digits


def burst_seed(test_seed: int, n: int) -> int:
    return int(hashlib.sha256(f"{test_seed}:{n}".encode()).hexdigest()[:8], 16)


def values_rng(test_seed: int, n: int) -> random.Random:
    return random.Random(f"{test_seed}:values:{n}")


def _size_from(text: str, label: str) -> Optional[Tuple[int, int]]:
    found = re.search(rf"{label} size:\s*{_SIZE.pattern}", text)
    return (int(found.group(1)), int(found.group(2))) if found else None


def _screen_size(text: str, facts) -> Tuple[int, int, str]:
    for size in (_size_from(text, "Override"), _size_from(text, "Physical")):
        if size:
            return size[0], size[1], ""
    found = _SIZE.fullmatch(facts.size or "")
    if found:
        return int(found.group(1)), int(found.group(2)), ""
    return 1080, 1920, SIZE_NOTE


def _turned(text: str) -> bool:
    found = _ROTATION.search(text)
    if not found:
        return False
    value = int(found.group(2))
    return value in (90, 270) if found.group(1) else value in (1, 3, 90, 270)


def _cut(area: Area, frame: Tuple[int, int, int, int], side: str) -> Area:
    """The area is inclusive: a bar's frame starts at its first pixel, so the area ends one pixel before it."""
    left, top, right, bottom = frame
    if side == "TOP":
        return area._replace(top=max(area.top, bottom))
    if side == "BOTTOM":
        return area._replace(bottom=min(area.bottom, top - 1))
    if side == "LEFT":
        return area._replace(left=max(area.left, right))
    if side == "RIGHT":
        return area._replace(right=min(area.right, left - 1))
    return area


def parse_area(text: str, facts) -> Tuple[Area, str]:
    width, height, note = _screen_size(text, facts)
    if _turned(text):
        width, height = height, width
    side, vertical = int(width * 0.06), int(height * 0.08)
    # The fixed margins always hold: some phones (a Xiaomi with gesture navigation) list only the top inset, and a swipe
    # from the bottom or a side edge then sends the phone home or Back, out of the app. A wider inset still wins.
    area = Area(side, vertical, width - 1 - side, height - 1 - vertical)
    cut = False
    for line in text.splitlines():
        inset = _INSET.search(line)
        hint = _SIDE_HINT.search(line)
        if not inset or not hint or "visible=false" in line:
            continue
        frame = tuple(int(inset.group(i)) for i in range(1, 5))
        area, cut = _cut(area, frame, hint.group(1)), True
    if cut:
        return area, note
    return area, (note + "; " if note else "") + FALLBACK_NOTE


def read_area(device, facts) -> Tuple[Area, str]:
    return parse_area(device.shell(AREA_COMMAND), facts)


def _weights(recipe: dict) -> List[Tuple[str, float]]:
    mix = recipe.get("mix") or {}
    if recipe.get("noTap") is True:
        scroll, back = mix.get("scroll", 0), mix.get("back", 0)
        return [("scroll", scroll), ("back", back)] if scroll > 0 or back > 0 else [("scroll", 90), ("back", 10)]
    weights = [(kind, mix.get(kind, 0)) for kind in KINDS if mix.get(kind, 0) > 0]
    return weights or [("scroll", 90), ("back", 10)]


def _choose(rng: random.Random, weights: List[Tuple[str, float]]) -> str:
    point = rng.random() * sum(weight for _, weight in weights)
    for kind, weight in weights:
        if point < weight:
            return kind
        point -= weight
    return weights[-1][0]


def _along(rng: random.Random, low: int, high: int, length: int) -> Tuple[int, int]:
    length = max(0, min(length, high - low))
    if rng.random() < 0.5:
        start = rng.randint(low + length, high)
        return start, start - length
    start = rng.randint(low, high - length)
    return start, start + length


def _point(rng: random.Random, area: Area) -> Tuple[int, int]:
    return rng.randint(area.left, area.right), rng.randint(area.top, area.bottom)


def _scroll(rng: random.Random, area: Area, middle: bool) -> List[str]:
    height = area.bottom - area.top
    shortest = -(-height * 4 // 10)
    y1, y2 = _along(rng, area.top, area.bottom, rng.randint(shortest, max(shortest, height * 8 // 10)))
    x = (area.left + area.right) // 2 if middle else rng.randint(area.left, area.right)
    return [f"Drag({x},{y1},{x},{y2},20)"]


def _fling(rng: random.Random, area: Area) -> List[str]:
    width, height = area.right - area.left, area.bottom - area.top
    shorter = min(width, height)
    shortest = max(1, -(-shorter // 10))
    length = rng.randint(shortest, max(shortest, shorter // 2))
    if rng.random() < 0.5:
        x1, x2 = _along(rng, area.left, area.right, length)
        y = rng.randint(area.top, area.bottom)
        return [f"Drag({x1},{y},{x2},{y},5)"]
    y1, y2 = _along(rng, area.top, area.bottom, length)
    x = rng.randint(area.left, area.right)
    return [f"Drag({x},{y1},{x},{y2},5)"]


def _pinch(rng: random.Random, area: Area) -> List[str]:
    half = max(2, min(area.right - area.left, area.bottom - area.top) // 2)
    near = rng.randint(1, max(1, half // 4))
    far = rng.randint(max(near + 1, half // 2), max(near + 1, half))
    start, end = (near, far) if rng.random() < 0.5 else (far, near)
    reach = min(max(start, end), (area.right - area.left) // 2)
    start, end = min(start, reach), min(end, reach)
    x = rng.randint(area.left + reach, area.right - reach)
    y = rng.randint(area.top, area.bottom)
    return [f"PinchZoom({x - start},{y},{x - end},{y},{x + start},{y},{x + end},{y},10)"]


def _text(rng: random.Random) -> List[str]:
    return ["DispatchString(" + "".join(rng.choice(_TEXT_CHARS) for _ in range(rng.randint(6, 12))) + ")"]


def _lines(rng: random.Random, kind: str, area: Area, no_tap: bool, room: int) -> List[str]:
    if kind == "scroll":
        return _scroll(rng, area, no_tap)
    if kind == "back":
        return ["DispatchPress(KEYCODE_BACK)"]
    if kind == "fling":
        return _fling(rng, area)
    if kind == "pinch":
        return _pinch(rng, area)
    if kind == "text":
        return _text(rng)
    x, y = _point(rng, area)
    if kind == "longPress":
        return [f"PressAndHold({x},{y},{HOLD_MS})"]
    return [f"Tap({x},{y})"] * (2 if kind == "doubleTap" and room >= 2 else 1)


def make_burst(seed: int, recipe: dict, area: Area, count: int, marker: str) -> str:
    rng = random.Random(seed)
    weights, no_tap = _weights(recipe), recipe.get("noTap") is True
    every = max(1, int(recipe.get("markerEvery") or DEFAULT_MARKER_EVERY))
    lines, sent = [], 0
    while sent < count:
        group = _lines(rng, _choose(rng, weights), area, no_tap, count - sent)
        # a marker never splits a group (a double tap's two taps stay ~300 ms apart); it carries the group's first number
        if any((sent + i) % every == 0 for i in range(len(group))):
            lines.append(f"RunCmd(log -t STRATA {marker}e{sent + 1})")
        lines.extend(group)
        sent += len(group)
    return as_script(lines)


def as_script(lines: Iterable[str]) -> str:
    """An event list Monkey's script runner reads."""
    return HEADER + "".join(f"{line}\n" for line in lines)


def _script_lines(script: str) -> List[str]:
    return script.split("start data >>\n", 1)[-1].splitlines()


def _kind(line: str) -> str:
    return line.split("(", 1)[0]


def _cost(line: str) -> int:
    kind = _kind(line)
    if kind == "Drag":
        return int(line[line.rindex(",") + 1 : line.rindex(")")]) + 2
    if kind == "PinchZoom":
        return int(line[line.rindex(",") + 1 : line.rindex(")")]) + 4
    return _COSTS.get(kind, 1)


STEP_EVENTS = 20
# The last line of an aimed step ended by `tapsPerStep` (D19). It is for the file, where a replay finds the steps again; it
# is never sent: Monkey would start a process for it and then wait as long as after a tap.
STEP_MARK = "RunCmd(log -t STRATA_STEP end)"
BACK_LINE = "DispatchPress(KEYCODE_BACK)"


def split_steps(script: str) -> List[str]:
    """Split a burst into steps of at most STEP_EVENTS input events; a step ends after a Back. Each step has the header.

    Markers and waits stay with the event after them; lines after the last event join the last step. A step mark
    (`STEP_MARK`) ends the step it follows (an aimed burst made with `tapsPerStep`).
    """
    lines = _script_lines(script)
    steps, current, pending, held = [], [], [], 0
    for i, line in enumerate(lines):
        if line == STEP_MARK:
            if held or current:
                current.extend(pending)
                current.append(line)
                steps.append(current)
                current, pending, held = [], [], 0
            elif steps and not pending:  # the step was closed already (20 events, a Back): the mark ends it
                steps[-1].append(line)
            else:
                pending.append(line)
            continue
        if _kind(line) in _NOT_INPUT:
            pending.append(line)
            continue
        double = line.startswith("Tap(") and lines[i + 1 : i + 2] == [line]  # a double tap: two equal taps, never cut between
        if double and held == STEP_EVENTS - 1:
            steps.append(current)
            current, held = [], 0
        current.extend(pending)
        current.append(line)
        pending, held = [], held + 1
        if held >= STEP_EVENTS or (line == BACK_LINE):
            steps.append(current)
            current, held = [], 0
    current.extend(pending)
    if current:
        if steps and not held:
            steps[-1].extend(current)
        else:
            steps.append(current)
    return [as_script(lines) for lines in steps]


def ends_with_back(step: str) -> bool:
    """True when the last input event of a step is Back (markers and waits after it do not count)."""
    last = [line for line in _script_lines(step) if _kind(line) not in _NOT_INPUT][-1:]
    return last == [BACK_LINE]


def drop_last_back(step: str) -> str:
    """The step without its last input event, which must be a Back; every other line stays."""
    lines = _script_lines(step)
    for i in range(len(lines) - 1, -1, -1):
        if _kind(lines[i]) not in _NOT_INPUT:
            del lines[i]
            break
    return as_script(lines)


def count_events(script: str) -> int:
    return sum(1 for line in _script_lines(script) if _kind(line) not in _NOT_INPUT)


def position(script: str, injected: int) -> int:
    """How many input events Monkey had begun when it had injected `injected` events (markers and waits cost but do not count)."""
    spent = begun = 0
    for line in _script_lines(script):
        if spent >= injected:
            break
        begun += _kind(line) not in _NOT_INPUT
        spent += _cost(line)
    return begun


TAP_KINDS = ("tap", "doubleTap", "longPress")


def holds_tap(plan) -> bool:
    """True when a planned step has a tap, a double tap or a press and hold: the kinds that need a target."""
    return any(group[0] in TAP_KINDS for group in plan)


class AimedBurst:
    """A burst made one step at a time, so that each tap can take the centre of an element of the screen of its step (D4).

    `plan()` draws the kinds of the next step (one rng draw per group, as `make_burst`); `build(plan, targets)` draws the
    points and returns the step text and how many places were left out (a tap with no target is left out, never put at a
    random point: G5). `text` is the whole burst so far; its steps split back as `split_steps` splits them, unless
    a left-out tap changed a step's size (then a replay may cut the steps differently; the same events are sent).
    """

    def __init__(self, seed: int, recipe: dict, area: Area, count: int, marker: str):
        self.rng = random.Random(seed)
        self.weights, self.no_tap = _weights(recipe), recipe.get("noTap") is True
        self.every = max(1, int(recipe.get("markerEvery") or DEFAULT_MARKER_EVERY))
        self.cap = recipes.taps_per_step(recipe)  # tap groups per step, or None
        self.area, self.count, self.marker = area, count, marker
        self.placed = 0        # places planned so far
        self.text = HEADER
        self._carry = None     # the group the last step had no place for: it begins the next one

    def plan(self):
        """The groups `(kind, room, place, size)` of the next step; empty when the burst is complete. A step looks at the screen
        once, before it begins, so a tap never follows a scroll, a pinch or typed text in it: it begins a step of its own."""
        step, held, taps = [], 0, 0
        while self._carry is not None or self.placed < self.count:
            if self._carry is not None:
                group, self._carry = self._carry, None
            else:
                room = self.count - self.placed
                kind = _choose(self.rng, self.weights)
                group = (kind, room, self.placed, 2 if kind == "doubleTap" and room >= 2 else 1)
                self.placed += group[3]
            moved = group[0] in TAP_KINDS and any(kind not in TAP_KINDS for kind, *_ in step)
            if moved or (group[3] == 2 and held == STEP_EVENTS - 1):  # two taps are never cut apart (as in `split_steps`)
                self._carry = group
                break
            step.append(group)
            held += group[3]
            taps += group[0] in TAP_KINDS
            if held >= STEP_EVENTS or group[0] == "back" or (self.cap and taps >= self.cap):
                break
        return step

    def build(self, plan, targets, instead=None):
        """`(step text, places left out)`; `targets` is a list of objects with a `centre` (or None when the step needs none).
        `instead` is a line to send in the place of a tap."""
        lines, left = [], 0
        for kind, room, place, size in plan:
            if kind in TAP_KINDS and instead is not None:
                group = [instead]
            elif kind in TAP_KINDS:
                if not targets:
                    left += size
                    continue
                x, y = self.rng.choice(targets).centre
                group = [f"PressAndHold({x},{y},{HOLD_MS})"] if kind == "longPress" else [f"Tap({x},{y})"] * size
            else:
                group = _lines(self.rng, kind, self.area, self.no_tap, room)
            last = (lines or self.text.splitlines()[-1:] or [""])[-1]
            # two groups at one centre must not touch: `split_steps` would read the first as a double tap
            if any((place + i) % self.every == 0 for i in range(len(group))) or (group[0].startswith("Tap(") and group[0] == last):
                lines.append(f"RunCmd(log -t STRATA {self.marker}e{place + 1})")
            lines.extend(group)
        if lines and (self._carry is not None or (self.cap and sum(1 for g in plan if g[0] in TAP_KINDS) >= self.cap)):
            lines.append(STEP_MARK)  # the step ended before it was full: a replay cuts the file the same way
        body = "".join(f"{line}\n" for line in lines)
        self.text += body
        return HEADER + body, left


def scroll_on(area: Area, down: bool) -> str:
    """The line that scrolls a list about half a screen further, `down` or back up."""
    left, top, right, bottom = area.left, area.top, area.right, area.bottom
    low, high = top + (bottom - top) * 3 // 4, top + (bottom - top) // 4
    begin, end = (low, high) if down else (high, low)
    x = (left + right) // 2
    return f"Drag({x},{begin},{x},{end},20)"


def each_in_turn(recipe: dict, available: Iterable[str]) -> List[str]:
    """The stressors of a recipe that applies each of them once, in its order: one between two bursts. `[]` for any other recipe."""
    if recipe.get("stressorOrder") != "each":
        return []
    available = set(available)
    return [name for name, chance in (recipe.get("stressors") or {}).items() if name in available and recipes.chance_above_zero(chance)]


def stressor_for(test_seed: int, n: int, recipe: dict, available: Iterable[str]) -> Optional[str]:
    if n <= 1:
        return None
    chances, available = recipe.get("stressors") or {}, set(available)
    if recipe.get("stressorOrder") == "each":
        turns = each_in_turn(recipe, available)
        return turns[n - 2] if n - 2 < len(turns) else None
    rng = random.Random(f"{test_seed}:stress:{n}")
    for name in sorted(chances):
        if rng.random() < chances[name] and name in available:
            return name
    return None
