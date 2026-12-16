"""Launching a run: detached, as the detached child, or as a replay (FR-C5, C6, F3, R9, S14, D7).

A detached run does exactly what a foreground run does, never more: the parent reads the device, asks the one
question a person can answer (FR-S14), writes the request and starts `strata run --from-request <folder>`; the child
reads that file and goes through `runner.run`. The device lock is never taken here (the child takes it). A replay
sends the recorded input of one test and nothing a normal run would not.
"""
import dataclasses
import json
from pathlib import Path

from strata import control, lock, manifest, prepare, replay as replays, results, runfolder, runner
from strata.errors import Refused

_REPLAY_KEYS = ("target", "run", "untilFirst")


# -- detached runs --------------------------------------------------------------------------------

def _holder(prepared, env):
    """`(run id, serial)` of a live run that holds the device, else None; the lock file is read, never taken."""
    path = lock.DeviceLock(prepared.serial, "launch", env.lock_folder).path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pid = data["pid"]
        if isinstance(pid, bool) or not isinstance(pid, int):
            return None
        if not (env.alive or lock.pid_alive)(pid):
            return None
        return str(data.get("run_id"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None  # missing or unreadable: the child takes the lock and refuses then


def _started(options, env, folder, run_id, started_at, error):
    """Nothing was started: the folder says so in a final `results.json`, so it never reads `running`."""
    reason = "The run could not be started: %s" % runner._home_as_tilde(str(error))
    try:
        runfolder.write_json(folder / runfolder.RESULTS,
                             results.refused(run_id, folder.name, {}, reason, 2, started_at))
    except (Exception, KeyboardInterrupt):
        pass  # the refusal below still says it
    return runner.refusal(options, env, Refused(reason))


def detach(options, env=None, tests=None):
    """Start the run as its own process and return at once (FR-C6). `Outcome(0, run_id, folder)` once it is started."""
    env = env or runner.Env()
    if options.dry_run:
        return runner.dry_run(options, env, tests)
    try:
        if tests is None:
            _, _, meta, tests = runner.tests_for(options, env)
        else:
            meta = runner._given_tests(options, tests)  # the checks a run holds given tests to
        prepared = prepare.open_device(
            runner._profile_ref(options), serial=options.device, package=options.package,
            captures_off=options.no_captures, adb_path=env.adb_path, run=env.run, make_device=env.make_device,
            env=env.environ, journal_folder=env.journal_folder)
        busy = _holder(prepared, env)
        if busy is not None:
            raise Refused("Run %s is using device %s; wait for it or stop it with `strata stop %s`."
                          % (busy, prepared.serial, busy))
        prepare.ask_consent(prepared, tests, yes=options.yes, interactive=env.interactive, json_mode=options.json,
                            ask=env.ask, folder=env.consent_folder)  # a person's yes is recorded: the child is not asked
    except Refused as error:
        return runner.refusal(options, env, error)
    started_at = runner._now_text(env)
    try:
        run_id, folder = runfolder.new_run(options.runs, env.now())
        # The plan's own time limit and name go with the tests: the child gets drawn tests, not the plan file (FR-C8).
        given = dataclasses.replace(options, detach=False, dry_run=False, from_request=str(folder.resolve()),
                                    max_minutes=meta["maxMinutes"])
        request = runner.options_to_request(given, tests)
        if meta.get("name") is not None:
            request["plan"] = meta["name"]
        runfolder.write_json(folder / runfolder.REQUEST, request)
    except OSError as error:
        return runner.refusal(options, env, Refused("Strata could not prepare the run folder: %s. Check that the "
                                                    "folder can be written." % error))
    try:
        pid = control.detach(folder, popen=env.popen, os_name=env.os_name, executable=env.executable)
    except OSError as error:
        return _started(options, env, folder, run_id, started_at, error)
    except Refused as error:  # the child IS running, only `run.pid` could not be written: it writes its own results
        return runner.refusal(options, env, error)
    if options.json:
        env.write(json.dumps({"runId": run_id, "folder": str(folder), "pid": pid}, ensure_ascii=False) + "\n")
    else:
        env.write("Run %s started in the background (pid %s): %s\n" % (run_id, pid, folder))
    return runner.Outcome(0, run_id, folder)


# -- the detached child ---------------------------------------------------------------------------

def child(folder, env=None):
    """The run a detached start left in `folder`: read `request.json`, never ask, run it (FR-C5, C6, R9)."""
    env = dataclasses.replace(env or runner.Env(), interactive=False)
    folder = Path(folder)
    started_at = runner._now_text(env)
    where = folder / runfolder.REQUEST
    try:
        options, tests = runner.options_from_request(runfolder.read_json(where), where=str(where))
    except Refused as error:
        return _child_refused(env, folder, error, started_at)
    options = dataclasses.replace(options, from_request=str(folder), detach=False)
    outcome = runner.run(options, env, tests=tests)
    if options.replay:
        _after_replay(options, env, outcome, None)
    return outcome


def _child_refused(env, folder, error, started_at):
    """A request the child cannot use: the run folder says so in a final `results.json` (guarded), then the refusal."""
    run_id = runfolder.run_id_of(folder.name)
    if run_id is not None:
        try:
            runfolder.write_json(folder / runfolder.RESULTS, results.refused(
                run_id, folder.name, {}, str(error), getattr(error, "exit_code", 2), started_at))
        except (Exception, KeyboardInterrupt):
            pass
    return runner.refusal(runner.Options(), env, error)._replace(run_id=run_id, folder=folder if run_id else None)


# -- replays --------------------------------------------------------------------------------------

def _replay_arguments(options):
    given = options.replay
    if not isinstance(given, dict) or any(key not in given for key in _REPLAY_KEYS):
        raise Refused("A replay needs a target, a run and whether to stop at the first finding.")
    return given["target"], given["run"], given["untilFirst"]


def _show(options, env, line_or_object):
    env.write((json.dumps(line_or_object, ensure_ascii=False) if options.json else line_or_object) + "\n")


def replay(options, env=None):
    """Replay one recorded test (FR-F3): the recorded input again, the class said first, the answer recorded after."""
    env = env or runner.Env()
    try:
        target, run_ref, until_first = _replay_arguments(options)
        found = replays.load(options.runs, target, run_ref)
        _, catalogue = runner.profile_for(options)
        test = replays.build_test(found, catalogue, until_first)  # every refusal of the files comes here, before the device
        if options.detach:
            return detach(options, env, tests=[test])  # the request keeps `replay`: the child records
        prepared = prepare.open_device(
            runner._profile_ref(options), serial=options.device, package=options.package,
            captures_off=options.no_captures, adb_path=env.adb_path, run=env.run, make_device=env.make_device,
            env=env.environ, journal_folder=env.journal_folder)
        cold = prepare.passive_backend(prepared)
        start = {"cold": True, "snapshot": None, "loggedIn": None,  # not known before the run: shown as not compared
                 "screen": {"id": test["screen"]["id"], "confirmed": None}}
        cls, differs = replays.classify(
            found.manifest, replays.current_manifest(prepared.app, prepared.facts, prepared.environment, cold.backend,
                                                     start))
    except Refused as error:
        return runner.refusal(options, env, error)
    if options.json:
        _show(options, env, {"type": "replay-class", "class": cls, "differs": list(differs)})
    else:
        env.write("Replay of %s from run %s: %s\n" % (target, run_ref, cls))
        for entry in differs:
            env.write("  %s\n" % entry)
    outcome = runner.run(dataclasses.replace(options, detach=False), env, tests=[test])
    _after_replay(options, env, outcome, found, (cls, differs))
    return outcome


def _after_replay(options, env, outcome, found, printed=None):
    """Count the replay in the original finding: did it come back, in which class (FR-F3).

    The class recorded is the new run's own (its manifest knows what the run found out). Where it cannot be read, the
    class printed before the start stands; the child printed none, so it records nothing and says why. The exit code
    stays the run's whatever happens here."""
    if outcome.folder is None or outcome.exit_code == 2:
        return
    try:
        target, run_ref, _ = _replay_arguments(options)
        if found is None:  # the detached child: load what the parent loaded
            found = replays.load(options.runs, target, run_ref)
        returned = replays.came_back(found, runfolder.read_json(outcome.folder / runfolder.RESULTS))
        try:
            cls, differs = replays.classify(found.manifest, manifest.read_manifest(
                outcome.folder / runfolder.TESTS / "t1" / replays.MANIFEST))
        except Refused:
            if printed is None:
                raise
            cls, differs = printed
        replays.record(found, returned, cls, differs)
    except Refused as error:
        env.write_error("strata: %s\n" % error)
        return
    if options.json:
        _show(options, env, {"type": "replay-recorded", "target": target, "cameBack": returned, "class": cls})
    else:
        env.write("Came back: %s\n" % ("yes" if returned else "no"))
