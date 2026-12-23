"""`strata check <screen>`: one screen in about a minute, and a short answer (docs/future.md, stage 1).

It is a run like any other, with the recipe `check` and a time limit: the same rules, journal, run folder and replay. Only
what is printed differs.
"""
import json
import re
import time

from strata import SCHEMA, activities, adb, blame, known, prepare, recipes, runfolder, runner, screens
from strata.errors import DeviceTrouble, Refused
from strata.history import finding_key

RECIPE = "check"
MINUTES = 1.0
AROUND_S = 15      # of the time asked for: the cold start before the test, and putting the phone back after it
SHORTEST_S = 15
BROKEN = ("crash", "native-crash", "anr", "process-death")  # the app stopped working; anything else is said below it
NAMES = {"crash": "CRASH", "native-crash": "CRASH in native code", "anr": "NOT RESPONDING", "process-death": "THE APP WENT AWAY"}
DONE = {"rotation": "rotated", "process_death": "closed and reopened"}


def screen_in_front(options, env=None) -> str:
    """The id of the catalogue screen the phone shows now (`--here`)."""
    env = env or runner.Env()
    prepared = prepare.open_device(options.profile or runner.profile_module.default_profile_name(), serial=options.device,
                                   package=options.package, adb_path=env.adb_path, run=env.run, make_device=env.make_device,
                                   env=env.environ, journal_folder=env.journal_folder)
    try:
        package, activity = screens._front(prepared.device)
    except adb.DeviceError as error:
        raise DeviceTrouble("The phone did not say what it shows: %s" % error)
    finally:
        prepared.close()
    if package != prepared.app.package:
        raise Refused("%s is in front, not %s. Open the screen on the phone, or name it: `strata check <screen>`."
                      % (package or "Nothing readable", prepared.app.package))
    found = [entry["id"] for entry in prepared.catalogue
             if activities.full(entry.get("expectedActivity"), package) == activity]
    if len(found) == 1:
        return found[0]
    shown = activities.simple(activity)
    if not found:
        raise Refused("No screen of the catalogue opens %s. `strata screens` lists the ones that can be checked." % shown)
    more = "" if len(found) <= 5 else " and %d more" % (len(found) - 5)
    raise Refused("%s is in front, and %d screens open it: %s%s. Name the one you mean." % (shown, len(found), ", ".join(found[:5]), more))


def run(options, screen, minutes=MINUTES, env=None, clock=time.monotonic, repo=None):
    """`(exit code, the answer, why there is none)`; the answer is None when nothing ran. `repo` is the app's source, or None."""
    if not recipes.minutes_ok(minutes):
        raise Refused("--minutes " + recipes.MINUTES_PROBLEM)
    began, said = clock(), []
    options.screens, options.recipes = (screen,), (RECIPE,)
    options.max_minutes = max(minutes * 60 - AROUND_S, SHORTEST_S) / 60
    env = env or runner.Env()
    env.write = env.write_error = said.append  # the events of the run: the answer below says what matters
    outcome = runner.run(options, env)
    data = None
    if outcome.folder is not None:
        try:
            data = runfolder.read_json(outcome.folder / runfolder.RESULTS)
        except (OSError, ValueError) as error:
            return outcome.exit_code, None, "The run ended, but its results cannot be read: %s" % error
    if not data or data.get("status") == "refused" or not data.get("tests"):
        return outcome.exit_code, None, (data or {}).get("reason") or _last_reason(said)
    result = answer(data, screen, outcome, clock() - began, known.load_or_nothing(options.runs), repo)
    return result["exitCode"], result, None


def was_stopped(result):
    """True when a person stopped the check: the ones after it are not wanted either."""
    return result["reason"] in ("stopped on request", "stopped at once")


def _last_reason(said):
    for text in reversed(said):
        if text.startswith("strata: "):
            return text[len("strata: "):].strip()
        try:
            reason = json.loads(text).get("reason")
        except (ValueError, AttributeError):
            continue
        if reason:
            return reason
    return "nothing ran"


def answer(data, screen, outcome, seconds, marked=None, repo=None) -> dict:
    """What `--json` prints: small enough for a coding agent to read whole. `marked` are the known findings (`known.load`): they
    neither make the screen broken nor the exit code 1."""
    test = data["tests"][0]
    found = [_finding(entry, test, marked or {}, repo) for entry in data.get("findings") or []]
    broken = any(entry["kind"] in BROKEN and entry["known"] is None for entry in found)
    code = outcome.exit_code
    if code == 1 and found and all(entry["known"] is not None for entry in found):
        code = 0
    ran = test.get("state") in ("passed", "found")
    return {
        "schema": SCHEMA, "screen": screen, "verdict": "broken" if broken else "ok" if ran else "incomplete",
        "reason": None if ran else test.get("reason"),
        "buttons": test.get("coverage"),
        "stressors": [{"name": one.get("name"), "effect": one.get("effect"), "detail": one.get("detail")} for one in test.get("stressors") or []],
        "findings": sorted(found, key=lambda entry: (entry["known"] is not None, entry["kind"] not in BROKEN)),
        "seconds": round(seconds), "restored": data.get("restored") is True, "exitCode": code,
        "runId": outcome.run_id, "report": str(outcome.folder / runfolder.REPORT),
    }


def _finding(entry, test, marked, repo):
    first = entry.get("first") or {}
    burst = next((one for one in test.get("bursts") or [] if one.get("n") == first.get("burst")), {})
    tapped = (burst.get("tapped") or [None])[-1] if burst.get("stoppedBy") else None  # Monkey stops at a crash: the last tap was it
    stack = [str(line) for line in entry.get("stack") or []]
    where, mark = _where(entry, stack), marked.get(finding_key(entry))
    return {"id": entry.get("id"), "kind": entry.get("kind"), "what": _what(entry, stack), "where": where,
            "source": blame.line_of(where, repo), "known": None if mark is None else str(mark.get("note") or ""),
            "afterTapping": tapped, "afterStressor": first.get("after"), "new": (entry.get("history") or {}).get("state") == "new",
            "replay": (entry.get("replay") or {}).get("command")}


def _what(entry, stack):
    """The exception with its message, without its package."""
    line = next((line for line in stack if re.match(r"[\w.$]+(Exception|Error)\b", line)), None)
    return re.sub(r"^(?:[a-z_]\w*\.)+", "", line) if line else str(entry.get("signature") or "")


def _where(entry, stack):
    """The app's own frame with its line, which the frame itself leaves out."""
    frame = str(entry.get("frame") or "")
    start = frame.rstrip(")")
    line = next((line for line in stack if start and start in line), "")
    return line.strip()[3:] if line.strip().startswith("at ") else frame


def lines(result):
    """The answer for a person."""
    buttons, stressed = result["buttons"], []
    for one in result["stressors"]:
        done = DONE.get(one["name"], one["name"])
        stressed.append(done if one["effect"] == "applied" else "not %s (%s)" % (done, one["detail"]))
    missing = [done for name, done in DONE.items() if name not in {one["name"] for one in result["stressors"]}]
    if missing:
        stressed.append("no time to be " + " or ".join(missing))
    word = {"ok": "ok", "broken": "BROKEN", "incomplete": "NOT FINISHED"}[result["verdict"]]
    yield "%s   %s   %s   %s" % (result["screen"], word, _tapped(buttons), ", ".join(stressed))
    if result["reason"]:
        yield "  " + result["reason"]
    for one in result["findings"]:
        yield ""
        if one["known"] is not None:
            yield "  Known: %s %s%s" % (NAMES.get(one["kind"], one["kind"]), one["what"], " (%s)" % one["known"] if one["known"] else "")
            continue
        if one["kind"] in BROKEN:
            yield "  %s%s" % (NAMES[one["kind"]], "" if one["new"] else " (seen before)")
            yield "  " + one["what"]
            yield "  " + one["where"]
            if one["source"]:
                yield "  " + blame.sentence(one["source"])
            elif blame.points_at_a_line(one["where"]):
                yield "  (Run it from the app's source folder, or add --repo, to see who changed this line.)"
        else:
            yield "  Also seen: %s %s" % (one["kind"], one["what"])
        if one["afterTapping"]:
            yield '  After tapping "%s"' % one["afterTapping"]
        elif one["afterStressor"]:
            yield "  After: " + one["afterStressor"]
        if one["replay"]:
            yield "  See it again:  " + one["replay"]
    yield ""
    yield "%d s. %s" % (result["seconds"], "The phone is as it was." if result["restored"]
                        else "The phone was NOT put back: run `strata restore`.")
    yield "Report: " + result["report"]


def _tapped(buttons):
    if not buttons or not buttons["seen"]:
        return "no button to tap"
    more = "" if buttons["complete"] or buttons["tapped"] < buttons["seen"] else " so far"
    first = ", %d for the first time" % buttons["firstTime"] if buttons["firstTime"] else ""
    return "%d of %d buttons%s%s" % (buttons["tapped"], buttons["seen"], more, first)
