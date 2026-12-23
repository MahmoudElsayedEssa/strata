"""`results.json`: the whole run in one file (FR-R6, FR-K5), rewritten while the run goes on.

`build` and `refused` make the final file; `ResultsWriter` is a recorder listener that keeps a `running` copy
current at every start and end of a test, finding and Strata error, so a person or a tool can read the run at any moment.
The hook dicts of the observer never reach this file: a test lists `findingIds`, and the findings come once, whole.
"""
import copy
import datetime
from pathlib import Path

from strata import SCHEMA
from strata import runfolder


# What changes the file: a burst does not, its test is listed once it ended (the burst itself is in `events.ndjson`).
_WRITE_ON = ("run-started", "test-started", "finding", "test-ended", "strata-error")


def _size(text):
    """`(width, height)` from `1080x2400`, or `(None, None)`."""
    try:
        width, height = str(text).split("x")
        return int(width), int(height)
    except ValueError:
        return None, None


def device_block(facts):
    """The `device` object. The screen is what the run starts with: an override of size or density counts."""
    width, height = _size(facts.size_override or facts.size)
    return {
        "serial": facts.serial, "model": facts.model, "manufacturer": facts.manufacturer, "android": facts.android,
        "api": facts.api, "abi": facts.abi, "emulator": bool(facts.emulator),
        "connection": "network" if facts.network_adb else "usb",
        "screen": {"widthPx": width, "heightPx": height, "density": facts.density_override or facts.density},
        "battery": {"level": facts.battery_level, "tempC": facts.battery_temp_c},
    }


def app_block(app):
    """The `app` object. Strata runs debuggable builds only, so the build type is `debug`."""
    return {"package": app.package, "versionName": app.version_name, "versionCode": app.version_code,
            "buildType": "debug", "flavor": None, "debuggable": bool(app.debuggable)}


def _time_of_day(value):
    if isinstance(value, (datetime.datetime, datetime.time)):
        return value.strftime("%H:%M:%S")
    return value


def _backend_reason(backend):
    hosts = backend.hosts_by_kind
    if hosts.get("production"):
        return "Production host seen: %s." % ", ".join(hosts["production"])
    if hosts.get("unlisted"):
        return "Host not in the profile: %s. Add it there under `hosts`, as `test` if it is one." % ", ".join(hosts["unlisted"])
    if hosts.get("test"):
        return "Only test hosts seen: %s." % ", ".join(hosts["test"])
    return "No call to a known test host was seen."


def backend_block(backend, calls, decided_at):
    """The `backend` object; `calls` maps a host to the lines that named it at the cold start."""
    calls = calls or {}
    return {
        "class": backend.cls, "decidedAt": _time_of_day(decided_at),
        "evidence": [{"host": host, "kind": kind, "calls": calls.get(host, 0)} for host, kind in backend.evidence],
        "reason": _backend_reason(backend), "notSeen": backend.note,
    }


def test_entry(result, digest):
    """One `tests[]` entry from the result `run_test` returned: finding ids instead of the finding dicts."""
    entry = {key: copy.deepcopy(result.get(key)) for key in (
        "id", "n", "screen", "recipe", "seed", "events", "state", "reason", "findingIds", "metrics", "bursts",
        "stressors", "recoveries", "reopens", "signal", "flow")}
    entry["recipe"] = {**(entry["recipe"] or {}), "digest": digest}
    for key in ("capture", "notes", "coverage"):
        if result.get(key) is not None:
            entry[key] = copy.deepcopy(result[key])
    return entry


def _digest_of(test):
    recipe = test.get("recipe") or {}
    if recipe.get("digest"):
        return recipe["digest"]
    try:
        from strata import recipes
    except ImportError:
        return None
    try:
        return recipes.digest(recipe)
    except Exception:  # a recipe the checker would refuse has no digest; the plan check says why
        return None


def _frame(run_id, folder_name, status, reason, exit_code, restored, started_at, ended_at, context):
    data = {
        "schema": SCHEMA, "runId": run_id, "folder": folder_name, "status": status, "reason": reason,
        "exitCode": exit_code, "restored": restored, "startedAt": started_at, "endedAt": ended_at,
        "device": copy.deepcopy(context.get("device")), "app": copy.deepcopy(context.get("app")),
        "backend": copy.deepcopy(context.get("backend")),
    }
    if context.get("acknowledged"):
        data["acknowledged"] = context["acknowledged"]
    data["plan"] = copy.deepcopy(context.get("plan") or {"name": None, "tests": 0})
    return data


def _tail(data, tests, findings, context, strata_errors, problems):
    data.update({
        "tests": tests, "findings": copy.deepcopy(findings), "skipped": copy.deepcopy(context.get("skipped") or []),
        "notes": list(context.get("notes") or []), "stratErrors": copy.deepcopy(strata_errors),
        "problems": copy.deepcopy(problems),
    })
    return data


def build(run_id, folder_name, context, tests, findings, summary, strata_errors, started_at, ended_at):
    """The final `results.json` from the engine's `summary`; `tests` is the plan's list (it names each recipe's digest)."""
    digests = {test["id"]: _digest_of(test) for test in tests}
    entries = [test_entry(result, digests.get(result["id"])) for result in summary["tests"]]
    data = _frame(run_id, folder_name, summary["status"], summary.get("reason"), summary["exitCode"], summary["restored"],
                  started_at, ended_at, context)
    return _tail(data, entries, findings, context, strata_errors, summary.get("problems") or [])


def refused(run_id, folder_name, context, reason, exit_code=2, started_at=None):
    """The `results.json` of a run that was refused before any test: exit 2, or 4 when the device was not put back."""
    data = _frame(run_id, folder_name, "refused", reason, exit_code, exit_code != 4, started_at, started_at, context)
    return _tail(data, [], [], context, [], [])


class ResultsWriter:
    """A recorder listener: rewrites `results.json` (status `running`) as the events come.

    `plan_tests` gives each test its screen, recipe and seed before it ran; `findings_source()` gives the findings
    so far; `context["startedAt"]` (optional) the start time. `tests` holds the tests whose `test-ended` came, the
    latest state of each. A failure to write never raises: the first one is kept in `error`.
    """

    def __init__(self, folder, run_id, folder_name, context, plan_tests, findings_source):
        self.folder, self.run_id, self.folder_name = folder, run_id, folder_name
        self.context, self.plan_tests, self.findings_source = context, list(plan_tests), findings_source
        self.strata_errors = []
        self.error = None
        self._seen = {}   # test id -> what its events showed
        self._ended = {}  # test id -> (state, reason)

    def __call__(self, record):
        try:
            kind = record.get("type")
            self._learn(kind, record)
            if kind in _WRITE_ON:
                self._write()
        except Exception as error:
            if self.error is None:
                self.error = error

    def _test(self, test_id):
        return self._seen.setdefault(test_id, {"bursts": [], "stressors": [], "recoveries": [], "findingIds": []})

    def _learn(self, kind, record):
        test_id = record.get("test")
        if kind == "burst" and test_id is not None:
            burst = {"n": record.get("burst"), "seed": record.get("seed"), "events": record.get("events"),
                     "eventsFile": record.get("eventsFile"), "injected": record.get("injected"), "rssMb": record.get("rssMb")}
            self._test(test_id)["bursts"].append(burst)
        elif kind == "stressor" and test_id is not None:
            seen = self._test(test_id)
            seen["stressors"].append({"order": len(seen["stressors"]) + 1, "burst": record.get("burst"),
                                      **{key: record.get(key) for key in ("name", "label", "effect", "detail", "values")}})
        elif kind == "recovery" and test_id is not None:
            self._test(test_id)["recoveries"].append({"burst": record.get("burst"), "detail": record.get("detail")})
        elif kind == "finding" and test_id is not None:
            ids = self._test(test_id)["findingIds"]
            if record.get("finding") not in ids:
                ids.append(record.get("finding"))
        elif kind == "test-ended" and test_id is not None:
            self._test(test_id)
            self._ended[test_id] = (record.get("state"), record.get("reason"))
        elif kind == "strata-error":
            self.strata_errors.append({"test": test_id, "detail": record.get("detail"), "t": record.get("t")})

    def _entry(self, test, findings):
        seen = self._seen.get(test["id"], {})
        state, reason = self._ended[test["id"]]
        recipe = test.get("recipe") or {}
        ids = [f["id"] for f in findings if test["id"] in (f.get("tests") or [])]
        ids += [i for i in seen.get("findingIds", []) if i not in ids]
        bursts = copy.deepcopy(seen.get("bursts", []))
        return {
            "id": test["id"], "n": test.get("n"),
            "screen": {"id": (test.get("screen") or {}).get("id"), "confirmed": None},
            "recipe": {"name": recipe.get("name"), "noTap": recipe.get("noTap") is True, "digest": _digest_of(test)},
            "seed": test.get("seed"), "events": {"planned": test.get("events"), "sent": sum(b["events"] or 0 for b in bursts)},
            "state": state, "reason": reason, "findingIds": ids, "metrics": None, "bursts": bursts,
            "stressors": copy.deepcopy(seen.get("stressors", [])), "recoveries": copy.deepcopy(seen.get("recoveries", [])),
            "reopens": 0, "signal": None, "flow": {"screens": [], "moves": [], "maxLevel": 0},
        }

    def _write(self):
        findings = list(self.findings_source() or [])
        plan = {t["id"]: t for t in self.plan_tests}
        entries = [self._entry(plan.get(i) or {"id": i}, findings) for i in self._order()]
        data = _frame(self.run_id, self.folder_name, "running", None, None, None, self.context.get("startedAt"), None, self.context)
        _tail(data, entries, findings, self.context, self.strata_errors, [])
        try:
            runfolder.write_json(Path(self.folder) / runfolder.RESULTS, data)
        except Exception as error:
            if self.error is None:
                self.error = error

    def _order(self):
        """Ended tests in plan order, then any the plan did not name, in the order they ended."""
        names = [t["id"] for t in self.plan_tests]
        return [i for i in names if i in self._ended] + [i for i in self._ended if i not in names]
