"""Stressors that act on the app, the network and its permissions (FR-ST3 to ST5, ST9, ST10, S6, S11).

`strata.stressors` lists them with the rest and says what an entry holds. `apply` never raises for a device problem: it answers
effect "failed" with the error in detail (FR-K3).
Every device change that must be put back goes through the journal (FR-S4).
"""
import re
from typing import List, Optional

from strata import screens
from strata.journal import read_until

SETTLE_S = 1.0
DEFAULT_WAIT_S = 5
START_TRIES = 5  # seconds an app has to come up again

NETWORK_COMMAND = "dumpsys connectivity | grep -m1 -E 'Active default network'"
# REVOKE_WHEN_REQUESTED: Android granted it by itself to an app that has not asked yet, and `pm revoke` does not take it away
SKIPPED_FLAGS = ("ONE_TIME", "POLICY_FIXED", "SYSTEM_FIXED", "REVOKE_WHEN_REQUESTED")
RESTORED_FLAGS = (("USER_SET", "user-set"), ("USER_FIXED", "user-fixed"))
HOME = "input keyevent KEYCODE_HOME"

_PERMISSION = re.compile(r"^\s*([\w.]+): granted=(true|false), flags=\[([^\]]*)\]")
_NETWORK = re.compile(r"Active default network:\s*(\S+)")
# radio -> (journal and read key, setting, turn off, turn on)
_RADIOS = {
    "wifi": ("settings global wifi_on", "global wifi_on", "svc wifi disable", "svc wifi enable"),
    "data": ("settings global mobile_data", "global mobile_data", "svc data disable", "svc data enable"),
}


def _result(name, label, values, effect, detail="", reopen=False, killed=False) -> dict:
    return {"name": name, "label": label, "values": values, "effect": effect, "detail": detail,
            "reopen": reopen, "killed": killed}


def _guarded(name, label):
    """apply() wrapper: a device problem becomes a failed result, never an exception."""
    def wrap(function):
        def apply(session, values):
            try:
                return function(session, dict(values or {}))
            except Exception as error:  # FR-K3: one failure never stops the plan
                return _result(name, label, dict(values or {}), "failed", f"{type(error).__name__}: {error}")
        return apply
    return wrap


def _pids(text: str) -> List[str]:
    return text.split()


def _come_back(session, left):
    """Bring the app back as it was left; `(package in front, what to say, whether the screen must be opened again)`."""
    session.device.shell(session.back or session.app.launch_command)
    session.sleep(SETTLE_S)
    package, shown = screens._front(session.device)
    if package != session.app.package:
        return package, "the app is not in front", True
    if left[0] == package and left[1] != shown:
        return package, f"it was on {left[1]} and came back on {shown}", True
    return package, f"back in {shown}", False


@_guarded("process_death", "process death")
def _process_death(session, values):
    device, package = session.device, session.app.package
    pidof = f"pidof {package}"
    before = screens._front(device)
    device.shell(HOME)
    first = _pids(device.shell(pidof))
    way = "am kill"
    device.shell(f"am kill {package}")
    session.sleep(SETTLE_S)
    left = _pids(device.shell(pidof))
    if first and left:
        way = "run-as kill"
        device.shell(f"run-as {package} kill -9 {left[0]}")
        session.sleep(SETTLE_S)
        left = _pids(device.shell(pidof))
    killed = bool(first) and first[0] not in left
    _, where, reopen = _come_back(session, before)
    last = _pids(device.shell(pidof))
    for _ in range(START_TRIES):
        if last:
            break
        session.sleep(SETTLE_S)
        last = _pids(device.shell(pidof))
    if killed and last and last != first:
        return _result("process_death", "process death", {}, "applied", f"killed with {way}, started again: {where}", reopen, killed=True)
    if not first:
        return _result("process_death", "process death", {}, "no-effect", "the app was not running")
    return _result("process_death", "process death", {}, "no-effect",
                   "the process could not be killed" if not killed else "the app did not start again", killed=killed)


@_guarded("background", "background")
def _background(session, values):
    wait = values.get("waitS", DEFAULT_WAIT_S)
    result_values = {"waitS": wait}
    label = f"background {wait} s"
    before = screens._front(session.device)
    session.device.shell(HOME)
    session.sleep(wait)
    front_package, where, reopen = _come_back(session, before)
    if front_package == session.app.package:
        return _result("background", label, result_values, "applied", where, reopen)
    return _result("background", label, result_values, "failed", f"the app is not in front after {wait} s in the background")


@_guarded("dont_keep_activities", "do not keep activities")
def _dont_keep_activities(session, values):
    change = session.journal.change_setting("global", "always_finish_activities", 1)
    if change.now == "1":
        return _result("dont_keep_activities", "do not keep activities", {}, "applied", "until the test ends")
    return _result("dont_keep_activities", "do not keep activities", {}, "no-effect",
                   f"the setting reads {change.now!r} after the change")


def offline_method(facts) -> Optional[str]:
    if facts.emulator:
        return "emulator"
    if facts.network_adb:
        return "data_only" if facts.telephony else None
    return "wifi_and_data"


def _radios(method) -> List[str]:
    return {"emulator": ["wifi", "data"], "wifi_and_data": ["wifi", "data"], "data_only": ["data"]}.get(method, [])


@_guarded("offline", "offline")
def _offline(session, values):
    # The safety rule is checked here again, whatever a recorded run says: over network adb Wi-Fi stays on (FR-S6).
    method = offline_method(session.facts)
    if method is None:
        return _result("offline", "offline", {"method": None}, "failed", "no safe way to go offline here")
    device, journal = session.device, session.journal
    turned_off = []
    for radio in _radios(method):
        key, setting, off, on = _RADIOS[radio]
        if device.shell(f"settings get {setting}") == "1":
            journal.change(key, read=f"settings get {setting}", apply=off, restore=on)
            turned_off.append(radio)
    for radio in turned_off:
        read_until(device, f"settings get {_RADIOS[radio][1]}", "0", session.sleep)
    session.sleep(SETTLE_S)
    found = _NETWORK.search(device.shell(NETWORK_COMMAND))
    state = found.group(1) if found else "unknown"
    result_values = {"method": method}
    detail = f"turned off: {', '.join(turned_off) or 'nothing (already off)'}; active default network: {state}"
    return _result("offline", f"offline ({method.replace('_', ' ')})", result_values,
                   "applied" if state == "none" else "no-effect", detail)


def _undo_offline(session, values) -> str:
    """Turn back on what apply turned off: the journal entry (original on) says which radio that was. The entry stays.
    It waits until the radios are on: the guard reads next what counts as unchanged, and would switch a late one off again.

    Never raises: a command that fails is named in the returned note ("" when all went well); the journal restores later (FR-K3).
    """
    notes = []
    try:
        method = offline_method(session.facts)
        pending = {entry.key: entry for entry in session.journal.pending()}
        for radio in _radios(method):
            key, setting, _off, on = _RADIOS[radio]
            if key in pending and pending[key].original == "1":
                try:
                    session.device.shell(on)
                    if read_until(session.device, f"settings get {setting}", "1", session.sleep) != "1":
                        notes.append(f"{radio} did not come back on")
                except Exception as error:
                    notes.append(f"{on} failed: {type(error).__name__}: {error}")
    except Exception as error:
        notes.append(f"offline undo failed: {type(error).__name__}: {error}")
    return "; ".join(notes)


def _runtime_permissions(text: str) -> List[dict]:
    """Lines of the `runtime permissions:` sections: {"name", "granted", "flags"}."""
    found, inside = [], False
    for line in text.splitlines():
        if line.strip() == "runtime permissions:":
            inside = True
            continue
        match = _PERMISSION.match(line) if inside else None
        if match:
            flags = [f.strip() for f in match.group(3).split("|") if f.strip()]
            found.append({"name": match.group(1), "granted": match.group(2) == "true", "flags": flags})
        else:
            inside = False
    return found


def _eligible(text: str) -> List[dict]:
    return [p for p in _runtime_permissions(text) if p["granted"] and not set(p["flags"]) & set(SKIPPED_FLAGS)]


@_guarded("permission_revoke", "permission revoke")
def _permission_revoke(session, values):
    device, package = session.device, session.app.package
    eligible = _eligible(device.shell(f"dumpsys package {package}"))
    wanted = values.get("permission")
    if wanted:  # a replay: this permission, and only if it can be restored
        chosen = next((p for p in eligible if p["name"] == wanted), None)
    else:
        chosen = eligible[values.get("pick", 0) % len(eligible)] if eligible else None
    if chosen is None:
        return _result("permission_revoke", "permission revoke", dict(values), "no-effect",
                       "no granted permission that can be put back" if not wanted else f"{wanted} is not granted or cannot be put back")
    permission = chosen["name"]
    short = permission.rsplit(".", 1)[-1]
    result_values = {"permission": permission}
    restore = f"pm grant {package} {permission}" + "".join(
        f"; pm set-permission-flags {package} {permission} {name}" for flag, name in RESTORED_FLAGS if flag in chosen["flags"])
    change = session.journal.change(f"permission:{package}:{permission}",
                                    read=f"dumpsys package {package} | grep -m1 '{permission}: granted'",
                                    apply=f"pm revoke {package} {permission}", restore=restore)
    session.sleep(SETTLE_S)
    label = f"permission revoke {permission}"
    if "granted=false" in change.now:
        return _result("permission_revoke", label, result_values, "applied", f"{short} revoked", reopen=True, killed=True)
    return _result("permission_revoke", label, result_values, "no-effect", f"{short} still reads: {change.now}")


def _nothing_to_pick(rng, facts):
    return {}


process_death = {"pick": _nothing_to_pick, "apply": _process_death}
dont_keep_activities = {"pick": _nothing_to_pick, "apply": _dont_keep_activities}
background = {"pick": lambda rng, facts: {"waitS": DEFAULT_WAIT_S}, "apply": _background}
offline = {"pick": lambda rng, facts: {"method": offline_method(facts)}, "apply": _offline, "undo": _undo_offline}
permission_revoke = {"pick": lambda rng, facts: {"pick": rng.randrange(1000)}, "apply": _permission_revoke}
