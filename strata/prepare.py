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

from strata import adb, backend, device as device_module, measure, recipes, redact, rules, stressors
from strata.adb import DeviceError, DeviceTimeout
from strata.captures import CapturePolicy
from strata.errors import NotRestored, Refused
from strata.journal import Journal
from strata.lock import DeviceLock
from strata.logline import parse, read_clock
from strata.logstream import Keeper, LogStream, in_a_daemon_thread
from strata.profile import load_catalogue, load_profile

LOCKS = Path.home() / ".strata" / "locks"
CONSENT = Path.home() / ".strata" / "consent"
COLD_START_S = 15.0
QUIET_S = 5.0        # no new call for this long after a test host was called: the start is over
READ_STEP_S = 0.5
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

SCREEN_TIMEOUT = "screen timeout"

_ROTATION = re.compile(r"mCurrentRotation=(ROTATION_)?([0-9]+)")
_DEVICE_TIME = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}$")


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

    def close(self):
        """End the connection to the device; everything read from it stays."""
        self.device.close()


@dataclass
class ColdStart:
    backend: backend.Backend
    calls: Dict[str, int]
    decided_at: Optional[str]
    log_time: Optional[str] = None  # the device's time up to which the log was read: the observer goes on from there


# -- adb itself ---------------------------------------------------------------------------------

def adb_command(adb_path: str, args: List[str], run=subprocess.run, timeout: float = 30) -> str:
    """One `adb` call that is not about a device; its output as text. No answer in time is a `DeviceTimeout`."""
    return (_run_adb(adb_path, args, run, timeout).stdout or b"").decode("utf-8", "replace")


def _run_adb(adb_path: str, args: List[str], run, timeout: float):
    try:
        return run([adb_path] + list(args), capture_output=True, timeout=timeout, **adb.OWN_GROUP)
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
    except (DeviceError, OSError):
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
    except DeviceError:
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
    except DeviceError as error:
        raise Refused("%s. Check that adb works (run `adb devices`) and try again." % error) from error
    except OSError as error:
        raise Refused("adb could not be started: %s. Check the adb path." % error) from error
    device = make_device(path, chosen) if make_device else adb.Adb(path, chosen, run=run)
    try:
        facts = device_module.read_facts(device, chosen)
        name = device_module.choose_package(device, profile["packages"], package)
        app = device_module.read_app(device, name, profile.get("launcher_activity"))
        return Prepared(
            adb_path=path, serial=chosen, device=device, journal=Journal(device, facts.key, journal_folder),
            facts=facts, profile=profile, catalogue=catalogue, app=app,
            policy=CapturePolicy(profile.get("no_capture_screens"), captures_off),
            skipped=stressors.skipped(facts),
            environment=read_environment(device), started_at=datetime.datetime.now())
    except BaseException as error:  # nobody else will close it
        device.close()
        if isinstance(error, DeviceError):
            raise Refused("The device gave no answer while it was read: %s. Check the connection and try again."
                          % error) from error
        raise


# -- the lock, leftovers and consent ----------------------------------------------------------------

def _lock(key: str, run_id: str, folder, alive) -> DeviceLock:
    try:
        return DeviceLock(key, run_id, folder, alive=alive).acquire()  # a live run refuses here
    except OSError as error:
        raise Refused("The device lock could not be taken in %s: %s. Check that the folder can be written."
                      % (folder, error)) from error


def _put_back(journal: Journal):
    """`(keys that waited, problems)`: every change an earlier run left goes back. Only under the device's lock."""
    # Another run may have journaled a change since the journal was loaded: read it again, or `save()` after the restore
    # would drop that entry and the device stays changed.
    journal.reload()
    waiting = [entry.key for entry in journal.pending()]
    try:
        return waiting, journal.restore()
    except (DeviceError, OSError) as error:  # partway: what is still listed is still on the device
        raise _partly_restored(journal, "the device gave no answer: %s" % error if isinstance(error, DeviceError) else error) from error


def _partly_restored(journal: Journal, why) -> NotRestored:
    left = ", ".join(entry.key for entry in journal.pending()) or "unknown"
    return NotRestored("Changes from an earlier run were being put back when this failed (%s); entries not put back: %s. "
                       "Run `strata restore` when the device answers." % (why, left))


def take_device(prepared: Prepared, run_id: str, lock_folder=LOCKS, alive=None) -> DeviceLock:
    """The device lock first (a live holder refuses before anything is touched), then leftovers go back (FR-D7, FR-S5)."""
    lock = _lock(prepared.facts.key, run_id, lock_folder, alive)
    try:
        waited, problems = _put_back(prepared.journal)
        if waited and not problems:  # it was described while those changes were on it
            prepared.facts = device_module.read_facts(prepared.device, prepared.serial)
            prepared.environment = read_environment(prepared.device)
        if problems:
            raise NotRestored(
                "Changes from an earlier run are still on %s and could not be put back; entries not put back: %s. "
                "Run `strata restore` (or put them back by hand) before the next run."
                % (prepared.serial, ", ".join(problem.key for problem in problems)))
    except BaseException:
        lock.release()
        raise
    return lock


def restore_device(serial=None, adb_path=None, run=subprocess.run, make_device=None, env=os.environ, journal_folder=None,
                   lock_folder=None, alive=None) -> dict:
    """What `strata restore` and the page's button do (FR-S5): `{"device", "putBack", "problems"}`, by journal key."""
    lock_folder = lock_folder or LOCKS
    path = adb_path or adb.find_adb(env)
    start_server(path, run)
    chosen = adb.choose_device(devices(path, run), serial)
    device = make_device(path, chosen) if make_device else adb.Adb(path, chosen, run=run)
    try:
        key = device_module.device_key(chosen, device.shell(device_module.SERIAL_COMMAND))
        lock = _lock(key, "restore-%d" % os.getpid(), lock_folder, alive)
        try:
            journal = Journal(device, key, journal_folder)
            waiting, problems = _put_back(journal)
        except KeyboardInterrupt as stopped:
            if not journal.pending():
                raise
            raise _partly_restored(journal, "it was stopped") from stopped
        finally:
            lock.release()
    finally:
        device.close()
    stuck = {problem.key for problem in problems}
    return {"device": chosen, "putBack": [name for name in waiting if name not in stuck],
            "problems": [dataclasses.asdict(problem) for problem in problems]}


def setting_keys(tests, skipped_names) -> List[str]:
    """The settings a person is asked about: only those a stressor of this plan can change on this device (FR-S14)."""
    skipped = set(skipped_names or ())
    words = {SCREEN_TIMEOUT}
    for test in tests:
        for name, chance in ((test.get("recipe") or {}).get("stressors") or {}).items():
            changes = stressors.STRESSORS.get(name, {}).get("changes")
            if changes and recipes.chance_above_zero(chance) and name not in skipped:
                words.add(changes)
    return sorted(words)


def ask_consent(prepared: Prepared, tests, yes: bool, interactive: bool, json_mode: bool, ask=None, folder=CONSENT) -> List[str]:
    """The one question on a real phone (FR-C5); never under `--json` or without a terminal."""
    keys = setting_keys(tests, [name for name, _ in prepared.skipped])
    rules.ensure_consent(prepared.facts.key, prepared.facts.emulator, folder, keys, yes, interactive, json_mode, ask)
    return keys


# -- the backend ----------------------------------------------------------------------------------

def unknown(note: str) -> ColdStart:
    nothing = {kind: [] for kind in backend.KINDS}
    return ColdStart(backend.Backend(backend.UNKNOWN, nothing, [], note), {}, None)




def cold_start(prepared: Prepared, clock, sleep, spawn=in_a_daemon_thread, wait_s: Optional[float] = None) -> ColdStart:
    """Force-stop the app, start it and look at the hosts it calls (FR-S2).

    It is over when a production host shows, when `wait_s` has passed, or when the class is clear (only test hosts were
    called, or one that is not in the profile) and no new call came for `QUIET_S`; the observer goes on watching for the whole
    run. Fails closed: an unreadable clock, a log that cannot be read or a device that stops answering is class `unknown`.
    """
    wait_s = COLD_START_S if wait_s is None else wait_s
    device, app, profile = prepared.device, prepared.app, prepared.profile
    keeper, calls, kept, lines, stream = Keeper(app.package, profile), collections.Counter(), [], collections.deque(), None

    def arrived(line):
        keeper.learn(line)
        lines.append(line)
    try:
        device.shell("am force-stop " + app.package)
        now = read_clock(device)
        if now is None:
            return unknown("The device clock could not be read.")
        stream = LogStream(device, now.start, arrived, spawn=spawn, sleep=sleep, clock=clock)
        device.shell(app.launch_command)
        keeper.see_pids(measure.app_pids(device, app.package))
        started = last_call = clock()
        while True:
            while lines:
                line = lines.popleft()
                host = backend.counted_host(line, profile) if keeper.owns(line) else None
                if host is not None:
                    kept.append(line)
                    calls[host] += 1
                    last_call = clock()
            seen = backend.classify(kept, profile)
            cls = seen.cls
            decided = cls == backend.TEST or seen.hosts_by_kind["unlisted"]  # that will not change, unless to production
            if stream.failed is not None and cls != backend.PRODUCTION:
                return unknown("The device log could not be read: %s." % stream.failed)
            if cls == backend.PRODUCTION or clock() - started >= wait_s or (decided and clock() - last_call >= QUIET_S):
                return ColdStart(seen, dict(calls), datetime.datetime.now().isoformat(timespec="seconds"),
                                 stream.last_time)
            sleep(READ_STEP_S)
    except DeviceError as error:
        return unknown("The device gave no answer during the cold start: %s." % error)
    finally:
        if stream is not None:
            stream.stop()


def passive_backend(prepared: Prepared) -> ColdStart:
    """A guess for a dry run: the app's recent log lines. It launches nothing and decides nothing (FR-C3, FR-D8)."""
    device, package, profile = prepared.device, prepared.app.package, prepared.profile
    try:
        pids = set(measure.app_pids(device, package))
        text = device.shell(RECENT_LOG)
    except DeviceError as error:
        return unknown("The device gave no answer: %s." % error)
    calls, kept = collections.Counter(), []
    for line in filter(None, map(parse, text.splitlines())):
        host = backend.counted_host(line, profile) if line.pid in pids else None
        if host is not None:
            kept.append(line)
            calls[host] += 1
    result = backend.classify(kept, profile)
    note = PASSIVE_NOTE
    if result.note.endswith(backend.ANY_TAG_NOTE):  # that sentence is a warning a guess must not lose
        note = PASSIVE_NOTE + "." + backend.ANY_TAG_NOTE
    return ColdStart(dataclasses.replace(result, note=note), dict(calls), None)
