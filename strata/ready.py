"""Is the device ready (FR-D9) and is the app logged in (FR-SC7, FR-SC8)."""
import re

from strata import activities
from strata.adb import DeviceError
from strata.errors import Refused

LOCK_COMMAND = "dumpsys window | grep -E 'mKeyguardShowing|isKeyguardShowing'"
RAISED_TIMEOUT_MS = 1800000
UNLOCK_INTERVAL_S = 2.0
SNAPSHOT_TIMEOUT_S = 120
NOT_RUN = "not run: logged out"

_KEYGUARD = re.compile(r"(?:mKeyguardShowing|isKeyguardShowing)=(true|false)", re.IGNORECASE)
_VERSION = re.compile(r"\bversionCode=(\d+)")
_UPDATED = re.compile(r"\blastUpdateTime=(.+)")


def screen_locked(device) -> bool:
    """True when the keyguard shows, and also when the answer cannot be read (fail closed)."""
    states = [s.lower() == "true" for s in _KEYGUARD.findall(device.shell(LOCK_COMMAND) or "")]
    return True if not states else any(states)


def refuse_if_locked(device):
    if screen_locked(device):
        raise Refused("The screen is locked, so apps would start but never show. Unlock the device and run again.")


def hold_settings(journal):
    """What every run changes, whatever its tests do; the journal puts it back. The screen must stay on, and each time Monkey
    ends it turns auto-rotate on and the screen upright."""
    for copy in ("", "_inner"):  # Xiaomi keeps a second copy of both, for the inner screen of a foldable, on every phone
        journal.keep_setting("system", "accelerometer_rotation" + copy)
        journal.keep_setting("system", "user_rotation" + copy)
    return journal.change_setting("system", "screen_off_timeout", RAISED_TIMEOUT_MS)


def on_login_screen(activity, profile) -> bool:
    return activities.listed((profile or {}).get("login_activities"), activity)


def after_logout(device, profile, start_app, emulator):
    """(outcome, reason): `continue` after a snapshot of the same build, else `interrupted`.

    `start_app` holds the build the run started with: `package`, `version_code` and
    `last_update_time`; the check fails closed when anything is unknown.
    """
    snapshot = (profile or {}).get("snapshot")
    if not snapshot or not emulator:
        return "interrupted", NOT_RUN
    try:
        answer = (device.emu(f"avd snapshot load {snapshot}", timeout=SNAPSHOT_TIMEOUT_S) or "").strip()
        if not answer.startswith("OK"):
            return "interrupted", f"The emulator snapshot {snapshot} was not confirmed as loaded (answer: {answer or 'none'}); {NOT_RUN}."
        text = device.shell(f"dumpsys package {start_app.package}") or ""
    except DeviceError as timeout:
        return "interrupted", f"The device did not answer while loading snapshot {snapshot}: {timeout}"
    code, updated = _VERSION.search(text), _UPDATED.search(text)
    before_code = getattr(start_app, "version_code", None)
    before_updated = getattr(start_app, "last_update_time", None)
    now_updated = updated.group(1).strip() if updated else None
    if not code or now_updated is None or before_code is None or before_updated is None:
        return "interrupted", (f"After loading snapshot {snapshot} the run could not confirm the snapshot holds the same build "
                               "(versionCode or lastUpdateTime unknown), so it ends here.")
    if int(code.group(1)) != before_code or now_updated != before_updated:
        return "interrupted", (f"Snapshot {snapshot} holds a different build (versionCode {code.group(1)}, "
                               f"updated {now_updated}) than the run started with ({before_code}, updated {before_updated}); the run ends here.")
    return "continue", f"Snapshot {snapshot} loaded; the installed build is the one the run started with."
