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
from strata.runlog import RunLog

SCHEMA = "strata/1"
_FLAGS = ("dry_run", "detach", "json", "yes", "allow_production_backend", "skip_refused", "no_captures")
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
                              captures_off=options.no_captures)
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
    return {"name": None, "maxMinutes": options.max_minutes}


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
    """A step whose failure must not change the outcome (a refusal already being reported)."""
    try:
        action()
    except Exception:
        pass


def _finish_files(options, env, folder, data):
    """g: the history of the run (its answer goes into the findings and the notes); h: the report."""
    histories = history.update(folder.parent, data, clock=env.clock, sleep=env.sleep,
                               alive=env.alive or lock.pid_alive, now=env.wall)
    for finding in data["findings"]:
        if finding.get("id") in histories:
            finding["history"] = histories[finding["id"]]
    if histories.get("_note"):
        data["notes"].append(histories["_note"])
    runfolder.write_json(folder / runfolder.RESULTS, data)


def _write_report(options, env, folder, data):
    path = report.write(folder, data)
    if not options.json:
        env.write("Report: %s\n" % path)


def run(options, env=None, tests=None):
    """One run, from the tests to the report (FR-R1, R8, R9, K5, C4, C5, D7, S2, S3, S5, S14); returns its `Outcome`."""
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
    held = put_back = None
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
            held = prepare.take_device(prepared, run_id, lock_folder=env.lock_folder, alive=env.alive)
            prepare.ask_consent(prepared, tests, yes=options.yes, interactive=env.interactive and not options.from_request,
                                json_mode=options.json, ask=env.ask, folder=env.consent_folder)
            cold = prepare.cold_start(prepared, env.clock, env.sleep, env.spawn or _in_a_daemon_thread)
            context["backend"] = results.backend_block(cold.backend, cold.calls, cold.decided_at)
            if options.allow_production_backend and cold.backend.cls != "test":
                context["acknowledged"] = rules.ACK_FLAG
            observer = observe.Observer(prepared.device, prepared.journal, prepared.profile, prepared.app,
                                        prepared.policy, recording, cold.backend, run_id, spawn=env.spawn,
                                        clock=env.clock, sleep=env.sleep)
            results_writer = results.ResultsWriter(folder, run_id, folder.name, context, tests, observer.findings.all)
            block = context["backend"]
            manifest_writer = manifests.ManifestWriter(
                prepared.app, {"class": block["class"], "evidence": block["evidence"]}, prepared.facts,
                prepared.environment, prepared.profile)
            recording.add(results_writer)
            recording.add(manifest_writer)
            recording.add(observer.on_event)
            hooks = recorder.Hooks(observer, manifest_writer, report=lambda test_id, detail: recording.emit(
                "strata-error", test=test_id, detail=detail))
            session = engine.Session(
                prepared.device, prepared.journal, prepared.profile, prepared.app, prepared.facts, prepared.policy,
                runlog=recording, hooks=hooks, skipped={name for name, _ in prepared.skipped}, clock=env.clock,
                sleep=env.sleep, stop=stop,
                connected=lambda: prepare.connected(prepared.adb_path, prepared.serial, env.run))
            summary = engine.run_plan(
                session, tests, cold.backend.cls, acknowledged=options.allow_production_backend,
                skip_refused=options.skip_refused, max_minutes=meta["maxMinutes"], run_id=run_id,
                run_test=env.run_test)
        except Refused as error:  # NotRestored too
            recording.listeners[:] = [item for item in recording.listeners
                                      if not isinstance(item, results.ResultsWriter)]  # as on the success path
            data = _refused(options, env, recording, printer, folder, run_id, context, error, started_at)
        else:
            if results_writer in recording.listeners:  # nothing after the run may write a `running` copy
                recording.listeners.remove(results_writer)
            data = results.build(run_id, folder.name, context, tests, observer.findings.all(), summary,
                                 results_writer.strata_errors, started_at, _now_text(env))
            runfolder.write_json(folder / runfolder.RESULTS, data)
            _finish_files(options, env, folder, data)
            _write_report(options, env, folder, data)
    finally:
        _cleanup(held.release if held is not None else None, printer.flush, put_back, recording.close)
    return Outcome(data["exitCode"], run_id, folder)


def _refused(options, env, recording, printer, folder, run_id, context, error, started_at):
    """A refusal after the folder exists (FR-R8, R9): the run ends `refused`, its results and report are written."""
    code = getattr(error, "exit_code", 2)
    _guarded(lambda: recording.emit("run-ended", status="refused", exitCode=code, reason=str(error)))
    if not options.json:
        env.write_error("strata: %s\n" % error)
    data = results.refused(run_id, folder.name, context, str(error), exit_code=code, started_at=started_at)
    runfolder.write_json(folder / runfolder.RESULTS, data)
    _guarded(lambda: _finish_files(options, env, folder, data))
    _guarded(lambda: _write_report(options, env, folder, data))
    return data
