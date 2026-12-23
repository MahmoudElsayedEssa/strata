"""Which buttons of a screen were tapped: the taps of `strata check` go to the least tapped one, not to a random one.

A minute has room for about eight taps on a phone, so they are chosen: every button in view once, the ones no earlier run
tapped first, then the screen is scrolled on. What earlier runs tapped is kept in `coverage.json` beside the runs. It holds a
fingerprint of each button and never its text, because a label can show whose account it is.
"""
import collections
import hashlib
import json
import re
from pathlib import Path
from typing import NamedTuple

from strata import SCHEMA, activities, elements, redact
from strata.files import write_private

FILE = "coverage.json"
MAX_BUTTONS = 500  # remembered per screen: a list with other rows every day must not grow the file for ever
LABEL_MAX = 40


class Pick(NamedTuple):
    element: object
    key: str
    label: str  # redacted, for the report


class _Screen:
    def __init__(self, earlier):
        self.earlier = earlier          # fingerprint -> taps of earlier runs
        self.seen, self.tapped = set(), collections.Counter()  # in this test
        self.done = set()               # tapped in this round
        self.rounds = 0                 # how often every button from one end of the screen to the other had its tap
        self.down = True                # the way the screen is scrolled in this round
        self.scrolled_from = None       # what was in view when the last scroll was sent


class Coverage:
    """The buttons of one test. `patterns` are the profile's own redaction patterns."""

    def __init__(self, root, package, patterns=()):
        self.path, self.package, self.patterns = Path(root) / FILE, package, tuple(patterns or ())
        self.screens = {}
        self.earlier = _read(self.path).get(package, {})

    def choose(self, activity, items, targets):
        """The `Pick` to tap next, or None: everything in view had its tap, so scroll on (`down` says which way)."""
        screen = self._screen(activity)
        keys = _fingerprints(items, targets)
        screen.seen.update(keys)
        if screen.scrolled_from == set(keys) and not set(keys) - screen.done:  # the scroll moved nothing: this is the end
            screen.rounds += 1
            screen.done.clear()
            screen.down, screen.scrolled_from = not screen.down, None
        fresh = [i for i, key in enumerate(keys) if key not in screen.done]
        if not fresh:
            screen.scrolled_from = set(keys)
            return None
        best = min(fresh, key=lambda i: (screen.tapped[keys[i]] + screen.earlier.get(keys[i], 0), i))
        return Pick(targets[best], keys[best], self._label(items, targets[best]))

    def tapped(self, activity, pick):
        """The tap was sent. One that was not is chosen again."""
        screen = self._screen(activity)
        screen.done.add(pick.key)
        screen.tapped[pick.key] += 1

    def down(self, activity):
        return self._screen(activity).down

    def complete(self, activity):
        """True when every button of the screen had its tap."""
        return self._screen(activity).rounds > 0

    def summary(self, activity):
        """`tests[].coverage` of docs/schema.md."""
        screen = self._screen(activity)
        return {"seen": len(screen.seen), "tapped": len(screen.tapped),
                "firstTime": sum(1 for key in screen.tapped if not screen.earlier.get(key)), "complete": screen.rounds > 0}

    def save(self):
        """Add the taps of this test to the file, which another run may have changed meanwhile."""
        if not any(screen.tapped for screen in self.screens.values()):
            return
        apps = _read(self.path)
        for activity, screen in self.screens.items():
            known = apps.setdefault(self.package, {}).setdefault(activity, {})
            for key, count in screen.tapped.items():
                known[key] = known.pop(key, 0) + count  # the ones tapped last stay longest
            for key in list(known)[:-MAX_BUTTONS]:
                del known[key]
        write_private(self.path, json.dumps({"schema": SCHEMA, "apps": apps}, indent=1))

    def _screen(self, activity):
        name = activities.full(activity)
        if name not in self.screens:
            self.screens[name] = _Screen(self.earlier.get(name, {}))
        return self.screens[name]

    def _label(self, items, element):
        words = redact.redact(elements.words(items, element), self.patterns)
        return " ".join(words.split())[:LABEL_MAX] or "a button without a text"


def _fingerprints(items, targets):
    """One per target, the same in every run: from its id and its words with the figures left out (a balance changes). Equal
    ones are told apart by their order on the screen."""
    found, before = [], collections.Counter()
    for target in targets:
        text = "%s|%s" % (target.resource_id, re.sub(r"\d+", "0", elements.words(items, target)))
        before[text] += 1
        found.append(hashlib.sha256(("%s|%d" % (text, before[text])).encode("utf-8", "replace")).hexdigest()[:16])
    return found


def _read(path):
    """`{package: {activity: {fingerprint: taps}}}`; what cannot be read counts as nothing: the worst is a tap that is not new."""
    try:
        apps = json.loads(path.read_text(encoding="utf-8"))["apps"]
        return {package: {activity: {key: count for key, count in known.items() if type(count) is int and count > 0}
                          for activity, known in screens.items()} for package, screens in apps.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}
