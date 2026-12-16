"""Getting a device ready for a run (FR-D1 to D7, FR-S1, S2, S5, S14, FR-C5, NFR-5).

`open_device` only reads: it sends no command that changes the device (FR-S4). `take_device` takes the
device lock and then puts leftovers from an earlier run back. `cold_start` decides the backend class from
the app's own log lines at a cold start; nothing is sent to the app before that is known.
"""
import collections
import dataclasses
import datetime
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from strata import adb, backend, capabilities, detectors, device as device_module, measure, recipes, redact, rules
from strata.adb import DeviceTimeout
from strata.captures import CapturePolicy
from strata.errors import NotRestored, Refused
from strata.evidence import DATE_COMMAND
from strata.journal import Journal
from strata.lock import DeviceLock
from strata.logstream import Keeper, LogStream
from strata.profile import load_catalogue, load_profile

LOCKS = Path.home() / ".strata" / "locks"
CONSENT = Path.home() / ".strata" / "consent"
COLD_START_S = 15.0
READ_STEP_S = 1.0
RECENT_LOG = "logcat -d -t 2000"
PASSIVE_NOTE = "from recent log lines; a run decides at its cold start"

SEPARATOR = "---strata---"
ENV_COMMAND = "; ".join([
    "settings get system font_scale",
    "echo " + SEPARATOR,
    "cmd uimode night",
    "echo " + SEPARATOR,
    "getprop persist.sys.locale",
    "echo " + SEPARATOR,
    "settings get secure navigation_mode",
    "echo " + SEPARATOR,
    "dumpsys window | grep -m1 mCurrentRotation",
    "echo " + SEPARATOR,
    "date '+%Y-%m-%dT%H:%M:%S'",
])
ENV_KEYS = ("fontScale", "darkMode", "language", "navigation", "rotation", "deviceTime")
NAVIGATION = {"0": "3-button", "1": "2-button", "2": "gestures"}
DARK_MODES = ("yes", "no", "auto")

SETTING_WORDS = {
    "rotation": "auto-rotate and rotation",
    "large_screen": "screen size and density",
    "dark_mode": "dark mode",
    "font_size": "font scale",
    "dont_keep_activities": "don't keep activities",
    "offline": "Wi-Fi and mobile data",
    "permission_revoke": "app permissions",
}
SCREEN_TIMEOUT = "screen timeout"

_ROTATION = re.compile(r"mCurrentRotation=(ROTATION_)?([0-9]+)")
_DEVICE_TIME = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}$")
_CLOCK = re.compile(r"^([0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]+|%N))?$")


@dataclass
class Prepared:
    adb_path: str
    serial: str
    device: object
    journal: Journal
    facts: device_module.DeviceFacts
    profile: dict
    catalogue: list
    app: device_module.AppFacts
    policy: CapturePolicy
    skipped: List[tuple]
    environment: dict
    started_at: datetime.datetime


@dataclass
class ColdStart:
    backend: backend.Backend
    calls: Dict[str, int]
    decided_at: Optional[str]


# -- adb itself ---------------------------------------------------------------------------------

def adb_command(adb_path: str, args: List[str], run=subprocess.run, timeout: float = 30) -> str:
    """One `adb` call that is not about a device; its output as text. No answer in time is a `DeviceTimeout`."""
    return (_run_adb(adb_path, args, run, timeout).stdout or b"").decode("utf-8", "replace")


def _run_adb(adb_path: str, args: List[str], run, timeout: float):
    try:
        return run([adb_path] + list(args), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as expired:
        raise DeviceTimeout("adb gave no answer within %s s: adb %s" % (timeout, " ".join(args))) from expired


def start_server(adb_path: str, run=subprocess.run) -> None:
    """Start the adb server before anything reads a device, so its start-up chatter never reaches a read (FR-D1)."""
    done = _run_adb(adb_path, ["start-server"], run, 60)
    if getattr(done, "returncode", 0):
        said = redact.redact((done.stderr or b"").decode("utf-8", "replace").strip())[:200]
        raise Refused("`adb start-server` failed (exit %s)%s. Check that adb works and try again."
                      % (done.returncode, ": " + said if said else ""))


def devices(adb_path: str, run=subprocess.run) -> List[adb.DeviceEntry]:
    return adb.parse_devices(adb_command(adb_path, ["devices", "-l"], run=run))


def connected(adb_path: str, serial: str, run=subprocess.run) -> bool:
    """True only when this serial is listed in state `device` (FR-D6); any trouble asking is False."""
    try:
        return any(entry.serial == serial and entry.state == "device" for entry in devices(adb_path, run))
    except (DeviceTimeout, OSError):
        return False


# -- the device's own state -----------------------------------------------------------------------

def _first_line(text: str) -> str:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return lines[0] if lines else ""


def _font_scale(text: str) -> Optional[float]:
    try:
        return float(_first_line(text))
    except ValueError:
        return None


def _dark_mode(text: str) -> Optional[str]:
    found = re.search(r"Night mode:\s*(\w+)", text)
    return found.group(1) if found and found.group(1) in DARK_MODES else None


def _rotation(text: str) -> Optional[int]:
    found = _ROTATION.search(text)
    if not found:
        return None
    value = int(found.group(2))
    if value in (0, 90, 180, 270):
        return value
    return value * 90 if not found.group(1) and value in (1, 2, 3) else None


def _device_time(text: str) -> Optional[str]:
    line = _first_line(text)
    return line if _DEVICE_TIME.match(line) else None


def read_environment(device) -> dict:
    """The settings the report shows (FR-F6), in one device call. A part that cannot be read is None."""
    nothing = {key: None for key in ENV_KEYS}
    try:
        text = device.shell(ENV_COMMAND)
    except DeviceTimeout:
        return nothing
    parts = [part for part in str(text).split(SEPARATOR)]
    if len(parts) != 6:
        return nothing
    font, night, language, navigation, rotation, time = parts
    return {
        "fontScale": _font_scale(font),
        "darkMode": _dark_mode(night),
        "language": _first_line(language) or None,
        "navigation": NAVIGATION.get(_first_line(navigation)),
        "rotation": _rotation(rotation),
        "deviceTime": _device_time(time),
    }


def open_device(profile_ref, serial=None, package=None, captures_off=False, adb_path=None, run=subprocess.run,
                make_device=None, env=os.environ, journal_folder=None) -> Prepared:
    """Everything a run needs to know about the device, by reading only (FR-S4).

    A missing adb, no device and several devices are `Refused` (FR-D1, FR-D2, FR-R8).
    """
    profile = load_profile(profile_ref)
    catalogue = load_catalogue(profile)
    try:
        path = adb_path or adb.find_adb(env=env)
        start_server(path, run)
        entries = devices(path, run)
        chosen = adb.choose_device(entries, serial)
    except (adb.AdbNotFound, adb.NoDevice, adb.SeveralDevices) as error:
        raise Refused(str(error)) from error
    except DeviceTimeout as error:
        raise Refused("%s. Check that adb works (run `adb devices`) and try again." % error) from error
    except OSError as error:
        raise Refused("adb could not be started: %s. Check the adb path." % error) from error
    device = make_device(path, chosen) if make_device else adb.Adb(path, chosen, run=run)
    try:
        facts = device_module.read_facts(device, chosen)
        name = device_module.choose_package(device, profile["packages"], package)
        app = device_module.read_app(device, name, profile.get("launcher_activity"))
    except DeviceTimeout as error:
        raise Refused("The device gave no answer while it was read: %s. Check the connection and try again."
                      % error) from error
    return Prepared(
        adb_path=path, serial=chosen, device=device, journal=Journal(device, chosen, journal_folder),
        facts=facts, profile=profile, catalogue=catalogue, app=app,
        policy=CapturePolicy(profile.get("no_capture_screens"), captures_off),
        skipped=capabilities.skipped(capabilities.STRESSORS, facts),
        environment=read_environment(device), started_at=datetime.datetime.now())


# -- the lock, leftovers and consent ----------------------------------------------------------------

def take_device(prepared: Prepared, run_id: str, lock_folder=LOCKS, alive=None) -> DeviceLock:
    """The device lock first (a live holder refuses before anything is touched), then leftovers go back (FR-D7, FR-S5)."""
    try:
        lock = DeviceLock(prepared.serial, run_id, lock_folder, alive=alive).acquire()
    except OSError as error:
        raise Refused("The device lock could not be taken in %s: %s. Check that the folder can be written."
                      % (lock_folder, error)) from error
    try:
        # Another run may have journaled a change since the journal was loaded (before the lock was ours):
        # read it again, or `save()` after the restore would drop that entry and the device stays changed.
        prepared.journal.reload()
        problems = prepared.journal.restore()
    except DeviceTimeout as error:
        lock.release()
        keys = ", ".join(entry.key for entry in prepared.journal.pending()) or "unknown"
        raise NotRestored(
            "The device gave no answer while changes from an earlier run were put back (%s); entries not put back: %s. "
            "Run `strata restore` when the device answers." % (error, keys)) from error
    except BaseException:
        lock.release()
        raise
    if problems:
        lock.release()
        keys = ", ".join(problem.key for problem in problems)
        raise NotRestored(
            "Changes from an earlier run are still on %s and could not be put back; entries not put back: %s. "
            "Run `strata restore` (or put them back by hand) before the next run." % (prepared.serial, keys))
    return lock


def setting_keys(tests, skipped_names) -> List[str]:
    """The settings a person is asked about: only those a stressor of this plan can change on this device (FR-S14)."""
    skipped = set(skipped_names or ())
    words = {SCREEN_TIMEOUT}
    for test in tests:
        for name, chance in ((test.get("recipe") or {}).get("stressors") or {}).items():
            if recipes.chance_above_zero(chance) and name not in skipped and name in SETTING_WORDS:
                words.add(SETTING_WORDS[name])
    return sorted(words)


def ask_consent(prepared: Prepared, tests, yes: bool, interactive: bool, json_mode: bool, ask=None, folder=CONSENT) -> List[str]:
    """The one question on a real phone (FR-C5); never under `--json` or without a terminal."""
    keys = setting_keys(tests, [name for name, _ in prepared.skipped])
    rules.ensure_consent(prepared.serial, prepared.facts.emulator, folder, keys, yes, interactive, json_mode, ask)
    return keys


# -- the backend ----------------------------------------------------------------------------------

def _call(line: str, profile: dict):
    """(host, line) for a log line that counts as backend evidence, else (None, None). The FULL line is kept so
    `classify` sees its tag: a test host under a non-HTTP tag is not evidence of a test backend, a production or
    unlisted host under any tag is (`backend.counted_host`)."""
    host = backend.counted_host(line, profile)
    return (host, line) if host else (None, None)


def _device_stamp(device) -> Optional[str]:
    """The device clock as the log writes it (`MM-DD HH:MM:SS.mmm`), or None when it cannot be read."""
    found = _CLOCK.match(str(device.shell(DATE_COMMAND)).strip())
    if not found:
        return None
    fraction = found.group(2) or ""
    return "%s.%s" % (found.group(1), (fraction + "000")[:3] if fraction.isdigit() else "000")


def unknown(note: str) -> ColdStart:
    nothing = {kind: [] for kind in backend.KINDS}
    return ColdStart(backend.Backend(backend.UNKNOWN, nothing, [], note), {}, None)


def _decided(kept: List[str], calls, profile) -> ColdStart:
    return ColdStart(backend.classify(kept, profile), dict(calls), datetime.datetime.now().isoformat(timespec="seconds"))


def cold_start(prepared: Prepared, clock, sleep, spawn, wait_s: float = COLD_START_S) -> ColdStart:
    """Force-stop the app, start it and read its own log lines until `wait_s` has passed or a production host shows (FR-S2).

    Fails closed: an unreadable clock or a device that stops answering is class `unknown`.
    """
    device, app, profile = prepared.device, prepared.app, prepared.profile
    keeper, calls, kept, stream = Keeper(app.package, profile), collections.Counter(), [], None
    try:
        device.shell("am force-stop " + app.package)
        stamp = _device_stamp(device)
        if stamp is None:
            return unknown("device clock unreadable")
        stream = LogStream(device, stamp, spawn=spawn, sleep=sleep, clock=clock)
        device.shell(app.launch_command)
        keeper.see_pids(measure.app_pids(device, app.package))
        started, production = clock(), False
        while not production:
            for line in stream.lines():
                keeper.store_lines(line)  # it learns the app's new process ids; what it keeps is not used here
                if not redact.keep_line(line, keeper.pids, app.package):
                    continue
                host, text = _call(line, profile)
                if host is None:
                    continue
                kept.append(text)
                calls[host] += 1
                production = production or backend.host_kind(host, profile) == "production"
            if production or clock() - started >= wait_s:
                break
            sleep(READ_STEP_S)
        return _decided(kept, calls, profile)
    except DeviceTimeout as error:
        return unknown("the device gave no answer during the cold start: %s" % error)
    finally:
        if stream is not None:
            stream.stop()


def passive_backend(prepared: Prepared) -> ColdStart:
    """A guess for a dry run: the app's recent log lines. It launches nothing and decides nothing (FR-C3, FR-D8)."""
    device, package, profile = prepared.device, prepared.app.package, prepared.profile
    try:
        pids = set(measure.app_pids(device, package))
        text = device.shell(RECENT_LOG)
    except DeviceTimeout as error:
        return unknown("the device gave no answer: %s" % error)
    calls, kept = collections.Counter(), []
    for line in text.splitlines():
        parsed = detectors.parse_line(line)
        if parsed is None or int(parsed.pid) not in pids:
            continue
        host, found = _call(line, profile)
        if host is not None:
            kept.append(found)
            calls[host] += 1
    result = backend.classify(kept, profile)
    note = PASSIVE_NOTE
    if result.note.endswith(backend.ANY_TAG_NOTE):  # that sentence is a warning a guess must not lose
        note = PASSIVE_NOTE + "." + backend.ANY_TAG_NOTE
    return ColdStart(dataclasses.replace(result, note=note), dict(calls), None)
