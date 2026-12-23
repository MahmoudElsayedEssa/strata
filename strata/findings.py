"""Findings: grouped by kind and signature, numbered, redacted, with a replay command (FR-F1 to F3).

A finding is a plain `dict` shaped like docs/schema.md `findings[]`, so it goes into `results.json` as it is.
"""
import os
import re
import shlex

from strata import runfolder
from strata.redact import redact

# What counts as "the same environment" for a replay (FR-F3): (section, key) of a manifest.
ENVIRONMENT = (
    ("app", "package"), ("app", "versionName"), ("app", "versionCode"), ("app", "buildType"),
    ("device", "model"), ("device", "android"), ("device", "widthPx"), ("device", "heightPx"),
    ("device", "density"), ("device", "rotation"), ("device", "fontScale"), ("device", "darkMode"),
    ("device", "language"), ("device", "navigation"),
    ("backend", "class"),
    ("start", "cold"), ("start", "snapshot"), ("start", "loggedIn"),
)


# Null is an answer here, not "unknown": no emulator snapshot was loaded (docs/schema.md `start`).
NULL_IS_A_VALUE = (("start", "snapshot"),)


TARGET = re.compile(r"F-[0-9]{4,}|t[0-9]+")                 # what can be replayed: a finding or a test
RUN_ID = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._-]{0,63}")  # never a leading `-`: it would read as an option
_NT_SAFE = set(" _.-:\\/()+,=@#~")  # beside letters and digits: a folder Strata will put inside double quotes on `nt`


def replay_command(target, run_id, runs=runfolder.DEFAULT_RUNS, os_name=os.name):
    """`(command, note)`: what a person or an agent runs to replay `target`, for the report, the page and `strata findings`.

    It is always built from a checked target and run id, never from text a results file holds, and names the runs folder when
    that is not the default one. `command` is None, with the reason in `note`, when a part cannot be trusted or the folder
    cannot be quoted."""
    if not isinstance(target, str) or not TARGET.fullmatch(target):
        return None, "the finding has no id Strata can replay"
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id) or not run_id.strip("."):
        return None, "the run id in the results file is not one Strata can replay"
    command = f"strata replay {target} --run {run_id} --until-first"
    if str(runs) == runfolder.DEFAULT_RUNS:
        return command, None
    folder = os.path.abspath(runs) if os_name == os.name else str(runs)
    if os_name != "nt":
        return f"{command} --runs {shlex.quote(folder)}", None
    if folder.endswith(("\\", "/")):  # in double quotes `\"` is a literal quote (a drive or share root ends so)
        return None, ("the runs folder %s ends in a backslash, which a quoted command line reads as a quote; give it "
                      "to `strata replay` yourself with --runs" % folder)
    if not all(c.isalnum() or c in _NT_SAFE for c in folder):  # cmd.exe and PowerShell act on much else, curly quotes too
        return None, ("the runs folder %s holds characters a command line acts on; give it to `strata replay` "
                      "yourself with --runs" % folder)
    return f'{command} --runs "{folder}"', None


def _record(value):
    """`value` when it is a dict, else `{}`: a hand-edited manifest may hold anything."""
    return value if isinstance(value, dict) else {}


def _lookup(manifest, section, key):
    """(value, known): known when the key is there and not null (a manifest writes null for unknown)."""
    value = _record(manifest).get(section)
    found = value.get(key) if isinstance(value, dict) else None
    if (section, key) in NULL_IS_A_VALUE:
        return found, isinstance(value, dict) and key in value
    return found, found is not None


def replay_class(recorded, current, lists_changed=()):
    """(class, differs): how faithful a replay is, and what differs (FR-F3).

    `recorded` is the manifest; `current` has the same sections for the device and app now. `lists_changed` is
    a list of sentences, one per change made to the event lists (for example rescaled to another screen size);
    any of them makes the replay `best-effort`. Without that, a difference in the environment gives
    `same-input` (the lists are sent unchanged) and none gives `same-input-env`. A key missing or null on either
    side was not compared: it is listed as `<section>.<key> not compared` and the class is at most `same-input`.
    """
    differs = list(lists_changed or ())
    changes = []
    for section, key in ENVIRONMENT:
        before, known_before = _lookup(recorded, section, key)
        now, known_now = _lookup(current, section, key)
        if not (known_before and known_now):
            changes.append("%s.%s not compared" % (section, key))
        elif before != now:
            changes.append("%s.%s: %s -> %s" % (section, key, before, now))
    screen_before = _record(_record(_record(recorded).get("start")).get("screen"))
    screen_now = _record(_record(_record(current).get("start")).get("screen"))
    id_before, id_now = screen_before.get("id"), screen_now.get("id")
    if id_before is None or id_now is None:
        changes.append("start.screen.id not compared")
    elif id_before != id_now:
        changes.append("start.screen.id: %s -> %s" % (id_before, id_now))
    if differs:
        return "best-effort", differs + changes
    if changes:
        return "same-input", changes
    return "same-input-env", []


class Findings:
    """The findings of one run, in the order they were first seen."""

    def __init__(self, run_id, redact_patterns=(), runs=runfolder.DEFAULT_RUNS):
        self.run_id, self.runs = run_id, runs
        self._next = 1
        self._patterns = tuple(redact_patterns or ())
        self._by_key = {}
        self._order = []

    def add(self, detection, test, burst, event, after=None, evidence=None):
        """Record one detection; the same kind and signature again only raises the count (FR-F1).

        `event` is the position in the test (FR-I2), `after` the stressor applied just before, `evidence` the
        evidence of the first occurrence (every key kept; later ones keep the first). The signature and the frame
        are redacted before they group and before they are stored. A repeat also moves `last`.

        Take evidence (`capture_for`, the UI dump) only when `is_new(finding["id"])`: a repeat would overwrite the
        first picture or write one nothing refers to.
        """
        signature = redact(detection.signature, self._patterns)
        key = (detection.kind, signature)
        position = {"test": test, "burst": burst, "event": event, "time": detection.time}
        finding = self._by_key.get(key)
        if finding is not None:
            finding["count"] += 1
            if test not in finding["tests"]:
                finding["tests"].append(test)
            finding["last"] = position
            return finding
        identifier = "F-%04d" % self._next
        self._next += 1
        finding = {
            "id": identifier,
            "kind": detection.kind,
            "signature": signature,
            "frame": redact(detection.frame, self._patterns),
            "stack": [redact(line, self._patterns) for line in detection.stack],
            "count": 1,
            "tests": [test],
            "first": {"test": test, "burst": burst, "event": event, "after": after,
                      "approximate": bool(detection.approximate), "time": detection.time},
            "last": dict(position),
            "history": {"state": "new"},
            "evidence": {"capture": None, "log": [], "logOmitted": 0},
            "replay": {"command": replay_command(identifier, self.run_id, self.runs)[0],
                       "class": "same-input-env", "differs": [], "reproduced": {"times": 0, "of": 0}},
        }
        if evidence:
            finding["evidence"].update(evidence)
        self._by_key[key] = finding
        self._order.append(finding)
        return finding

    def is_new(self, identifier):
        """True while the finding was seen once: call it right after `add`, before the next detection."""
        return self._need(identifier)["count"] == 1

    def _need(self, identifier):
        finding = self.get(identifier)
        if finding is None:
            raise KeyError("no finding %s" % identifier)
        return finding

    def get(self, identifier):
        return next((f for f in self._order if f["id"] == identifier), None)

    def all(self):
        return list(self._order)

    def set_evidence(self, identifier, capture=None, log=None, **more):
        """Complete a finding's evidence later (the log window ends 5 s after it)."""
        finding = self._need(identifier)
        if capture is not None:
            finding["evidence"]["capture"] = capture
        if log is not None:
            finding["evidence"]["log"] = list(log)
        finding["evidence"].update(more)
        return finding
