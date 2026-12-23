"""Who changed the line a crash points at, from the git of the app's source (docs/future.md, stage 2).

Git is only read. The answer is made when it is printed and is never stored with a run: a run folder and the copy made for
others hold no names of colleagues.
"""
import os
import re
import subprocess
import time
from pathlib import Path

from strata.errors import Refused

TIMEOUT_S = 5
NOT_COMMITTED = "0" * 40

_FRAME = re.compile(r"^(?P<cls>[\w.$]+)\.[\w$<>-]+\((?P<file>[\w$-]+\.(?:kt|java)):(?P<line>\d+)\)$")
_ANOTHER_REPO = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX")  # set when a git hook starts Strata


def git(folder, *arguments):
    """What git says, or None when it cannot answer."""
    kept = {key: value for key, value in os.environ.items() if key not in _ANOTHER_REPO}
    try:
        done = subprocess.run(["git", "--no-optional-locks", *arguments], cwd=str(folder), env=dict(kept, LC_ALL="C"), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=TIMEOUT_S)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def repository(folder=None):
    """The top folder of the source: of `folder`, which must be one, or of the folder Strata was started in, else None."""
    top = git(folder or ".", "rev-parse", "--show-toplevel")
    if top is None and folder is not None:
        raise Refused("--repo: %s is not a folder of a git repository." % folder)
    return Path(top.rstrip("\n")) if top else None


def points_at_a_line(where):
    return _FRAME.match(where or "") is not None


def line_of(where, repo):
    """`{file, line, state, author, mine, date, commit, summary, fileChanged}` of a frame such as
    `com.example.Bundles.show(Bundles.kt:142)`; None when the file is not in this repository, or two could be meant.

    `state`: `not-committed`, `committed`, `new-file` (git does not know it yet) or `gone` (the file has no such line: the
    build was made from other code)."""
    frame = _FRAME.match(where or "")
    if repo is None or not frame:
        return None
    path, number = _file(repo, frame["cls"], frame["file"]), int(frame["line"])
    if path is None:
        return None
    found = {"file": path, "line": number, "state": "committed", "author": None, "mine": False, "date": None, "commit": None,
             "summary": None, "fileChanged": False}
    status = git(repo, "--literal-pathspecs", "status", "--porcelain", "--", path)
    found["fileChanged"] = bool(status)
    if (status or "").startswith("??"):
        return dict(found, state="new-file", mine=True)
    said = git(repo, "blame", "--line-porcelain", "-L", "%d,%d" % (number, number), "--", path)
    if said is None:
        return dict(found, state="gone")
    facts = dict(line.split(" ", 1) for line in said.split("\n\t")[0].splitlines()[1:] if " " in line)
    commit = said.split(" ", 1)[0]
    if commit == NOT_COMMITTED:
        return dict(found, state="not-committed", mine=True)
    me = (git(repo, "config", "user.email") or "").strip().lower()
    return dict(found, author=facts.get("author"), commit=commit[:10], summary=facts.get("summary"), date=_day(facts.get("author-time")),
                mine=bool(me) and facts.get("author-mail", "").strip("<>").lower() == me)


def _file(repo, cls, name):
    """The path of the class in the repository: the file of that name in the folder of its package, or the only one of that name."""
    listed = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ":(glob)**/" + name)
    paths = sorted(set(filter(None, (listed or "").split("\0"))))
    package = "/".join(cls.split(".")[:-1] + [name])
    exact = [path for path in paths if path == package or path.endswith("/" + package)]
    found = exact or paths
    return found[0] if len(found) == 1 else None


def _day(seconds):
    try:
        return time.strftime("%Y-%m-%d", time.localtime(int(seconds)))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def sentence(found):
    """`<file>:<line>  changed by you, not committed`"""
    place = "%s:%d" % (found["file"], found["line"])
    if found["state"] == "new-file":
        return place + "  in a new file, not committed"
    if found["state"] == "not-committed":
        return place + "  changed by you, not committed"
    if found["state"] == "gone":
        return place + "  is not in this code: the app was built from another version"
    who = "you" if found["mine"] else found["author"] or "someone"
    more = "; the file has other changes that are not committed" if found["fileChanged"] else ""
    return "%s  last changed by %s on %s (%s %s)%s" % (place, who, found["date"] or "an unknown day", found["commit"], found["summary"] or "", more)
