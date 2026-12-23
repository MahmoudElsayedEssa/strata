"""History across runs: `<runs>/index.json` (FR-R5, FR-U5).

A later run *covers* a finding only when it ran the same screen with the same recipe content to completion, with at
least as many events as it took to hit the finding the first time. Random testing can miss a bug by chance, so no
state here ever says the problem is gone: a finding is `new`, `seen`, `quiet` (not seen in covering runs) or
`uncovered` (no covering run since it was last seen). Nothing here talks to a device.
"""
import bisect
import json
import math
import os
import re
import threading
import time
from pathlib import Path

from strata import SCHEMA
from strata import lock as pidlock
from strata import runfolder
from strata.errors import Refused

INDEX = "index.json"
COVERING_STATES = ("passed", "found")
UNKNOWN_DEVICE = "unknown model"
QUIET_SHOWN = 5  # covering runs named for a quiet finding; all of them are counted
LOCK = "index.lock"
LOCK_WAIT = 5.0  # seconds a run waits for another run to finish writing the index
LOCK_STEP = 0.05
STALE_AGE = 60.0  # seconds: a lock this old is stale whatever its text says (a write under it takes far less)
BLANK_STALE_AGE = 2.0  # seconds: an empty or non-digit lock this old was left by an owner that died before its pid

_RUN_ID = re.compile(r"run-([0-9]{8})-([0-9]{6})(?:-([0-9]+))?")


def finding_key(f):
    """The registry key of a finding: its kind and signature, so the same problem in two runs is one entry."""
    return "%s|%s" % (f.get("kind"), f.get("signature"))


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _number(value):
    """A finite number, else None (the index is read by a page's JSON parser: no NaN, no Infinity)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _run_key(run_id):
    """Sort key of a run id: date, time, then the `-n` suffix as a number (a run id without the form sorts first)."""
    found = _RUN_ID.fullmatch(run_id) if isinstance(run_id, str) else None
    if not found:
        return ("", "", 0, str(run_id))
    return (found.group(1), found.group(2), int(found.group(3) or 1), run_id)


def events_to_hit(results, finding):
    """Events sent before the finding's first sighting: the bursts before it, plus its event position.

    With no event position the whole burst counts. None when the test, the burst or a figure is unknown, and
    when any burst from 1 up to the finding's is missing (a too-low figure would let a short run look like cover).
    """
    first = finding.get("first") or {}
    burst = first.get("burst")
    if not _whole(burst) or burst < 1:  # bursts count from 1
        return None
    test = next((t for t in results.get("tests") or [] if t.get("id") == first.get("test")), None)
    if test is None:
        return None
    bursts, given = {}, {}
    for entry in test.get("bursts") or []:
        if not isinstance(entry, dict):
            return None
        number, events = entry.get("n"), entry.get("events")
        if not _whole(number):
            continue
        if number in given and given[number] != events:  # one burst, two counts: nothing can be trusted
            return None
        given[number] = events
        if _whole(events):
            bursts[number] = events
    event = first.get("event")
    needed = range(1, burst) if event is not None else range(1, burst + 1)
    if any(number not in bursts for number in needed):  # a missing burst would make the figure too low
        return None
    total = sum(bursts[number] for number in range(1, burst))
    if event is not None:
        return total + event if _whole(event) else None
    return total + bursts[burst]


def _spent(test):
    """The events of its plan a test went through: what it sent and the taps it could not aim. `events_to_hit` counts the
    same places, so a run that repeats the first one covers it."""
    events = test.get("events") or {}
    sent, left_out = events.get("sent"), (events.get("taps") or {}).get("leftOut", 0)
    return sent + left_out if _whole(sent) and _whole(left_out) else None


def _screen_id(test):
    screen = test.get("screen")
    return screen.get("id") if isinstance(screen, dict) else screen


def _covering(screen, digest, sent, want_screen, want_digest, needed):
    """The one rule: same screen, same recipe content, at least `needed` events; anything unknown never covers."""
    return (want_screen is not None and screen == want_screen and want_digest is not None and digest == want_digest
            and _whole(needed) and _whole(sent) and sent >= needed)


def covers(test, screen_id, digest, needed):
    """True when this `tests[]` entry is a covering run of a finding: see the module note.

    A digest or a number of events that is unknown (None) never covers: Strata does not claim a reassurance it
    cannot back.
    """
    if test.get("state") not in COVERING_STATES:
        return False
    return _covering(_screen_id(test), (test.get("recipe") or {}).get("digest"), _spent(test),
                     screen_id, digest, needed)




def _empty():
    return {"schema": SCHEMA, "runs": [], "findings": {}, "trends": {}}


def _dicts(value):
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def _check(index):
    """The index when it has the shape of a Strata history, else ValueError (code below relies on this shape)."""
    if not isinstance(index, dict) or not _dicts(index.get("runs")) or not isinstance(index.get("findings"), dict) \
            or not isinstance(index.get("trends"), dict):
        raise ValueError("not a Strata history")
    if not all(_dicts(run.get("covered", [])) for run in index["runs"]):
        raise ValueError("not a Strata history")
    for entry in index["findings"].values():
        if not isinstance(entry, dict) or not isinstance(entry.get("runs"), list) \
                or not all(isinstance(r, str) for r in entry["runs"]):
            raise ValueError("not a Strata history")
    for series_list in index["trends"].values():
        if not _dicts(series_list) or not all(_dicts(series.get("points")) for series in series_list):
            raise ValueError("not a Strata history")
    return index


def _read_index(root):
    """The checked index, or an empty one when there is no file. ValueError when it is not a history; an OSError
    from reading is raised as it is (a good history is never set aside because it could not be read)."""
    path = Path(root) / INDEX
    if not path.exists():
        return _empty()
    with open(path, "rb") as handle:
        data = json.loads(handle.read().decode("utf-8"))
    return _check(data)


def load(root):
    """The index of the runs folder; an empty one when there is none. `Refused` naming the file when unreadable."""
    path = Path(root) / INDEX
    try:
        return _read_index(root)
    except (OSError, ValueError) as error:
        raise Refused("Strata could not read %s: %s" % (path, error))


def _device_name(device):
    device = device or {}
    return device.get("model") or UNKNOWN_DEVICE


def _app_name(app):
    app = app or {}
    parts = [app.get("package"), app.get("versionName"), app.get("buildType")]
    return " ".join(str(part) for part in parts if part)


def _covered(tests):
    """`covered[{screen, digest, sent}]`: the most events each screen and recipe content got to completion."""
    best = {}
    for test in tests:
        recipe = test.get("recipe") or {}
        screen, digest = _screen_id(test), recipe.get("digest")
        sent = _spent(test)
        if test.get("state") not in COVERING_STATES or screen is None or digest is None or not _whole(sent):
            continue
        key = (screen, digest)
        best[key] = max(best.get(key, 0), sent)
    return [{"screen": screen, "digest": digest, "sent": sent} for (screen, digest), sent in sorted(best.items())]


def _run_entry(results):
    counts = {}
    for test in results.get("tests") or []:
        state = test.get("state")
        counts[state] = counts.get(state, 0) + 1
    return {
        "runId": results.get("runId"), "folder": results.get("folder"), "status": results.get("status"),
        "exitCode": results.get("exitCode"), "startedAt": results.get("startedAt"), "endedAt": results.get("endedAt"),
        "device": _device_name(results.get("device")), "app": _app_name(results.get("app")),
        "backend": (results.get("backend") or {}).get("class"), "tests": counts,
        "findings": len(results.get("findings") or []), "restored": results.get("restored"),
        "reason": results.get("reason"), "covered": _covered(results.get("tests") or []),
    }


def _point(run_id, test):
    metrics = test.get("metrics")
    if not isinstance(metrics, dict):
        return None
    point = {
        "runId": run_id,
        "jankyPct": _number((metrics.get("frames") or {}).get("jankyPct")),
        "cpuPer1k": _number((metrics.get("cpu") or {}).get("per1kEvents")),
        "rssPeakMb": _number((metrics.get("memory") or {}).get("rssPeakMb")),
    }
    return point if any(point[key] is not None for key in ("jankyPct", "cpuPer1k", "rssPeakMb")) else None


def _update_trends(trends, results):
    run_id = results.get("runId")
    device = _device_name(results.get("device"))
    build_type = (results.get("app") or {}).get("buildType")
    for test in results.get("tests") or []:
        screen, digest = _screen_id(test), (test.get("recipe") or {}).get("digest")
        point = _point(run_id, test) if test.get("state") in COVERING_STATES else None
        if screen is None or point is None:
            continue
        series_list = trends.setdefault(screen, [])
        series = next((s for s in series_list if (s.get("device"), s.get("buildType"), s.get("digest"))
                       == (device, build_type, digest)), None)
        if series is None:
            series = {"device": device, "buildType": build_type, "digest": digest, "points": []}
            series_list.append(series)
        points = [p for p in series["points"] if p.get("runId") != run_id] + [point]
        series["points"] = sorted(points, key=lambda p: _run_key(p.get("runId")))


def _drop_run_from_trends(trends, run_id):
    for screen in list(trends):
        kept = []
        for series in trends[screen]:
            series["points"] = [p for p in series["points"] if p.get("runId") != run_id]
            if series["points"]:
                kept.append(series)
        if kept:
            trends[screen] = kept
        else:
            del trends[screen]


def _update_findings(registry, results):
    """Add this run's findings to the registry; returns `{finding id: history}`."""
    run_id = results.get("runId")
    for key in list(registry):  # a run written again starts from nothing of its own
        entry = registry[key]
        entry["runs"] = [r for r in entry["runs"] if r != run_id]
        if not entry["runs"]:
            del registry[key]
        else:
            entry["firstRun"], entry["lastRun"] = entry["runs"][0], entry["runs"][-1]
    tests = {t.get("id"): t for t in results.get("tests") or []}
    given = {}
    for finding in results.get("findings") or []:
        if not isinstance(finding.get("kind"), str) or not isinstance(finding.get("signature"), str):
            continue
        key = finding_key(finding)
        test = tests.get((finding.get("first") or {}).get("test")) or {}
        sighting = {"screen": _screen_id(test), "digest": (test.get("recipe") or {}).get("digest"),
                    "eventsToHit": events_to_hit(results, finding)}
        entry = registry.get(key)
        if entry is None:
            entry = registry[key] = dict(sighting, kind=finding["kind"], signature=finding["signature"], runs=[])
        elif (entry.get("eventsToHit") is None or entry.get("digest") is None) \
                and all(value is not None for value in sighting.values()):
            entry.update(sighting)  # screen, recipe and count from one sighting, never mixed
        if run_id not in entry["runs"]:
            entry["runs"].append(run_id)
            entry["runs"].sort(key=_run_key)
        entry["firstRun"], entry["lastRun"] = entry["runs"][0], entry["runs"][-1]
        count = len(entry["runs"])
        given[finding.get("id")] = {"state": "new" if count == 1 else "seen", "seenCount": count,
                                    "firstRun": entry["firstRun"], "quietRuns": 0, "since": None}
    return given


def _set_aside(root, run_id, error):
    path = Path(root) / INDEX
    name = run_id if isinstance(run_id, str) and _RUN_ID.fullmatch(run_id) else "unknown"
    aside = Path(root) / ("index.unreadable-%s.json" % name)
    number = 2
    while aside.exists():  # an earlier unreadable index is never overwritten
        aside = Path(root) / ("index.unreadable-%s-%d.json" % (name, number))
        number += 1
    try:
        path.replace(aside)
    except OSError as problem:
        return "The history file %s could not be read (%s) and could not be moved aside (%s); a new one replaces it." % (
            path, error, problem)
    return "The history file could not be read (%s); it was kept as %s and a new one was started." % (error, aside)


_THREADS = threading.Lock()


class _IndexLock:
    """`<runs>/index.lock`, made exclusively and holding the pid of its owner. Never raises: when the lock cannot be
    taken within `wait` seconds (or cannot be made at all) the run goes on without it, and `note` says so."""

    def __init__(self, root, clock, sleep, alive, wait, now=time.time):
        self.path = Path(root) / LOCK
        self.clock, self.sleep, self.alive, self.wait, self.now = clock, sleep, alive, wait, now
        self.held = False
        self.note = None

    def _try(self):
        """True when taken; False when another run holds it; raises OSError when it cannot be made."""
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
        return True

    @staticmethod
    def _pid(text):
        """The pid in `text`, or None: only ASCII digits, 1 to 2**32-1 (0 would signal a group, more wraps on
        Windows), and an int() that does not raise (newer Pythons limit the digits)."""
        if not (text.isdecimal() and text.isascii()):
            return None
        try:
            pid = int(text)
        except (ValueError, OverflowError):
            return None
        return pid if 1 <= pid <= 2 ** 32 - 1 else None

    def _stale(self):
        """True when the lock is stale or gone, so the caller tries again (a stale lock is removed here).

        Rules, in order: (1) older than STALE_AGE by file time (read before the text) is stale whatever the bytes;
        (2) the text is a pid only when it is all decimal digits and `alive` answers without raising (a huge or
        odd number is "not a pid"); (3) our own pid is our leftover (a failed unlink on Windows): taken at once;
        (4) a pid whose process is gone is stale; (5) not a pid and older than BLANK_STALE_AGE is stale (an
        empty lock younger than that is its owner writing its pid right now). A lock taken over for its age alone
        while its process is alive adds a note: that run may still have been writing.
        """
        try:
            before = self.path.stat()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        age = self.now() - before.st_mtime
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        try:
            text = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            text = ""  # unreadable bytes are not a pid
        pid_alive = None  # None: not a pid
        pid = self._pid(text)
        if text == str(os.getpid()):
            age = STALE_AGE  # our own leftover: no wait, no note
        elif pid is not None:
            try:
                pid_alive = bool(self.alive(pid))
            except (ValueError, OverflowError, OSError):
                pid_alive = None
        if age >= STALE_AGE:
            note = bool(pid_alive)
        elif pid_alive is not None:
            if pid_alive:
                return False
            note = False
        elif age < BLANK_STALE_AGE:
            return False
        else:
            note = False
        try:
            again = self.path.stat()
            if again.st_mtime_ns == before.st_mtime_ns and self.path.read_bytes() == raw:
                self.path.unlink()
                if note:
                    self._say("index.lock of process %s was older than %g s and was taken over; if that run was still "
                              "writing, its entry may be missing from the history." % (text, STALE_AGE))
            return True
        except FileNotFoundError:
            return True  # someone else removed it: try again
        except OSError:
            return False

    def _say(self, sentence):
        self.note = sentence if not self.note else self.note + " " + sentence

    def __enter__(self):
        deadline = self.clock() + self.wait
        try:
            while True:
                if self._try():
                    self.held = True
                    return self
                if self._stale():
                    continue
                if self.clock() >= deadline:
                    self._say("Another run was still writing the history file; Strata went on without the lock "
                              "(%s) after %g seconds, so an entry of that run may be missing." % (self.path, self.wait))
                    return self
                self.sleep(LOCK_STEP)
        except OSError as error:
            self._say("The history lock %s could not be made (%s); Strata went on without it." % (self.path, error))
            return self

    def __exit__(self, *exc):
        if self.held:
            try:
                if self.path.read_text(encoding="utf-8").strip() == str(os.getpid()):  # not one taken over from us
                    self.path.unlink()
            except (OSError, ValueError):
                pass


def update(root, results, clock=time.monotonic, sleep=time.sleep, alive=pidlock.pid_alive, wait=LOCK_WAIT,
           now=time.time):
    """Add one run's `results` to `<root>/index.json`; returns `{finding id: history}` for this run's findings.

    The same run id written again replaces its entry. An index that is not a Strata history (bad JSON, bad shape) is
    moved aside to `index.unreadable-<runId>.json` (`-2`, `-3` when taken), a new one is started, and the return
    carries a sentence under `"_note"`; an index that cannot be read at all (an OSError) is raised, never discarded. The read-modify-write is
    under `<root>/index.lock` (see `_IndexLock`; a lock not taken within `wait` seconds adds a note and goes on).
    A write failure is raised (the caller decides: a run never stops for it).
    The file lock is per process (a lock with our own pid is our own leftover); `_THREADS` serialises the threads
    of this process (the `strata ui` server), so that rule only ever meets a real leftover. A thread of this process
    waits on `_THREADS` without a limit: the other thread's write is short and its own file-lock wait is bounded.
    """
    root = Path(root)
    run_id = results.get("runId")
    with _THREADS, _IndexLock(root, clock, sleep, alive, wait, now) as guard:
        notes = [guard.note] if guard.note else []
        try:
            index = _read_index(root)
        except ValueError as error:
            notes.append(_set_aside(root, run_id, error))
            index = _empty()
        index["runs"] = [r for r in index["runs"] if r.get("runId") != run_id] + [_run_entry(results)]
        index["runs"].sort(key=lambda r: _run_key(r.get("runId")), reverse=True)  # newest first
        _drop_run_from_trends(index["trends"], run_id)
        _update_trends(index["trends"], results)
        given = _update_findings(index["findings"], results)
        index["schema"] = SCHEMA
        runfolder.write_json(root / INDEX, index)
    if notes:
        given["_note"] = " ".join(notes)
    return given


def _day(run):
    started = run.get("startedAt")
    if isinstance(started, str) and len(started) >= 10:
        return started[:10]
    found = _RUN_ID.fullmatch(run.get("runId") or "")
    if found:
        stamp = found.group(1)
        return "%s-%s-%s" % (stamp[:4], stamp[4:6], stamp[6:8])
    return None


def finding_states(index):
    """One row per finding in the registry, newest sighting first, with its state (FR-R5, FR-U5).

    `new`/`seen` when the newest run saw it; else `quiet` when runs after the last sighting covered it (`quietRuns` of
    them; `quiet` names the newest `QUIET_SHOWN` with their build and device), else `uncovered` since the date of the
    last sighting.
    """
    runs = sorted(index.get("runs") or [], key=lambda r: _run_key(r.get("runId")))
    order = [_run_key(r.get("runId")) for r in runs]
    covering = {}  # (screen, digest) -> [(place in `runs`, events sent)], in run order
    for place, run in enumerate(runs):
        for entry in run.get("covered") or []:
            if _whole(entry.get("sent")):
                covering.setdefault((entry.get("screen"), entry.get("digest")), []).append((place, entry["sent"]))
    rows = []
    for key, entry in (index.get("findings") or {}).items():
        seen = sorted(entry.get("runs") or [], key=_run_key)
        last = seen[-1] if seen else entry.get("lastRun")
        row = {"key": key, "kind": entry.get("kind"), "signature": entry.get("signature"),
               "screen": entry.get("screen"), "firstRun": seen[0] if seen else entry.get("firstRun"),
               "lastRun": last,
               "seenCount": len(seen), "state": None, "quietRuns": 0, "quiet": [], "since": None}
        if runs and last == runs[-1].get("runId"):
            row["state"] = "new" if len(seen) == 1 else "seen"
        else:
            after, needed = bisect.bisect_right(order, _run_key(last)), entry.get("eventsToHit")
            known = _whole(needed) and entry.get("screen") is not None and entry.get("digest") is not None
            sent = covering.get((entry.get("screen"), entry.get("digest")), []) if known else []
            places = sorted({place for place, events in sent[bisect.bisect_left(sent, (after, -1)):] if events >= needed})
            if places:
                row["state"], row["quietRuns"] = "quiet", len(places)
                row["quiet"] = [{"runId": runs[i].get("runId"), "build": runs[i].get("app"), "device": runs[i].get("device")}
                                for i in reversed(places[-QUIET_SHOWN:])]
            else:
                row["state"] = "uncovered"
                row["since"] = _day(next((r for r in runs if r.get("runId") == last), {"runId": last}))
        rows.append(row)
    rows.sort(key=lambda r: _run_key(r["lastRun"]), reverse=True)
    return rows
