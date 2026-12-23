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

from . import (backend as hosts, device, events, findings, manifest as manifests, manifests as writer, recipes,
               runfolder)
from .errors import Refused

MANIFEST = manifests.FILE_NAME

NO_TAP_MIN_DRAG_PX = 100  # a shorter drag is a tap (`events._scroll` is at least 40% of the area tall)
_N = "(0|[1-9][0-9]{0,4})"  # a coordinate, or a hold in ms; no leading zero, so a number reads one way
_S = "([1-9][0-9]{0,2})"    # steps of a drag or a pinch (the values `events.make_burst` writes are checked below)
SCROLL_STEPS, FLING_STEPS, PINCH_STEPS = 20, 5, 10  # as written by `events._scroll`, `_fling`, `_pinch` (events.py has no names)
MAX_EVENTS_FILE_BYTES = 1024 * 1024  # a burst is at most `recipes.MAX_BURST` lines of under 200 bytes
MAX_BACKGROUND_S = 60                # `background` waits at most this long (a run waits 5 s)
# The grammar of `events.make_burst`, nothing wider: a line Strata does not write is never sent (full match each).
MARKER = re.compile(r"RunCmd\(log -t STRATA t[1-9][0-9]{0,5}b[1-9][0-9]{0,5}e[1-9][0-9]{0,8}\)")
TAP = re.compile(r"Tap\(%s,%s\)" % (_N, _N))
HOLD = re.compile(r"PressAndHold\(%s,%s,%s\)" % (_N, _N, _N))
DRAG = re.compile(r"Drag\(%s,%s,%s,%s,%s\)" % (_N, _N, _N, _N, _S))
PINCH = re.compile(r"PinchZoom\(%s,%s,%s,%s,%s,%s,%s,%s,%s\)" % ((_N,) * 8 + (_S,)))
BACK = re.compile(r"DispatchPress\(KEYCODE_BACK\)")
TEXT = re.compile(r"DispatchString\([a-z0-9]{1,12}\)")
_EFFECTS = ("applied", "no-effect", "failed")

Replay = collections.namedtuple("Replay", "run_folder results test_id finding manifest test_folder")


def load(root, target, run_ref):
    """The `Replay` of `target` (`F-NNNN` or `tN`) in run `run_ref` under `root`; `Refused` when it cannot be found."""
    if not isinstance(target, str) or not findings.TARGET.fullmatch(target):
        raise Refused("%r is not something to replay: give a finding such as F-0003 or a test such as t2." % (target,))
    run_folder = runfolder.find_run(root, run_ref)
    results = runfolder.read_json(run_folder / runfolder.RESULTS)
    if not isinstance(results, dict):
        raise Refused("Strata could not read %s: it is not a results file." % (run_folder / runfolder.RESULTS))
    finding = None
    if target.startswith("F-"):
        listed = results.get("findings")
        if not isinstance(listed, list):
            raise Refused("Run %s has no list of findings in its results, so %s cannot be replayed." % (run_ref, target))
        finding = next((f for f in listed if isinstance(f, dict) and f.get("id") == target), None)
        if finding is None:
            raise Refused("Run %s has no finding %s." % (run_ref, target))
        first = finding.get("first")
        test_id = first.get("test") if isinstance(first, dict) else None
        if not isinstance(test_id, str) or not findings.TARGET.fullmatch(test_id) or test_id.startswith("F-"):
            raise Refused("Finding %s does not say which test showed it first, so it cannot be replayed." % target)
    else:
        test_id = target
        listed = results.get("tests")
        if not isinstance(listed, list) or not any(isinstance(t, dict) and t.get("id") == test_id for t in listed):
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
    """The event-list files of the manifest as `[(n, resolved path)]` in burst order, or `Refused` naming the first bad one.

    Burst numbers are whole numbers from 1 and not repeated. Every `eventsFile` must be relative, free of `..`,
    resolve (symlinks followed) inside the test folder and exist; the resolved path is what is returned and sent.
    Nothing is read: a manifest edited by hand must not send a file from elsewhere to the device.
    """
    bursts = manifest.get("bursts")
    if not isinstance(bursts, list) or not bursts:
        raise Refused("The manifest in %s records no bursts, so there is nothing to replay." % test_folder)
    numbered, seen = [], set()
    for index, burst in enumerate(bursts):
        number = burst.get("n") if isinstance(burst, dict) else None
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise Refused("Burst number %r in the manifest of %s is not a whole number from 1." % (number, test_folder))
        if number in seen:
            raise Refused("Burst number %d appears twice in the manifest of %s." % (number, test_folder))
        seen.add(number)
        numbered.append((number, burst))
    inside = os.path.realpath(test_folder)
    files = []
    for number, burst in sorted(numbered, key=lambda item: item[0]):
        name = burst.get("eventsFile")
        if not isinstance(name, str) or not name:
            raise Refused("Burst %d in the manifest of %s has no events file, so it cannot be replayed." % (number, test_folder))
        if _outside(name):
            raise Refused("The events file %s is not inside the test folder %s; Strata does not send it." % (name, test_folder))
        path = os.path.realpath(os.path.join(test_folder, name))
        if os.path.commonpath([inside, path]) != inside or path == inside:
            raise Refused("The events file %s leads outside the test folder %s; Strata does not send it." % (name, test_folder))
        if not os.path.isfile(path):
            raise Refused("The events file %s is missing from %s, so this test cannot be replayed." % (name, test_folder))
        files.append((number, Path(path)))
    return files


def _recorded_numbers(manifest):
    bursts = manifest.get("bursts")
    return {b["n"] for b in bursts if isinstance(b, dict) and isinstance(b.get("n"), int)
            and not isinstance(b.get("n"), bool)} if isinstance(bursts, list) else set()


def _chance_above_zero(manifest, name):
    recipe = manifest.get("recipe")
    chances = recipe.get("stressors") if isinstance(recipe, dict) else None
    chance = chances.get(name) if isinstance(chances, dict) else None
    return recipes.chance_above_zero(chance)


def check_stressors(manifest, where="this test"):
    """The recorded stressors as `[{order, burst, name, values, effect}]` by `order`, or `Refused` naming the bad one.

    A stressor is replayed only when the recipe gives it a chance above 0 (the rule consent and the dry run
    use), so no one is asked to agree to less than what is sent.
    """
    entries = manifest.get("stressors")
    if not isinstance(entries, list):
        raise Refused("The manifest of %s does not list its stressors, so this test cannot be replayed." % where)
    numbers, orders, bursts, checked = _recorded_numbers(manifest), set(), set(), []
    for place, entry in enumerate(entries, 1):
        name = entry.get("name") if isinstance(entry, dict) else None
        label = "Stressor %d%s in the manifest of %s: " % (place, " (%s)" % name if isinstance(name, str) else "", where)
        if not isinstance(entry, dict):
            raise Refused(label + "it is not a record of a stressor.")
        order, burst = entry.get("order"), entry.get("burst")
        if isinstance(order, bool) or not isinstance(order, int) or order < 1:
            raise Refused(label + "its order is not a whole number from 1.")
        if order in orders:
            raise Refused(label + "its order %d appears twice." % order)
        if isinstance(burst, bool) or burst not in numbers:
            raise Refused(label + "its burst is not one of the recorded bursts.")
        if burst in bursts:
            raise Refused(label + "burst %d has another stressor already." % burst)
        if not isinstance(name, str):
            raise Refused(label + "it has no name.")
        if not _chance_above_zero(manifest, name):
            raise Refused(label + "it is not a stressor the recipe asks for (chance above 0), so no one agreed to it; "
                          "Strata does not apply it.")
        values = entry.get("values")
        if not isinstance(values, dict):
            raise Refused(label + "its values are not a set of settings.")
        if name == "background" and "waitS" in values:
            wait = values["waitS"]
            if not recipes.is_number(wait) or not 0 <= wait <= MAX_BACKGROUND_S:
                raise Refused(label + "the time in the background (waitS) is not a number from 0 to %d seconds."
                              % MAX_BACKGROUND_S)
        if entry.get("effect") not in _EFFECTS:
            raise Refused(label + "its effect is not one of %s." % ", ".join(_EFFECTS))
        orders.add(order)
        bursts.add(burst)
        checked.append({key: entry[key] for key in ("order", "burst", "name", "values", "effect")})
    return sorted(checked, key=lambda item: item["order"])


def _kind_of(line, drag, hold, pinch):
    """The `events.KINDS` names a line that passed the grammar can be (a tap line is `tap` or `doubleTap`)."""
    if drag:
        return ("scroll",) if int(drag.group(5)) == SCROLL_STEPS else ("fling",)
    if hold:
        return ("longPress",)
    if pinch:
        return ("pinch",)
    if BACK.fullmatch(line):
        return ("back",)
    return ("text",) if TEXT.fullmatch(line) else ("tap", "doubleTap")


def _coordinates(drag, hold, pinch, tap):
    """The numbers of a line that are positions on the screen (not the steps, not the hold time)."""
    if drag:
        return [int(drag.group(i)) for i in range(1, 5)]
    if hold or tap:
        return [int(g) for g in (hold or tap).groups()[:2]]
    return [int(pinch.group(i)) for i in range(1, 9)] if pinch else []


def _check_events(path, no_tap, recipe, longest):
    """The number of input events in the file, or `Refused` at the first line `events.make_burst` would not write.

    After the grammar and the noTap rule, a line must be a kind the recipe's mix sends (`events._weights`), the
    file may hold at most `recipe["burst"]` input events, and every coordinate must be below `longest` (the longer
    side of the recorded screen).
    """
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_EVENTS_FILE_BYTES + 1)
        if len(data) > MAX_EVENTS_FILE_BYTES:
            raise Refused("The events file %s is too large (over %d bytes); Strata does not send it."
                          % (path, MAX_EVENTS_FILE_BYTES))
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as problem:
        raise Refused("The events file %s cannot be read: %s." % (path, problem))
    if not text.startswith(events.HEADER):
        raise Refused("%s does not start with the header Strata writes; Strata does not send it." % path)
    parts = text[len(events.HEADER):].split("\n")  # not splitlines: a "\r" must fail
    first = events.HEADER.count("\n") + 1  # the header is lines 1 to 4, the first body line is 5
    if parts[-1] != "":
        raise Refused("%s line %d is not a line Strata writes (%r); Strata does not send it."
                      % (path, first + len(parts) - 1, parts[-1][:60]))
    count, off_screen = 0, None
    sent = {kind for kind, weight in events._weights(recipe) if weight > 0}
    if recipe.get("coverage") is True:
        sent.add("scroll")  # what such a test sends when each button in view had its tap
    for k, line in enumerate(parts[:-1], first):
        if MARKER.fullmatch(line) or line == events.STEP_MARK:
            continue
        drag, hold, pinch = DRAG.fullmatch(line), HOLD.fullmatch(line), PINCH.fullmatch(line)
        written = ((drag and int(drag.group(5)) in (SCROLL_STEPS, FLING_STEPS)) or (hold and int(hold.group(3)) == events.HOLD_MS)
                   or (pinch and int(pinch.group(9)) == PINCH_STEPS)
                   or any(p.fullmatch(line) for p in (BACK, TAP, TEXT)))
        if not written:
            raise Refused("%s line %d is not a line Strata writes (%r); Strata does not send it." % (path, k, line[:60]))
        if no_tap and not (BACK.fullmatch(line) or (drag and drag.group(1) == drag.group(3) and int(drag.group(5)) == SCROLL_STEPS
                                                    and abs(int(drag.group(2)) - int(drag.group(4))) >= NO_TAP_MIN_DRAG_PX)):
            raise Refused("%s line %d (%s) is not allowed when the recipe of this test has noTap true; Strata does not "
                          "send it." % (path, k, line))
        if not sent.intersection(_kind_of(line, drag, hold, pinch)):
            raise Refused("%s line %d (%s) is a kind of input the recipe of this test does not send; Strata does not "
                          "send it." % (path, k, line))
        if off_screen is None and any(n >= longest for n in _coordinates(drag, hold, pinch, TAP.fullmatch(line))):
            off_screen = (k, line)
        count += 1
    if count == 0:
        raise Refused("%s has no input events, only markers; there is nothing to replay." % path)
    if events.count_events(text) > recipe["burst"]:
        raise Refused("%s has %d input events; the recipe sends at most %d in one burst."
                      % (path, events.count_events(text), recipe["burst"]))
    if off_screen:
        raise Refused("%s line %d (%s) points off the screen the test was recorded on (%d px is the longer side); "
                      "Strata does not send it." % (path, off_screen[0], off_screen[1], longest))
    return count


def _longest_side(manifest, where):
    """The longer of the recorded `device.widthPx` and `heightPx` (a stressor may have turned the screen)."""
    device = manifest.get("device")
    sizes = [device.get(key) if isinstance(device, dict) else None for key in ("widthPx", "heightPx")]
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in sizes):
        raise Refused("The manifest %s does not say the screen size (device.widthPx and device.heightPx, whole numbers "
                      "from 1), so it cannot be replayed." % where)
    return max(sizes)


def build_test(replay, catalogue, until_first):
    """The test dict to run: `t1`, the recorded recipe and seed, today's catalogue entry, the recorded files.

    A replay file may never do more than a normal run: each file must be what `events.make_burst` writes for this
    recipe (grammar, kinds of the mix, at most `burst` input events) with every coordinate on the recorded screen.
    Accepted gaps: the system-bar edges are not refused (the drawing area is not in the manifest; a later step after
    7n adds it), a replay of a replay recorded on a bigger device is refused ("off the screen"; the replay's manifest
    has the replaying device's size, and the drawing-area step compares against the current device), and a file
    swapped between this check and `bursts._script` (that takes a process already running as the user).
    """
    recorded = replay.manifest
    files = check_files(recorded, replay.test_folder)
    stressors = check_stressors(recorded, str(replay.test_folder))
    seed = recorded.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise Refused("The manifest of %s has no seed, so this test cannot be replayed." % replay.test_id)
    where = str(replay.test_folder / MANIFEST)
    recipe = recorded.get("recipe")
    if not isinstance(recipe, dict):
        raise Refused("The manifest of %s has no recipe, so this test cannot be replayed." % replay.test_id)
    recipe = recipes.check_recipe(recipe, where)  # the ranges a run holds to
    start = recorded.get("start")
    screen = start.get("screen") if isinstance(start, dict) else None
    screen_id = screen.get("id") if isinstance(screen, dict) else None
    if not isinstance(screen_id, str) or not screen_id:
        raise Refused("The manifest %s does not say which screen the test started on (start.screen.id), so it cannot "
                      "be replayed." % where)
    entry = next((s for s in catalogue if s.get("id") == screen_id), None)
    if entry is None:
        raise Refused("The screen %s of test %s is not in today's catalogue, so it cannot be replayed."
                      % (screen_id, replay.test_id))
    longest = _longest_side(recorded, where)
    seeds = {b.get("n"): b.get("seed") for b in recorded["bursts"]}
    bursts, total = [], 0
    for number, path in files:
        burst_seed = seeds.get(number)
        bursts.append({"n": number, "eventsFile": str(path),
                       "seed": burst_seed if isinstance(burst_seed, int) and not isinstance(burst_seed, bool) else None})
        total += _check_events(path, recipe.get("noTap") is True, recipe, longest)
    target = replay.finding["id"] if replay.finding else replay.test_id
    return {
        "id": "t1", "n": 1, "screen": dict(entry), "recipe": recipe, "seed": seed, "events": total,
        "replay": {"bursts": bursts,
                   "stressors": [{"burst": s["burst"], "name": s["name"], "values": s["values"]}
                                 for s in stressors if s["effect"] != "no-effect"],
                   "untilFirst": bool(until_first), "folder": str(replay.test_folder)},
        "replayOf": {"run": runfolder.run_id_of(replay.run_folder.name) or replay.run_folder.name, "target": target},
    }


def current_manifest(app, facts, environment, backend, start):
    """What `findings.replay_class` compares with the recorded manifest: the same sections, as of now.

    Built from what `prepare` reads, through `ManifestWriter`, so the blocks are the ones a run writes.
    """
    if isinstance(app, dict) or isinstance(facts, dict):
        raise TypeError("current_manifest takes prepare's AppFacts and DeviceFacts, not a manifest or results block")
    if isinstance(backend, hosts.Backend):
        backend = {"class": backend.cls, "evidence": [{"host": host, "kind": kind} for host, kind in backend.evidence]}
    made = writer.ManifestWriter(app, backend, facts, environment, None)
    return manifests.Manifest("", made.app, made.backend, made.device, start, None, None).to_dict()


def _tests_bursts(results, test_id):
    """`{n: burst}` of one test in a results file, `{}` when the shape is not as Strata writes it."""
    listed = results.get("tests") if isinstance(results, dict) else None
    test = next((t for t in listed if isinstance(t, dict) and t.get("id") == test_id), None) if isinstance(listed, list) else None
    shown = test.get("bursts") if isinstance(test, dict) else None
    return {b["n"]: b for b in shown if isinstance(b, dict) and isinstance(b.get("n"), int)} if isinstance(shown, list) else {}


def _follow_backs(burst):
    """The Backs a burst sent to leave followed screens; 0 when it followed none."""
    follow = burst.get("follow")
    backs = follow.get("backs") if isinstance(follow, dict) else 0
    return backs if isinstance(backs, int) and not isinstance(backs, bool) else 0


def run_differences(found, new_results):
    """The sentences for what the replay sent that the recording did not (D6, G6): a recorded tap left out on the skip
    list, a Back left out or a burst cut that differs, steps cut another way. Compared burst by burst, with the
    recorded test's bursts in the original `results.json` and the replay's own (`t1`). A recorded burst or key that is
    missing is not compared; `[]` when nothing differs."""
    before, now = _tests_bursts(found.results, found.test_id), _tests_bursts(new_results, "t1")
    out = []
    for n in sorted(now):
        burst, then = now[n], before.get(n)
        aim = burst.get("aim")
        left = aim.get("leftOut") if isinstance(aim, dict) else 0
        if isinstance(left, int) and not isinstance(left, bool) and left > 0:
            out.append("burst %d: %d recorded tap%s %s left out (they land on the skip list, or the UI tree could not be "
                       "read to check them)" % (n, left, "" if left == 1 else "s", "was" if left == 1 else "were"))
        if then is None:
            continue
        steps, recorded_steps = burst.get("steps"), then.get("steps")
        both = isinstance(steps, list) and isinstance(recorded_steps, list)
        # a burst that ended early (a crash, a cut) is compared over the steps both sides reached only
        same_reach = not both or len(steps) == len(recorded_steps)
        ended_early = bool(burst.get("stoppedBy") or then.get("stoppedBy") or burst.get("cut") or then.get("cut"))
        moved = False
        if both:
            common = min(len(steps), len(recorded_steps))
            moved = steps[:common] != recorded_steps[:common]
        skipped, recorded_skips = burst.get("backSkipped", 0), then.get("backSkipped", 0)
        # a differing Back count is said when both sides reached the same step or neither ended early; when the steps
        # themselves differ, that one sentence says it (a step left empty by a left-out Back shows as 0)
        if skipped != recorded_skips and (same_reach or not ended_early) and not moved:
            out.append("burst %d: Back left out %s time(s), %s when recorded" % (n, skipped, recorded_skips))
        # D09: a step sent on another screen than the recording's, and a differing count of Backs that left followed
        # screens; a recording without `stepsOn` is not compared on either (a replay never follows: its `follow` is 0)
        on, recorded_on = burst.get("stepsOn"), then.get("stepsOn")
        if not moved and isinstance(on, list) and isinstance(recorded_on, list):
            for i in range(min(len(on), len(recorded_on))):
                if on[i] != recorded_on[i]:
                    out.append("burst %d: step %d was sent on %s, recorded on %s" % (n, i + 1, on[i], recorded_on[i]))
                    break
        if isinstance(then.get("stepsOn"), list) and (same_reach or not ended_early):
            backs, recorded_backs = _follow_backs(burst), _follow_backs(then)
            if backs != recorded_backs:
                out.append("burst %d: %d Back%s sent to leave followed screens, %d when recorded" % (
                    n, backs, "" if backs == 1 else "s", recorded_backs))
        if burst.get("cut") != then.get("cut"):
            out.append("burst %d: cut %s, %s when recorded" % (
                n, "(%s)" % burst["cut"] if burst.get("cut") else "never", "(%s)" % then["cut"] if then.get("cut") else "never"))
        if moved:
            out.append("burst %d: sent in steps of %s events, %s when recorded" % (n, steps, recorded_steps))
    return out


def classify(recorded, current, run_changed=()):
    """`(class, differs)` of a replay. The lists are sent unchanged; a stressor that failed when recorded is sent
    again, which is a change the class says (`best-effort`); so is anything in `run_changed` (`run_differences`)."""
    start = recorded.get("start") if isinstance(recorded, dict) else None
    if start is not None and not isinstance(start, dict) or isinstance(start, dict) and not isinstance(
            start.get("screen", {}), (dict, type(None))):
        raise Refused("The manifest of this test has a start or a start screen that is not a record, so it cannot be "
                      "compared.")
    changed = ["stressor %s after burst %d failed when recorded; sent again" % (s["name"], s["burst"])
               for s in check_stressors(recorded) if s["effect"] == "failed"] + list(run_changed)
    return findings.replay_class(recorded, current, lists_changed=changed)


def came_back(replay, new_results):
    """True when the replay run shows the finding again (same kind and signature); for a test, any finding."""
    listed = new_results.get("findings") if isinstance(new_results, dict) else None
    shown = [f for f in listed if isinstance(f, dict)] if isinstance(listed, list) else []
    if replay.finding is None:
        return bool(shown)
    return any(f.get("kind") == replay.finding.get("kind") and f.get("signature") == replay.finding.get("signature")
               for f in shown)


def _count_of(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def record(replay, returned, cls, differs):
    """Count this replay in the original run's finding: its class, what differed, `reproduced` (+1 of, +1 times)."""
    if replay.finding is None:
        return
    path = replay.run_folder / runfolder.RESULTS
    results = runfolder.read_json(path)  # again: the file may have changed since `load`

    def refuse(why):
        raise Refused("%s is not a results file Strata can count in: %s." % (path, why))

    if not isinstance(results, dict):
        refuse("it is not a results file")
    listed = results.get("findings")
    if not isinstance(listed, list):
        refuse("its findings are not a list")
    finding = next((f for f in listed if isinstance(f, dict) and f.get("id") == replay.finding["id"]), None)
    if finding is None:
        return
    shown = finding.setdefault("replay", {})
    if not isinstance(shown, dict):
        refuse("the replay of %s is not an object" % replay.finding["id"])
    before = shown.get("reproduced", {})
    if not isinstance(before, dict) or not all(_count_of(before.get(key, 0)) for key in ("times", "of")):
        refuse("the count of replays of %s is not whole numbers" % replay.finding["id"])
    times, of = before.get("times", 0), before.get("of", 0)
    shown.update({"class": cls, "differs": list(differs),
                  "reproduced": {"times": times + (1 if returned else 0), "of": of + 1}})
    runfolder.write_json(path, results)
