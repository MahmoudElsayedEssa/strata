"""The screens an uncommitted change affects: what `strata check` checks when no screen is named (docs/future.md, stage 2).

Codesoul knows which screens run a changed function (`codesoul check --json`). Without it, or with one that cannot say it yet,
only a changed activity itself is found, and the answer says so. The source is only read.
"""
import json
import subprocess
from typing import List, NamedTuple, Optional

from strata import activities, blame
from strata.errors import Refused

TIMEOUT_S = 180  # the first question after a large change can take a while
MOST = 5         # about a minute each: more than this is a run, not a check
SHOWN = 5        # names in one line for a person; `--json` has them all
ONLY_ITSELF = "Codesoul %s, so only activities you changed themselves are found, not the screens that use other changed code."


class Changed(NamedTuple):
    files: List[str]
    screens: List[str]        # ids of the catalogue, the nearest to the change first
    left_out: List[dict]      # {"screen", "reason"}: affected and not checked
    not_placed: List[str]     # changed files no screen was found for
    note: Optional[str]

    def to_dict(self):
        return {"files": self.files, "screens": self.screens, "leftOut": self.left_out, "notPlaced": self.not_placed, "note": self.note}


def find(repo, profile, catalogue, run=subprocess.run) -> Changed:
    answer, problem = _ask_codesoul(repo, run)
    if answer is None:
        files = _changed_files(repo)
        found = {activity: 0 for activity in _activities_in(files, catalogue)}
        placed = {path for path in files for activity in found if _is_file_of(path, activity)}
        rest, note = [path for path in files if path not in placed], ONLY_ITSELF % problem
    else:
        files, rest, note = [one["path"] for one in answer["files"]], list(answer["notPlaced"]), None
        found = {}
        for screen in answer["screens"]:
            for activity in screen["activities"]:
                found[activity] = min(screen["hops"], found.get(activity, screen["hops"]))
    ids, left = [], []
    for activity in sorted(found, key=lambda name: (found[name], name)):
        entry = next((one for one in catalogue if one.get("expectedActivity") and activities.listed([one["expectedActivity"]], activity)), None)
        if activities.listed(profile.get("blocked_screens"), activity):
            left.append({"screen": activities.simple(activity), "reason": "blocked in the profile"})
        elif entry is None:
            left.append({"screen": activities.simple(activity), "reason": "not in the catalogue"})
        elif len(ids) == MOST:
            left.append({"screen": entry["id"], "reason": "more than %d screens (name one to check it)" % MOST})
        else:
            ids.append(entry["id"])
    return Changed(files, ids, left, rest, note)


def _ask_codesoul(repo, run):
    """`(answer, None)`, or `(None, why)` when there is no Codesoul that can say it. One that can and fails is a refusal: its
    reason says what to do."""
    try:
        done = run(["codesoul", "check", "--json", "--repo", str(repo)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                   stderr=subprocess.PIPE, timeout=TIMEOUT_S)
    except FileNotFoundError:
        return None, "is not installed"
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused("Codesoul did not answer (%s). Name a screen instead: `strata check <screen>`." % type(error).__name__)
    said = done.stderr.decode("utf-8", "replace").strip()
    if done.returncode != 0:
        if "no such option" in said.lower():
            return None, "is too old for this (its `check` has no --json)"
        raise Refused("Codesoul could not say which screens the change affects: %s" % (said.splitlines() or ["no reason given"])[-1])
    try:
        answer = json.loads(done.stdout.decode("utf-8"))
        if not (all(isinstance(one["path"], str) for one in answer["files"]) and all(isinstance(path, str) for path in answer["notPlaced"])
                and all(isinstance(name, str) for one in answer["screens"] for name in one["activities"])
                and all(type(one["hops"]) is int for one in answer["screens"])):
            raise ValueError
        return answer, None
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Refused("Codesoul's answer cannot be read. Name a screen instead: `strata check <screen>`.")


def _changed_files(repo):
    said = blame.git(repo, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
    if said is None:
        raise Refused("git could not list the changed files in %s." % repo)
    return sorted(entry[3:] for entry in said.split("\0") if len(entry) > 3)


def _activities_in(files, catalogue):
    known = {activities.full(one.get("expectedActivity")).lstrip(".") for one in catalogue}
    return sorted(activity for activity in known if activity and any(_is_file_of(path, activity) for path in files))


def _is_file_of(path, activity):
    return ("/" + path).endswith(tuple("/" + activity.replace(".", "/") + ending for ending in (".kt", ".java")))


def _some(names):
    return ", ".join(names[:SHOWN]) + (" and %d more" % (len(names) - SHOWN) if len(names) > SHOWN else "")


def lines(changed):
    """What a person reads before the checks begin."""
    if not changed.files:
        yield "Nothing is changed that is not committed."
        return
    count = "%d file%s" % (len(changed.files), "" if len(changed.files) == 1 else "s")
    yield "Changed: %s. " % count + ("Screens that use %s: %s." % ("it" if len(changed.files) == 1 else "them", ", ".join(changed.screens)) if changed.screens
                                     else "No screen to check.")
    for reason in dict.fromkeys(one["reason"] for one in changed.left_out):
        yield "  Not checked, %s: %s" % (reason, _some([one["screen"] for one in changed.left_out if one["reason"] == reason]))
    if changed.not_placed:
        yield "  No screen found for: " + _some([path.rsplit("/", 1)[-1] for path in changed.not_placed])
    if changed.note:
        yield "  " + changed.note
