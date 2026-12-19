"""The runner: options, the tests of a run, the dry run, the request file and the run itself (FR-C2 to C8, R1, R8, R9).

A refusal before any run folder exists prints one line and returns its exit code; a dry run only reads the device
(FR-S4). The command line, the web page and a detached child all go through here. `run` wires the parts together:
the folder and the run log, the recorder with its listeners (console, results file, manifests, observer), the device
(lock, leftovers, consent, cold start), the engine, then `results.json`, the history and the report. The device lock
is let go and the log closed whatever happens.

Hooks order: the observer is the FIRST part (it answers `burst_started`, and the manifest must see its notes); the
engine's other hooks (for example `burst_cut`, once the observer has it) reach the observer through `Hooks`.
"""
import dataclasses
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Optional

from strata import (captures, console, control, engine, history, lock, manifests, observe, plan, prepare,
                    profile as profile_module, recipes, recorder, redact, report, results, rules, runfolder)
from strata.errors import Refused
from strata.observe import BACKEND_CHANGED
from strata.runlog import RunLog

SCHEMA = "strata/1"
_FLAGS = ("dry_run", "detach", "json", "yes", "allow_production_backend", "allow_production_taps",
          "skip_refused", "no_captures")
_TEXT_LISTS = ("screens", "recipes")
_TEXT_OR_NONE = ("profile", "device", "package", "plan", "from_request")
_WHOLE_OR_NONE = ("events", "seed")


@dataclass
class Options:
    profile: Optional[str] = None
    device: Optional[str] = None
    package: Optional[str] = None
    screens: tuple = ()
    recipes: tuple = ()
    plan: Optional[str] = None
    events: Optional[int] = None
    seed: Optional[int] = None
    max_minutes: Optional[float] = None
    dry_run: bool = False
    detach: bool = False
    json: bool = False
    yes: bool = False
    allow_production_backend: bool = False
    allow_production_taps: bool = False
    skip_refused: bool = False
    no_captures: bool = False
    runs: str = "strata-runs"
    from_request: Optional[str] = None
    replay: Optional[dict] = None


def _isatty():
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


@dataclass
class Env:
    """Everything the runner touches outside itself; a test swaps any of it."""
    adb_path: Optional[str] = None
    run: object = subprocess.run
    make_device: object = None
    environ: object = field(default_factory=lambda: os.environ)
    clock: object = time.monotonic
    sleep: object = time.sleep
    wall: object = time.time
    spawn: object = None
    now: object = datetime.datetime.now
    interactive: bool = field(default_factory=_isatty)
    ask: object = None
    write: object = field(default_factory=lambda: sys.stdout.write)
    write_error: object = field(default_factory=lambda: sys.stderr.write)
    popen: object = subprocess.Popen
    os_name: str = os.name
    executable: str = sys.executable
    run_test: object = None
    signals: object = signal
    install_interrupts: bool = True
    lock_folder: object = prepare.LOCKS
    consent_folder: object = prepare.CONSENT
    journal_folder: object = None
    alive: object = None
    rng: object = None
    recipe_folder: object = recipes.RECIPES


class Outcome(NamedTuple):
    exit_code: int
    run_id: Optional[str]
    folder: object


# -- the tests of a run ---------------------------------------------------------------------------

def _profile_ref(options):
    return options.profile or profile_module.default_profile_name()


def profile_for(options):
    loaded = profile_module.load_profile(_profile_ref(options))
    return loaded, profile_module.load_catalogue(loaded)


def tests_for(options, env):
    """`(profile, catalogue, meta, tests)` from a plan file or from the screens and recipes given (FR-C2, C8)."""
    loaded, catalogue = profile_for(options)
    if options.plan:
        if options.screens or options.recipes or options.events is not None or options.seed is not None:
            raise Refused("--plan takes its screens, recipes, events and seeds from the file; "
                          "leave out --screen, --recipe, --events and --seed.")
        meta, tests = plan.load_plan(options.plan, loaded, catalogue, rng=env.rng, recipe_folder=env.recipe_folder)
    else:
        if not options.screens or not options.recipes:
            raise Refused("Give at least one --screen and one --recipe, or --plan <file>.")
        tests = plan.grid(catalogue, list(options.screens), list(options.recipes), events=options.events,
                          seed=options.seed, rng=env.rng, recipe_folder=env.recipe_folder)
        meta = {"name": None, "maxMinutes": None}
    if options.max_minutes is not None:
        if not recipes.minutes_ok(options.max_minutes):
            raise Refused("--max-minutes " + recipes.MINUTES_PROBLEM)
        meta["maxMinutes"] = options.max_minutes
    plan.check_tests(tests)
    return loaded, catalogue, meta, tests


# -- refusals and the dry run ---------------------------------------------------------------------

def refusal(options, env, error):
    """One line for a refusal before any run folder exists, and its exit code (FR-R8, FR-C4)."""
    code = getattr(error, "exit_code", 2)
    if options.json:
        env.write(json.dumps({"type": "run-ended", "status": "refused", "exitCode": code, "reason": str(error)},
                             ensure_ascii=False) + "\n")
    else:
        env.write_error("strata: %s\n" % error)
    return Outcome(code, None, None)


def _dry_text(report, backend_class):
    estimate = report["estimate"]
    lines = ["Dry run: %d tests, about %s s (%s)" % (len(report["tests"]), estimate["seconds"], estimate["formula"])]
    for test in report["tests"]:
        lines.append("%s %s · %s  %d events  seed %d"
                     % (test["id"], test["screen"], test["recipe"], test["events"], test["seed"]))
    for item in report["refused"]:
        lines.append("Refused %s (%s): %s" % (item["test"], item["recipe"], item["reason"]))
    for item in report["skipped"]:
        lines.append("Skipped %s: %s" % (item["stressor"], item["reason"]))
    lines.extend(report["captureNotes"])
    lines.append("Backend (a guess from recent log lines): %s" % backend_class)
    return lines


def dry_run(options, env=None, tests=None):
    """What a run would do, by reading only: no folder, no lock, no consent, no device change (FR-C3, FR-S4)."""
    env = env or Env()
    try:
        if tests is None:
            _, _, _, tests = tests_for(options, env)
        else:
            _check_given(tests)
        prepared = prepare.open_device(
            _profile_ref(options), serial=options.device, package=options.package,
            captures_off=options.no_captures, adb_path=env.adb_path, run=env.run, make_device=env.make_device,
            env=env.environ, journal_folder=env.journal_folder)
        cold = prepare.passive_backend(prepared)
        report = plan.dry_run(tests, cold.backend.cls, options.allow_production_backend, prepared.skipped,
                              captures_off=options.no_captures, taps=options.allow_production_taps,
                              profile=prepared.profile)
    except Refused as error:
        return refusal(options, env, error)
    if options.json:
        data = {"type": "dry-run", **report,
                "backend": results.backend_block(cold.backend, cold.calls, cold.decided_at),
                "device": results.device_block(prepared.facts), "app": results.app_block(prepared.app)}
        env.write(json.dumps(data, ensure_ascii=False) + "\n")
    else:
        for line in _dry_text(report, cold.backend.cls):
            env.write(line + "\n")
    return Outcome(0, None, None)


# -- the request file -----------------------------------------------------------------------------

def options_to_request(options, tests=None):
    """The request a detached child reads (FR-C6): every option, and the tests when they are already drawn."""
    values = {}
    for item in dataclasses.fields(Options):
        value = getattr(options, item.name)
        if isinstance(value, tuple):
            value = list(value)
        elif isinstance(value, dict):
            value = dict(value)
        values[item.name] = value
    request = {"schema": SCHEMA, "options": values}
    if tests is not None:
        request["tests"] = tests
    return request


def _check_given(tests):
    """The checks every source of tests goes through, and the ranges a hand-edited request or manifest can break (FR-R8).

    A recipe that lacks keys the plan reads (`stressors`, `burst`, `throttleMs`) is refused; the rest is the recipe
    module's own check (`recipes.check_recipe`: a pace of 0 is allowed, `fast` has it), run on a copy.
    """
    plan.check_tests(tests)
    for test in tests:
        recipe = test["recipe"]
        missing = [key for key in ("stressors", "burst", "throttleMs") if key not in recipe]
        if missing:
            raise Refused("Test %s: its recipe lacks %s." % (test["id"], ", ".join(missing)))
        try:
            recipes.check_recipe(recipe, "test %s: recipe" % test["id"])
        except Refused as error:
            raise Refused("Test %s: %s" % (test["id"], error)) from error


def _is_whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_text_list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def options_from_request(data, where="request.json"):
    """`(Options, tests or None)` from a request file; a refusal names the file and the key (FR-R8)."""
    if not isinstance(data, dict):
        raise Refused("%s: the request must be a JSON object." % where)
    if data.get("schema") != SCHEMA:
        raise Refused('%s: schema: must be "%s".' % (where, SCHEMA))
    given = data.get("options")
    if not isinstance(given, dict):
        raise Refused("%s: options: must be an object." % where)
    known = [item.name for item in dataclasses.fields(Options)]
    values = {}
    for key, value in given.items():
        if key not in known:
            raise Refused("%s: options: %s is not an option.%s" % (where, repr(key[:60]), recipes.closest(key, known)))
        if key in _FLAGS and not isinstance(value, bool):
            raise Refused("%s: options: %s must be true or false." % (where, key))
        if key in _TEXT_LISTS:
            if not _is_text_list(value):
                raise Refused("%s: options: %s must be a list of texts." % (where, key))
            value = tuple(value)
        if key in _TEXT_OR_NONE and not (value is None or isinstance(value, str)):
            raise Refused("%s: options: %s must be a text or null." % (where, key))
        if key == "runs" and not isinstance(value, str):
            raise Refused("%s: options: runs must be a text (the folder of the runs)." % where)
        if key in _WHOLE_OR_NONE and not (value is None or _is_whole(value)):
            raise Refused("%s: options: %s must be a whole number or null." % (where, key))
        if key == "max_minutes" and not (value is None or recipes.is_number(value)):
            raise Refused("%s: options: max_minutes must be a number or null." % where)
        if key == "replay":
            if not (value is None or isinstance(value, dict)):
                raise Refused("%s: options: replay must be an object or null." % where)
            value = dict(value) if value is not None else None
        values[key] = value
    tests = data.get("tests")
    if "tests" in data and not isinstance(tests, list):
        raise Refused("%s: tests: must be a list." % where)
    return Options(**values), tests


# -- the run --------------------------------------------------------------------------------------

def _in_a_daemon_thread(target):
    threading.Thread(target=target, daemon=True).start()


def _given_tests(options, tests):
    """The meta of tests that were drawn before (a detached child, a replay): checked like any other source."""
    _check_given(tests)
    if options.max_minutes is not None and not recipes.minutes_ok(options.max_minutes):
        raise Refused("--max-minutes " + recipes.MINUTES_PROBLEM)
    name = None
    if options.from_request:  # a detached run keeps the name of its plan (the request's top-level `plan`)
        try:
            given = runfolder.read_json(Path(options.from_request) / runfolder.REQUEST).get("plan")
            name = given if isinstance(given, str) and given else None
        except Exception:
            name = None
    return {"name": name, "maxMinutes": options.max_minutes}


def _capture_needs(tests):
    """One `{name, needs_captures}` per recipe name, in test order (`captures.notes_before_run`)."""
    needs, seen = [], set()
    for test in tests:
        recipe = test["recipe"]
        name = recipe.get("name", plan.INLINE_NAME)
        if name not in seen:
            seen.add(name)
            needs.append({"name": name, "needs_captures": recipe.get("capturesEveryBurst") is True})
    return needs


def _now_text(env):
    return env.now().isoformat(timespec="seconds")


def _cleanup(*steps):
    """Every step runs, in order, whatever the one before did; an interrupt is raised again after the last (R7)."""
    interrupted = None
    for step in steps:
        if step is None:
            continue
        try:
            step()
        except KeyboardInterrupt as error:
            interrupted = interrupted or error
        except Exception:
            pass
    if interrupted is not None:
        raise interrupted


def _guarded(action):
    """A step whose failure must not change the outcome (a refusal already being reported, a part of the closing)."""
    try:
        action()
    except (Exception, KeyboardInterrupt):
        pass


def _home_as_tilde(text, home=None, os_name=os.name):
    """The home folder shown as `~`, only where it is a whole path start (a shareable report keeps these lines).

    On Windows the folder also shows doubled backslashes (an `OSError` text) and forward slashes, in any case, and
    after the long-path prefix `\\\\?\\`."""
    if home is None:
        home = os.path.expanduser("~")
    home = home.rstrip("/\\")
    if len(home) <= 1 or re.fullmatch(r"[A-Za-z]:", home):  # a drive root would match every path on that drive
        return text
    forms = [home]
    if os_name == "nt":
        forms += [home.replace("\\", "\\\\"), home.replace("\\", "/")]
    forms = sorted(set(forms), key=len, reverse=True)
    start = r"(?<![\w.~/\\-])"
    if os_name == "nt":
        start = r"(?:" + start + r"|(?<=\\\\\?\\))"
    pattern = start + r"(?:" + "|".join(re.escape(form) for form in forms) + r")(?![\w-])(?!\.\w)"
    return re.sub(pattern, "~", text, flags=re.IGNORECASE if os_name == "nt" else 0)


def _text(error):
    """What an error says, never raising, the home folder shown as `~` (the text of an error may hold a path)."""
    try:
        text = str(error)
    except Exception:
        return "<unprintable>"
    return _home_as_tilde(text)


def _strata_error(recording, into, part, error):
    """A part of the end of a run failed (FR-K3): one `strata-error` event and one line in `into` (the `stratErrors`)."""
    text = _text(error)
    detail = "%s: %s: %s" % (part, type(error).__name__, text) if text else "%s: %s" % (part, type(error).__name__)
    _guarded(lambda: recording.emit("strata-error", test=None, detail=detail))
    if not any(item.get("test") is None and item.get("detail") == detail for item in into):  # a writer may have it
        into.append({"test": None, "detail": detail, "t": None})


def _drop_writers(recording):
    """Nothing after the run may write a `running` copy of `results.json` (`Recorder.close()` sends count lines)."""
    recording.listeners[:] = [item for item in recording.listeners if not isinstance(item, results.ResultsWriter)]


def _save(folder, data, recording, part="results"):
    try:
        runfolder.write_json(folder / runfolder.RESULTS, data)
    except (Exception, KeyboardInterrupt) as error:
        _strata_error(recording, data["stratErrors"], part, error)


def _publish(options, env, recording, folder, data):
    """g: the history of the run (its answer goes into the findings and the notes); h: the report. Each in its own
    `try`: a failure is a `strata-error`, never a change of the exit code."""
    try:
        histories = history.update(folder.parent, data, clock=env.clock, sleep=env.sleep,
                                   alive=env.alive or lock.pid_alive, now=env.wall)
        for finding in data["findings"]:
            if finding.get("id") in histories:
                finding["history"] = histories[finding["id"]]
        if histories.get("_note"):
            data["notes"].append(histories["_note"])
    except (Exception, KeyboardInterrupt) as error:
        _strata_error(recording, data["stratErrors"], "history", error)
    _save(folder, data, recording)  # the findings' history, the note and any line above
    try:
        path = report.write(folder, data)
        if not options.json:
            env.write("Report: %s\n" % path)
    except (Exception, KeyboardInterrupt) as error:
        _strata_error(recording, data["stratErrors"], "report", error)
        _save(folder, data, recording)


def _has_kept_capture(findings, tests):
    def kept(holder):
        capture = holder.get("capture") if isinstance(holder, dict) else None
        return isinstance(capture, dict) and capture.get("state") == "kept"
    return any(kept(f.get("evidence")) for f in findings) or any(kept(t) for t in tests)


def _taps_sent(options, context, tests, cls):
    """Record in `context["acknowledged"]` what the run did on a production or unknown backend (FR-S3, FR-R9). The
    backend flag goes in when a test ended because the backend changed; the taps flag when a tap test started or ended
    there (a start counts: a cut-off test may emit no end). A refused run or a plan of no-tap recipes sent no taps.
    When unsure, over-report. `cls` is the class at the cold start; a switch is read from the reason of an ended test."""
    by_id = {t["id"]: t for t in tests}
    seen = {"production": cls != "test"}
    both = options.allow_production_backend is True and options.allow_production_taps is True

    def taps(record):
        recipe = (by_id.get(record.get("test")) or {}).get("recipe")
        return isinstance(recipe, dict) and recipe.get("noTap") is not True

    def mark(with_taps):
        if with_taps:
            context["acknowledged"] = rules.ACK_FLAG + " " + rules.TAPS_FLAG
        else:
            context.setdefault("acknowledged", rules.ACK_FLAG)

    def listen(record):
        kind = record.get("type")
        if kind == "test-started":
            if seen["production"] and both and taps(record):
                mark(True)
        elif kind == "test-ended":
            if record.get("state") != "notrun" and seen["production"] and both and taps(record):
                mark(True)
            if str(record.get("reason") or "").startswith(BACKEND_CHANGED):
                seen["production"] = True
                if options.allow_production_backend is True:
                    mark(both and taps(record))
    return listen


class _NotingHooks(recorder.Hooks):
    """The hooks, noting the id of a started test first, even when the run-log write of `test-started` fails (then
    the listeners never see the event). The engine calls `test_started` before that write."""

    def __init__(self, ending, *parts, **kwargs):
        super().__init__(*parts, **kwargs)
        self.ending = ending

    def test_started(self, test, folder):
        _note_started(self.ending, test.get("id"))
        return self.__getattr__("test_started")(test, folder)


def _note_started(ending, test_id):
    ending.setdefault("started", set()).add(test_id)


def _started_listener(ending):
    """A recorder listener that notes the id of every `test-started`."""
    def listen(record):
        if record.get("type") == "test-started":
            _note_started(ending, record.get("test"))
    return listen


def _end_observer(observer, recording, errors, ending):
    """The observer's end of the run (a backend change left, the leak wait, the findings), done once; never raises.

    The engine calls it after the device was put back and before `run-ended`; `_ended_early` calls it too. `ending`
    keeps what it found (`changes`, `notes`) for `_close` and the answer for a second call. The answer is the
    engine's hook answer: `{"reason": ..., "findings": [...]}`."""
    if ending.get("done"):
        return ending.get("answer") or {"reason": None, "findings": []}  # an interrupt may land before it is set
    ending["done"] = True
    if observer is None:
        ending["answer"] = {"reason": None, "findings": []}
        return ending["answer"]
    try:
        items = observer.end_run()
        if not isinstance(items, list):
            items = []
    except (Exception, KeyboardInterrupt) as error:
        _strata_error(recording, errors, "end of run", error)
        items = []
    items = [item for item in items if isinstance(item, dict)]
    ending["changes"] = [item for item in items if item.get("kind") == "backend"]
    ending["notes"] = [item["text"] for item in items if item.get("kind") == "note" and isinstance(item.get("text"), str)]
    try:
        findings = observer.findings.all()
    except (Exception, KeyboardInterrupt) as error:
        findings = []
        _strata_error(recording, errors, "end of run", error)
    reason = "backend changed: %s" % ending["changes"][0].get("host") if ending["changes"] else None
    ending["answer"] = {"reason": reason, "findings": findings}
    return ending["answer"]


def _taps_at_the_end(options, context, tests, summary, started=()):
    """A backend change found only at the end of the run (R12): the backend flag is recorded when it was given, the
    taps flag too when both flags were given and a tap test started (`started`: the ids of every `test-started`, or its
    state is not `notrun`; a cut-off test has no end). When unsure, over-report."""
    if options.allow_production_backend is not True:
        return
    ran = {t.get("id") for t in summary.get("tests") or [] if isinstance(t, dict) and t.get("state") != "notrun"}
    ran |= set(started)
    taps = any(t["id"] in ran and not (isinstance(t.get("recipe"), dict) and t["recipe"].get("noTap") is True)
               for t in tests)
    if options.allow_production_taps is True and taps:
        context["acknowledged"] = rules.ACK_FLAG + " " + rules.TAPS_FLAG
    else:
        context.setdefault("acknowledged", rules.ACK_FLAG)


def _close(options, env, recording, folder, run_id, context, tests, started_at, summary, observer, results_writer,
           ending):
    """The end of a run that has a summary (b to h): the observer's end ran before `run-ended` (`_end_observer`;
    its late findings are already in the summary); a backend change left at the end, the notes, `results.json`,
    the history, the report. Every part has its own `try`; the exit code is the run's."""
    errors = results_writer.strata_errors if results_writer is not None else []
    changes = ending.get("changes") or []
    _guarded(lambda: _drop_writers(recording))  # b
    try:
        findings = observer.findings.all() if observer is not None else []
    except (Exception, KeyboardInterrupt) as error:
        findings = []
        _strata_error(recording, errors, "end of run", error)
    try:
        if changes:  # d
            host = changes[0].get("host")
            context.setdefault("notes", []).append(
                "backend changed: %s (seen at the end of the run; no test was left to stop)" % host)
            summary["reason"] = summary.get("reason") or "backend changed: %s" % host
            _taps_at_the_end(options, context, tests, summary, ending.get("started") or ())
        notes = context.setdefault("notes", [])
        for text in ending.get("notes") or []:  # what the end of the run left out (a stop, the wait's limit)
            if text not in notes:
                notes.append(text)
        # e
        if _has_kept_capture(findings, summary["tests"]) and report.CAPTURE_NOTE not in notes:
            notes.append(report.CAPTURE_NOTE)
    except (Exception, KeyboardInterrupt) as error:
        _strata_error(recording, errors, "end of run", error)
    data = _build_data(recording, run_id, folder, context, tests, findings, summary, errors, started_at, env)  # f
    _save(folder, data, recording)
    _publish(options, env, recording, folder, data)
    return data


def _plain_results(run_id, folder, context, summary, findings, errors, started_at, ended_at):
    """The last resort when `results.build` and `results.refused` both fail: a dict that only needs the summary."""
    return {"schema": results.SCHEMA, "runId": run_id, "folder": folder.name, "status": summary["status"],
            "reason": summary.get("reason"), "exitCode": summary["exitCode"], "restored": summary["restored"],
            "startedAt": started_at, "endedAt": ended_at, "device": None, "app": None, "backend": None,
            "plan": {"name": None, "tests": len(summary["tests"])}, "tests": list(summary["tests"]),
            "findings": list(findings), "skipped": [], "notes": [], "stratErrors": list(errors),
            "problems": list(summary.get("problems") or [])}


def _build_data(recording, run_id, folder, context, tests, findings, summary, errors, started_at, env):
    """f: `results.build`; failing that, the same summary on the refused frame; failing that, a plain dict."""
    ended_at = _now_text(env)
    try:
        return results.build(run_id, folder.name, context, tests, findings, summary, errors, started_at, ended_at)
    except (Exception, KeyboardInterrupt) as error:
        _strata_error(recording, errors, "results", error)
    try:
        data = results.refused(run_id, folder.name, context, summary.get("reason"), started_at=started_at)
        data.update({"status": summary["status"], "exitCode": summary["exitCode"], "restored": summary["restored"],
                     "stratErrors": list(errors), "problems": list(summary.get("problems") or []),
                     "findings": list(findings), "endedAt": ended_at})
        try:
            data["tests"] = [results.test_entry(result, None) for result in summary["tests"]]
        except (Exception, KeyboardInterrupt):
            data["tests"] = list(summary["tests"])
        return data
    except (Exception, KeyboardInterrupt):
        return _plain_results(run_id, folder, context, summary, findings, errors, started_at, ended_at)


def _anything_pending(prepared):
    """Whether the journal still lists a change to put back, in memory or in its file (read fresh: another run may
    have written it after this one loaded the journal; no device command). An error reading either counts as yes."""
    if prepared is None:
        return True
    try:
        return bool(prepared.journal.pending()) or bool(prepared.journal.load())
    except (Exception, KeyboardInterrupt):
        return True


def _ended_early(options, env, recording, folder, run_id, context, tests, started_at, prepared, held, taking, observer,
                 ended, error, results_writer, ending):
    """A second Ctrl-C or a Strata failure before `run_plan` returned: restore the journal, say so, write the report.

    The device is touched only while this run holds its lock (`held`): without it another live run may own the
    journal, so nothing is sent. A run interrupted inside `take_device` may have started putting leftovers back
    (`taking`): when the journal still lists a change it says so and exits 4, else exit 3."""
    problems, restored = [], True
    if held is not None and prepared is not None:
        try:
            problems = [dataclasses.asdict(problem) for problem in prepared.journal.restore()]
            restored = not problems and not prepared.journal.pending()
        except (Exception, KeyboardInterrupt) as failure:
            restored = False
            problems.append({"key": "journal", "expected": "restored",
                             "actual": "restore failed: %s: %s" % (type(failure).__name__, _text(failure))})
    elif taking and _anything_pending(prepared):
        restored = False
        problems.append({"key": "journal", "expected": "restored",
                         "actual": "Strata stopped while changes from an earlier run were being put back; run "
                                   "`strata restore` when no other run is using the device."})
    if isinstance(error, KeyboardInterrupt):
        status, why = "stopped", engine.NOT_RUN_STOPPED
        reason = "stopped at once" if observer is not None else "stopped at once before the first test"
    else:
        status, why = "interrupted", engine.NOT_RUN_FAILED
        reason = "Strata failed: %s: %s" % (type(error).__name__, _text(error))
    entries = []
    for test in tests:
        try:
            state, said = ended.get(test["id"], ("notrun", why))
            entries.append(engine.blank_result(test, state, said))
        except (Exception, KeyboardInterrupt):
            entries.append({"id": test.get("id"), "state": "notrun", "reason": why, "findingIds": []})
    summary = {"runId": run_id, "status": status, "reason": reason, "exitCode": 3 if restored else 4,
               "restored": restored, "tests": entries, "problems": problems}
    errors = results_writer.strata_errors if results_writer is not None else []
    if observer is not None:  # the leak wait and the late findings come before `run-ended`, as in a whole run
        answer = _end_observer(observer, recording, errors, ending)
        try:
            for entry in engine.late_findings(entries, answer["findings"]):
                _guarded(lambda: recording.emit("test-ended", test=entry["id"], state="found",
                                                reason=entry.get("reason")))
        except (Exception, KeyboardInterrupt) as failure:
            _strata_error(recording, errors, "end of run", failure)
    _guarded(lambda: recording.emit("run-ended", status=status, exitCode=summary["exitCode"], reason=reason))
    return _close(options, env, recording, folder, run_id, context, tests, started_at, summary, observer,
                  results_writer, ending)


def run(options, env=None, tests=None):
    """One run, from the tests to the report (FR-R1, R8, R9, K5, C4, C5, D7, S2, S3, S5, S14); returns its `Outcome`.

    Nothing escapes it but a `KeyboardInterrupt` that arrives while the lock and the handlers are let go. Whatever
    happens the journal is restored, the lock released, the report written and `results.json` ends in its final state.

    One window stays: a second Ctrl-C in the few bytecodes between `take_device` returning and `held` being set leaves
    this run's lock file until the process ends (a later run takes it over: its pid is dead) and nothing is restored
    by this run; the exit code is 3 when the journal lists nothing, else 4 with the `strata restore` line. Closing it
    needs `prepare.take_device` to hand the lock out before its restore (another file; not worth it for that window).
    """
    env = env or Env()
    early = None
    try:
        if tests is None:
            _, _, meta, tests = tests_for(options, env)
        else:
            meta = _given_tests(options, tests)
    except Refused as error:
        if options.dry_run or not options.from_request:
            return refusal(options, env, error)
        early, meta, tests = error, {"name": None, "maxMinutes": None}, []  # the folder exists: say it there
    if options.dry_run:
        return dry_run(options, env, tests)
    try:
        if options.from_request:
            folder = Path(options.from_request)
            run_id = runfolder.run_id_of(folder.name)
            if run_id is None:
                return refusal(options, env, Refused("%s is not a run folder." % folder))
        else:
            run_id, folder = runfolder.new_run(options.runs, env.now())
            runfolder.write_json(folder / runfolder.REQUEST, options_to_request(options, tests))
        runfolder.write_pid(folder)  # this process, the one that really runs
    except OSError as error:
        return refusal(options, env, Refused("Strata could not prepare the run folder: %s. Check that the folder "
                                             "can be written." % error))
    started_at = _now_text(env)
    runlog = RunLog(folder, env.clock)
    printer = console.Printer(console.Console(json_mode=options.json), lambda line: env.write(line + "\n"))
    recording = recorder.Recorder(runlog, [printer])
    stop = control.StopSource(folder)
    held = put_back = prepared = observer = results_writer = None
    taking = False  # inside `take_device`: its leftover restore may have started
    ended = {}  # test id -> (state, reason) of the tests whose `test-ended` came
    ending = {}  # what the observer's end of the run found (`_end_observer`), kept for `_close`
    context = {"startedAt": started_at}
    data = None
    try:
        if env.install_interrupts:
            try:  # before the device steps: a Ctrl-C during the cold start is a stop request
                put_back = stop.install(env.signals)
            except (ValueError, OSError):
                put_back = None  # not the main thread: no handler, the stop file still works
        try:
            if early is not None:
                raise early
            prepared = prepare.open_device(
                _profile_ref(options), serial=options.device, package=options.package,
                captures_off=options.no_captures, adb_path=env.adb_path, run=env.run, make_device=env.make_device,
                env=env.environ, journal_folder=env.journal_folder)
            context.update({
                "device": results.device_block(prepared.facts), "app": results.app_block(prepared.app),
                "plan": {"name": meta["name"], "tests": len(tests)},
                "skipped": [{"stressor": name, "reason": reason} for name, reason in prepared.skipped],
                "notes": [redact.redaction_note()] + ([prepared.policy.report_note()] if prepared.policy.report_note()
                                                      else []) + captures.notes_before_run(_capture_needs(tests),
                                                                                           options.no_captures)})
            taking = True
            held = prepare.take_device(prepared, run_id, lock_folder=env.lock_folder, alive=env.alive)
            prepare.ask_consent(prepared, tests, yes=options.yes, interactive=env.interactive and not options.from_request,
                                json_mode=options.json, ask=env.ask, folder=env.consent_folder)
            cold = prepare.cold_start(prepared, env.clock, env.sleep, env.spawn or _in_a_daemon_thread)
            context["backend"] = results.backend_block(cold.backend, cold.calls, cold.decided_at)
            if options.allow_production_backend is True and cold.backend.cls != "test":
                context["acknowledged"] = rules.ACK_FLAG
            observer = observe.Observer(prepared.device, prepared.journal, prepared.profile, prepared.app,
                                        prepared.policy, recording, cold.backend, run_id, spawn=env.spawn,
                                        clock=env.clock, sleep=env.sleep,
                                        stopping=lambda: stop() >= 1)  # a stop request ends the leak wait
            results_writer = results.ResultsWriter(folder, run_id, folder.name, context, tests, observer.findings.all)
            block = context["backend"]
            manifest_writer = manifests.ManifestWriter(
                prepared.app, {"class": block["class"], "evidence": block["evidence"]}, prepared.facts,
                prepared.environment, prepared.profile)
            recording.add(_taps_sent(options, context, tests, cold.backend.cls))  # before the writer: same event
            recording.add(results_writer)
            recording.add(manifest_writer)
            recording.add(observer.on_event)
            recording.add(_started_listener(ending))
            recording.add(lambda record: ended.update(
                {record.get("test"): (record.get("state"), record.get("reason"))}) if record.get("type") == "test-ended" else None)
            hooks = _NotingHooks(ending, observer, manifest_writer, report=lambda test_id, detail: recording.emit(
                "strata-error", test=test_id, detail=detail))
            session = engine.Session(
                prepared.device, prepared.journal, prepared.profile, prepared.app, prepared.facts, prepared.policy,
                runlog=recording, hooks=hooks, skipped={name for name, _ in prepared.skipped}, clock=env.clock,
                sleep=env.sleep, stop=stop, catalogue=prepared.catalogue,
                connected=lambda: prepare.connected(prepared.adb_path, prepared.serial, env.run),
                before_run_ended=lambda: _end_observer(observer, recording, results_writer.strata_errors, ending))
            summary = engine.run_plan(
                session, tests, cold.backend.cls, acknowledged=options.allow_production_backend,
                taps=options.allow_production_taps, skip_refused=options.skip_refused, max_minutes=meta["maxMinutes"], run_id=run_id,
                run_test=env.run_test)
        except Refused as error:  # NotRestored too
            _guarded(lambda: _drop_writers(recording))  # as on the success path
            data = _refused(options, env, recording, printer, folder, run_id, context, error, started_at)
        except (Exception, KeyboardInterrupt) as error:  # a second Ctrl-C, or a Strata bug: nothing escapes `run`
            data = _ended_early(options, env, recording, folder, run_id, context, tests, started_at, prepared,
                                held, taking, observer, ended, error, results_writer, ending)
        else:
            data = _close(options, env, recording, folder, run_id, context, tests, started_at, summary, observer,
                          results_writer, ending)
    finally:
        _cleanup(held.release if held is not None else None, printer.flush, put_back, recording.close)
    if data is not None and (folder / runfolder.RESULTS).exists():  # F3: last, after results.json: crash-safe order
        runfolder.clear_pid(folder)
    return Outcome(data["exitCode"], run_id, folder)


def _refused(options, env, recording, printer, folder, run_id, context, error, started_at):
    """A refusal after the folder exists (FR-R8, R9): the run ends `refused`, its results and report are written."""
    code = getattr(error, "exit_code", 2)
    _guarded(lambda: recording.emit("run-ended", status="refused", exitCode=code, reason=str(error)))
    if not options.json:
        _guarded(lambda: env.write_error("strata: %s\n" % error))
    summary = {"status": "refused", "reason": str(error), "exitCode": code, "restored": code != 4, "tests": [],
               "problems": []}
    try:
        data = results.refused(run_id, folder.name, context, str(error), exit_code=code, started_at=started_at)
    except (Exception, KeyboardInterrupt) as failure:
        data = _plain_results(run_id, folder, context, summary, [], [], started_at, started_at)
        _strata_error(recording, data["stratErrors"], "results", failure)
    _save(folder, data, recording)
    _publish(options, env, recording, folder, data)
    return data
