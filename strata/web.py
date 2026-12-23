"""The web server and its API (FR-S10, FR-U1 to U7, FR-S3, FR-S13, FR-S14, FR-K4, FR-R9).

The page and the command line are two faces of one engine: a request here does what the same command does, through
the same code (`launch.detach`, `launch.replay`, `control.stop`, `doctor.check`, `history`, `report`). The server adds a
door and nothing else, and the door is shut by default:

- it listens on `127.0.0.1` only, and its address holds a random token (`http://127.0.0.1:<port>/<token>/`);
- every request is checked for the token (404), the `Host` header (403: DNS rebinding) and, when it carries one or is
  a POST, the `Origin` (403); a POST must be `application/json` (415) and at most `MAX_BODY` bytes (413);
- there is no CORS and nothing is logged (an address holds the token);
- a path from the page never leaves the runs folder: only `tests/<tN>/evidence/<file>` of a run is served, and a link
  anywhere on the way makes it a 404;
- a run is started only through `launch.detach`. `yes` is never taken from a request. The production
  acknowledgement (`allowProductionBackend`, the page's checkbox, FR-S3) and the first-run consent on a real phone
  (`consent`, the page's dialog, FR-S14) are the person's own click, accepted only as JSON `true`; the server never asks
  a question itself.

`App.handle(method, path, headers, body)` is pure: it returns `(status, headers, body)`; the `BaseHTTPRequestHandler`
only adapts it. The server keeps every `Popen` it starts and polls them before any `api/runs` answer, so a run that
ended is reaped and not a zombie that `os.kill(pid, 0)` reads as alive (7z2 R3).
"""
import collections
import dataclasses
import hmac
import html
import json
import os
import re
import secrets
import stat
import sys
import tempfile
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from strata import SCHEMA, control, doctor, errors, history, launch, lock, plan, prepare, recipes, report, rules
from strata import replay as replays
from strata import profile as profiles
from strata import runfolder, runner
from strata.errors import Refused
from strata.findings import RUN_ID, TARGET, replay_command

_dumps = json.dumps  # `serve` has a parameter named `json`
HOST = "127.0.0.1"
MAX_BODY = 64 * 1024          # a run request is a few hundred bytes
MAX_FILE = 32 * 1024 * 1024   # the largest evidence file or page file the server reads
MAX_QUERY_FIELDS = 20
SOCKET_TIMEOUT_S = 30
FILES_KEPT = 8                # files whose content is kept while they do not change
RUNNING_SCANNED = 20          # folders that are not in the index and are asked whether they still run
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
}
# What `report.render` writes needs one inline style block and nothing else (no script, image, data: or url()); evidence
# is plain relative links. The report route alone gets this narrower policy; run data cannot run script or submit.
REPORT_POLICY = ("default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; "
                 "frame-ancestors 'none'; sandbox")
JSON_TYPE = "application/json; charset=utf-8"
PAGE_FILES = {
    "": ("index.html", "text/html; charset=utf-8"), "index.html": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"), "app.css": ("app.css", "text/css; charset=utf-8"),
}
RUN_KEYS = ("screens", "recipes", "events", "seed", "maxMinutes", "noCaptures", "allowProductionBackend",
            "allowProductionTaps", "skipRefused", "consent")
REPLAY_KEYS = ("run", "target", "untilFirst", "consent")
PLAN_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
EVIDENCE = re.compile(r"tests/(t[0-9]+)/evidence/([A-Za-z0-9][A-Za-z0-9._-]*)")
FROM = re.compile(r"[0-9]{1,9}")

_ROUTES = tuple((verb, re.compile(pattern), name) for verb, pattern, name in (
    ("GET", r"api/device", "_device"),
    ("POST", r"api/device/launch", "_device_launch"),
    ("GET", r"api/screens", "_screens"),
    ("GET", r"api/recipes", "_recipes"),
    ("GET", r"api/plans", "_plans"),
    ("POST", r"api/plans", "_plan_save"),
    ("GET", r"api/plans/(?P<name>[^/]+)", "_plan_load"),
    ("POST", r"api/estimate", "_estimate"),
    ("GET", r"api/runs", "_runs_list"),
    ("POST", r"api/runs", "_run_start"),
    ("GET", r"api/runs/(?P<run>[^/]+)", "_run_detail"),
    ("GET", r"api/runs/(?P<run>[^/]+)/events", "_run_events"),
    ("POST", r"api/runs/(?P<run>[^/]+)/stop", "_run_stop"),
    ("GET", r"api/runs/(?P<run>[^/]+)/report", "_run_report"),
    ("GET", r"api/runs/(?P<run>[^/]+)/files/(?P<path>.+)", "_run_file"),
    ("GET", r"api/runs/(?P<run>[^/]+)/(?P<path>tests/.+)", "_run_file"),  # the report's own relative links
    ("GET", r"api/findings", "_findings"),
    ("POST", r"api/restore", "_restore"),
    ("POST", r"api/replay", "_replay"),
))


class _Problem(Exception):
    """An answer that is not a success: the status, the reason, and keys to add to the JSON."""

    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def _json(status, data, **headers):
    return status, dict({"Content-Type": JSON_TYPE}, **headers), runfolder.to_json(data).encode("utf-8")


def _lowered(headers):
    items = headers.items() if hasattr(headers, "items") else headers
    return {str(key).lower(): str(value) for key, value in items}


def _same(left, right):
    return hmac.compare_digest(left.encode("utf-8", "replace"), right.encode("utf-8", "replace"))


def _show(text):
    return repr(str(text)[:60])


def _object(body):
    """The JSON object of a request body; an empty body is `{}`."""
    if not body.strip():
        return {}
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        raise _Problem(400, "The request body is not JSON.")
    if not isinstance(data, dict):
        raise _Problem(400, "The request body must be a JSON object.")
    return data


def _one(query, key, default=None):
    values = query.get(key)
    if values is None:
        return default
    if len(values) != 1:
        raise _Problem(400, "%s is given more than once." % key)
    return values[0]


def _read_file(path, limit=None):
    """The bytes of a plain file, or None: never through a link, never a device or a folder."""
    # O_NONBLOCK: opening a named pipe for reading waits for a writer for ever; it is a thread lost, and not a file
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(str(path), flags)
    except (OSError, ValueError):
        return None
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            return None
        limit = MAX_FILE if limit is None else limit
        if info.st_size > limit:
            raise _Problem(413, "That file is too large to show.")
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise _Problem(413, "That file is too large to show.")
    return data


def _reason(lines, fallback):
    """The reason in the JSON line a refused command wrote (`{"reason": ...}`), else its text."""
    text = "".join(lines)
    for line in reversed(text.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("reason"), str):
            return data["reason"]
    return errors.home_as_tilde(text.strip()) or fallback


class App:
    """The API over one runs folder and one profile. Nothing here listens; `serve` does."""

    def __init__(self, runs, profile_ref, token, port, env, static=None):
        self.runs = str(runs)
        self.profile = profile_ref
        self.token, self.port = token, port
        self.static = Path(static) if static is not None else Path(__file__).parent / "web"
        self.children = []
        self._files = collections.OrderedDict()  # path -> (stamp, what was made of the file): see `_made_of`
        self._children_lock = threading.Lock()
        self._popen = env.popen
        self.env = dataclasses.replace(env, popen=self._keep_child)
        self.hosts = {"%s:%d" % (HOST, port), "localhost:%d" % port}
        self.origins = {"http://" + host for host in self.hosts}

    # -- children ---------------------------------------------------------------------------------

    def _keep_child(self, *args, **kwargs):
        """`env.popen` of every run this server starts: the `Popen` is kept so it can be reaped (7z2 R3)."""
        child = self._popen(*args, **kwargs)
        with self._children_lock:
            self.children.append(child)
        return child

    def _reap(self):
        """`poll()` every kept child once and drop those that ended: a finished child that was never waited for is a
        zombie, and `os.kill(pid, 0)` reads a zombie as alive (a run that ended would read `running` for ever)."""
        with self._children_lock:
            kept = []
            for child in self.children:
                try:
                    if child.poll() is None:
                        kept.append(child)
                except Exception:
                    pass  # a child that cannot be asked is not kept
            self.children[:] = kept

    def _alive(self):
        return self.env.alive or lock.pid_alive

    # -- one request ------------------------------------------------------------------------------

    def reply(self, status, data, **headers):
        """A finished answer: the status, every security header, a JSON body."""
        status, extra, payload = _json(status, data, **headers)
        return status, dict(SECURITY_HEADERS, **extra), payload

    def handle(self, method, path, headers, body=b""):
        """`(status, headers, body)`. Pure: no socket; every failure is an answer, never a traceback."""
        try:
            status, extra, payload = self._dispatch(method, path, _lowered(headers), body)
        except _Problem as problem:
            status, extra, payload = _json(problem.status, dict({"error": problem.message}, **problem.extra))
        except Refused as error:
            status, extra, payload = _json(409, {"error": errors.said(error), "exitCode": error.exit_code})
        except errors.DeviceTrouble as error:
            status, extra, payload = _json(409, {"error": errors.said(error), "exitCode": 2})
        except Exception as error:  # a bug is one line for the page, never a traceback
            status, extra, payload = _json(500, {"error": "Strata failed: %s: %s" % (type(error).__name__,
                                                                                    errors.said(error))})
        return status, dict(SECURITY_HEADERS, **extra), payload

    def _dispatch(self, method, path, headers, body):
        host = headers.get("host")
        if host is None or host.lower() not in self.hosts:
            raise _Problem(403, "This address is not served.")
        if method not in ("GET", "POST"):
            return _json(405, {"error": "Only GET and POST are served."}, Allow="GET, POST")
        target = path.partition("?")[0]
        query = path.partition("?")[2]
        prefix = "/%s/" % self.token
        if not _same(target[:len(prefix)], prefix):
            raise _Problem(404, "Not found.")
        try:
            rest = urllib.parse.unquote(target[len(prefix):], errors="strict")
        except UnicodeError:
            raise _Problem(404, "Not found.")
        if any(ord(c) < 32 or c in "\x7f\\" for c in rest):
            raise _Problem(404, "Not found.")
        self._reap()  # before anything reads a pid or a lock: a child that ended and was not waited for reads alive
        origin = headers.get("origin")
        if (origin is not None and origin not in self.origins) or (method == "POST" and origin is None):
            raise _Problem(403, "This page may not ask for that.")
        if method == "POST":
            kind = headers.get("content-type", "").partition(";")[0].strip().lower()
            if kind != "application/json":
                raise _Problem(415, "A POST must be application/json.")
        if len(body) > MAX_BODY:
            raise _Problem(413, "The request is too large.")
        if rest in PAGE_FILES:
            if method != "GET":
                return _json(405, {"error": "Only GET is served here."}, Allow="GET")
            return self._page(*PAGE_FILES[rest])
        try:
            fields = urllib.parse.parse_qs(query, keep_blank_values=True, max_num_fields=MAX_QUERY_FIELDS,
                                           errors="strict")
        except (ValueError, UnicodeError):
            raise _Problem(400, "The query is not valid.")
        allowed = []
        for verb, pattern, name in _ROUTES:
            found = pattern.fullmatch(rest)
            if not found:
                continue
            if verb != method:
                allowed.append(verb)
                continue
            return getattr(self, name)(found, fields, body)
        if allowed:
            return _json(405, {"error": "That is not served with %s." % method}, Allow=", ".join(allowed))
        raise _Problem(404, "Not found.")

    def _page(self, name, kind):
        data = _read_file(self.static / name)
        if data is None:
            raise _Problem(404, "Not found.")
        return 200, {"Content-Type": kind}, data

    # -- helpers ----------------------------------------------------------------------------------

    def _profile_ref(self):
        return self.profile or profiles.default_profile_name()

    def _captured(self):
        """An environment that never prints or asks: what a command would say goes into `lines`."""
        lines = []
        return dataclasses.replace(self.env, write=lines.append, write_error=lines.append, interactive=False), lines

    def _folder(self, ref):
        if len(ref) > 80:
            raise _Problem(404, "There is no such run.")
        try:
            return runfolder.find_run(self.runs, ref)
        except Refused:
            raise _Problem(404, "There is no such run.")

    def _made_of(self, path, make):
        """`make()` for the file as it is now, made again only when the file changed: the page asks every second, and a
        run or a long history hardly ever changed since. The answer is shared, so nobody may change it."""
        try:
            info = os.stat(str(path))
        except OSError:
            return make()
        key, stamp = (str(path), make.__name__), (info.st_mtime_ns, info.st_size, info.st_ino)
        known = self._files.get(key)
        if known is None or known[0] != stamp:
            known = (stamp, make())
            if known[1] is None:  # it could not be read just now: ask again next time
                return None
            self._files[key] = known
            while len(self._files) > FILES_KEPT:
                self._files.popitem(last=False)
        return known[1]

    def _results(self, folder):
        path = Path(folder) / runfolder.RESULTS

        def results():
            try:
                data = runfolder.read_json(path)
            except Refused:
                return None
            return data if isinstance(data, dict) else None
        return self._made_of(path, results)

    def _flag(self, data, key):
        value = data.get(key, False)
        if type(value) is not bool:
            raise _Problem(400, "%s must be true or false." % key)
        return value

    def _whole(self, data, key):
        value = data.get(key)
        if value is not None and type(value) is not int:
            raise _Problem(400, "%s must be a whole number." % key)
        return value

    def _texts(self, data, key, most):
        value = data.get(key, [])
        if not (isinstance(value, list) and len(value) <= most
                and all(isinstance(item, str) and 0 < len(item) <= 200 for item in value)):
            raise _Problem(400, "%s must be a list of at most %d texts." % (key, most))
        return tuple(value)

    def _options(self, data, **fixed):
        """The `Options` of a run request: the command-line options the page may set, nothing else (FR-U2)."""
        for key in data:
            if key not in RUN_KEYS:
                raise _Problem(400, "%s is not something a run request takes." % _show(key))
        minutes = data.get("maxMinutes")
        if minutes is not None and not recipes.is_number(minutes):
            raise _Problem(400, "maxMinutes must be a number.")
        self._flag(data, "consent")
        return runner.Options(
            profile=self.profile, screens=self._texts(data, "screens", 500), recipes=self._texts(data, "recipes", 20),
            events=self._whole(data, "events"), seed=self._whole(data, "seed"), max_minutes=minutes,
            no_captures=self._flag(data, "noCaptures"),
            allow_production_backend=self._flag(data, "allowProductionBackend"),
            allow_production_taps=self._flag(data, "allowProductionTaps"),
            skip_refused=self._flag(data, "skipRefused"), runs=self.runs, json=True, **fixed)

    # -- the device -------------------------------------------------------------------------------

    def _doctor(self, launching):
        env = self.env
        return _json(200, doctor.check(
            self._profile_ref(), adb_path=env.adb_path, run=env.run, make_device=env.make_device, clock=env.clock,
            sleep=env.sleep, spawn=env.spawn, journal_folder=env.journal_folder, lock_folder=env.lock_folder,
            launch=launching))

    def _device(self, found, query, body):
        return self._doctor(False)

    def _device_launch(self, found, query, body):
        _object(body)
        return self._doctor(True)

    def _screens(self, found, query, body):
        loaded = profiles.load_profile(self._profile_ref())
        return _json(200, {"screens": profiles.search(profiles.load_catalogue(loaded), _one(query, "q", ""))})

    def _recipes(self, found, query, body):
        return _json(200, recipes.list_recipes(self.env.recipe_folder))

    # -- plans ------------------------------------------------------------------------------------

    def _plan_folder(self):
        return Path(profiles.load_profile(self._profile_ref())["_folder"]) / "plans"

    @staticmethod
    def _plain_file(path):
        return os.path.isfile(str(path)) and not os.path.islink(str(path))

    def _plans(self, found, query, body):
        folder = self._plan_folder()
        try:
            entries = sorted(os.listdir(str(folder)))
        except OSError:
            entries = []
        names = []
        for entry in entries:
            stem, extension = os.path.splitext(entry)
            if extension == ".json" and PLAN_NAME.fullmatch(stem) and self._plain_file(folder / entry):
                names.append(stem)
        return _json(200, {"plans": names})

    def _plan_load(self, found, query, body):
        name = found.group("name")
        path = self._plan_folder() / (name + ".json")
        if not PLAN_NAME.fullmatch(name) or not self._plain_file(path):
            raise _Problem(404, "There is no such plan.")
        loaded = profiles.load_profile(self._profile_ref())
        meta, _ = plan.load_plan(str(path), loaded, profiles.load_catalogue(loaded), rng=self.env.rng,
                                 recipe_folder=self.env.recipe_folder)  # a plan that does not load is not offered
        return _json(200, {"name": meta["name"], "maxMinutes": meta["maxMinutes"], "plan": runfolder.read_json(path)})

    def _plan_save(self, found, query, body):
        data = _object(body)
        name = data.pop("name", None)
        if not isinstance(name, str) or not PLAN_NAME.fullmatch(name):
            raise _Problem(400, "name must be letters, digits, - and _ (at most 64).")
        options = self._options(data)
        _, _, meta, tests = runner.tests_for(options, self.env)
        path = self._plan_folder() / (name + ".json")
        if os.path.islink(str(path)):
            raise Refused("The plan file %s is a link; Strata does not write through it." % name)
        try:
            plan.save_plan(path, name, tests, meta["maxMinutes"])
        except OSError as error:
            raise Refused("Strata could not write the plan: %s." % errors.said(error))
        return _json(200, {"name": name})

    # -- starting a run ---------------------------------------------------------------------------

    def _estimate(self, found, query, body):
        options = self._options(_object(body), dry_run=True)
        env, lines = self._captured()
        outcome = runner.dry_run(options, env)
        if outcome.exit_code != 0:
            return _json(409, {"error": _reason(lines, "Strata could not estimate the run."),
                               "exitCode": outcome.exit_code})
        for line in reversed("".join(lines).splitlines()):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict) and data.get("type") == "dry-run":
                return _json(200, {key: value for key, value in data.items() if key != "type"})
        raise Refused("Strata could not estimate the run.")

    def _consent(self, env, options, tests, data):
        """The first-run question on a real phone (FR-S14), answered by the page: None when nothing is needed or the
        person's `consent: true` was recorded, else the 409 that lists the settings. Never `yes`, never a question."""
        prepared = prepare.open_device(
            runner._profile_ref(options), captures_off=options.no_captures, adb_path=env.adb_path, run=env.run,
            make_device=env.make_device, env=env.environ, journal_folder=env.journal_folder)
        prepared.close()
        keys = prepare.setting_keys(tests, [name for name, _ in prepared.skipped])
        if not rules.consent_needed(prepared.facts.key, prepared.facts.emulator, env.consent_folder, keys):
            return None
        if data.get("consent") is not True:
            return _json(409, {"consentNeeded": keys})
        try:
            rules.record_consent(prepared.facts.key, env.consent_folder, keys)  # the person's yes in the dialog
        except OSError as error:
            raise Refused("Strata could not record your answer: %s." % errors.said(error))
        return None

    def _run_start(self, found, query, body):
        data = _object(body)
        options = self._options(data, detach=True)
        env, lines = self._captured()
        _, _, _, tests = runner.tests_for(options, env)
        asked = self._consent(env, options, tests, data)
        if asked is not None:
            return asked
        outcome = launch.detach(options, env, tests=tests)
        if outcome.exit_code != 0:
            return _json(409, {"error": _reason(lines, "The run could not be started."), "exitCode": outcome.exit_code})
        return _json(200, {"runId": outcome.run_id})

    def _replay(self, found, query, body):
        data = _object(body)
        for key in data:
            if key not in REPLAY_KEYS:
                raise _Problem(400, "%s is not something a replay request takes." % _show(key))
        run, target, until_first = data.get("run"), data.get("target"), data.get("untilFirst", False)
        if not (isinstance(run, str) and RUN_ID.fullmatch(run)):
            raise _Problem(400, "run must be the id of a run.")
        if not (isinstance(target, str) and TARGET.fullmatch(target)):
            raise _Problem(400, "target must be a finding id (F-0001) or a test id (t1).")
        if type(until_first) is not bool:
            raise _Problem(400, "untilFirst must be true or false.")
        self._flag(data, "consent")
        options = runner.Options(profile=self.profile, runs=self.runs, json=True, detach=True,
                                 replay={"target": target, "run": run, "untilFirst": until_first})
        env, lines = self._captured()
        # the test a replay sends is built here too, to know which settings it changes; a refusal is the one
        # `launch.replay` would give
        _, catalogue = runner.profile_for(options)
        test = replays.build_test(replays.load(self.runs, target, run), catalogue, until_first)
        asked = self._consent(env, options, [test], data)
        if asked is not None:
            return asked
        outcome = launch.replay(options, env)
        if outcome.exit_code != 0:
            return _json(409, {"error": _reason(lines, "The replay could not be started."),
                               "exitCode": outcome.exit_code})
        return _json(200, {"runId": outcome.run_id})

    # -- runs -------------------------------------------------------------------------------------

    def _runs_list(self, found, query, body):
        index = Path(self.runs) / runfolder.INDEX

        def runs():
            """The runs of the history as JSON text (without what only the history itself needs) and their ids."""
            listed = [{key: value for key, value in run.items() if key != "covered"} for run in history.load(self.runs)["runs"]]
            return runfolder.to_json(listed), {run.get("runId") for run in listed}
        data = {}
        try:
            text, indexed = self._made_of(index, runs)
        except Refused as error:  # the folders that still run are shown all the same
            text, indexed, data["note"] = "[]", set(), errors.said(error)
        newest = [name for name in reversed(runfolder._runs(self.runs)) if runfolder.run_id_of(name) not in indexed]
        data["running"] = []
        for name in newest[:RUNNING_SCANNED]:
            try:
                state = control.status(self.runs, name, self._alive(), self._results)
            except Refused:
                continue
            if state["status"] == "running":
                data["running"].append(state)
        body = '{"runs": %s, %s' % (text, runfolder.to_json(data)[1:])
        return 200, {"Content-Type": JSON_TYPE}, body.encode("utf-8")

    def _with_commands(self, results, folder):
        """The results with every finding's replay command rebuilt from its checked id and the run id: the text of a
        results file is never shown as a command (the rules of `strata findings`)."""
        listed = results.get("findings")
        if not isinstance(listed, list):
            return results
        run_id = results.get("runId") if isinstance(results.get("runId"), str) else runfolder.run_id_of(folder.name)
        rows = []
        for item in listed:
            if not isinstance(item, dict):
                rows.append(item)
                continue
            command, note = replay_command(item.get("id"), run_id, self.runs)
            given = item.get("replay") if isinstance(item.get("replay"), dict) else {}
            replay = {key: value for key, value in given.items() if key not in ("command", "commandNote")}
            replay["command"] = command
            if note:
                replay["commandNote"] = note
            rows.append(dict(item, replay=replay))
        return dict(results, findings=rows)

    def _run_detail(self, found, query, body):
        folder = self._folder(found.group("run"))
        results = self._results(folder)
        return _json(200, {"status": control.status(self.runs, folder.name, self._alive(), self._results),
                           "results": self._with_commands(results, folder) if results is not None else None})

    def _run_events(self, found, query, body):
        folder = self._folder(found.group("run"))
        start = _one(query, "from", "0")
        if not FROM.fullmatch(start):
            raise _Problem(400, "from must be a whole number.")
        events, following = runfolder.read_events(folder, int(start))
        return _json(200, {"events": events, "next": following})

    def _run_stop(self, found, query, body):
        _object(body)
        folder = self._folder(found.group("run"))
        return _json(200, control.stop(self.runs, folder.name))

    def _run_report(self, found, query, body):
        folder = self._folder(found.group("run"))
        shareable = _one(query, "shareable", "0")
        if shareable not in ("0", "1"):
            raise _Problem(400, "shareable must be 0 or 1.")
        results = self._results(folder)
        if results is None:
            raise _Problem(404, "This run has no results yet.")
        return (200, {"Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": REPORT_POLICY},
                report.render(results, shareable == "1").encode("utf-8"))

    def _run_file(self, found, query, body):
        """Only `tests/<tN>/evidence/<file>` of one run, `.png` or `.ui.xml`, with no link on the way."""
        folder = self._folder(found.group("run"))
        named = EVIDENCE.fullmatch(found.group("path"))
        if not named:
            raise _Problem(404, "Not found.")
        test, name = named.groups()
        if name.endswith(".png"):
            kind = "image/png"
        elif name.endswith(".ui.xml"):
            kind = "text/plain; charset=utf-8"
        else:
            raise _Problem(404, "Not found.")
        path = runfolder.evidence_path(folder, test, "evidence/" + name)
        expected = Path(folder).resolve() / runfolder.TESTS / test / "evidence" / name
        if path is None or Path(path) != expected:  # a link in `evidence` or the file itself resolves elsewhere
            raise _Problem(404, "Not found.")
        data = _read_file(expected)
        if data is None:
            raise _Problem(404, "Not found.")
        return 200, {"Content-Type": kind}, data

    def _findings(self, found, query, body):
        def states():
            return history.finding_states(history.load(self.runs))
        return _json(200, {"findings": self._made_of(Path(self.runs) / runfolder.INDEX, states)})

    # -- restore ----------------------------------------------------------------------------------

    def _restore(self, found, query, body):
        """What `strata restore` does."""
        _object(body)
        env = self.env
        data = prepare.restore_device(adb_path=env.adb_path, run=env.run, make_device=env.make_device, env=env.environ,
                                      journal_folder=env.journal_folder, lock_folder=env.lock_folder, alive=env.alive)
        return _json(200, dict(data, exitCode=4 if data["problems"] else 0))


# -- the socket ---------------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    """Adapts a socket to `App.handle`. One request per connection; nothing is logged (an address holds the token)."""

    protocol_version = "HTTP/1.0"
    server_version = "Strata"
    sys_version = ""
    timeout = SOCKET_TIMEOUT_S
    box = None

    def log_message(self, *args):
        pass

    def _send(self, status, headers, payload):
        if self.request_version == "HTTP/0.9":  # a line with no version: still answer with a status line and headers
            self.request_version = "HTTP/1.0"
        try:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)
        except (OSError, ValueError):
            pass  # the page went away
        self.close_connection = True

    def send_error(self, code, message=None, explain=None):
        """The standard library's own error pages (a bad request line, a line that is too long, a method it does not
        know) are HTML without the security headers and echo the request: answer as the API does, with a fixed text."""
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "Error"
        self._send(*self.box.app.reply(code, {"error": phrase + ".", "exitCode": 2}))

    def _serve(self):
        app = self.box.app
        try:
            names = [key.lower() for key in self.headers.keys()]
            if any(names.count(name) > 1 for name in ("host", "origin", "content-type", "content-length")):
                return self._send(*app.reply(400, {"error": "A header is given twice."}))
            if self.headers.get("Transfer-Encoding") is not None:
                return self._send(*app.reply(400, {"error": "A chunked body is not accepted."}))
            raw, length = self.headers.get("Content-Length"), 0
            if raw is not None:
                if not (raw.isascii() and raw.isdigit() and len(raw) <= 9):
                    return self._send(*app.reply(400, {"error": "Content-Length is not valid."}))
                length = int(raw)
            if length > MAX_BODY:
                return self._send(*app.reply(413, {"error": "The request is too large."}))
            body = self.rfile.read(length) if length and self.command == "POST" else b""
            if len(body) != (length if self.command == "POST" else 0):
                return self._send(*app.reply(400, {"error": "The request body is incomplete."}))
            self._send(*app.handle(self.command, self.path, dict(self.headers.items()), body))
        except Exception:  # never the default traceback on stderr: it could name the path
            self._send(*app.reply(500, {"error": "Strata failed."}))

    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _serve


def _write_now(text):
    """The address must reach a pipe or a file at once: the server does not return."""
    sys.stdout.write(text)
    sys.stdout.flush()


def _redirect_file(address):
    """The page the browser is opened on: an owner-only file (`mkstemp`: mode 0600, a random name) that forwards to the
    address, so the token is never in the browser's command line (a process list shows that to every user of this
    computer). None when it cannot be written: nothing is opened, and the address is printed all the same."""
    page = ('<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=%s"><title>Strata</title>'
            '<p><a href="%s">Open Strata</a></p>' % (html.escape(address), html.escape(address)))
    try:
        descriptor, name = tempfile.mkstemp(prefix="strata-ui-", suffix=".html")
    except OSError:
        return None
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(page)
    except OSError:
        try:
            os.remove(name)
        except OSError:
            pass
        return None
    return name


def _handler(box):
    return type("Handler", (_Handler,), {"box": box})


def serve(runs, profile=None, port=0, open_browser=True, server_class=ThreadingHTTPServer, opener=webbrowser.open,
          json=False, env=None, out=None, static=None):
    """Run the page's server until Ctrl-C (FR-S10). Binds `127.0.0.1` only; the address holds a random token.

    It prints the address (one JSON object `{"schema", "address", "host", "port"}` when `json` is true, and nothing
    else) and opens the browser unless told not to. A run started from the page is its own process: closing the server
    does not stop it (FR-U7)."""
    if type(port) is not int or not 0 <= port <= 65535:
        raise Refused("The port must be a whole number from 0 to 65535.")
    box = SimpleNamespace(app=None)
    redirect = None
    try:
        server = server_class((HOST, port), _handler(box))
    except OSError as error:
        raise Refused("Strata could not listen on %s:%d: %s." % (HOST, port, errors.said(error)))
    try:
        bound = server.server_address[1]
        token = secrets.token_urlsafe(24)
        box.app = App(runs, profile, token, bound, env or runner.Env(), static=static)
        address = "http://%s:%d/%s/" % (HOST, bound, token)
        write = out or _write_now
        if json:
            write(_dumps({"schema": SCHEMA, "address": address, "host": HOST, "port": bound},
                         ensure_ascii=False) + "\n")
        else:
            write("Strata is running at %s\nOpen it in a browser on this computer. Press Ctrl-C to stop the page; "
                  "a run started from it keeps going.\n" % address)
        if open_browser:
            redirect = _redirect_file(address)
            if redirect is not None:
                try:
                    opener(Path(redirect).resolve().as_uri())
                except Exception:
                    pass  # the address is printed: the person can open it
        server.serve_forever()
    finally:
        server.server_close()
        if redirect is not None:
            try:
                os.remove(redirect)
            except OSError:
                pass
