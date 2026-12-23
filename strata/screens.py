"""Open a catalogue screen and say whether it opened (FR-SC3 to SC5, SC11).

The clock and the sleep are passed in. The device is read at most once per interval while waiting.
"""
import html
import re
import shlex
from dataclasses import dataclass
from typing import Optional

from strata import activities
from strata.captures import WITHHELD
from strata.journal import DUMP_FILE

FRONT_COMMAND = "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity:'"
FRONT_TASK_COMMAND = "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity:|\\* Hist'"
# The file goes before the dump too: one that a stopped run left must never be read as the screen of now.
DUMP_COMMAND = (f"rm -f {DUMP_FILE}; uiautomator dump {DUMP_FILE} >/dev/null 2>&1; cat {DUMP_FILE} 2>/dev/null; "
                f"rm -f {DUMP_FILE}")
INTERVAL_S = 0.5
EXPORT_IT = ('. Android opens an activity from outside only when its manifest says android:exported="true": '
             "give this screen a deep link, or export it in the debug manifest")

_RECORD = re.compile(r"ActivityRecord\{\S+ u\d+ ([\w.$]+)/(\S+?) t-?\d+\}")
_TASK_RECORD = re.compile(r"ActivityRecord\{\S+ u\d+ ([\w.$]+)/(\S+?) t(-?\d+)\}")
_ATTRIBUTES = re.compile(r'\b(resource-id|text|content-desc)="([^"]*)"')


@dataclass
class Opened:
    state: str  # confirmed | unconfirmed | not-opened
    activity: Optional[str]
    reason: str
    launch_ms: Optional[int] = None


def _front(device):
    """(package, full class) of the activity in front, or (None, None)."""
    found = _RECORD.search(device.shell(FRONT_COMMAND))
    if not found:
        return None, None
    return found.group(1), activities.full(found.group(2), found.group(1))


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
    return resumed.group(1), activities.full(resumed.group(2), resumed.group(1)), depth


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


def back_command(entry, package, profile, app):
    """Brings the app back as it was left. Android starts nothing when the first intent of the task is this one: it only
    shows the task, as the list of recent apps does. The launcher's intent would put the app's start screen on top."""
    how = entry.get("open") or {}
    kind = how.get("kind", "app")
    if kind == "deeplink":
        url = how.get("url") or (profile.get("open") or {}).get("deeplink_template", "").replace("{id}", str(entry.get("id", "")))
        name = shlex.quote("%s/%s" % (package, (profile.get("open") or {}).get("entry_activity", "")))
        return f"am start -W -n {name} -a android.intent.action.VIEW -d {shlex.quote(str(url))}"
    if kind == "activity":
        command = "am start -W -n " + shlex.quote("%s/%s" % (package, how.get("activity", "")))
        for key, value in (how.get("extras") or {}).items():
            command += f" --es {shlex.quote(key)} {shlex.quote(value)}"
        return command
    return app.launch_command


def _open_command(entry, package, profile, app):
    """Opens the screen in a new task: over an old task that began with the same intent, Android would only show that one."""
    return back_command(entry, package, profile, app) + " --activity-clear-task"


def _flags(entry):
    parts = [f"`{g['flag']}` is {'true' if g.get('default') else 'false'} by default" for g in entry.get("gatedBy") or []]
    return (" It is gated by " + ", ".join(parts) + ".") if parts else ""


def read_dump(device) -> str:
    """The UI tree of the screen in front as XML, or "" when it could not be read."""
    return device.shell(DUMP_COMMAND)


def check_marker(device, entry, policy):
    """(seen, reason): is the marker of the catalogue entry on screen now (FR-I4).

    `seen` is None with `capture withheld` when the entry or the policy forbids a capture of the screen in front;
    otherwise one dump is read and True or False is returned with an empty reason.
    """
    _, shown = _front(device)
    screen_id = entry.get("id")
    if entry.get("noCapture") or not policy.may_take(shown, screen_id):
        return None, f"{WITHHELD}: the screen in front is not captured, so its marker was not looked for."
    xml = read_dump(device)
    _, after = _front(device)
    if after != shown:
        if not policy.may_take(after, screen_id):
            return None, f"{WITHHELD}: the screen in front changed to one that is not captured."
        return False, ""
    return marker_seen(xml, entry.get("marker")), ""


def _refused(output):
    """Why Android did not start the activity, or None: the line of `am start` that says so."""
    for pattern in (r"^Error:.*$", r"^Error.*$", r"^(?:Caused by: )?[\w.]+Exception: .*$"):
        found = re.search(pattern, output or "", re.MULTILINE)
        if found:
            said = found.group(0).strip()
            return said + EXPORT_IT if "not exported" in said else said
    return None


def open_screen(device, entry, package, profile, app, policy, clock, sleep, timeout=10) -> Opened:
    """Send the open command, wait up to `timeout` seconds for the screen, and say what happened."""
    started = clock()
    output = device.shell(_open_command(entry, package, profile, app) + " 2>&1")  # a refusal comes on the error output
    took = re.search(r"TotalTime:\s*(\d+)", output or "")
    launch_ms = int(took.group(1)) if took else None
    refused = _refused(output)
    if refused:
        return Opened("not-opened", None, f"The app could not start it: {refused}.{_flags(entry)}", launch_ms)

    expected = entry.get("expectedActivity")
    expected_full = activities.full(expected, package)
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
            xml = read_dump(device)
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
