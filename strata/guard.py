"""Input guard: notice a setting Monkey or the app changed behind our back, put it back, report it (FR-S8 c, FR-DT8).

One device call reads the notification shade closed and seven settings. A put-back restores the device's own earlier
value, so it needs no journal entry; the escape is still reported.
"""
import re
import time

from strata.adb import DeviceTimeout

SETTLE_S = 1.0  # svc and airplane-mode answer before the radio has changed; read back only after this long
AIRPLANE = "global airplane_mode_on"
ZEN_MODES = {"0": "off", "1": "priority", "2": "none", "3": "alarms"}  # `cmd notification set_dnd <mode>`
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

    def _changed(self, values):
        return [(name, self._baseline[name], value) for name, value in zip(GUARD_SETTINGS, values)
                if name in self._baseline and value is not None and value != self._baseline[name]]

    def _put_back_and_read(self, changed):
        """Send the put-backs, wait, read once; `(read-back values by setting or None, names whose command timed out)`."""
        timed_out = set()
        for name, before, _ in changed:
            try:
                self.device.shell(_put_back(name, before))
            except DeviceTimeout:
                timed_out.add(name)
                self._notes.append(f"The put-back of {name} did not answer in time.")
        self._sleep(SETTLE_S)
        try:
            return dict(zip(GUARD_SETTINGS, _values(self.device.shell(guard_command())))), timed_out
        except DeviceTimeout:
            self._notes.append("The read-back after a put-back did not answer in time, so it is not known whether it took.")
            return None, timed_out

    def check(self):
        """Changed settings as `{"setting", "before", "after", "putBack"}`; each is put back and read again once.

        Airplane mode goes first (it also switches Wi-Fi and Bluetooth), then the others are read again. A put-back
        that does not take is reported once and the value seen then becomes the baseline (with a note), so it is
        neither sent nor reported at every boundary. The read-back can still be a false alarm on a slow radio.
        """
        values = _values(self.device.shell(guard_command()))
        changed = self._changed(values)
        if not changed:
            return []
        reports = []  # (name, before, after, putBack)

        def settle(done, again, timed_out):
            for name, before, after in done:
                took = again is not None and again.get(name) == before and name not in timed_out
                reports.append((name, before, after, took))
                if not took:
                    seen = again.get(name) if again else None
                    self._baseline[name] = seen if seen is not None and _NUMBER.fullmatch(seen) else after
                    self._notes.append(f"{name} could not be put back to {before}; {self._baseline[name]} is now the baseline.")

        airplane = [c for c in changed if c[0] == AIRPLANE]
        rest = [c for c in changed if c[0] != AIRPLANE]
        if airplane:
            again, timed_out = self._put_back_and_read(airplane)
            settle(airplane, again, timed_out)
            rest = self._changed([again.get(name) for name in GUARD_SETTINGS]) if again else []
            rest = [c for c in rest if c[0] != AIRPLANE]
        if rest:
            again, timed_out = self._put_back_and_read(rest)
            settle(rest, again, timed_out)
        order = {name: index for index, name in enumerate(GUARD_SETTINGS)}
        reports.sort(key=lambda report: order[report[0]])
        return [{"setting": name, "before": before, "after": after, "putBack": took}
                for name, before, after, took in reports]
