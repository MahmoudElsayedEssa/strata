"""Launching a run: detached, as the detached child, or as a replay (FR-C5, C6, F3, R9, S14, D7).

A detached run does exactly what a foreground run does, never more: the parent reads the device, asks the one
question a person can answer (FR-S14), writes the request and starts `strata run --from-request <folder>`; the child
reads that file and goes through `runner.run`. The device lock is never taken here (the child takes it). A replay
sends the recorded input of one test and nothing a normal run would not.
"""
import dataclasses
import json
import os
from pathlib import Path

from strata import control, findings, lock, manifest, prepare, replay as replays, results, runfolder, runner
from strata.errors import Refused, home_as_tilde

_REPLAY_KEYS = ("target", "run", "untilFirst")
_NOT_RUN = ("notrun", "blocked", "error")  # states of a test that never sent its bursts


# -- detached runs --------------------------------------------------------------------------------

def _holder(prepared, env):
    """The run id of a live run that holds the device (`""` when the lock does not name it in a plain way), else
    None; the lock file is read, never taken."""
    path = lock.DeviceLock(prepared.facts.key, "launch", env.lock_folder).path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pid = data["pid"]
        if isinstance(pid, bool) or not isinstance(pid, int):
            return None
        if not (env.alive or lock.pid_alive)(pid):
            return None
        name = data.get("run_id")
        return name if isinstance(name, str) and findings.RUN_ID.fullmatch(name) else ""
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None  # missing or unreadable: the child takes the lock and refuses then


def _not_started(options, env, folder, run_id, started_at, reason):
    """Nothing was started: the folder says so in a final `results.json`, so it never reads `running` or `starting`.
    When even that cannot be written, an empty folder is removed (never anything else)."""
    reason = home_as_tilde(reason)
    try:
        runfolder.write_json(folder / runfolder.RESULTS,
                             results.refused(run_id, folder.name, {}, reason, 2, started_at))
    except (Exception, KeyboardInterrupt):
        try:
            os.rmdir(str(folder))
        except OSError:
            pass
    return runner.refusal(options, env, Refused(reason))


def detach(options, env=None, tests=None):
    """Start the run as its own process and return at once (FR-C6). `Outcome(0, run_id, folder)` once it is started.

    A detached replay prints no class before it starts (ux J5): the parent reads no backend and the child has no
    terminal; the class is recorded with the answer, after the run."""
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
        prepared.close()  # what follows needs no answer from the device; the child opens its own connection
        busy = _holder(prepared, env)
        if busy is not None:
            raise Refused("Run %s is using device %s; wait for it or stop it with `strata stop %s`."
                          % (busy, prepared.serial, busy) if busy else
                          "A run is using device %s; wait for it or stop it with `strata stop <run>`." % prepared.serial)
        prepare.ask_consent(prepared, tests, yes=options.yes, interactive=env.interactive, json_mode=options.json,
                            ask=env.ask, folder=env.consent_folder)  # a person's yes is recorded: the child is not asked
    except Refused as error:
        return runner.refusal(options, env, error)
    started_at = runner._now_text(env)
    try:
        run_id, folder = runfolder.new_run(options.runs, env.now())
    except OSError as error:
        return runner.refusal(options, env, Refused("Strata could not prepare the run folder: %s. Check that the "
                                                    "folder can be written." % error))
    try:
        # The parent's device and app are pinned: the child runs on what was read and asked about here (FR-S14).
        # The plan's own time limit and name go with the tests: the child gets drawn tests, not the plan file (FR-C8).
        given = dataclasses.replace(options, detach=False, dry_run=False, from_request=str(folder.resolve()),
                                    max_minutes=meta["maxMinutes"], device=prepared.serial,
                                    package=prepared.app.package)
        request = runner.options_to_request(given, tests)
        if meta.get("name") is not None:
            request["plan"] = meta["name"]
        runfolder.write_json(folder / runfolder.REQUEST, request)
    except (OSError, TypeError, ValueError) as error:  # `write_json` also refuses what is not JSON
        return _not_started(options, env, folder, run_id, started_at,
                            "Strata could not prepare the run folder: %s. Check that the folder can be written." % error)
    try:
        pid = control.detach(folder, popen=env.popen, os_name=env.os_name, executable=env.executable)
    except OSError as error:
        return _not_started(options, env, folder, run_id, started_at, "The run could not be started: %s" % error)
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
    try:
        options = dataclasses.replace(options, from_request=str(folder), detach=False, dry_run=False)
        tests = _tests_of(options, tests)
    except Refused as error:
        return _child_refused(env, folder, error, started_at)
    outcome = runner.run(options, env, tests=tests)
    if options.replay:
        _after_replay(options, env, outcome, None)
    return outcome


def _screens_of_the_catalogue(options, tests):
    """A foreground run cannot change a screen entry (its `noCapture`, how it is opened, what gates it): a request
    that does is refused. Each test's screen must be the catalogue's entry of the same id, as the parent drew it."""
    if not tests:
        return tests
    _, catalogue = runner.profile_for(options)
    entries = {entry.get("id"): json.loads(json.dumps(entry)) for entry in catalogue if isinstance(entry, dict)}
    for test in tests:
        screen = test.get("screen") if isinstance(test, dict) else None
        if not isinstance(screen, dict) or entries.get(screen.get("id")) != json.loads(json.dumps(screen)):
            shown = screen.get("id") if isinstance(screen, dict) else None
            raise Refused("request.json: the screen %r of a test is not the one in today's catalogue; Strata does not "
                          "open it." % (shown,))
    return tests


def _tests_of(options, tests):
    """The tests a child may run. A request is a file anyone can edit: input recorded for a replay (`replay`, the
    events files `bursts._script` sends as they are) is trusted only when it is what `replay.build_test` makes of the
    recorded run now, under the same rules as in the foreground. A replay request runs that rebuilt test; one that
    carries another test, or a request that is no replay but carries recorded input, is refused before any device call."""
    if options.replay is None:
        for test in tests or []:
            if isinstance(test, dict) and ("replay" in test or "replayOf" in test):
                raise Refused("request.json: a test carries recorded input to replay, but the request is not a replay; "
                              "Strata does not send it.")
        return _screens_of_the_catalogue(options, tests)
    target, run_ref, until_first = _replay_arguments(options)
    found = replays.load(options.runs, target, run_ref)
    _, catalogue = runner.profile_for(options)
    rebuilt = replays.build_test(found, catalogue, until_first)
    if tests is not None and json.loads(json.dumps(tests)) != json.loads(json.dumps([rebuilt])):
        raise Refused("request.json: its test is not the one a replay of %s from run %s builds from the recorded run; "
                      "Strata does not send it." % (target, run_ref))
    return [rebuilt]


def _child_refused(env, folder, error, started_at):
    """A request the child cannot use: the run folder says so in a final `results.json` (guarded), then the refusal."""
    run_id = runfolder.run_id_of(folder.name)
    if run_id is not None:
        try:
            runfolder.write_json(folder / runfolder.RESULTS, results.refused(
                run_id, folder.name, {}, str(error), getattr(error, "exit_code", 2), started_at))
            runfolder.clear_pid(folder)  # the final results are on disk: the parent's `run.pid` must not outlive them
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
        if options.detach:  # the request keeps `replay`; the run is pinned: `latest` would be the child's own folder
            pinned = runfolder.run_id_of(found.run_folder.name) or found.run_folder.name
            options = dataclasses.replace(options, replay=dict(options.replay, run=pinned))
            return detach(options, env, tests=[test])
        prepared = prepare.open_device(
            runner._profile_ref(options), serial=options.device, package=options.package,
            captures_off=options.no_captures, adb_path=env.adb_path, run=env.run, make_device=env.make_device,
            env=env.environ, journal_folder=env.journal_folder)
        try:
            cold = prepare.passive_backend(prepared)
        finally:
            prepared.close()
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

    Only a replay that sent its bursts counts: a refused or stopped run (exit 2, 3), a test that did not run, was
    blocked or failed, or sent no input says so on stderr and records nothing. The class recorded is the new run's
    own (its manifest knows what the run found out). Where it cannot be read, the class printed before the start
    stands; the child printed none, so it records nothing and says why. The exit code stays the run's. A replay that
    ends with exit 4 (the device was not put back) still counts when its test sent bursts: the input was sent (FR-F3)."""
    if outcome.folder is None:
        return

    def not_recorded(why):
        env.write_error("strata: The replay was not recorded: %s.\n" % why)

    if outcome.exit_code in (2, 3):
        return not_recorded("the run ended with exit code %d before it could show anything" % outcome.exit_code)
    try:
        target, run_ref, _ = _replay_arguments(options)
        if found is None:  # the detached child: load what the parent loaded
            found = replays.load(options.runs, target, run_ref)
        new_results = runfolder.read_json(outcome.folder / runfolder.RESULTS)
        listed = new_results.get("tests") if isinstance(new_results, dict) else None
        ran = next((t for t in listed if isinstance(t, dict) and t.get("id") == "t1"), None) \
            if isinstance(listed, list) else None
        if not isinstance(ran, dict) or ran.get("state") in _NOT_RUN or not ran.get("bursts"):
            return not_recorded("the test did not send its bursts")
        returned = replays.came_back(found, new_results)
        try:
            cls, differs = replays.classify(found.manifest, manifest.read_manifest(
                outcome.folder / runfolder.TESTS / "t1" / replays.MANIFEST), replays.run_differences(found, new_results))
        except Refused:
            if printed is None:
                raise
            cls, differs = printed
        replays.record(found, returned, cls, differs)
    except Refused as error:
        env.write_error("strata: %s\n" % error)
        return
    if options.json:
        _show(options, env, {"type": "replay-recorded", "target": target, "cameBack": returned, "class": cls,
                              "differs": list(differs)})
    else:
        if printed is not None and (cls, list(differs)) != (printed[0], list(printed[1])):
            env.write("Replay class after the run: %s\n" % cls)  # the run knows more than the start did
            for entry in differs:
                env.write("  %s\n" % entry)
        env.write("Came back: %s\n" % ("yes" if returned else "no"))
