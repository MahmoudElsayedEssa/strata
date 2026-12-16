"""History across runs: `<runs>/index.json` (FR-R5, FR-U5).

A later run *covers* a finding only when it ran the same screen with the same recipe content to completion, with at
least as many events as it took to hit the finding the first time. Random testing can miss a bug by chance, so no
state here ever says the problem is gone: a finding is `new`, `seen`, `quiet` (not seen in covering runs) or
`uncovered` (no covering run since it was last seen). Nothing here talks to a device.
"""
import math
import re
from pathlib import Path

from strata import runfolder
from strata.errors import Refused

INDEX = "index.json"
SCHEMA = "strata/1"
COVERING_STATES = ("passed", "found")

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

    With no event position the whole burst counts. None when the test, the burst or a figure is unknown.
    """
    first = finding.get("first") or {}
    burst = first.get("burst")
    if not _whole(burst):
        return None
    test = next((t for t in results.get("tests") or [] if t.get("id") == first.get("test")), None)
    if test is None:
        return None
    total, own = 0, None
    for entry in test.get("bursts") or []:
        number, events = entry.get("n"), entry.get("events")
        if not _whole(number) or not _whole(events):
            return None
        if number < burst:
            total += events
        elif number == burst:
            own = events
    event = first.get("event")
    if event is not None:
        return total + event if _whole(event) else None
    return None if own is None else total + own


def _screen_id(test):
    screen = test.get("screen")
    return screen.get("id") if isinstance(screen, dict) else screen


def covers(test, screen_id, digest, needed):
    """True when this `tests[]` entry is a covering run of a finding: see the module note.

    A digest or a number of events that is unknown (None) never covers: Strata does not claim a reassurance it
    cannot back.
    """
    if test.get("state") not in COVERING_STATES:
        return False
    if screen_id is None or _screen_id(test) != screen_id:
        return False
    recipe = test.get("recipe") or {}
    if digest is None or recipe.get("digest") != digest:
        return False
    sent = (test.get("events") or {}).get("sent")
    return _whole(needed) and _whole(sent) and sent >= needed


def _covers_entry(entry, screen_id, digest, needed):
    return (screen_id is not None and entry.get("screen") == screen_id and digest is not None
            and entry.get("digest") == digest and _whole(needed) and _whole(entry.get("sent"))
            and entry["sent"] >= needed)


def _empty():
    return {"schema": SCHEMA, "runs": [], "findings": {}, "trends": {}}


def _check(index):
    if not isinstance(index, dict) or not isinstance(index.get("runs"), list) \
            or not isinstance(index.get("findings"), dict) or not isinstance(index.get("trends"), dict):
        raise ValueError("not a Strata history")
    return index


def load(root):
    """The index of the runs folder; an empty one when there is none. `Refused` naming the file when unreadable."""
    path = Path(root) / INDEX
    if not path.exists():
        return _empty()
    data = runfolder.read_json(path)
    try:
        return _check(data)
    except ValueError as error:
        raise Refused("Strata could not read %s: %s" % (path, error))


def _device_name(device):
    device = device or {}
    return device.get("model") or device.get("serial")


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
        sent = (test.get("events") or {}).get("sent")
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
        entry["runs"] = [r for r in entry.get("runs", []) if r != run_id]
        if not entry["runs"]:
            del registry[key]
    tests = {t.get("id"): t for t in results.get("tests") or []}
    given = {}
    for finding in results.get("findings") or []:
        if not isinstance(finding.get("kind"), str) or not isinstance(finding.get("signature"), str):
            continue
        key = finding_key(finding)
        entry = registry.get(key)
        if entry is None:
            test = tests.get((finding.get("first") or {}).get("test")) or {}
            entry = registry[key] = {
                "kind": finding["kind"], "signature": finding["signature"], "screen": _screen_id(test),
                "digest": (test.get("recipe") or {}).get("digest"), "eventsToHit": events_to_hit(results, finding),
                "runs": [], "firstRun": run_id, "lastRun": run_id}
        elif entry.get("eventsToHit") is None:
            entry["eventsToHit"] = events_to_hit(results, finding)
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
    aside = Path(root) / ("index.unreadable-%s.json" % run_id)
    try:
        path.replace(aside)
    except OSError as problem:
        return "The history file %s could not be read (%s) and could not be moved aside (%s); a new one replaces it." % (
            path, error, problem)
    return "The history file could not be read (%s); it was kept as %s and a new one was started." % (error, aside)


def update(root, results):
    """Add one run's `results` to `<root>/index.json`; returns `{finding id: history}` for this run's findings.

    The same run id written again replaces its entry. An index that cannot be read is moved aside to
    `index.unreadable-<runId>.json`, a new one is started, and the return carries a sentence under `"_note"`.
    A write failure is raised (the caller decides: a run never stops for it).
    """
    root = Path(root)
    note = None
    try:
        index = load(root)
    except Refused as error:
        note = _set_aside(root, results.get("runId"), error)
        index = _empty()
    run_id = results.get("runId")
    index["runs"] = [r for r in index["runs"] if r.get("runId") != run_id] + [_run_entry(results)]
    index["runs"].sort(key=lambda r: _run_key(r.get("runId")), reverse=True)  # newest first
    _drop_run_from_trends(index["trends"], run_id)
    _update_trends(index["trends"], results)
    given = _update_findings(index["findings"], results)
    index["schema"] = SCHEMA
    runfolder.write_json(root / INDEX, index)
    if note:
        given["_note"] = note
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

    `new`/`seen` when the newest run saw it; else `quiet` when runs after the last sighting covered it (their count
    and each one's build and device), else `uncovered` since the date of the last sighting.
    """
    runs = sorted(index.get("runs") or [], key=lambda r: _run_key(r.get("runId")))
    newest = runs[-1].get("runId") if runs else None
    rows = []
    for key, entry in (index.get("findings") or {}).items():
        seen = entry.get("runs") or []
        last = entry.get("lastRun")
        row = {"key": key, "kind": entry.get("kind"), "signature": entry.get("signature"),
               "screen": entry.get("screen"), "firstRun": entry.get("firstRun"), "lastRun": last,
               "seenCount": len(seen), "state": None, "quietRuns": 0, "quiet": [], "since": None}
        if last == newest:
            row["state"] = "new" if len(seen) == 1 else "seen"
        else:
            after = [r for r in runs if _run_key(r.get("runId")) > _run_key(last) and any(
                _covers_entry(c, entry.get("screen"), entry.get("digest"), entry.get("eventsToHit"))
                for c in r.get("covered") or [])]
            if after:
                row["state"] = "quiet"
                row["quiet"] = [{"runId": r.get("runId"), "build": r.get("app"), "device": r.get("device")}
                                for r in reversed(after)]
                row["quietRuns"] = len(after)
            else:
                row["state"] = "uncovered"
                row["since"] = _day(next((r for r in runs if r.get("runId") == last), {"runId": last}))
        rows.append(row)
    rows.sort(key=lambda r: _run_key(r["lastRun"]), reverse=True)
    return rows
