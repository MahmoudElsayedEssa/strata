import argparse
import copy
import dataclasses
import importlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from strata import __version__
from strata.errors import NotRestored, Refused
from strata import adb, build_profile, control, doctor, findings as finding_module, history, launch, lock, prepare, recipes
from strata import journal as journals
from strata import profile as profiles
from strata import report, runfolder, runner

DEFAULT_RUNS = "strata-runs"
SCHEMA_FILE = Path(__file__).resolve().parent.parent / "docs" / "schema.md"
RUN_COMMANDS = ("run", "replay")  # their errors are one `run-ended` event line under --json (FR-C4)
_DEVICE_ERRORS = (adb.AdbNotFound, adb.NoDevice, adb.SeveralDevices, adb.DeviceTimeout)


class _Parser(argparse.ArgumentParser):
    """A usage error is a refusal (exit 2) like any other, so `--json` can print it as JSON."""

    def __init__(self, *args, **kwargs):
        kwargs["allow_abbrev"] = False  # `--a` must never be read as `--allow-production-backend` (subparsers inherit this)
        super().__init__(*args, **kwargs)

    def error(self, message):
        raise Refused("%s (see `%s --help`)" % (message, self.prog))


def _json_flag(p):
    p.add_argument("--json", action="store_true", help="Print JSON.")


def _runs_flag(p):
    p.add_argument("--runs", default=DEFAULT_RUNS, help="The folder of the runs (default: strata-runs).")


def _device_flags(p):
    p.add_argument("--device", help="Device serial (default: the only connected device).")
    p.add_argument("--package", help="App package (default: the profile's only package).")


def _safety_flags(p):
    p.add_argument("--yes", action="store_true", help="Answer the first-run question on a phone with yes.")
    p.add_argument("--allow-production-backend", action="store_true",
                   help="Acknowledge a production or unknown backend; recipes with taps also need "
                        "--allow-production-taps.")
    p.add_argument("--allow-production-taps", action="store_true",
                   help="With --allow-production-backend: let recipes with taps run on a production or unknown "
                        "backend, this run only.")
    p.add_argument("--no-captures", action="store_true", help="Take no screenshots.")


def parser():
    p = _Parser(prog="strata", description="Stress-test an Android app on a connected device.")
    p.add_argument("--version", action="version", version=f"strata {__version__}")
    sub = p.add_subparsers(dest="command")
    screens = sub.add_parser("screens", help="List and search the screens of a profile's catalogue.")
    screens.add_argument("search", nargs="?", default="", help="Text to find in a screen's id, name or keywords.")
    screens.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    _json_flag(screens)
    prof = sub.add_parser("profile", help="Work on a profile.")
    prof_sub = prof.add_subparsers(dest="profile_command", required=True)
    build = prof_sub.add_parser("build", help="Propose a screen catalogue from the app's source files.")
    build.add_argument("name", nargs="?", help="Profile name (same as --profile).")
    build.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    build.add_argument("--repo", required=True, help="The app's source folder (only read, never written).")
    _json_flag(build)

    check = sub.add_parser("doctor", help="Check the device, the app and the backend before a run.")
    check.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    _device_flags(check)
    check.add_argument("--launch", action="store_true", help="Start the app to read its backend (changes the device).")
    _json_flag(check)

    devices = sub.add_parser("devices", help="List the connected devices.")
    _json_flag(devices)
    listing = sub.add_parser("recipes", help="List the recipes.")
    _json_flag(listing)

    run = sub.add_parser("run", help="Run a test, a grid of tests or a plan.")
    run.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    _device_flags(run)
    run.add_argument("--screen", action="append", help="A screen id; repeat it to make a grid.")
    run.add_argument("--recipe", action="append", help="A recipe name or file; repeat it to make a grid.")
    run.add_argument("--plan", help="A plan file (instead of --screen and --recipe).")
    run.add_argument("--events", type=int, help="Events per test.")
    run.add_argument("--seed", type=int, help="Seed of the first test.")
    run.add_argument("--max-minutes", type=float, help="Time limit of the whole run, in minutes.")
    run.add_argument("--dry-run", action="store_true", help="Say what would run; send nothing.")
    run.add_argument("--detach", action="store_true", help="Start the run as its own process and print its id.")
    run.add_argument("--skip-refused", action="store_true", help="Leave out tests this backend refuses.")
    _safety_flags(run)
    _runs_flag(run)
    _json_flag(run)
    run.add_argument("--from-request", help=argparse.SUPPRESS)

    for name, help_text in (("status", "Say how a run is."), ("stop", "Ask a running run to stop.")):
        one = sub.add_parser(name, help=help_text)
        one.add_argument("run", help="A run id, a folder name or `latest`.")
        _runs_flag(one)
        _json_flag(one)
    waiting = sub.add_parser("wait", help="Wait for a run to end; exit with its exit code.")
    waiting.add_argument("run", help="A run id, a folder name or `latest`.")
    waiting.add_argument("--timeout", type=float, help="Seconds to wait; then exit 3 with the run still running.")
    _runs_flag(waiting)
    _json_flag(waiting)

    found = sub.add_parser("findings", help="List the findings of a run with stacks, evidence and replay commands.")
    found.add_argument("run", help="A run id, a folder name or `latest`.")
    found.add_argument("--kind", help="Only findings of this kind (crash, anr, ...).")
    _runs_flag(found)
    _json_flag(found)

    again = sub.add_parser("replay", help="Send one recorded test again.")
    again.add_argument("target", help="A finding (F-0003) or a test (t2) of the run.")
    again.add_argument("--run", required=True, help="The run to replay from: a run id, a folder name or `latest`.")
    again.add_argument("--until-first", action="store_true", help="Stop after the first burst with a finding.")
    again.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    _device_flags(again)
    _safety_flags(again)
    again.add_argument("--detach", action="store_true", help="Start the replay as its own process.")
    _runs_flag(again)
    _json_flag(again)

    rebuilt = sub.add_parser("report", help="Rebuild a run's HTML report from its results.")
    rebuilt.add_argument("run", help="A run id, a folder name or `latest`.")
    rebuilt.add_argument("--shareable", action="store_true", help="Write the copy with hosts and serial left out.")
    _runs_flag(rebuilt)
    _json_flag(rebuilt)
    past = sub.add_parser("history", help="List the runs, or the findings across them.")
    past.add_argument("--findings", action="store_true", help="List findings with their state instead of runs.")
    _runs_flag(past)
    _json_flag(past)
    back = sub.add_parser("restore", help="Put back what a run left changed on the device.")
    back.add_argument("--device", help="Device serial (default: the only connected device).")
    _json_flag(back)
    text = sub.add_parser("schema", help="Print the data schema.")
    _json_flag(text)
    page = sub.add_parser("ui", help="Start the web page.")
    page.add_argument("--port", type=int, default=0, help="Port (default: any free one).")
    page.add_argument("--no-browser", action="store_true", help="Do not open a browser.")
    page.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    _runs_flag(page)
    _json_flag(page)
    return p


def _utf8_output():
    """UTF-8 out, and a character the stream cannot write shows as `?` instead of stopping the command."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass  # a stream that cannot change keeps its encoding; never stop for that


def run_screens(args):
    profile = profiles.load_profile(args.profile or profiles.default_profile_name())
    found = profiles.search(profiles.load_catalogue(profile), args.search)
    if args.json:
        _say(json.dumps({"schema": profiles.SCHEMA, "screens": found}, indent=2))
        return 0
    for screen in found:
        line = f"{screen['id']}\t{screen['name']}\t{screen['open']['kind']}"
        if screen.get("expectedActivity"):
            line += "\t" + screen["expectedActivity"]
        _say(line)
    _say(f"{len(found)} screen(s) in profile {profile['name']}.")
    return 0


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def run_profile_build(args):
    profile = profiles.load_profile(args.profile or args.name or profiles.default_profile_name())
    path = build_profile.write_proposed(profile, args.repo)
    proposal = json.loads(path.read_text(encoding="utf-8"))
    counts = {
        "screens": len(proposal["screens"]),
        "unconfirmed": sum(1 for s in proposal["screens"] if s["confirm"] == "unconfirmed"),
        "duplicatesDropped": len(proposal["duplicatesDropped"]),
        "blockedTexts": len(proposal["blockedTexts"]),
        "noCaptureCandidates": len(proposal["noCaptureCandidates"]),
        "endpoints": len(proposal["endpoints"]),
    }
    if args.json:
        _say(json.dumps({"schema": profiles.SCHEMA, "file": str(path), "counts": counts,
                          "notes": proposal["notes"]}, indent=2, ensure_ascii=False))
        return 0
    _say(f"Wrote {path}")
    _say(f"{_plural(counts['screens'], 'screen')} ({counts['unconfirmed']} unconfirmed), "
          f"{_plural(counts['duplicatesDropped'], 'duplicate')} dropped, "
          f"{_plural(counts['blockedTexts'], 'blocked text')}, "
          f"{_plural(counts['noCaptureCandidates'], 'no-capture candidate')}, "
          f"{_plural(counts['endpoints'], 'endpoint')}.")
    for note in proposal["notes"]:
        _say(f"- {note}")
    _say("Review it, then copy it to catalogue.json; Strata never does that for you.")
    return 0


# -- output ---------------------------------------------------------------------------------------

_failures = []  # write errors that were not a closed pipe: `main` reports the first (exit 3)


_NULL = []  # the one stream that replaces a stdout or stderr that has no file descriptor to redirect


def _silence(stream_name):
    """The reader of this stream went away or it cannot be written: send what is left to the null device, quietly,
    so that nothing fails again at the interpreter's exit (exit 120)."""
    stream = getattr(sys, stream_name)
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(null, stream.fileno())
        finally:
            os.close(null)
    except (OSError, ValueError, AttributeError):  # no real file behind it (a test, an embedded caller)
        try:
            if not _NULL:
                _NULL.append(open(os.devnull, "w"))
            setattr(sys, stream_name, _NULL[0])
        except OSError:
            pass


def _close_stdout():
    _silence("stdout")


def _say(text=""):
    try:
        print(text)
    except (BrokenPipeError, ValueError):  # a reader that is gone, or a stream that is closed
        _close_stdout()
    except OSError as error:  # disk full, file too large: the output is lost, which `main` reports (exit 3)
        _failures.append(error)


def _err(text):
    """One line on stderr that can fail without stopping anything; with no stderr (descriptor 2 closed) there is none."""
    if sys.stderr is None:
        return
    try:
        print(text, file=sys.stderr)
    except (OSError, ValueError):
        _silence("stderr")


def _print_json(data):
    _say(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False))  # never `NaN` or `Infinity`: not JSON


_BIDI = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def _safe(text):
    """One line for a terminal: a control character (an escape sequence from a log), a lone surrogate, a direction
    mark or a line separator shows as `?`; a tab stays, and so do the joiners that Arabic spelling uses."""
    return "".join("?" if (unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") and c != "\t") or c in _BIDI else c
                   for c in str(text))


def _answer(args, data, lines):
    """One JSON object under --json (with the schema name), else the text lines."""
    if args.json:
        _print_json({"schema": profiles.SCHEMA, **data})
    else:
        for line in lines:
            _say(_safe(line))
    return 0


def _error(command, as_json, message, code, status="refused"):
    """One error: an object `{"error", "exitCode"}` under --json (one `run-ended` line for `run`, FR-C4), else a line on stderr."""
    if as_json and command in RUN_COMMANDS:
        _say(json.dumps({"type": "run-ended", "status": status, "exitCode": code, "reason": message}, ensure_ascii=False))
    elif as_json:
        _say(json.dumps({"error": message, "exitCode": code}, ensure_ascii=False))
    else:
        _err(_safe(f"strata: {message}"))
    return code


def _words(counts):
    return ", ".join(f"{name} {number}" for name, number in sorted((counts or {}).items())) or "none"


# -- doctor, devices, recipes ---------------------------------------------------------------------

def run_doctor(args):
    report_data = doctor.check(args.profile or profiles.default_profile_name(), serial=args.device,
                               package=args.package, launch=args.launch)
    lines = []
    for entry in report_data["checks"]:
        lines.append(f"[{entry['state']}] {entry['title']}" + (f": {entry['detail']}" if entry.get("detail") else ""))
        if entry.get("fix"):
            lines.append(f"    Fix: {entry['fix']}")
    lines.append("Everything needed is in place." if report_data["ok"] else "Fix the failures above before a run.")
    _answer(args, report_data, lines)
    return 0 if report_data["ok"] else 2


def run_devices(args):
    path = adb.find_adb()
    prepare.start_server(path)
    found = prepare.devices(path)
    lines = [f"{d.serial}\t{d.state}\t{d.model or ''}" for d in found] or ["No device is connected."]
    return _answer(args, {"devices": [dataclasses.asdict(d) for d in found]}, lines)


def run_recipes(args):
    listed = recipes.list_recipes()
    lines = [f"{r['name']}\t{'no taps' if r.get('noTap') else 'taps'}\t{r.get('description', '')}"
             for r in listed["recipes"]]
    lines += [f"Problem in {p['file']}: {p['error']}" for p in listed["problems"]]
    return _answer(args, listed, lines)


# -- run, replay, and the runs ------------------------------------------------------------------------

def _flags(args):
    return dict(device=args.device, package=args.package, json=args.json, yes=args.yes, no_captures=args.no_captures,
                allow_production_backend=args.allow_production_backend,
                allow_production_taps=args.allow_production_taps, runs=args.runs)


def run_run(args):
    if args.from_request:  # the hidden argument a detached child runs with: it reads every option from the request
        given = {key: value for key, value in vars(args).items() if key != "from_request"}
        if given != {key: value for key, value in vars(parser().parse_args(["run"])).items() if key != "from_request"}:
            raise Refused("--from-request is for the detached child only; it takes no other option of `run`.")
        return launch.child(args.from_request).exit_code
    options = runner.Options(
        profile=args.profile, screens=tuple(args.screen or ()), recipes=tuple(args.recipe or ()), plan=args.plan,
        events=args.events, seed=args.seed, max_minutes=args.max_minutes, dry_run=args.dry_run, detach=args.detach,
        skip_refused=args.skip_refused, **_flags(args))
    return (launch.detach if args.detach else runner.run)(options).exit_code


def run_replay(args):
    options = runner.Options(
        profile=args.profile, detach=args.detach, replay={"target": args.target, "run": args.run,
                                                          "untilFirst": args.until_first}, **_flags(args))
    return launch.replay(options).exit_code


def _status_lines(data):
    lines = [f"Run {data.get('runId')}: {data.get('status')}" + (f" ({data['reason']})" if data.get("reason") else "")]
    if data.get("exitCode") is not None:
        lines.append(f"Exit code: {data['exitCode']}")
    lines.append(f"Tests: {_words(data.get('tests'))}")
    lines.append(f"Findings: {_words(data.get('findings'))}")
    current = data.get("current")
    if current:
        lines.append(f"Now: {current.get('test')}" + (f", after burst {current['burst']}" if current.get("burst") else ""))
    if data.get("restored") is not None:
        lines.append("The device was put back." if data["restored"] else "The device was NOT put back: run `strata restore`.")
    if data.get("stopRequested"):
        lines.append(f"Stop requested ({data['stopRequested']}).")
    return lines


def run_status(args):
    data = control.status(args.runs, args.run)
    return _answer(args, data, _status_lines(data))


def run_wait(args):
    timeout = args.timeout
    if timeout is not None and (timeout != timeout or timeout < 0):  # NaN never ends the wait; a negative one is no wait
        raise Refused("--timeout must be a number of seconds, 0 or more.")
    data = control.wait(args.runs, args.run, timeout, time.monotonic, time.sleep)
    lines = _status_lines(data)
    if data.get("waited") == "timeout":
        lines.append(f"Still running after {timeout:g} s; ask again with `strata wait {args.run}`.")
    _answer(args, data, lines)
    code = data.get("exitCode")
    if data.get("waited") == "timeout" or data.get("status") == "running" or type(code) is not int \
            or code not in (0, 1, 2, 3, 4):
        return 3  # `True` is not an exit code, whatever a hand-edited file says
    return code


def run_stop(args):
    data = control.stop(args.runs, args.run)
    more = " Ask again to stop at once." if data.get("level") == 1 else ""
    return _answer(args, data, [f"Stop requested for run {data['runId']}: {data['meaning']}.{more}"])


_FINDING_ID = re.compile(r"F-[0-9]{4,}|t[0-9]+")
_RUN_ID = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._-]{0,63}")  # as `launch._RUN_ID`, and never a leading `-`
_TEST_ID = re.compile(r"t[0-9]+")
_NT_SAFE = set(" _.-:\\/()+,=@#~")  # beside letters and digits: a folder Strata will put inside double quotes on `nt`


def _replay_command(target, run_id, folder=None, os_name=os.name):
    """`(command, note)`: always rebuilt from a checked target and run id, never from text a results file holds.

    `folder` is the absolute runs folder when it is not the default. `command` is None, with the reason in `note`, when a
    part cannot be trusted or the folder cannot be quoted."""
    if not isinstance(target, str) or not _FINDING_ID.fullmatch(target):
        return None, "the finding has no id Strata can replay"
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id) or not run_id.strip("."):
        return None, "the run id in the results file is not one Strata can replay"
    command = f"strata replay {target} --run {run_id} --until-first"
    if folder is None:  # the runs folder is the default one
        return command, None
    if os_name == "nt":
        if folder.endswith(("\\", "/")):  # in double quotes `\"` is a literal quote (a drive or share root ends so)
            return None, ("the runs folder %s ends in a backslash, which a quoted command line reads as a quote; give it "
                          "to `strata replay` yourself with --runs" % folder)
        if not all(c.isalnum() or c in _NT_SAFE for c in folder):  # cmd.exe and PowerShell act on much else, curly quotes too
            return None, ("the runs folder %s holds characters a command line acts on; give it to `strata replay` "
                          "yourself with --runs" % folder)
        return f'{command} --runs "{folder}"', None
    return f"{command} --runs {shlex.quote(folder)}", None


def _evidence_path(folder, test, name):
    """The absolute path of an evidence file, or None when anything could leave `tests/<test>` of the run.

    Neither `tests` nor `tests/<test>` may be a link, and the file's own resolved path must stay under `tests/<test>`."""
    if not isinstance(test, str) or not _TEST_ID.fullmatch(test) or not isinstance(name, str):
        return None
    parts = name.replace("\\", "/").split("/")
    if any(part in ("", ".", "..") or ":" in part for part in parts):
        return None
    try:
        tests = Path(folder).resolve() / runfolder.TESTS
        base = tests / test
        if os.path.islink(str(tests)) or os.path.islink(str(base)):
            return None
        path = base.joinpath(*parts).resolve()  # a link loop or a NUL byte raises here
        path.relative_to(base)
    except (OSError, ValueError, RuntimeError):
        return None
    return str(path)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _writable(text):
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _bare_row(found, run_id, runs):
    """What a finding that cannot be read shows: its id and kind (when they are texts), and that it was unreadable."""
    row = {key: found[key] for key in ("id", "kind") if isinstance(found.get(key), str) and _writable(found[key])}
    command, note = _replay_command(row.get("id"), run_id, None if runs == DEFAULT_RUNS else os.path.abspath(runs))
    row["unreadable"] = True
    row["replay"] = {"command": command, "commandNote": note or "the finding could not be read in full"}
    return row


def _finding_row(found, folder, run_id, runs):
    """The finding with its absolute evidence paths and a rebuilt replay command; a finding Strata cannot copy, read
    or print as JSON (too deep, NaN, a damaged value) is shown bare, the others are listed as usual."""
    try:
        row = _full_row(found, folder, run_id, runs)
        json.dumps(row, allow_nan=False, ensure_ascii=False).encode("utf-8")  # what is printed: JSON, writable as UTF-8
        return row
    except Exception:  # RecursionError and ValueError (NaN) included
        return _bare_row(found, run_id, runs)


def _full_row(found, folder, run_id, runs):
    row = copy.deepcopy(found)
    first = _dict(row.get("first"))
    tests = row.get("tests") if isinstance(row.get("tests"), list) else []
    test = first.get("test") or (tests[0] if tests else None)
    evidence = _dict(row.get("evidence"))
    for key, suffix in (("capture", ".png"), ("uiDump", ".ui.xml")):
        item = evidence.get(key)
        if isinstance(item, dict) and item.get("state") == "kept":
            name = item.get("file") or f"evidence/{row.get('id')}{suffix}"
            path = _evidence_path(folder, test, name)
            if path:
                item["path"] = path
    replay = _dict(row.get("replay"))
    command, note = _replay_command(row.get("id"), run_id, None if runs == DEFAULT_RUNS else os.path.abspath(runs))
    replay = {key: value for key, value in replay.items() if key != "commandNote"}
    replay["command"] = command
    if note:
        replay["commandNote"] = note
    row["replay"] = replay
    return row


def _texts(value):
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _name(value):
    return value if isinstance(value, str) and value else "?"


def _finding_lines(row):
    tests = ", ".join(map(str, _texts(row.get("tests"))))
    count = row.get("count") if type(row.get("count")) is int else 1
    lines = [f"{_name(row.get('id'))}\t{_name(row.get('kind'))}\t{_name(row.get('frame') or row.get('signature'))}"
             f"\tseen {count}x"
             + (f" in {tests}" if tests else "")]
    lines += [f"    {line}" for line in _texts(row.get("stack"))[:5]]
    for key in ("capture", "uiDump"):
        item = _dict(_dict(row.get("evidence")).get(key))
        if isinstance(item.get("path"), str):
            lines.append(f"    {key}: {item['path']}")
    if row.get("unreadable"):
        lines.append("    (this finding could not be read in full)")
    replay = row["replay"]
    lines.append(f"    replay: {replay['command']}" if replay["command"]
                 else f"    replay: not shown ({replay.get('commandNote')})")
    return lines


def run_findings(args):
    folder = runfolder.find_run(args.runs, args.run)
    data = runfolder.read_json(folder / runfolder.RESULTS)
    if not isinstance(data, dict):
        raise Refused(f"Strata could not read {folder / runfolder.RESULTS}: it is not a results file.")
    run_id = data.get("runId") if isinstance(data.get("runId"), str) else runfolder.run_id_of(folder.name)
    listed = data.get("findings") if isinstance(data.get("findings"), list) else []
    rows = [_finding_row(f, folder, run_id, args.runs) for f in listed
            if isinstance(f, dict) and (not args.kind or f.get("kind") == args.kind)]
    lines = [] if args.json else [line for row in rows for line in _finding_lines(row)] or ["No findings."]
    return _answer(args, {"runId": run_id, "findings": rows}, lines)


def run_report(args):
    folder = runfolder.find_run(args.runs, args.run)
    path = report.write(folder, shareable=args.shareable)
    if args.json:
        _print_json({"schema": profiles.SCHEMA, "runId": runfolder.run_id_of(folder.name), "file": str(path),
                     "shareable": args.shareable})
    else:
        _say(_safe(path))
    return 0


def run_history(args):
    index = history.load(args.runs)
    if args.findings:
        rows = history.finding_states(index)
        lines = [f"{r['key']}\t{r['kind']}\t{r['state']}\tseen {r['seenCount']}x\tlast {r['lastRun']}\t{r['screen']}"
                 for r in rows] or ["No findings yet."]
        return _answer(args, {"findings": rows}, lines)
    runs = index["runs"]
    lines = [f"{r.get('runId')}\t{r.get('status')}\texit {r.get('exitCode')}\t{r.get('device')}\t{r.get('app')}"
             f"\t{r.get('findings', 0)} finding(s)" for r in runs] or ["No runs yet."]
    return _answer(args, {"runs": runs}, lines)


# -- restore --------------------------------------------------------------------------------------

def run_restore(args):
    """Put back what a run left (FR-S5): the device lock first, the journal read again, then `restore`."""
    path = adb.find_adb()
    prepare.start_server(path)
    serial = adb.choose_device(prepare.devices(path), args.device)
    device = adb.Adb(path, serial)
    journal = journals.Journal(device, serial)
    try:
        held = lock.DeviceLock(serial, f"restore-{os.getpid()}", prepare.LOCKS).acquire()  # a live run refuses here
    except OSError as error:
        raise Refused(f"The device lock could not be taken in {prepare.LOCKS}: {error}. "
                      "Check that the folder can be written.") from error
    try:
        journal.reload()  # another run may have journaled a change since the journal was read
        waiting = [entry.key for entry in journal.pending()]
        try:
            problems = journal.restore()
        except KeyboardInterrupt as stopped:  # Ctrl-C partway: what is still listed is still on the device
            keys = ", ".join(entry.key for entry in journal.pending())
            if not keys:
                raise
            raise NotRestored(f"Stopped while changes were put back; entries not put back: {keys}. "
                              "Run `strata restore` again.") from stopped
        except OSError as error:  # the pipe to adb broke, a file could not be written: say what stays
            keys = ", ".join(entry.key for entry in journal.pending())
            if not keys:
                raise
            raise NotRestored(f"Changes were being put back when this failed ({error}); entries not put back: {keys}. "
                              "Run `strata restore` again.") from error
        except adb.DeviceTimeout as error:
            keys = ", ".join(entry.key for entry in journal.pending()) or "unknown"
            raise NotRestored(f"The device gave no answer while changes were put back ({error}); entries not put back: "
                              f"{keys}. Run `strata restore` when the device answers.") from error
    finally:
        held.release()
    stuck = {problem.key for problem in problems}
    data = {"device": serial, "putBack": [key for key in waiting if key not in stuck],
            "problems": [dataclasses.asdict(problem) for problem in problems]}
    if problems:
        lines = [f"Could not put back on {serial}:"]
        lines += [f"  {p.key}: expected {p.expected!r}, the device says {p.actual!r}" for p in problems]
        lines.append("Run `strata restore` again when it can be done.")
    elif waiting:
        lines = [f"Put back {len(waiting)} change(s) on {serial}: {', '.join(waiting)}."]
    else:
        lines = [f"Nothing to put back on {serial}."]
    _answer(args, data, lines)
    return 4 if problems else 0


# -- schema, ui -----------------------------------------------------------------------------------

def run_schema(args):
    try:
        text = SCHEMA_FILE.read_text(encoding="utf-8")
    except OSError as error:
        raise Refused(f"Strata could not read {SCHEMA_FILE}: {error}.") from error
    if args.json:
        _print_json({"schema": profiles.SCHEMA, "text": text})
    else:
        _say(text.rstrip("\n"))
    return 0


def run_ui(args):
    web = importlib.import_module("strata.web")  # only here: the other commands never load the server
    try:
        web.serve(args.runs, profile=args.profile, port=args.port, open_browser=not args.no_browser, json=args.json)
    except KeyboardInterrupt:
        pass  # closing the page's server is not a failure
    return 0


COMMANDS = {
    "screens": run_screens, "doctor": run_doctor, "devices": run_devices, "recipes": run_recipes, "run": run_run,
    "status": run_status, "wait": run_wait, "stop": run_stop, "findings": run_findings, "replay": run_replay,
    "report": run_report, "history": run_history, "restore": run_restore, "schema": run_schema, "ui": run_ui,
}


def _interrupted(command):
    if command == "wait":
        return "Stopped waiting; the run itself keeps going."
    if command in RUN_COMMANDS:
        return "Interrupted. If the device may not have been put back, run `strata restore`."
    return "Interrupted."


def _flush_stdout():
    """The last flush: a pipe is block-buffered, so a reader that is gone shows here, not at the interpreter's exit.

    A closed pipe is not a failure of ours (None: the command's own exit code stands). Any other write error is
    returned; stdout then goes to the null device so that the exit-time flush cannot fail again (exit 120).
    `sys.stdout` is None when descriptor 1 was closed: there is nothing to flush."""
    if sys.stdout is None:
        return None
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        _close_stdout()
    except OSError as error:
        _close_stdout()
        return error
    except ValueError:
        pass  # a stream that is already closed
    return None


def main(argv):
    del _failures[:]
    stop = None
    try:
        code = _main(argv)
    except SystemExit as exit_request:  # `--help` and `--version`: let them end the program after the flush
        stop, code = exit_request, None
    failure = _flush_stdout() or (_failures[0] if _failures else None)
    if failure is not None:  # exit 3 (Strata could not do its job), whatever the command meant to say
        _close_stdout()
        _err(f"strata: the output could not be written: {type(failure).__name__}")
        # FR-R8: the highest of 4, 2, 3, 1, 0 wins; what the output was to say is lost, but 4 and 2 must stay
        # visible (the device was not put back; nothing ran). An argparse usage error is a SystemExit with code 2.
        wanted = stop.code if stop is not None else code
        return wanted if wanted in (4, 2) else 3
    if stop is not None:
        raise stop
    return code


def _main(argv):
    _utf8_output()
    command, as_json = next((a for a in argv if not a.startswith("-")), None), "--json" in argv
    try:
        args = parser().parse_args(argv)
        command, as_json = args.command, getattr(args, "json", False)
        if command == "profile":
            return run_profile_build(args)
        if command is None:
            _err(parser().format_usage().rstrip("\n"))
            return 2
        return COMMANDS[command](args)
    except Refused as refusal:
        return _error(command, as_json, str(refusal), refusal.exit_code)
    except _DEVICE_ERRORS as error:
        return _error(command, as_json, str(error), 2)
    except KeyboardInterrupt:
        return _error(command, as_json, _interrupted(command), 3, "interrupted")
    except OSError as error:
        return _error(command, as_json, str(error), 2)
    except Exception as error:  # never a traceback, and never exit 1 (that means findings)
        return _error(command, as_json, f"Strata failed: {type(error).__name__}: {error}", 3, "interrupted")
