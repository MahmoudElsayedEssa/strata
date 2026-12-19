"""Open a catalogue screen and say whether it opened (FR-SC3 to SC5, SC11).

The clock and the sleep are passed in. The device is read at most once per interval while waiting.
"""
import html
import re
from dataclasses import dataclass
from typing import Optional

FRONT_COMMAND = "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity:'"
FRONT_TASK_COMMAND = "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity:|\\* Hist'"
DUMP_FILE = "/data/local/tmp/strata-ui.xml"
DUMP_KEY = f"file:{DUMP_FILE}"
INTERVAL_S = 1.0
WITHHELD = "capture withheld"

_RECORD = re.compile(r"ActivityRecord\{\S+ u\d+ ([\w.$]+)/(\S+?) t-?\d+\}")
_TASK_RECORD = re.compile(r"ActivityRecord\{\S+ u\d+ ([\w.$]+)/(\S+?) t(-?\d+)\}")
_ATTRIBUTES = re.compile(r'\b(resource-id|text|content-desc)="([^"]*)"')


@dataclass
class Opened:
    state: str  # confirmed | unconfirmed | not-opened
    activity: Optional[str]
    reason: str
    launch_ms: Optional[int] = None


def _full(package, cls):
    """'.Cls' -> 'pkg.Cls'; 'pkg/.Cls' -> 'pkg.Cls'; 'pkg/pkg.Cls' -> 'pkg.Cls'; a full name stays."""
    if "/" in cls:
        package, cls = cls.split("/", 1)
    return package + cls if cls.startswith(".") else cls


def _front(device):
    """(package, full class) of the activity in front, or (None, None)."""
    found = _RECORD.search(device.shell(FRONT_COMMAND))
    if not found:
        return None, None
    return found.group(1), _full(found.group(1), found.group(2))


def front_task(device):
    """(package, full class, depth) of the resumed activity and the activities in its task; (None, None, 0) when unreadable.

    Depth counts every record of the resumed task; it assumes Strata's own `am start` made that task new.
    """
    lines = device.shell(FRONT_TASK_COMMAND).splitlines()
    resumed = None
    for marker in ("topResumedActivity=", "ResumedActivity:"):  # API 26 to 28 have no topResumedActivity
        for line in lines:
            if "Hist" not in line and marker in line:
                resumed = resumed or _TASK_RECORD.search(line)
        if resumed:
            break
    if not resumed:
        return None, None, 0
    task, depth = resumed.group(3), 0
    for line in lines:
        found = _TASK_RECORD.search(line) if "* Hist" in line else None
        if found and found.group(3) == task:
            depth += 1
    return resumed.group(1), _full(resumed.group(1), resumed.group(2)), depth


def top_activity(device) -> Optional[str]:
    return _front(device)[1]


def marker_seen(xml: str, marker) -> bool:
    """True when a resource id (as written, or its part after `:id/`) or a text of the marker is in the UI dump."""
    ids = list((marker or {}).get("ids") or [])
    texts = list((marker or {}).get("texts") or [])
    if not xml or not (ids or texts):
        return False
    for name, raw in _ATTRIBUTES.findall(xml):
        value = html.unescape(raw)
        if not value:
            continue
        if name == "resource-id" and any(value == i or value.endswith(":id/" + i) or value.endswith("/" + i) for i in ids):
            return True
        if name != "resource-id" and any(t in value for t in texts):
            return True
    return False


def _quote(value):
    value = str(value)
    if re.fullmatch(r"[\w.:/@%+=,-]+", value):
        return value
    return "'" + value.replace("'", "'\\''") + "'"


def _open_command(entry, package, profile, app):
    how = entry.get("open") or {}
    kind = how.get("kind", "app")
    if kind == "deeplink":
        url = how.get("url") or (profile.get("open") or {}).get("deeplink_template", "").replace("{id}", str(entry.get("id", "")))
        entry_activity = (profile.get("open") or {}).get("entry_activity", "")
        quoted = "'" + str(url).replace("'", "'\\''") + "'"
        return f"am start -W -n {package}/{entry_activity} -a android.intent.action.VIEW -d {quoted}"
    if kind == "activity":
        command = f"am start -W -n {package}/{how.get('activity', '')}"
        for key, value in (how.get("extras") or {}).items():
            command += f" --es {_quote(key)} {_quote(value)}"
        return command
    return app.launch_command


def _flags(entry):
    parts = [f"`{g['flag']}` is {'true' if g.get('default') else 'false'} by default" for g in entry.get("gatedBy") or []]
    return (" It is gated by " + ", ".join(parts) + ".") if parts else ""


def _read_dump(device, journal):
    # A file left by a crashed session goes first, so the journal's original state is always "absent".
    device.shell(f"rm -f {DUMP_FILE}")
    journal.change(DUMP_KEY, read=f"ls {DUMP_FILE} 2>/dev/null", apply=f"uiautomator dump {DUMP_FILE}",
                   restore=f"rm -f {DUMP_FILE}")
    try:
        return device.shell(f"cat {DUMP_FILE}")
    finally:
        # an old dump must never confirm a later screen; the journal entry stays the safety net
        device.shell(f"rm -f {DUMP_FILE}")


def check_marker(device, journal, entry, package, policy):
    """(seen, reason): is the marker of the catalogue entry on screen now (FR-I4).

    `seen` is None with `capture withheld` when the entry or the policy forbids a capture of the screen in front;
    otherwise one journaled dump is read and True or False is returned with an empty reason.
    """
    _, shown = _front(device)
    screen_id = entry.get("id")
    if entry.get("noCapture") or not policy.may_take(shown, screen_id):
        return None, f"{WITHHELD}: the screen in front is not captured, so its marker was not looked for."
    xml = _read_dump(device, journal)
    _, after = _front(device)
    if after != shown:
        if not policy.may_take(after, screen_id):
            return None, f"{WITHHELD}: the screen in front changed to one that is not captured."
        return False, ""
    return marker_seen(xml, entry.get("marker")), ""


def open_screen(device, entry, package, profile, app, journal, policy, clock, sleep, timeout=10) -> Opened:
    """Send the open command, wait up to `timeout` seconds for the screen, and say what happened."""
    started = clock()
    output = device.shell(_open_command(entry, package, profile, app))
    took = re.search(r"TotalTime:\s*(\d+)", output or "")
    launch_ms = int(took.group(1)) if took else None
    failed = re.search(r"^Error:.*$", output or "", re.MULTILINE) or re.search(r"^Error.*$", output or "", re.MULTILINE)
    if failed:
        return Opened("not-opened", None, f"The app could not start it: {failed.group(0).strip()}.{_flags(entry)}", launch_ms)

    expected = entry.get("expectedActivity")
    expected_full = _full(package, expected) if expected else None
    confirm = entry.get("confirm", "unconfirmed")
    marker = entry.get("marker") or {}
    screen_id = entry.get("id")
    shown, seen_activity, marker_missing = None, None, False
    while True:
        front_package, shown = _front(device)
        arrived = shown is not None and (shown == expected_full if expected_full else front_package == package)
        if arrived:
            seen_activity = shown
            if confirm == "activity" or (confirm == "unconfirmed" and (entry.get("open") or {}).get("kind") == "app"):
                return Opened("confirmed", shown, "", launch_ms)
            if confirm == "unconfirmed":
                return Opened("unconfirmed", shown, f"Opened, not confirmed: {shown} is in front, and it holds more than this screen.", launch_ms)
            if entry.get("noCapture") or not policy.may_take(shown, screen_id):
                return Opened("unconfirmed", shown, f"Opened, not confirmed: {WITHHELD} on this screen, so its marker was not looked for.", launch_ms)
            xml = _read_dump(device, journal)
            _, after = _front(device)
            if after != shown:
                xml = ""  # the dump may show another screen than the one that was checked
                if not policy.may_take(after, screen_id):
                    return Opened("unconfirmed", after, f"Opened, not confirmed: {WITHHELD}; the screen in front changed to one that is not captured.", launch_ms)
            elif marker_seen(xml, marker):
                return Opened("confirmed", shown, "", launch_ms)
            marker_missing = True
        if clock() - started + INTERVAL_S > timeout:
            break
        sleep(INTERVAL_S)
    waited = f"{timeout:g} s"
    if marker_missing:
        reason = f"The marker of the screen was not seen on {seen_activity} after {waited}."
    elif expected_full:
        reason = f"Expected {expected_full} in front after {waited}; the app showed {shown or 'no activity'}."
    else:
        reason = f"The app was not in front after {waited}; it showed {shown or 'no activity'}."
    return Opened("not-opened", shown, reason + _flags(entry), launch_ms)
