"""Replay of one recorded test (FR-F3, FR-F6, FR-C7): find it, check its files, build the test, class the result.

Nothing here talks to a device. `load` finds the run, the test and (for a finding) the finding; `build_test` makes
the test dict `bursts.run_test` replays: the recorded event lists and stressor values, byte for byte, never made
again from the seed (NFR-6). `classify` says how faithful the replay is, and `record` counts how often a finding
came back in the original run's `results.json`.
"""
import collections
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import events, findings, manifest as manifests, runfolder
from .errors import Refused

TARGET = re.compile(r"^(F-[0-9]{4,}|t[0-9]+)$")
MANIFEST = manifests.FILE_NAME

Replay = collections.namedtuple("Replay", "run_folder results test_id finding manifest test_folder")


def load(root, target, run_ref):
    """The `Replay` of `target` (`F-NNNN` or `tN`) in run `run_ref` under `root`; `Refused` when it cannot be found."""
    if not isinstance(target, str) or not TARGET.fullmatch(target):
        raise Refused("%r is not something to replay: give a finding such as F-0003 or a test such as t2." % (target,))
    run_folder = runfolder.find_run(root, run_ref)
    results = runfolder.read_json(run_folder / runfolder.RESULTS)
    if not isinstance(results, dict):
        raise Refused("Strata could not read %s: it is not a results file." % (run_folder / runfolder.RESULTS))
    finding = None
    if target.startswith("F-"):
        finding = next((f for f in results.get("findings") or [] if isinstance(f, dict) and f.get("id") == target), None)
        if finding is None:
            raise Refused("Run %s has no finding %s." % (run_ref, target))
        test_id = (finding.get("first") or {}).get("test")
        if not isinstance(test_id, str) or not TARGET.fullmatch(test_id) or test_id.startswith("F-"):
            raise Refused("Finding %s does not say which test showed it first, so it cannot be replayed." % target)
    else:
        test_id = target
        if not any(isinstance(t, dict) and t.get("id") == test_id for t in results.get("tests") or []):
            raise Refused("Run %s has no test %s." % (run_ref, target))
    test_folder = run_folder / runfolder.TESTS / test_id
    recorded = manifests.read_manifest(test_folder / MANIFEST)
    return Replay(run_folder, results, test_id, finding, recorded, test_folder)


def _outside(name):
    """True when `name` is not a plain relative path: absolute (either style), a drive, or a `..` part."""
    if os.path.isabs(name) or PurePosixPath(name).is_absolute() or PureWindowsPath(name).anchor:
        return True
    if name.startswith(("/", "\\")):
        return True
    return ".." in re.split(r"[\\/]", name)


def check_files(manifest, test_folder):
    """The event-list files of the manifest as `[(n, absolute path)]`, or `Refused` naming the first bad one.

    Every `eventsFile` must be relative, free of `..`, resolve (symlinks followed) inside the test folder and
    exist. Nothing is read: a manifest edited by hand must not send a file from elsewhere to the device.
    """
    bursts = manifest.get("bursts")
    if not isinstance(bursts, list) or not bursts:
        raise Refused("The manifest in %s records no bursts, so there is nothing to replay." % test_folder)
    inside = os.path.realpath(test_folder)
    files = []
    for index, burst in enumerate(sorted(bursts, key=lambda b: b.get("n") if isinstance(b, dict) and isinstance(b.get("n"), int) else 0)):
        name = burst.get("eventsFile") if isinstance(burst, dict) else None
        if not isinstance(name, str) or not name:
            raise Refused("Burst %d in the manifest of %s has no events file, so it cannot be replayed." % (index + 1, test_folder))
        number = burst.get("n")
        if isinstance(number, bool) or not isinstance(number, int):
            raise Refused("Burst %d in the manifest of %s has no burst number (%s)." % (index + 1, test_folder, name))
        if _outside(name):
            raise Refused("The events file %s is not inside the test folder %s; Strata does not send it." % (name, test_folder))
        path = os.path.realpath(os.path.join(test_folder, name))
        if os.path.commonpath([inside, path]) != inside or path == inside:
            raise Refused("The events file %s leads outside the test folder %s; Strata does not send it." % (name, test_folder))
        if not os.path.isfile(path):
            raise Refused("The events file %s is missing from %s, so this test cannot be replayed." % (name, test_folder))
        files.append((number, Path(os.path.join(test_folder, name))))
    return files


def _count(path):
    try:
        with open(path, "rb") as handle:
            return events.count_events(handle.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError) as problem:
        raise Refused("The events file %s cannot be read: %s." % (path, problem))


def build_test(replay, catalogue, until_first):
    """The test dict to run: `t1`, the recorded recipe and seed, today's catalogue entry, the recorded files."""
    recorded = replay.manifest
    files = check_files(recorded, replay.test_folder)
    seed = recorded.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise Refused("The manifest of %s has no seed, so this test cannot be replayed." % replay.test_id)
    recipe = recorded.get("recipe")
    if not isinstance(recipe, dict):
        raise Refused("The manifest of %s has no recipe, so this test cannot be replayed." % replay.test_id)
    screen_id = ((recorded.get("start") or {}).get("screen") or {}).get("id")
    entry = next((s for s in catalogue if s.get("id") == screen_id), None) if isinstance(screen_id, str) else None
    if entry is None:
        raise Refused("The screen %s of test %s is not in today's catalogue, so it cannot be replayed."
                      % (screen_id, replay.test_id))
    seeds = {b.get("n"): b.get("seed") for b in recorded["bursts"]}
    bursts, total = [], 0
    for number, path in files:
        burst_seed = seeds.get(number)
        bursts.append({"n": number, "eventsFile": str(path),
                       "seed": burst_seed if isinstance(burst_seed, int) and not isinstance(burst_seed, bool) else None})
        total += _count(path)
    target = replay.finding["id"] if replay.finding else replay.test_id
    return {
        "id": "t1", "n": 1, "screen": dict(entry), "recipe": dict(recipe), "seed": seed, "events": total,
        "replay": {"bursts": bursts, "stressors": manifests.stressor_order(recorded),
                   "untilFirst": bool(until_first), "folder": str(replay.test_folder)},
        "replayOf": {"run": replay.results.get("runId"), "target": target},
    }


def current_manifest(app_block, backend, device_block, start):
    """What `findings.replay_class` compares with the recorded manifest: the same sections, as of now."""
    return manifests.Manifest("", app_block, backend, device_block, start, None, None).to_dict()


def classify(recorded, current):
    """`(class, differs)` of a replay. The lists are sent unchanged in P1, so no change to them is ever listed."""
    return findings.replay_class(recorded, current, lists_changed=())


def came_back(replay, new_results):
    """True when the replay run shows the finding again (same kind and signature); for a test, any finding."""
    shown = [f for f in (new_results or {}).get("findings") or [] if isinstance(f, dict)]
    if replay.finding is None:
        return bool(shown)
    return any(f.get("kind") == replay.finding.get("kind") and f.get("signature") == replay.finding.get("signature")
               for f in shown)


def record(replay, came_back, cls, differs):
    """Count this replay in the original run's finding: its class, what differed, `reproduced` (+1 of, +1 times)."""
    if replay.finding is None:
        return
    path = replay.run_folder / runfolder.RESULTS
    results = runfolder.read_json(path)  # again: the file may have changed since `load`
    finding = next((f for f in results.get("findings") or [] if f.get("id") == replay.finding["id"]), None)
    if finding is None:
        return
    shown = finding.setdefault("replay", {})
    before = shown.get("reproduced") or {}
    times, of = before.get("times", 0), before.get("of", 0)
    shown.update({"class": cls, "differs": list(differs),
                  "reproduced": {"times": times + (1 if came_back else 0), "of": of + 1}})
    runfolder.write_json(path, results)
