"""The runner: options, the tests of a run, the dry run and the request file (FR-C2, C3, C4, C8, R8, S12).

Part 1 of the runner. A refusal before any run folder exists prints one line and returns its exit code; a dry run
only reads the device (FR-S4). The command line, the web page and a detached child all go through here.
"""
import dataclasses
import datetime
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import NamedTuple, Optional

from strata import plan, prepare, profile as profile_module, recipes, results
from strata.errors import Refused

SCHEMA = "strata/1"
_FLAGS = ("dry_run", "detach", "json", "yes", "allow_production_backend", "skip_refused", "no_captures")
_TEXT_LISTS = ("screens", "recipes")
_TEXT_OR_NONE = ("profile", "device", "package", "plan", "runs", "from_request")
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
            plan.check_tests(tests)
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
            raise Refused('%s: options: "%s" is not an option.%s' % (where, key, recipes.closest(key, known)))
        if key in _FLAGS and not isinstance(value, bool):
            raise Refused("%s: options: %s must be true or false." % (where, key))
        if key in _TEXT_LISTS:
            if not _is_text_list(value):
                raise Refused("%s: options: %s must be a list of texts." % (where, key))
            value = tuple(value)
        if key in _TEXT_OR_NONE and not (value is None or isinstance(value, str)):
            raise Refused("%s: options: %s must be a text or null." % (where, key))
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
