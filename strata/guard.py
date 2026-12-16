"""Input guard: notice a setting Monkey or the app changed behind our back, put it back, report it (FR-S8 c, FR-DT8).

One device call reads the notification shade closed and seven settings. A put-back restores the device's own earlier
value, so it needs no journal entry; the escape is still reported.
"""
import re

SEPARATOR = "---strata---"
GUARD_SETTINGS = ("global wifi_on", "global mobile_data", "global airplane_mode_on", "global bluetooth_on",
                  "system accelerometer_rotation", "system screen_brightness", "global zen_mode")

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
        "global zen_mode": f"cmd notification set_dnd {'on' if on else 'off'}",
    }
    if name in commands:
        return commands[name]
    return f"settings put {name} {baseline}"


class Guard:
    def __init__(self, device):
        self.device = device
        self._baseline = {}
        self._notes = []
        self._noted = set()

    def baseline(self):
        """Read the settings once; a value that is not a number is not guarded (and gives a note)."""
        values = _values(self.device.shell(guard_command()))
        self._baseline = {}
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

    def check(self):
        """Changed settings as `{"setting", "before", "after", "putBack"}`; each is put back and read again once."""
        values = _values(self.device.shell(guard_command()))
        changed = [(name, self._baseline[name], value) for name, value in zip(GUARD_SETTINGS, values)
                   if name in self._baseline and value is not None and value != self._baseline[name]]
        if not changed:
            return []
        for name, before, _ in changed:
            self.device.shell(_put_back(name, before))
        again = dict(zip(GUARD_SETTINGS, _values(self.device.shell(guard_command()))))
        return [{"setting": name, "before": before, "after": after, "putBack": again.get(name) == before}
                for name, before, after in changed]
