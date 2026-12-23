"""`strata doctor`: what is wrong before a run, and how to fix it (FR-D8, FR-D7, FR-S2, FR-S5, FR-SC12, FR-U1).

Doctor only reads. The one exception is `launch=True`: the app is then force-stopped and started for a cold
start, under the device lock, so the backend class rests on what the app calls (FR-S2). A check that cannot run
because an earlier one failed is left out, and the failure names it.
"""
import json
import os
import re
import shutil
import subprocess
import time
from typing import List, Optional

from strata import adb, measure, prepare, ready, redact, screens
from strata import device as device_module
from strata.adb import DeviceError
from strata.errors import Refused
from strata.journal import Journal
from strata.lock import DeviceLock, pid_alive
from strata.logline import parse
from strata.logstream import in_a_daemon_thread
from strata.profile import load_profile

STORAGE_COMMAND = "df /data/local/tmp"
LOW_STORAGE_KB = 100 * 1024
CODESOUL = "codesoul"

NEEDS_APP = ("logged-in", "logs", "backend")
NEEDS_DEVICE = ("app",) + NEEDS_APP + ("pending", "busy", "storage")
INSTALL_FIX = "Install a debuggable build of the app on the device, or add its package name to the profile."


def _check(id: str, state: str, title: str, detail: str = "", fix: str = "") -> dict:
    return {"id": id, "state": state, "title": title, "detail": detail, "fix": fix}


def _left_out(detail: str, ids) -> str:
    return "%s Not checked: %s." % (detail, ", ".join(ids))


def _size(kb: int) -> str:
    if kb >= 1024 * 1024:
        return "%.1f GB" % (kb / (1024.0 * 1024.0))
    return "%d MB" % (kb // 1024)


# -- adb and the device -----------------------------------------------------------------------------

def _adb(adb_path, run, which):
    """(path, check): adb is found and its server starts."""
    try:
        path = adb_path or adb.find_adb(which=which)
        prepare.start_server(path, run)
    except adb.AdbNotFound as error:
        return None, _check("adb", "failure", "adb was not found", str(error),
                            "Put the Android SDK platform-tools folder on PATH, or set ANDROID_HOME to the SDK folder.")
    except (DeviceError, Refused, OSError) as error:  # Refused: `adb start-server` exited non-zero
        return None, _check("adb", "failure", "adb does not answer", str(error),
                            "Check that adb works (run `adb devices`), then try again.")
    return path, _check("adb", "ok", "adb found", path)


def _choose(path, serial, run):
    """(serial, check): exactly one ready device, or the one that was asked for."""
    try:
        entries = prepare.devices(path, run)
        chosen = adb.choose_device(entries, serial)
    except adb.SeveralDevices as error:
        ready_ones = ["%s (%s)" % (entry.serial, entry.model or "unknown model") for entry in entries if entry.state == "device"]
        detail = "%d devices are connected: %s." % (len(ready_ones), ", ".join(ready_ones))
        return None, _check("device", "failure", "Several devices are connected", detail,
                            "Choose one with --device <serial>.")
    except adb.NoDevice as error:
        return None, _check("device", "failure", "No device is ready", str(error),
                            "Connect a phone with USB debugging on (and accept the prompt on it), or start an emulator.")
    except (DeviceError, OSError) as error:
        return None, _check("device", "failure", "adb could not list the devices", str(error),
                            "Check that adb works (run `adb devices`), then try again.")
    return chosen, None


def _facts(device, chosen):
    """(facts, check)."""
    try:
        facts = device_module.read_facts(device, chosen)
    except Refused as error:
        return None, _check("device", "failure", "This device cannot be used", str(error),
                            "Use a device or emulator with Android 8.0 (API 26) or newer.")
    except DeviceError as error:
        return None, _check("device", "failure", "The device gives no answer", str(error),
                            "Unlock the phone, check the cable, and try again.")
    kind = "emulator" if facts.emulator else "phone"
    detail = "%s %s (%s), Android %s (API %d), %s" % (facts.manufacturer, facts.model, chosen, facts.android, facts.api, kind)
    return facts, _check("device", "ok", "Device %s" % chosen, detail.strip())


def _device_dict(facts) -> dict:
    return {"serial": facts.serial, "model": facts.model, "manufacturer": facts.manufacturer, "android": facts.android,
            "api": facts.api, "emulator": facts.emulator, "batteryLevel": facts.battery_level}


def _app(device, profile, package):
    """(app facts, check)."""
    try:
        name = device_module.choose_package(device, profile["packages"], package)
        app = device_module.read_app(device, name, profile.get("launcher_activity"))
    except Refused as error:
        return None, _check("app", "failure", "The app cannot be used", _left_out(str(error), NEEDS_APP), INSTALL_FIX)
    except DeviceError as error:
        return None, _check("app", "failure", "The device gave no answer about the app",
                            _left_out(str(error), NEEDS_APP), "Unlock the phone and try again.")
    version = "version %s (%s)" % (app.version_name or "unknown", app.version_code if app.version_code is not None else "?")
    return app, _check("app", "ok", "App %s is debuggable" % app.package, version)


def _app_dict(app) -> dict:
    return {"package": app.package, "versionName": app.version_name, "versionCode": app.version_code,
            "debuggable": app.debuggable, "launcher": app.launcher}


# -- the app on the device ----------------------------------------------------------------------------

class _ReadOnce:
    """The device, except that the recent log is read once: the logs check and the backend guess share it."""

    def __init__(self, device):
        self._device, self._recent = device, None

    def shell(self, command, *args, **kwargs):
        if command != prepare.RECENT_LOG:
            return self._device.shell(command, *args, **kwargs)
        if self._recent is None:
            self._recent = str(self._device.shell(command, *args, **kwargs))
        return self._recent

    def __getattr__(self, name):
        return getattr(self._device, name)


def _logged_in(device, app, profile):
    """(check, whether the app is in front)."""
    try:
        package, activity = screens._front(device)
    except DeviceError as error:
        return _check("logged-in", "warning", "Could not see what is in front", str(error), "Open the app and run doctor again."), False
    if package != app.package:
        shown = package or "nothing readable"
        return _check("logged-in", "warning", "The app is not in front",
                      "%s is in front, so whether the app is logged in is not known." % shown,
                      "Open the app on the device (logged in) and run doctor again."), False
    if ready.on_login_screen(activity, profile):
        return _check("logged-in", "failure", "The app shows its login screen", "%s is in front." % activity,
                      "Log in on the device, then run doctor again."), True
    return _check("logged-in", "ok", "The app is in front and logged in", "%s is in front." % activity), True


def _logs(device, app, in_front) -> dict:
    try:
        pids = set(measure.app_pids(device, app.package))
        if not pids:
            return _check("logs", "warning", "Debug logs not checked", "The app is not running, so its log lines cannot be looked for.",
                          "Open the app and run doctor again.")
        lines = str(device.shell(prepare.RECENT_LOG)).splitlines()
    except DeviceError as error:
        return _check("logs", "warning", "Debug logs not checked", str(error), "Unlock the phone and run doctor again.")
    seen = [line for line in lines if (parsed := parse(line)) is not None and parsed.pid in pids]
    if not seen and in_front:
        return _check("logs", "failure", "Debug logs are hidden",
                      "The app is running and in front but none of the last %d log lines is its own: debug logs are not visible on this device."
                      % len(lines),
                      "Allow debug logs on this phone (some makers drop them), or use another phone or an emulator.")
    if not seen:
        return _check("logs", "warning", "No log lines of the app yet",
                      "The app is running but none of the last %d log lines is its own; an app in the background can be quiet, so this is not known."
                      % len(lines),
                      "Open the app, use it a little, and run doctor again.")
    return _check("logs", "ok", "Debug logs are visible", "%d of the last %d log lines are the app's own." % (len(seen), len(lines)))


def _error_text(error, home=None, os_name=os.name) -> str:
    """`<Type>: <message>` with secrets masked and the home folder shown as `~` (only where a path part ends);
    just `<Type>` for an empty or unprintable message."""
    try:
        message = str(error)
    except Exception:  # a message that cannot be made is as good as an empty one
        message = ""
    home = os.path.expanduser("~") if home is None else home
    if len(home) > 1:
        if os_name == "nt":
            message = re.sub(re.escape(home) + r"(?=[\\/]|$)", lambda _: "~", message, flags=re.IGNORECASE)
        else:
            message = re.sub(re.escape(home) + r"(?=/|$)", lambda _: "~", message)
    message = redact.redact(message)
    return "%s: %s" % (type(error).__name__, message) if message else type(error).__name__


def _backend(target, launch, lock_folder, clock, sleep, spawn, hold_off=None, recheck=None):
    """(check, backend dict). `hold_off` is (detail, fix) when something stops the launch before it is tried;
    `recheck()` gives the same once the lock is held (a run may have journaled a change since the first read)."""
    refusal, refusal_fix = "", ""
    unread = None  # the error of a cold start that failed
    source = "recent log lines"
    if launch and hold_off:
        refusal, refusal_fix = hold_off
        found = prepare.passive_backend(target)
    elif launch:
        try:
            held = DeviceLock(target.facts.key, "doctor-%d" % os.getpid(), lock_folder).acquire()
        except Refused as error:
            refusal = "The app was not started: %s" % error
            refusal_fix = "Run `strata doctor --launch` when no run is using the device."
            found = prepare.passive_backend(target)
        except OSError as error:
            refusal = "The app was not started: the lock folder %s cannot be used (%s)." % (lock_folder, error)
            refusal_fix = "Make that folder usable, then run `strata doctor --launch`."
            found = prepare.passive_backend(target)
        else:
            try:
                late = recheck() if recheck else None
                if late:
                    refusal, refusal_fix = late
                    found = prepare.passive_backend(target)
                else:
                    try:
                        found = prepare.cold_start(target, clock, sleep, spawn)
                        source = "a cold start"
                    except Exception as error:  # doctor reports; one failed read never escapes `check()`
                        unread = error
                        found = prepare.unknown("the cold start failed")  # no second device call: it could fail too
                        source = "a cold start that failed"
            finally:
                held.release()
    else:
        found = prepare.passive_backend(target)
    cls = found.backend.cls
    kinds = dict(found.backend.evidence)
    evidence = [{"host": host, "kind": kinds[host], "calls": found.calls.get(host, 0)} for host, _ in found.backend.evidence]
    lines = ["%s (%s, %d calls)" % (item["host"], item["kind"], item["calls"]) for item in evidence]
    detail = "Class %s, from %s. %s" % (cls, source, found.backend.note)
    if lines:
        detail += " Seen: %s." % "; ".join(lines)
    if refusal:
        detail = refusal + " " + detail
    backend = {"class": cls, "evidence": evidence, "note": found.backend.note, "decidedAt": found.decided_at, "source": source}
    if unread is not None:
        return (_check("backend", "warning", "Backend not read",
                       "The app was started but its calls could not be read: %s" % _error_text(unread),
                       "Run `strata doctor --launch` again; if it repeats, report it."), backend)
    state = "ok" if cls == "test" and not refusal else "warning"
    if cls == "production":
        title = "The backend is production"
        fix = ("Use a build that calls a test server. Recipes with taps run here only with --allow-production-taps "
               "(and --allow-production-backend) and a profile that lists blocked_screens and login_activities, "
               "chosen for that run.")
    elif cls == "unknown":
        title = "The backend is not known yet"
        fix = refusal_fix or "Run `strata doctor --launch` to start the app and read its first calls, or open the app and run doctor again."
    else:
        title, fix = "The backend is a test server", ""
        if refusal:
            title, fix = "The backend is a test server (not confirmed)", refusal_fix
    return (_check("backend", state, title, detail, fix),
            backend)


# -- what is left on the device, who is using it, how much room there is --------------------------------

def _pending(device, key, journal_folder):
    """(check, [{key, original}]): changes an earlier run left; listed, never put back."""
    try:
        journal = Journal(device, key, journal_folder)
        entries = journal.pending()
    except (Refused, OSError) as error:  # Refused names the file; OSError: the folder cannot be read
        return _check("pending", "failure", "The journal cannot be read", str(error),
                      "Fix the file or move it away; Strata does not delete it. Then put the device back by hand if changes are left, or run `strata restore`."), []
    if not entries:
        return _check("pending", "ok", "No changes are waiting to be put back"), []
    keys = ", ".join(entry.key for entry in entries)
    return (_check("pending", "warning", "%d change%s from an earlier run still on the device" % (len(entries), "" if len(entries) == 1 else "s"),
                   keys, "Run `strata restore`; the next run also puts them back before it starts."),
            [{"key": entry.key, "original": entry.original} for entry in entries])


def _busy(key, lock_folder) -> dict:
    path = DeviceLock(key, "doctor", lock_folder).path
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _check("busy", "ok", "No run is using the device")
    except OSError as error:
        return _check("busy", "warning", "The lock file cannot be read", "%s: %s" % (path, error), "Delete that file if no run is going.")
    try:
        data = json.loads(text)
        run_id, pid = str(data["run_id"]), int(data["pid"])
    except (ValueError, KeyError, TypeError):
        return _check("busy", "warning", "The lock file cannot be read", "%s is empty or damaged: a run may be starting." % path,
                      "Delete that file if no run is going.")
    if not pid_alive(pid):
        return _check("busy", "ok", "No run is using the device", "The lock of run %s is left from a run that is gone." % run_id)
    return _check("busy", "warning", "A run is using the device", "Run %s (process %d) holds the device." % (run_id, pid),
                  "Wait for it to finish, or stop it with `strata stop`.")


def _free_kb(text: str) -> Optional[int]:
    rows = [line.split() for line in text.splitlines() if line.strip()]
    if len(rows) < 2:
        return None
    header, row = rows[0], rows[-1]
    if "Available" not in header or "1K-blocks" not in header:  # other block sizes would be misread as KB
        return None
    try:
        return int(row[header.index("Available")])
    except (IndexError, ValueError):
        return None


def _storage(device) -> dict:
    try:
        free = _free_kb(str(device.shell(STORAGE_COMMAND)))
    except DeviceError as error:
        return _check("storage", "warning", "Free storage not read", str(error), "Unlock the phone and run doctor again.")
    if free is None:
        return _check("storage", "warning", "Free storage not read", "`%s` gave an answer that cannot be read." % STORAGE_COMMAND)
    if free < LOW_STORAGE_KB:
        return _check("storage", "warning", "The device is almost full", "%s free on the device." % _size(free),
                      "Free some space (evidence and a ui dump are written on the device first).")
    return _check("storage", "ok", "Free storage on the device", "%s free." % _size(free))


def _codesoul(which) -> dict:
    found = which(CODESOUL)
    if not found:
        return _check("codesoul", "warning", "Codesoul is not installed",
                      "Strata then reads the app's source files itself, with less detail.",
                      "Install Codesoul and index the app's repo to get more detail (optional).")
    return _check("codesoul", "ok", "Codesoul found", found)


def _hold_off(pending, entries):
    """(detail, fix) when `--launch` must wait: every command that touches a device first finishes a pending restore (FR-S5)."""
    if pending["state"] == "ok":
        return None
    if pending["state"] == "failure":
        return ("The app was not started: the journal of earlier changes cannot be read (%s)." % pending["detail"],
                "Look at the journal file (see the pending check), then run `strata doctor --launch`.")
    keys = ", ".join(entry["key"] for entry in entries)
    return ("The app was not started: changes from an earlier run are still on the device (%s); `strata restore` puts them back first." % keys,
            "Run `strata restore`, then `strata doctor --launch`.")


# -- the whole check -------------------------------------------------------------------------------------

def check(profile_ref, serial=None, package=None, launch=False, adb_path=None, run=subprocess.run, make_device=None,
          which=shutil.which, clock=time.monotonic, sleep=time.sleep, spawn=None, journal_folder=None,
          lock_folder=prepare.LOCKS) -> dict:
    """Every check in order. Only `launch=True` starts the app (under the device lock); nothing else changes the device."""
    profile = load_profile(profile_ref)
    checks: List[dict] = []
    report = {"checks": checks, "device": None, "app": None, "backend": None, "pending": [], "ok": True}

    def finish() -> dict:
        checks.append(_codesoul(which))
        report["ok"] = all(entry["state"] != "failure" for entry in checks)
        return report

    path, entry = _adb(adb_path, run, which)
    checks.append(entry)
    if path is None:
        entry["detail"] = _left_out(entry["detail"], ("device",) + NEEDS_DEVICE)
        return finish()
    chosen, entry = _choose(path, serial, run)
    if chosen is None:
        entry["detail"] = _left_out(entry["detail"], NEEDS_DEVICE)
        checks.append(entry)
        return finish()
    device = make_device(path, chosen) if make_device else adb.Adb(path, chosen, run=run)
    try:
        return _check_device(device, chosen, path, profile, package, launch, report, finish, clock, sleep, spawn,
                             journal_folder, lock_folder)
    finally:
        device.close()


def _check_device(device, chosen, path, profile, package, launch, report, finish, clock, sleep, spawn, journal_folder,
                  lock_folder) -> dict:
    """The checks that need the device `check` chose, added to `report`."""
    checks = report["checks"]
    facts, entry = _facts(device, chosen)
    checks.append(entry)
    if facts is None:  # its journal and its lock carry a name that only it can say
        entry["detail"] = _left_out(entry["detail"], NEEDS_DEVICE)
        return finish()
    key = facts.key
    pending, report["pending"] = _pending(device, key, journal_folder)
    busy = _busy(key, lock_folder)
    report["device"] = _device_dict(facts)
    app, entry = _app(device, profile, package)
    checks.append(entry)
    if app is not None:
        report["app"] = _app_dict(app)
        device = _ReadOnce(device)
        target = prepare.Prepared(adb_path=path, serial=chosen, device=device, journal=None, facts=facts, profile=profile,
                                  catalogue=[], app=app, policy=None, skipped=[], environment={}, started_at=None)
        # first, though shown last: a launch changes what is in front and what the app logs
        backend, report["backend"] = _backend(target, launch, lock_folder, clock, sleep, spawn or in_a_daemon_thread,
                                              _hold_off(pending, report["pending"]),
                                              lambda: _hold_off(*_pending(device, key, journal_folder)))
        entry, in_front = _logged_in(device, app, profile)
        checks.extend((entry, _logs(device, app, in_front), backend))
    checks.extend((pending, busy))
    checks.append(_storage(device))
    return finish()
