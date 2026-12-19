"""The screen flow of one test: which screens were reached from which (pure, no device)."""
from strata import captures

MONEY_NAME_WORDS = ("pay", "checkout", "recharge", "cash", "wallet", "purchase", "buy", "subscribe",
                    "topup", "renew", "bill", "otp", "transfer", "creditcard")
VIA_MAX = 5
LABEL_MAX = 40


def simple(activity):
    """'pkg/.a.b.Cls' or 'a.b.Cls' -> 'Cls'; None or empty -> ''."""
    if not activity:
        return ""
    return str(activity).replace("/", ".").rsplit(".", 1)[-1]


def full(activity):
    """The key of a screen: the full class name. 'pkg/.a.Cls' -> 'pkg.a.Cls', 'pkg/pkg.a.Cls' -> 'pkg.a.Cls';
    None or blank -> ''. Two classes with one simple name in two packages stay two screens."""
    if not activity:
        return ""
    text = str(activity).strip()
    if "/" in text:
        package, name = text.split("/", 1)
        text = package + name if name.startswith(".") else name
    return text


def level(depth, open_depth):
    """Task depth above the depth at open; None when either is unknown (fail closed)."""
    if not open_depth or not depth or depth < 0 or open_depth < 0:
        return None
    return depth - open_depth


def money_name(activity):
    name = simple(activity).lower()
    return any(word in name for word in MONEY_NAME_WORDS)


def entry_for(catalogue, activity):
    """The catalogue entry for an activity (full or listed name, also activities); a host activity of
    many entries with none confirmed by activity gives None."""
    entries = catalogue.get("screens") if isinstance(catalogue, dict) else catalogue
    found = []
    for entry in entries or []:
        names = [entry.get("expectedActivity")] + list(entry.get("alsoActivities") or [])
        if any(name and captures._matches(name, activity, None) for name in names):
            found.append(entry)
    if len(found) == 1:
        return found[0]
    for entry in found:
        if entry.get("confirm") == "activity":
            return entry
    return None


def label(element, patterns=()):
    """The text of a tap target: redacted with `patterns` over the whole text first, then whitespace collapsed and cut."""
    text = (getattr(element, "text", "") or "").strip()
    desc = (getattr(element, "desc", "") or "").strip()
    rid = getattr(element, "resource_id", "") or ""
    if text:
        out = text
    elif desc:
        out = desc
    elif rid:
        out = rid.split("/", 1)[-1]
    else:
        x, y = element.centre
        out = f"{x},{y}"
    from strata import redact
    out = redact.redact(out, patterns or ())  # always: the built-in rules run without profile patterns
    return " ".join(out.split())[:LABEL_MAX]


class Flow:
    def __init__(self):
        self._screens = {}
        self._moves = {}
        self._last = None
        self._max = 0

    def _screen(self, activity):
        """The record of a screen, keyed by full class name; `activity` in it is the simple name (display only).
        None when the activity is empty (nothing is recorded for it)."""
        name = full(activity)
        if not name:
            return None
        if name not in self._screens:
            self._screens[name] = {"activity": simple(name), "screen": None, "level": None, "visits": 0,
                                   "steps": 0, "events": 0, "left": {}, "tree": None}
        return self._screens[name]

    def seen(self, activity, level=None, screen_id=None):
        item = self._screen(activity)
        if item is None:
            return
        key = full(activity)
        if self._last != key:
            item["visits"] += 1
            self._last = key
        if screen_id is not None:
            item["screen"] = screen_id
        if level is not None:
            if item["level"] is None or level < item["level"]:
                item["level"] = level
            self._max = max(self._max, level)

    def sent(self, activity, events):
        item = self._screen(activity)
        if item is None:
            return
        item["steps"] += 1
        item["events"] += events if isinstance(events, int) else len(events)

    def move(self, frm, to, level=None, outcome="followed", by="none", via=()):
        if not full(frm) or not full(to):
            return
        self._screen(frm)
        self._screen(to)
        key = (full(frm), full(to), outcome)
        item = self._moves.get(key)
        if item is None:
            item = self._moves[key] = {"from": simple(key[0]), "to": simple(key[1]), "level": level, "count": 0,
                                       "by": by, "via": [], "outcome": outcome}
        item["count"] += 1
        for name in via or ():
            if name not in item["via"] and len(item["via"]) < VIA_MAX:
                item["via"].append(name)
        if level is not None:
            self._max = max(self._max, level)

    def relabel(self, pair, old, new):
        """One move (from, to) of outcome `old` is counted under `new` instead (the outcome is known later)."""
        if not pair:
            return
        key = (full(pair[0]), full(pair[1]), old)
        item = self._moves.get(key)
        if item is None:
            return
        item["count"] -= 1
        if item["count"] <= 0:
            del self._moves[key]
        target = self._moves.get((key[0], key[1], new))
        if target is None:
            target = self._moves[(key[0], key[1], new)] = dict(item, count=0, via=list(item["via"]), outcome=new)
        target["count"] += 1
        for name in item["via"]:
            if name not in target["via"] and len(target["via"]) < VIA_MAX:
                target["via"].append(name)

    def left(self, activity, reason):
        item = self._screen(activity)
        if item is None:
            return
        item["left"][reason] = item["left"].get(reason, 0) + 1

    def tree(self, activity, path):
        item = self._screen(activity)
        if item is not None:
            item["tree"] = path

    def to_dict(self):
        return {"screens": [dict(s, left=dict(s["left"])) for s in self._screens.values()],
                "moves": [dict(m, via=list(m["via"])) for m in self._moves.values()],
                "maxLevel": self._max}
