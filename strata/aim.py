"""What may be tapped on the screen in front (FR-I9, T-006): a fresh UI tree, the skip list, and what this test learned.

Every look is one UI dump. A tap goes to an element or nowhere: when the tree cannot be read or offers nothing, the taps of
the step are left out, never put at random points.
"""
import os
import re

from strata import activities, elements, events, flow, recipes, redact, screens
from strata.files import make_private_folder, write_private

COST_NOTE = ("Aimed taps read a UI dump before each step: the jank and CPU figures of this test include the dump cost, so they "
             "are not comparable with a test of random taps.")
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {f"COM{n}" for n in range(1, 10)} | {f"LPT{n}" for n in range(1, 10)}


def tap_point(line):
    """`(x, y)` of a Tap or PressAndHold line of an event list, else None. One that is malformed gives (-1, -1): it is
    looked at as a tap and left out, never sent unchecked."""
    if events._kind(line) not in ("Tap", "PressAndHold"):
        return None
    try:
        x, y = line[line.index("(") + 1:line.index(")")].split(",")[:2]
        return int(x), int(y)
    except ValueError:
        return -1, -1


def has_taps(step):
    return any(tap_point(line) for line in events._script_lines(step))


def new_counts():
    """`bursts[].aim` of docs/schema.md."""
    return {"dumps": 0, "failed": 0, "targets": 0, "skipped": 0, "leftOut": 0, "outside": 0, "inner": 0, "learned": 0}


class Aim:
    """The aiming of one test. `note(text)` puts a sentence into the report, once."""

    def __init__(self, device, policy, profile, folder, screen_flow, note):
        self.device, self.policy, self.folder, self.flow, self.note = device, policy, folder, screen_flow, note
        self.patterns = tuple(profile.get("redact_patterns") or ())
        self.safe_buttons, self.safe_web_views = profile.get("safe_buttons") or (), profile.get("safe_web_views") or ()
        self.area = None      # where input may go on this screen; the test reads it, a display stressor changes it
        self.learned = set()  # labels of tapped elements that took the front off the tested screen: not aimed at again (F4)
        self.trees = {}       # full class name -> the kept first tree of that screen, relative to the test folder (D12)

    def may_look(self, activity, entry):
        return not entry.get("noCapture") and self.policy.may_take(activity, entry.get("id"))

    def look(self, activity, entry, counts):
        """`(elements, xml)` of the screen in front; no elements (and a note) when its tree cannot be read, None when the
        screen is not captured (FR-S12) and nothing was read."""
        if not self.may_look(activity, entry):
            self.note(f"Taps on {activity} were left out: its screen is not captured, so no UI tree was read to aim them.")
            return None
        counts["dumps"] += 1
        self.note(COST_NOTE)
        try:
            text = screens.read_dump(self.device)
            items, problem = elements.parse(text), "no elements in the answer"
        except Exception as error:  # a dump that fails costs the taps of this step, not the test
            text, items, problem = "", [], f"{type(error).__name__}: {error}"
        if not items:
            counts["failed"] += 1
            self.note(f"The UI tree could not be read before a step ({problem}); its taps were left out.")
        return items, text

    def asks_for_money(self, items, entries):
        """True when anything on the screen is on the skip list: a followed screen with that gets no tap at all (D05)."""
        return elements.shows_skip_word(items, self.area, *_blocked(entries))

    def _rules(self, items, activity, entries):
        """What `elements` asks beside the screen: the blocked texts and ids, the safe buttons, and whether a web view may be
        tapped; a note when it may not."""
        web = activities.listed(self.safe_web_views, activity)
        if not web and any(item.web for item in items):
            self.note(f"Taps in the web view on {activities.simple(activity)} were left out: nobody sees which server it calls. If it is "
                      f"a test server, add the screen to `safe_web_views` in the profile.")
        return (*_blocked(entries), self.safe_buttons, web)

    def targets(self, items, activity, entries, counts):
        """The elements a tap may go to, `[]` with a note when there is none."""
        blocked = self._rules(items, activity, entries)
        found = elements.targets(items, self.area, *blocked)
        kept = [item for item in found if flow.label(item, self.patterns) not in self.learned] if self.learned else found
        counts["learned"] += len(found) - len(kept)
        counts["targets"] += len(kept)
        counts["skipped"] += elements.withheld_count(items, self.area, *blocked)
        counts["outside"] += elements.outside_count(items, self.area)
        counts["inner"] += sum(1 for item in kept if item.inner)
        if not kept:
            self.note(f"No element on {activity} may be tapped (there is none, or each is on the skip list, "
                      f"stands with a price or is in a web view; `safe_buttons` in the profile names buttons a price does not matter for); "
                      f"its taps were left out.")
        return kept

    def recorded(self, step, items, activity, entries):
        """`(step, taps left out)` of a recorded step: a tap that lands on the skip list, or that nothing can be said
        about because there is no tree, is not sent again (G6)."""
        blocked = self._rules(items, activity, entries)
        kept, left = [], 0
        for line in events._script_lines(step):
            point = tap_point(line)
            if point and (not items or point == (-1, -1) or elements.lands_on_skip(items, *point, self.area, *blocked)):
                left += 1
            else:
                kept.append(line)
        return events.as_script(kept), left

    def labels(self, step, targets):
        """What the step taps: redacted labels, each once, at most `flow.VIA_MAX`."""
        by_centre = {element.centre: element for element in targets or ()}
        found = []
        for line in events._script_lines(step):
            element = by_centre.get(tap_point(line))
            text = flow.label(element, self.patterns) if element is not None else None
            if text is not None and text not in found and len(found) < flow.VIA_MAX:
                found.append(text)
        return found

    def keep(self, activity, text):
        """D12: the first tree of each screen in this test, redacted, as `screens/<SimpleName>.ui.xml` in the test folder.
        Best effort: a file that cannot be written is no failure."""
        key = activities.full(activity)
        if not key or key in self.trees or self.folder is None:
            return
        base = re.sub(r"[^A-Za-z0-9_$-]", "_", activities.simple(key)) or "screen"
        if base.upper() in _WINDOWS_RESERVED:
            base += "_"
        try:
            tree = redact.redact_tree(text, self.patterns)
            if tree is None:
                return
            make_private_folder(str(self.folder / "screens"))
            taken = {name.lower() for name in os.listdir(str(self.folder / "screens"))}  # file systems may ignore case
            number, name = 1, f"{base}.ui.xml"
            while name.lower() in taken:
                number += 1
                name = f"{base}-{number}.ui.xml"
            write_private(self.folder / "screens" / name, tree)
        except Exception:
            return
        self.trees[key] = f"screens/{name}"
        self.flow.tree(activity, self.trees[key])


def _blocked(entries):
    """`(texts, ids)` the catalogue blocks on these screens."""
    blocked = [entry.get("blocked") or {} for entry in entries]
    return ([text for one in blocked for text in one.get("texts") or ()], [name for one in blocked for name in one.get("ids") or ()])


def is_aimed(recipe):
    return recipes.aim(recipe) == "elements"
