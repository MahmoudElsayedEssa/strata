"""Capture policy (FR-S12) and private run folders (FR-S13)."""
import os
import stat

WITHHELD = "capture withheld"


def _full_class(text):
    """'pkg/.Cls' -> 'pkg.Cls'; 'pkg/pkg.Cls' -> 'pkg.Cls'; a bare name stays."""
    if "/" not in text:
        return text
    pkg, cls = text.split("/", 1)
    return pkg + cls if cls.startswith(".") else cls


def _matches(entry, activity, screen_id):
    if screen_id is not None and entry == screen_id:
        return True
    if not activity:
        return False
    if entry == activity:
        return True
    full, want = _full_class(activity), _full_class(entry)
    if want.startswith("."):
        want = want[1:]
    return full == want or full.endswith("." + want)


class CapturePolicy:
    def __init__(self, no_capture_screens, captures_off):
        self.no_capture_screens = list(no_capture_screens or [])
        self.captures_off = bool(captures_off)

    def keep(self, outcome):
        """(a) A capture is written to disk only for a finding or an aborted test."""
        return (not self.captures_off) and outcome in ("finding", "aborted")

    def may_take(self, activity, screen_id):
        """(b) Never take a capture while a listed screen is in front."""
        if self.captures_off:
            return False
        if self.no_capture_screens and not (activity and activity.strip()):
            return False
        return not any(_matches(e, activity, screen_id) for e in self.no_capture_screens)

    def evidence_text(self, activity, screen_id):
        return "" if self.may_take(activity, screen_id) else WITHHELD

    def report_note(self):
        """(c) The report says its evidence is reduced when captures are off."""
        if self.captures_off:
            return "Evidence is reduced: captures were turned off for this run (--no-captures)."
        return ""


def notes_before_run(recipes, captures_off):
    """(d) Shown before the run: which recipes need a picture of every burst."""
    notes = []
    for recipe in recipes:
        if not recipe.get("needs_captures"):
            continue
        name = recipe.get("name", "?")
        if captures_off:
            notes.append(f"Recipe {name} runs with reduced evidence: --no-captures is on.")
        else:
            notes.append(f"Recipe {name} takes a capture at every burst; "
                         "captures are kept only for a finding or an aborted test.")
    return notes


def _tighten(folder):
    """Make an existing folder owner-only, if the user owns it; never fail the run."""
    try:
        info = os.lstat(folder)
        if stat.S_ISLNK(info.st_mode):
            return
        if hasattr(os, "getuid") and info.st_uid != os.getuid():
            return
        os.chmod(folder, 0o700)
    except OSError:
        pass


def make_private_folder(path, root=None):
    """Create the folder readable by its owner only, where the system allows it.

    With `root`, an existing folder from `root` down to `path` is tightened too;
    folders above `root` are never touched."""
    missing = []
    folder = os.path.abspath(path)
    while not os.path.isdir(folder):
        missing.append(folder)
        folder = os.path.dirname(folder)
    created = []
    for made in reversed(missing):
        try:
            os.mkdir(made, 0o700)
        except FileExistsError:
            if not os.path.isdir(made):
                raise
            continue
        created.append(made)
    try:
        for made in created:
            os.chmod(made, 0o700)
    except OSError:
        pass
    if root is not None:
        top = os.path.abspath(root)
        walk = os.path.abspath(path)
        inside = []
        while walk != top:
            parent = os.path.dirname(walk)
            if parent == walk:
                inside = []
                break
            inside.append(walk)
            walk = parent
        else:
            inside.append(top)
        for existing in inside:
            if existing not in created:
                _tighten(existing)
    return path
