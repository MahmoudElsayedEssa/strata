"""Is the device ready (FR-D9) and is the app logged in (FR-SC7, FR-SC8)."""
import re

from strata.adb import DeviceTimeout
from strata.errors import Refused

LOCK_COMMAND = "dumpsys window | grep -E 'mKeyguardShowing|isKeyguardShowing'"
TIMEOUT_KEY = "settings system screen_off_timeout"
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


def wait_for_unlock(device, clock, sleep, limit=60) -> bool:
    """Wait up to `limit` seconds for an unlock; True when the screen is unlocked."""
    started = clock()
    while screen_locked(device):
        left = limit - (clock() - started)
        if left <= 0:
            return False
        sleep(min(UNLOCK_INTERVAL_S, left))
    return True


def keep_screen_on(journal):
    """Raise the screen timeout for the run; the journal puts the original back."""
    return journal.change(TIMEOUT_KEY, read="settings get system screen_off_timeout",
                          apply=f"settings put system screen_off_timeout {RAISED_TIMEOUT_MS}",
                          restore="settings put system screen_off_timeout {original}")


def _full(text):
    if "/" not in text:
        return text
    package, cls = text.split("/", 1)
    return package + cls if cls.startswith(".") else cls


def on_login_screen(activity, profile) -> bool:
    if not activity:
        return False
    shown = _full(activity)
    for name in (profile or {}).get("login_activities") or []:
        want = _full(name).lstrip(".")
        if shown == want or shown.endswith("." + want):
            return True
    return False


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
    except DeviceTimeout as timeout:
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
