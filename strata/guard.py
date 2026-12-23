"""Input guard: notice a setting Monkey or the app changed behind our back, put it back, report it (FR-S8 c, FR-DT8).

One device call reads the notification shade closed and seven settings. A put-back restores the device's own earlier
value, so it needs no journal entry; the escape is still reported.
"""
import re
import time

from strata.adb import DeviceError

SETTLE_S = 1.0  # svc and airplane-mode answer before the radio has changed; read back only after this long
AIRPLANE = "global airplane_mode_on"
RADIOS = ("global wifi_on", "global mobile_data", "global bluetooth_on")
SLOW = (AIRPLANE, "global zen_mode") + RADIOS  # the others are written by `settings put` before it answers
ZEN_MODES = {"0": "off", "1": "priority", "2": "none", "3": "alarms"}  # `cmd notification set_dnd <mode>`
SEPARATOR = "---strata---"
GUARD_SETTINGS = ("global wifi_on", "global mobile_data", "global airplane_mode_on", "global bluetooth_on",
                  "system accelerometer_rotation", "system screen_brightness", "global zen_mode")

# Monkey turns auto-rotate on when it ends, whatever it was before: the Xiaomi's M1 run shows `input-escaped
# system accelerometer_rotation 0->1` in every burst (tests/fixtures/device/xiaomi-25080RABDG-api37/probe-results.json
# reads the setting as 1). Such a change is put back like any other but is not input, so it is not an escape.
MONKEY_LEAVES = {"system accelerometer_rotation": "1"}

_NUMBER = re.compile(r"-?\d+")


def guard_command() -> str:
    reads = "; ".join(f"settings get {name}" for name in GUARD_SETTINGS)
    return f"cmd statusbar collapse; echo {SEPARATOR}; {reads}"


def _values(text):
    """One value per setting, in order; None for a line that is missing."""
    after = (text or "").split(SEPARATOR, 1)[-1] if SEPARATOR in (text or "") else ""
    lines = after.replace("\r", "").split("\n")
    if lines and lines[0] == "":
        lines = lines[1:]
    lines = [line.strip() for line in lines[:len(GUARD_SETTINGS)]]
    return lines + [None] * (len(GUARD_SETTINGS) - len(lines))


def _put_back(name, baseline):
    on = baseline != "0"
    switch = "enable" if on else "disable"
    commands = {
        "global wifi_on": f"svc wifi {switch}",
        "global mobile_data": f"svc data {switch}",
        "global airplane_mode_on": f"cmd connectivity airplane-mode {'enable' if baseline == '1' else 'disable'}",
        "global bluetooth_on": f"svc bluetooth {switch}",
    }
    if name == "global zen_mode" and baseline in ZEN_MODES:
        return f"cmd notification set_dnd {ZEN_MODES[baseline]}"
    if name in commands:
        return commands[name]
    return f"settings put {name} {baseline}"


class Guard:
    def __init__(self, device, sleep=None):
        self.device = device
        self._sleep = sleep or time.sleep
        self._baseline = {}
        self._held = {}  # setting Strata gave up on -> the value it was left at
        self._notes = []
        self._noted = set()
        self._monkey_noted = False

    def baseline(self):
        """Read the settings once; a value that is not a number is not guarded (and gives a note)."""
        values = _values(self.device.shell(guard_command()))
        self._baseline = {}
        self._held = {}
        for name, value in zip(GUARD_SETTINGS, values):
            if value is not None and _NUMBER.fullmatch(value):
                self._baseline[name] = value
            elif name not in self._noted:
                self._noted.add(name)
                self._notes.append(f"{name} could not be read at the start (got {value or 'nothing'}), so it is not guarded.")

    rebaseline = baseline

    def take_notes(self):
        notes, self._notes = self._notes, []
        return notes

    def _judge(self, values, names):
        """Escapes `(name, baseline, value)` among `names` (guarded, in order) in one read, `values` by setting.

        A value at the baseline ends a hold; the value a hold was left at is not a change; anything else is an escape.
        """
        escapes = []
        for name in names:
            value = values.get(name)
            if value is None:
                continue
            if value == self._baseline[name]:
                self._held.pop(name, None)
            elif value != self._held.get(name):
                self._held.pop(name, None)
                escapes.append((name, self._baseline[name], value))
        return escapes

    def _put_back_and_read(self, changed):
        """Send the put-backs, wait, read once; the read-back values by setting, or None when it timed out."""
        for name, before, _ in changed:
            try:
                self.device.shell(_put_back(name, before))
            except DeviceError:
                self._notes.append(f"The put-back command for {name} did not answer in time.")
        if any(name in SLOW for name, _, _ in changed):
            self._sleep(SETTLE_S)
        try:
            return dict(zip(GUARD_SETTINGS, _values(self.device.shell(guard_command()))))
        except DeviceError:
            self._notes.append("The read-back after a put-back did not answer in time, so it is not known whether it took.")
            return None

    def _settle(self, done, again, reports):
        """Report each put-back `(name, before, after)`; one that is not confirmed is held at the value seen."""
        for name, before, after in done:
            seen = again.get(name) if again is not None else None
            took = seen == before
            reports.append((name, before, after, took))
            if took:
                continue
            if seen is not None and _NUMBER.fullmatch(seen):
                self._held[name] = seen
                self._notes.append(f"{name} could not be put back to {before} (read back {seen}); it is left as it is "
                                   f"and reported again only if it changes to another value.")
            else:
                self._held[name] = after
                self._notes.append(f"It is not known whether {name} was put back to {before}; it is reported again "
                                   f"only if it changes to another value than {after}.")

    def check(self):
        """Changed settings as `{"setting", "before", "after", "putBack"}`, in `GUARD_SETTINGS` order.

        `before` is the baseline, `after` the value that started the escape. An escape is reported once, at the check
        where it is seen; each is put back and read back once (after `SETTLE_S`). `putBack` True: the read-back showed
        the baseline (also when the command itself timed out). `putBack` False: not confirmed (read back another
        value, or unknown); the setting is then held: while it reads the held value `check` sends nothing, reports
        nothing and adds no note; when it reads the baseline the hold ends silently; any third value is a new escape.
        The baseline only changes in `baseline()`.

        Airplane mode goes first (it also switches Wi-Fi, mobile data and Bluetooth), then the other settings are read
        again and judged. While airplane mode is not confirmed back the radios are not judged and get no command.
        """
        values = dict(zip(GUARD_SETTINGS, _values(self.device.shell(guard_command()))))
        guarded = [name for name in GUARD_SETTINGS if name in self._baseline]
        airplane_back = AIRPLANE not in self._baseline or values[AIRPLANE] == self._baseline[AIRPLANE]
        changed = self._judge(values, [n for n in guarded if airplane_back or n not in RADIOS])
        if not changed:
            return []
        reports = []  # (name, before, after, putBack)
        airplane = [c for c in changed if c[0] == AIRPLANE]
        rest = [c for c in changed if c[0] != AIRPLANE]
        if airplane:
            again = self._put_back_and_read(airplane)
            if again is not None and again[AIRPLANE] == self._baseline[AIRPLANE]:
                rest = self._judge(again, [n for n in guarded if n != AIRPLANE])
            else:
                rest = [c for c in rest if c[0] not in RADIOS]
            self._settle(airplane, again, reports)
        if rest:
            self._settle(rest, self._put_back_and_read(rest), reports)
        order = {name: index for index, name in enumerate(GUARD_SETTINGS)}
        reports.sort(key=lambda report: order[report[0]])
        monkey = [r for r in reports if MONKEY_LEAVES.get(r[0]) == r[2]]
        if monkey and not self._monkey_noted:
            self._monkey_noted = True
            name, before = monkey[0][0], monkey[0][1]
            self._notes.append(f"Monkey turns auto-rotate on when it ends ({name} {MONKEY_LEAVES[name]}); Strata put it "
                               f"back to {before} at each burst boundary; this is not an input escape.")
        reports = [r for r in reports if r not in monkey]
        return [{"setting": name, "before": before, "after": after, "putBack": took}
                for name, before, after, took in reports]
