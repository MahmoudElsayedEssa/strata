"""Plans: the grid of screens and recipes, plan files, checks, the estimate and the dry run (FR-C2, C3, C8, R8, U6)."""
import copy
import difflib
import json
import math
import os
import random
import re
import tempfile
from pathlib import Path

from strata import captures, profile as profiles, recipes, rules
from strata.errors import Refused

OPEN_S = 6.0
BOUNDARY_S = 2.5
FORMULA = "events × pace + bursts × boundary + open"
SEED_LIMIT = 2 ** 31
MAX_SEED = 2 ** 53 - 1  # the page reads results.json with JavaScript numbers
PLAN_KEYS = ("schema", "name", "seed", "maxMinutes", "tests")
TEST_KEYS = ("screen", "recipe", "events", "seed", "maxMinutes")
MAX_EVENTS = recipes.MAX_EVENTS
SCHEMA = "strata/1"
INLINE_NAME = "custom"


def _whole(value, low=0):
    return isinstance(value, int) and not isinstance(value, bool) and value >= low


def _seed_ok(value):
    return _whole(value) and value <= MAX_SEED


def _seed(value, where):
    if not _seed_ok(value):
        raise Refused("%s: the seed must be a whole number from 0 to %d." % (where, MAX_SEED))
    return value


def _events_ok(value):
    return _whole(value, 1) and value <= MAX_EVENTS


def _events(value, where):
    if not _events_ok(value):
        raise Refused("%s: events must be a whole number from 1 to %d." % (where, MAX_EVENTS))
    return value


def _screen(catalogue, screen_id, where):
    for entry in catalogue:
        if entry["id"] == screen_id:
            return entry
    text = str(screen_id)
    close = [e["id"] for e in profiles.search(catalogue, text)][:3]
    close = close or difflib.get_close_matches(text, [e["id"] for e in catalogue], n=3, cutoff=0.5)
    hint = "Close: %s." % ", ".join(close) if close else "Screens: %s." % ", ".join(e["id"] for e in catalogue)
    raise Refused('%s: no screen "%s" in the catalogue. %s' % (where, text, hint))


def _draw(rng):
    return (rng or random.SystemRandom()).randrange(SEED_LIMIT)


def _test(n, screen, recipe, events, seed):
    return {"id": "t%d" % n, "n": n, "screen": screen, "recipe": recipe, "seed": seed, "events": events}


def grid(catalogue, screen_ids, recipe_names, events=None, seed=None, rng=None, recipe_folder=recipes.RECIPES) -> list:
    """One test per (screen, recipe), screen-major; `seed` goes to every test, else each draws its own."""
    if events is not None:
        _events(events, "--events")
    if seed is not None:
        _seed(seed, "--seed")
    loaded = [recipes.load_recipe(name, recipe_folder) for name in recipe_names]
    tests = []
    for screen_id in screen_ids:
        entry = _screen(catalogue, screen_id, "--screens")
        for recipe in loaded:
            copied = json.loads(json.dumps(recipe))
            tests.append(_test(len(tests) + 1, entry, copied, events or copied["events"],
                               seed if seed is not None else _draw(rng)))
    check_tests(tests)
    return tests


def check_tests(tests) -> None:
    """The one check every source of tests goes through (FR-R8)."""
    if not isinstance(tests, list) or not tests:
        raise Refused("The plan has no tests. Give at least one screen and one recipe.")
    seen = set()
    for test in tests:
        name = test.get("id") if isinstance(test, dict) else None
        if not isinstance(name, str) or not name:
            raise Refused("A test in the plan has no id.")
        if name in seen:
            raise Refused("Two tests in the plan have the same id (%s); every test needs its own." % name)
        seen.add(name)
        if not _seed_ok(test.get("seed")):
            raise Refused("Test %s has no seed (a whole number from 0 to %d); Strata always keeps one."
                          % (name, MAX_SEED))
        if not isinstance(test.get("screen"), dict) or not isinstance(test.get("recipe"), dict):
            raise Refused("Test %s needs a screen entry and a recipe." % name)
        if not _events_ok(test.get("events")):
            raise Refused("Test %s: events must be a whole number from 1 to %d." % (name, MAX_EVENTS))


def _read_plan(path: Path):
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Refused("%s: no plan file there." % path)
    except (OSError, ValueError) as err:  # UnicodeDecodeError is a ValueError; so is a NUL in the path
        raise Refused("%s: cannot read the plan (%s)." % (recipes._shown(path), err))
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as err:  # a file nested too deep is a RecursionError
        raise Refused("%s: the plan is not valid JSON (%s)." % (path, err))


def _plan_path(name_or_path, profile) -> Path:
    text = str(name_or_path)
    if recipes.NAME.fullmatch(text):
        return Path(profile["_folder"]) / "plans" / (text + ".json")
    return Path(text)


def _check_keys(data, known, where):
    for key in data:
        if key not in known:
            raise Refused("%s: %s: unknown key.%s" % (where, key, recipes.closest(str(key), known)))


def _plan_recipe(raw, where, recipe_folder, plan_folder, cache):
    if isinstance(raw, str):
        if raw not in cache:  # a plan of many tests reads each recipe file once
            if recipes.NAME.fullmatch(raw):
                cache[raw] = recipes.load_recipe(raw, recipe_folder)
            else:
                cache[raw] = recipes.load_recipe(str(plan_folder / raw), None)
        return copy.deepcopy(cache[raw])
    if isinstance(raw, dict):
        recipe = recipes.check_recipe(raw, where)
        recipe.setdefault("name", INLINE_NAME)
        return recipe
    raise Refused("%s: recipe must be a recipe name or a recipe object." % where)


def _plan_test(n, raw, plan_seed, catalogue, rng, where, recipe_folder, plan_folder, cache):
    here = "%s: tests[%d]" % (where, n - 1)
    if not isinstance(raw, dict):
        raise Refused("%s: must be an object." % here)
    _check_keys(raw, TEST_KEYS, here)
    for key in ("screen", "recipe"):
        if key not in raw:
            raise Refused("%s: %s: is missing and needed." % (here, key))
    entry = _screen(catalogue, raw["screen"], here)
    recipe = _plan_recipe(raw["recipe"], here + ": recipe", recipe_folder, plan_folder, cache)
    if "maxMinutes" in raw:
        recipe = recipes.check_recipe({**recipe, "maxMinutes": raw["maxMinutes"]}, here)
    events = _events(raw["events"], here) if "events" in raw else recipe["events"]
    if "seed" in raw:
        seed = _seed(raw["seed"], here)
    else:
        seed = plan_seed if plan_seed is not None else _draw(rng)
    return _test(n, entry, recipe, events, seed)


def load_plan(name_or_path, profile, catalogue, rng=None, recipe_folder=recipes.RECIPES):
    """Read a plan file: `({"name", "maxMinutes"}, tests)`. A name is `profiles/<profile>/plans/<name>.json`."""
    path = _plan_path(name_or_path, profile)
    where = str(path)
    data = _read_plan(path)
    if not isinstance(data, dict):
        raise Refused("%s: the plan must be a JSON object." % where)
    _check_keys(data, PLAN_KEYS, where)
    if data.get("schema") != SCHEMA:
        raise Refused('%s: schema: must be "%s".' % (where, SCHEMA))
    name = data.get("name", path.stem)
    if not (isinstance(name, str) and name):
        raise Refused("%s: name: must be a text." % where)
    plan_seed = _seed(data["seed"], where) if "seed" in data else None
    minutes = data.get("maxMinutes")
    if "maxMinutes" in data and not recipes.minutes_ok(minutes):
        raise Refused("%s: maxMinutes: %s" % (where, recipes.MINUTES_PROBLEM))
    raw_tests = data.get("tests")
    if not isinstance(raw_tests, list) or not raw_tests:
        raise Refused("%s: tests: the plan has no tests." % where)
    cache = {}
    tests = [_plan_test(n, raw, plan_seed, catalogue, rng, where, recipe_folder, path.parent, cache)
             for n, raw in enumerate(raw_tests, 1)]
    check_tests(tests)
    return {"name": name, "maxMinutes": minutes}, tests


def _by_name(recipe):
    """The recipe's name when the built-in file of that name has the same content, else None."""
    name = recipe.get("name")
    if not (isinstance(name, str) and recipes.NAME.fullmatch(name)):
        return None
    try:
        same = recipes.digest(recipes.load_recipe(name)) == recipes.digest(recipe)
    except Refused:
        return None
    return name if same else None


def save_plan(path, name, tests, max_minutes=None) -> None:
    """Write the plan so that `load_plan` gives the same tests back (FR-U6); atomic."""
    data = {"schema": SCHEMA, "name": name}
    if max_minutes is not None:
        data["maxMinutes"] = max_minutes
    data["tests"] = [{"screen": t["screen"]["id"], "recipe": _by_name(t["recipe"]) or t["recipe"],
                      "events": t["events"], "seed": t["seed"]} for t in tests]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def _figure(value):
    value = round(value, 1)
    return int(value) if value == int(value) else value


def estimate(tests) -> dict:
    parts = []
    for test in tests:
        recipe, events = test["recipe"], test["events"]
        bursts = math.ceil(events / recipe["burst"])
        pace, boundary = events * recipe["throttleMs"] / 1000, bursts * BOUNDARY_S
        parts.append({"test": test["id"], "events": events, "paceS": _figure(pace), "bursts": bursts,
                      "boundaryS": _figure(boundary), "openS": _figure(OPEN_S),
                      "seconds": _figure(pace + boundary + OPEN_S)})
    return {"seconds": _figure(sum(p["seconds"] for p in parts)), "parts": parts,
            "formula": FORMULA, "note": "an estimate"}


def _item(test):
    recipe = test["recipe"]
    return {"name": recipe.get("name", INLINE_NAME), "no_tap": recipe.get("noTap") is True,
            "types": isinstance(recipe.get("mix"), dict) and (recipe["mix"].get("text") or 0) > 0, "test": test}


def dry_run(tests, backend_class, acknowledged, skipped, captures_off=False, taps=False, profile=None) -> dict:
    """What a run would do, without a device change. A refusal (FR-S3) is raised as in a run."""
    to_run, refused = rules.allowed([_item(t) for t in tests], backend_class, acknowledged, True,
                                   taps=taps, profile=profile)
    running = [item["test"] for item in to_run]
    usable = {name for t in running for name, chance in t["recipe"]["stressors"].items() if recipes.chance_above_zero(chance)}
    needs, seen = [], set()
    for t in running:
        name = t["recipe"].get("name", INLINE_NAME)
        if name not in seen:
            seen.add(name)
            needs.append({"name": name, "needs_captures": t["recipe"].get("capturesEveryBurst") is True})
    return {
        "tests": [{"id": t["id"], "screen": t["screen"]["id"], "recipe": t["recipe"].get("name", INLINE_NAME),
                   "events": t["events"], "seed": t["seed"]} for t in running],
        "refused": [{"test": item["test"]["id"], "recipe": item["name"], "reason": reason}
                    for item, reason in refused],
        "skipped": [{"stressor": name, "reason": reason} for name, reason in skipped if name in usable],
        "estimate": estimate(running),
        "captureNotes": captures.notes_before_run(needs, captures_off),
    }
