"""Recipes: the built-in files, the checks on a recipe and its digest (FR-C8, FR-I7, FR-R8, FR-R5)."""
import difflib
import hashlib
import json
import math
import re
from pathlib import Path

from strata.errors import Refused
from strata.stressors import STRESSORS

RECIPES = Path(__file__).resolve().parent.parent / "recipes"
BUILT_IN = ("taps", "fast", "restore", "offline", "rotate", "largescreen", "bigtext", "chaos", "sweep", "check")
MIX_KEYS = ("tap", "doubleTap", "longPress", "scroll", "fling", "pinch", "back", "text")
MAX_BURST = 500
MAX_EVENTS = 1000000
KEYS = ("name", "description", "noTap", "events", "burst", "throttleMs", "mix", "stressors", "stressorOrder",
        "stay", "markerEvery", "maxMinutes", "capturesEveryBurst", "aim", "follow", "tapsPerStep", "coverage")
NO_TAP_MIX = ("scroll", "back")
AIMS = ("random", "elements")
NAME = re.compile(r"[a-z0-9_-]+")
DEFAULTS = {"noTap": False, "events": 1000, "burst": 100, "throttleMs": 250, "markerEvery": 10,
            "stressorOrder": "random"}


def aim(recipe):
    """`random` (taps at random points, the default) or `elements` (taps at the controls of the UI tree)."""
    value = recipe.get("aim") if isinstance(recipe, dict) else None
    return value if value in AIMS else "random"


FOLLOW_KEYS = ("depth", "stepsPerScreen")
FOLLOW_STEPS = 5  # stepsPerScreen when `follow` names none


def follow(recipe):
    """`(depth, stepsPerScreen)` when the recipe follows the screens its taps open, else None (absent or depth 0)."""
    value = recipe.get("follow") if isinstance(recipe, dict) else None
    if not isinstance(value, dict) or not value.get("depth"):
        return None
    return value["depth"], value.get("stepsPerScreen", FOLLOW_STEPS)


def taps_per_step(recipe):
    """Tap groups an aimed step holds at most (a double tap is one), or None for no limit beyond the step size."""
    value = recipe.get("tapsPerStep") if isinstance(recipe, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _fail(where, key, problem):
    raise Refused("%s: %s: %s" % (where, key, problem))


def closest(key, known):
    near = difflib.get_close_matches(key, known, n=1, cutoff=0.6)
    return ' Did you mean "%s"?' % near[0] if near else " Known: %s." % ", ".join(known)


def is_number(value):
    """An int or float that is not a bool, not NaN or infinite, and fits a float (`json.loads` accepts all of those)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:  # a whole number too large for a float
        return False


def rule_item(recipe):
    """What `rules.allowed` asks of a recipe."""
    return {"name": recipe.get("name"), "no_tap": recipe.get("noTap") is True, "aimed": aim(recipe) == "elements",
            "types": types_text(recipe)}


def types_text(recipe):
    """True when the recipe's mix sends text (weight above 0); a bad mix counts as typing only if its text weight is above 0."""
    mix = recipe.get("mix") if isinstance(recipe, dict) else None
    return isinstance(mix, dict) and is_number(mix.get("text")) and mix["text"] > 0


def chance_above_zero(value):
    """True for a number above 0: the one rule for which stressors count (consent, dry run, replay and the draw)."""
    return is_number(value) and value > 0


MAX_MINUTES = 10080  # one week
MAX_WEIGHT = 1000000  # 8 kinds of at most 1e6 each cannot add up to more than a float holds, so no sum check
MINUTES_PROBLEM = "must be a number above 0, up to %d (one week)." % MAX_MINUTES


def minutes_ok(value):
    return is_number(value) and 0 < value <= MAX_MINUTES


def _whole(data, where, key, low, high):
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        _fail(where, key, "must be a whole number from %d to %d." % (low, high))
    return value


def _mix(value, where):
    if not isinstance(value, dict):
        _fail(where, "mix", "must be an object of weights.")
    for key, weight in value.items():
        if key not in MIX_KEYS:
            _fail(where, "mix." + str(key), "unknown kind of event." + closest(str(key), MIX_KEYS))
        if not is_number(weight) or not 0 <= weight <= MAX_WEIGHT:
            _fail(where, "mix." + key, "must be a weight from 0 to %d." % MAX_WEIGHT)
    return dict(value)


def _stressors(value, where):
    if not isinstance(value, dict):
        _fail(where, "stressors", "must be an object of chances.")
    known = sorted(STRESSORS)
    for name, chance in value.items():
        if name not in known:
            _fail(where, "stressors." + str(name),
                  "Strata cannot apply this stressor." + closest(str(name), known))
        if not is_number(chance) or not 0 <= chance <= 1:
            _fail(where, "stressors." + name, "a chance must be a number from 0 to 1.")
    return dict(value)


def _follow(value, recipe, where):
    if not isinstance(value, dict):
        _fail(where, "follow", "must be an object with depth and stepsPerScreen.")
    for key in value:
        if key not in FOLLOW_KEYS:
            _fail(where, "follow." + str(key), "unknown key." + closest(str(key), FOLLOW_KEYS))
    for key, low, high in (("depth", 0, 5), ("stepsPerScreen", 0, 50)):
        if key in value:
            if isinstance(value[key], bool) or not isinstance(value[key], int) or not low <= value[key] <= high:
                _fail(where, "follow." + key, "must be a whole number from %d to %d." % (low, high))
    if recipe.get("aim") != "elements":
        _fail(where, "follow", 'follow needs "aim": "elements".')


def _choice(data, where, key, options):
    if data[key] not in options:
        _fail(where, key, "must be %s." % " or ".join('"%s"' % o for o in options))


def check_recipe(data, where) -> dict:
    """The recipe with its defaults filled, or a refusal naming `where` and the key."""
    if not isinstance(data, dict):
        raise Refused("%s: a recipe must be a JSON object." % where)
    for key in data:
        if key not in KEYS:
            _fail(where, key, "unknown key." + closest(str(key), KEYS))
    recipe = {**DEFAULTS, "mix": {}, "stressors": {}, **data}
    if "name" in data and not (isinstance(data["name"], str) and data["name"]):
        _fail(where, "name", "must be a text.")
    if "description" in data and not isinstance(data["description"], str):
        _fail(where, "description", "must be a text.")
    for key in ("noTap", "capturesEveryBurst", "coverage"):
        if key in recipe and not isinstance(recipe[key], bool):
            _fail(where, key, "must be true or false.")
    _whole(recipe, where, "events", 1, MAX_EVENTS)
    _whole(recipe, where, "burst", 1, MAX_BURST)
    _whole(recipe, where, "throttleMs", 0, 10000)
    _whole(recipe, where, "markerEvery", 1, 1000000)
    recipe["mix"] = _mix(recipe["mix"], where)
    recipe["stressors"] = _stressors(recipe["stressors"], where)
    _choice(recipe, where, "stressorOrder", ("random", "each"))
    if "stay" in recipe:
        _choice(recipe, where, "stay", ("stay", "roam"))
    if "aim" in recipe:
        _choice(recipe, where, "aim", AIMS)
    if "follow" in recipe:
        _follow(recipe["follow"], recipe, where)
    if "tapsPerStep" in recipe:
        _whole(recipe, where, "tapsPerStep", 1, 20)
        if recipe.get("aim") != "elements":
            _fail(where, "tapsPerStep", 'tapsPerStep needs "aim": "elements".')
    if recipe.get("coverage") and recipe.get("aim") != "elements":
        _fail(where, "coverage", 'coverage needs "aim": "elements".')
    if "maxMinutes" in recipe and not minutes_ok(recipe["maxMinutes"]):
        _fail(where, "maxMinutes", MINUTES_PROBLEM)
    taps = sorted(k for k, weight in recipe["mix"].items() if weight and k not in NO_TAP_MIX)
    if recipe["noTap"] and taps:
        _fail(where, "mix", "a recipe with noTap true may only weigh %s; remove %s."
              % (" and ".join(NO_TAP_MIX), ", ".join(taps)))
    return recipe


def _shown(path):
    """The path for a message: escaped when it holds a NUL (so no raw NUL reaches a terminal or a log)."""
    return repr(str(path)) if "\0" in str(path) else path


def _read(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Refused("%s: no recipe file there. Built-in recipes: %s." % (path, ", ".join(BUILT_IN)))
    except (OSError, ValueError) as err:  # UnicodeDecodeError is a ValueError; so is a NUL in the path
        raise Refused("%s: cannot read the recipe (%s)." % (_shown(path), err))
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as err:  # a file nested too deep is a RecursionError
        raise Refused("%s: the recipe is not valid JSON (%s)." % (path, err))
    return check_recipe(data, str(path))


def load_recipe(name_or_path, folder=RECIPES) -> dict:
    """A name like `taps` is `<folder>/taps.json`; anything else is a path."""
    text = str(name_or_path)
    if folder is not None and NAME.fullmatch(text):
        path = Path(folder) / (text + ".json")
    else:
        path = Path(text)
    recipe = _read(path)
    recipe.setdefault("name", path.stem)
    return recipe


def list_recipes(folder=RECIPES) -> dict:
    found, problems = [], []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            found.append(load_recipe(str(path), None))
        except Refused as err:
            problems.append({"file": path.name, "error": str(err)})
    return {"recipes": sorted(found, key=lambda r: r["name"]), "problems": problems}


def digest(recipe: dict) -> str:
    """16 hex characters over the recipe's content; the description does not count."""
    content = {k: v for k, v in recipe.items() if k != "description"}
    text = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
