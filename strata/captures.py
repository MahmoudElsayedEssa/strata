"""Capture policy: which screens are never in the evidence (FR-S12)."""
from strata import activities

WITHHELD = "capture withheld"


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
        return screen_id not in self.no_capture_screens and not activities.listed(self.no_capture_screens, activity)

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
