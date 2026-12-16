"""The replay manifest of one test, `tests/<tN>/manifest.json` (FR-F6, FR-K5; shape in docs/schema.md).

It is written after every burst, whole or not at all: a temporary file in the same folder, then `os.replace`.
A failed write never stops the run: the old file stays, `error` says why, and the next write tries again.
"""
import copy
import json
import os
import tempfile

from . import __version__
from .captures import make_private_folder
from .errors import Refused

SCHEMA = "strata/1"
FILE_NAME = "manifest.json"
APP_KEYS = ("package", "versionName", "versionCode", "buildType", "installTime")
DEVICE_KEYS = ("model", "android", "widthPx", "heightPx", "density", "rotation", "fontScale", "darkMode",
               "language", "navigation")


def _pick(values, keys):
    values = values or {}
    return {key: _json_safe(values.get(key)) for key in keys}


def _json_safe(value):
    """A copy of `value` that `json` can write: what it cannot write as it is becomes text."""
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):  # a loop, or a key that is not text
        return str(value)


def _start(start):
    start = start or {}
    return {**_pick(start, ("cold", "snapshot", "loggedIn")), "screen": _pick(start.get("screen"), ("id", "confirmed"))}


class Manifest:
    def __init__(self, folder, app, backend, device, start, recipe, seed, strata_version=__version__):
        self.folder = folder
        self.path = os.path.join(folder, FILE_NAME)
        self.error = None
        backend = backend or {}
        self._data = {
            "schema": SCHEMA,
            "strata": strata_version,
            "app": _pick(app, APP_KEYS),
            "backend": {"class": backend.get("class"), "evidence": _json_safe(backend.get("evidence") or [])},
            "device": _pick(device, DEVICE_KEYS),
            "start": _start(start),
            "recipe": _json_safe(recipe),  # the whole recipe as used, not its name
            "seed": _json_safe(seed),
            "bursts": [],
            "stressors": [],
            "recoveries": [],
            "ended": None,
        }

    def to_dict(self):
        return copy.deepcopy(self._data)

    def set_start(self, **fields):
        """Change `start` keys (`cold`, `snapshot`, `loggedIn`; `screen` is merged) and write; True when it is on disk."""
        unknown = sorted(set(fields) - {"cold", "snapshot", "loggedIn", "screen"})
        if unknown:
            raise ValueError("start has no key %s" % ", ".join(unknown))
        start = dict(self._data["start"])
        for key, value in fields.items():
            start[key] = {**start["screen"], **(value or {})} if key == "screen" else value
        self._data["start"] = _start(start)
        return self.write()

    def add_burst(self, n, seed, events_file, injected):
        self._data["bursts"].append({"n": n, "seed": _json_safe(seed), "eventsFile": events_file, "injected": injected})
        return self.write()

    def add_stressor(self, order, burst, name, values, effect):
        self._data["stressors"].append({"order": order, "burst": burst, "name": name,
                                        "values": _json_safe(values), "effect": _json_safe(effect)})
        return self.write()

    def add_recovery(self, burst, detail):
        self._data["recoveries"].append({"burst": burst, "detail": _json_safe(detail)})
        return self.write()

    def end(self, state, reason):
        self._data["ended"] = {"state": state, "reason": reason}
        return self.write()

    def write(self):
        """Write the whole manifest atomically; True when it is on disk."""
        temporary = None
        try:
            make_private_folder(self.folder)
            descriptor, temporary = tempfile.mkstemp(dir=self.folder, prefix=".manifest-", suffix=".tmp")
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, ensure_ascii=False, indent=1, default=str)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            temporary = None
        except (OSError, TypeError, ValueError) as problem:
            self.error = "manifest not written to %s: %s" % (self.path, problem)
            return False
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
        self.error = None
        return True


def read_manifest(path):
    """The manifest as a dict, for a replay; `Refused` when it is missing, unreadable or of another schema."""
    path = os.fspath(path)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise Refused("There is no manifest at %s, so this test cannot be replayed." % path)
    except (OSError, ValueError, RecursionError) as problem:
        raise Refused("The manifest %s cannot be read: %s." % (path, problem))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        found = data.get("schema") if isinstance(data, dict) else None
        raise Refused("The manifest %s has schema %s; this Strata reads %s." % (path, found, SCHEMA))
    return data


def burst_files(manifest):
    """`[(burst number, event-list file relative to the test folder)]` in burst order."""
    return [(burst["n"], burst["eventsFile"]) for burst in sorted(manifest["bursts"], key=lambda b: b["n"])]


def stressor_order(manifest):
    """The stressors as they were run: `[{burst, name, values}]` ordered by their place in the test."""
    return [{"burst": s["burst"], "name": s["name"], "values": s["values"]}
            for s in sorted(manifest["stressors"], key=lambda s: s["order"])]
