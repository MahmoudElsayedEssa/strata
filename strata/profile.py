"""The per-app profile and its screen catalogue (FR-SC1, FR-SC6, NFR-10).

Every problem raises Refused naming the file and the key. Nothing here knows an app.
"""
import copy
import difflib
import json
import re
import unicodedata
from pathlib import Path

from strata import SCHEMA
from strata import redact
from strata.errors import Refused

PROFILES = Path(__file__).resolve().parent.parent / "profiles"
PROFILE_FILE = "profile.json"
CATALOGUE_FILE = "catalogue.json"
DEFAULT_FAILED = r"^<-- HTTP FAILED: (?P<error>.+)$"

KEYS = (
    "schema", "name", "packages", "launcher_activity", "hosts", "http_patterns", "http_tags",
    "redact_patterns", "no_capture_screens", "login_activities", "blocked_screens",
    "safe_buttons", "safe_web_views", "app_frame_prefixes", "open", "snapshot", "hot_battery_c", "codesoul", "source",
)
REQUIRED = ("packages", "hosts")
HOST_KINDS = ("production", "test", "neutral")
HTTP_GROUPS = {"request": ("method", "url"), "response": ("status", "url"), "failed": ("error",)}
SOURCE_GROUPS = {"registry_pattern": ("id", "cls"), "endpoint_pattern": ("method", "path")}
LIST_KEYS = ("redact_patterns", "no_capture_screens", "login_activities", "blocked_screens", "app_frame_prefixes",
             "safe_buttons", "safe_web_views")

ENTRY_KEYS = ("id", "name", "open", "expectedActivity", "confirm", "keywords", "marker", "gatedBy",
              "blocked", "noCapture", "alsoActivities", "source", "evidence")
OPEN_KINDS = ("app", "deeplink", "activity")
CONFIRMS = ("activity", "marker", "unconfirmed")
SOURCES = ("codesoul", "source-files", "person")


# What Android takes as a name; all of these reach a shell on the device.
_PACKAGE = re.compile(r"[A-Za-z]\w*(\.[A-Za-z]\w*)+", re.ASCII)
_CLASS = re.compile(r"\.?[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*", re.ASCII)


def _fail(where, key, problem):
    raise Refused(f"{where}: {key}: {problem}")


def _closest(key, known):
    near = difflib.get_close_matches(key, known, n=1, cutoff=0.6)
    return f" Did you mean \"{near[0]}\"?" if near else f" Known keys: {', '.join(known)}."


def _check_unknown(data, known, where, prefix=""):
    for key in data:
        if key not in known:
            _fail(where, prefix + str(key), "unknown key." + _closest(str(key), known))


def _text_list(value, where, key, allow_empty=True):
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        _fail(where, key, "must be a list of non-empty texts.")
    if not value and not allow_empty:
        _fail(where, key, "must not be empty.")
    return list(value)


def _compile(pattern, where, key, groups=()):
    if not isinstance(pattern, str):
        _fail(where, key, "must be a regular expression text.")
    try:
        compiled = re.compile(pattern)
    except re.error as err:
        _fail(where, key, f"is not a valid regular expression ({err}).")
    for group in groups:
        if group not in compiled.groupindex:
            _fail(where, key, f"needs a named group (?P<{group}>...).")
    return pattern


def _shown(path):
    """The path for a message: escaped when it holds a NUL (so no raw NUL reaches a terminal or a log)."""
    return repr(str(path)) if "\0" in str(path) else path


def _read_json(path, what):
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as err:  # UnicodeDecodeError is a ValueError; so is a NUL in the path
        raise Refused(f"{_shown(path)}: cannot read the {what} ({err}).")
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as err:  # a file nested too deep is a RecursionError
        raise Refused(f"{path}: the {what} is not valid JSON ({err}).")


def available_profiles(root=None):
    root = Path(root) if root else PROFILES
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if (p / PROFILE_FILE).is_file())


def default_profile_name():
    """The one shipped profile, or a refusal asking the person to choose."""
    names = available_profiles()
    if len(names) == 1:
        return names[0]
    raise Refused("Name a profile with --profile <name or folder>. "
                  + (f"Available: {', '.join(names)}." if names else "No profile is installed."))


def _locate(name_or_path):
    text = str(name_or_path)
    bare = not any(sep in text for sep in ("/", "\\", ":")) and not text.endswith(".json") and text not in (".", "..")
    if bare:
        folder = PROFILES / text
        if not (folder / PROFILE_FILE).is_file():
            names = available_profiles()
            raise Refused(f"No profile named \"{text}\" in {PROFILES}. "
                          f"Available: {', '.join(names) if names else 'none'}. "
                          "Or give the path of a profile folder.")
        return folder / PROFILE_FILE
    path = Path(text)
    file = path / PROFILE_FILE if path.is_dir() else path
    if not file.is_file():
        raise Refused(f"{_shown(file)}: no profile file there. Give a profile folder or a profile.json.")
    return file


def _open_block(value, where):
    if not isinstance(value, dict):
        _fail(where, "open", "must be an object.")
    _check_unknown(value, ("entry_activity", "deeplink_template"), where, "open.")
    entry = value.get("entry_activity")
    template = value.get("deeplink_template")
    if entry is not None and (not isinstance(entry, str) or not _CLASS.fullmatch(entry)):
        _fail(where, "open.entry_activity", "must be an activity class name.")
    if template is not None and (not isinstance(template, str) or "{id}" not in template):
        _fail(where, "open.deeplink_template", "must be a text holding {id}.")
    return {"entry_activity": entry, "deeplink_template": template}


def _hosts_block(value, where):
    if not isinstance(value, dict):
        _fail(where, "hosts", "must be an object with production, test and neutral lists.")
    _check_unknown(value, HOST_KINDS, where, "hosts.")
    return {kind: _text_list(value.get(kind, []), where, f"hosts.{kind}") for kind in HOST_KINDS}


def _http_block(value, where):
    if not isinstance(value, dict):
        _fail(where, "http_patterns", "must be an object.")
    _check_unknown(value, tuple(HTTP_GROUPS), where, "http_patterns.")
    out = dict(redact.DEFAULT_HTTP_PATTERNS)
    out["failed"] = DEFAULT_FAILED
    out.update(value)
    for key, groups in HTTP_GROUPS.items():
        _compile(out[key], where, "http_patterns." + key, groups)
    return out


def _launcher(value, packages, where):
    if value is None:
        return None
    package = value.split("/", 1)[0] if isinstance(value, str) and "/" in value else None
    if not package or not _CLASS.fullmatch(value.split("/", 1)[1]):
        _fail(where, "launcher_activity", f"must look like <package>/<.Class>, got {value!r}.")
    if package not in packages:
        _fail(where, "launcher_activity",
              f"{value} belongs to {package}, which is not one of the profile's packages ({', '.join(packages)}).")
    if "leakcanary" in value.lower():
        _fail(where, "launcher_activity", f"{value} is LeakCanary's launcher; name the app's own launcher activity.")
    return value


def _source_block(value, where):
    if value is None:
        return None
    if not isinstance(value, dict):
        _fail(where, "source", "must be an object.")
    _check_unknown(value, ("registry_file", "registry_pattern", "endpoint_pattern", "blocked_words",
                           "no_capture_words"), where, "source.")
    out = dict(value)
    if "registry_file" in out and not (isinstance(out["registry_file"], str) and out["registry_file"]):
        _fail(where, "source.registry_file", "must be a file path text.")
    for key, groups in SOURCE_GROUPS.items():
        if key in out:
            _compile(out[key], where, "source." + key, groups)
    if "blocked_words" in out:
        words = out["blocked_words"]
        if not isinstance(words, dict):
            _fail(where, "source.blocked_words", "must be an object with en and ar lists.")
        _check_unknown(words, ("en", "ar"), where, "source.blocked_words.")
        out["blocked_words"] = {k: _text_list(words.get(k, []), where, f"source.blocked_words.{k}")
                                for k in ("en", "ar")}
    if "no_capture_words" in out:
        out["no_capture_words"] = _text_list(out["no_capture_words"], where, "source.no_capture_words")
    return out


def _codesoul_block(value, where):
    if value is None:
        return None
    if not isinstance(value, dict):
        _fail(where, "codesoul", "must be an object with rules and branch.")
    _check_unknown(value, ("rules", "branch"), where, "codesoul.")
    for key in ("rules", "branch"):
        if not (isinstance(value.get(key), str) and value[key]):
            _fail(where, "codesoul." + key, "is needed and must be a text.")
    rules = value["rules"]
    if rules == ".." or any(sep in rules for sep in ("/", "\\", ":")):
        _fail(where, "codesoul.rules", "must be a file name inside the profile folder, "
              "without a folder, \"..\" or a drive.")
    return {"rules": value["rules"], "branch": value["branch"]}


def load_profile(name_or_path):
    """A name is looked up in profiles/ beside the package; a path (folder or file) is used as is."""
    file = _locate(name_or_path)
    where = str(file)
    data = _read_json(file, "profile")
    if not isinstance(data, dict):
        raise Refused(f"{where}: the profile must be a JSON object.")
    _check_unknown(data, KEYS, where)
    for key in REQUIRED:
        if key not in data:
            _fail(where, key, "is missing and needed.")
    if data.get("schema", SCHEMA) != SCHEMA:
        _fail(where, "schema", f"must be \"{SCHEMA}\".")

    packages = _text_list(data["packages"], where, "packages", allow_empty=False)
    for package in packages:
        if not _PACKAGE.fullmatch(package):
            _fail(where, "packages", f"{package!r} is not a package name.")
    http_tags = _text_list(data.get("http_tags", list(redact.HTTP_TAGS)), where, "http_tags", allow_empty=False)
    lists = {key: _text_list(data.get(key, []), where, key) for key in LIST_KEYS}
    for i, pattern in enumerate(lists["redact_patterns"]):
        _compile(pattern, where, f"redact_patterns[{i}]")
    snapshot = data.get("snapshot")
    if snapshot is not None and not (isinstance(snapshot, str) and snapshot):
        _fail(where, "snapshot", "must be a snapshot name or null.")
    battery = data.get("hot_battery_c", 40)
    if isinstance(battery, bool) or not isinstance(battery, (int, float)):
        _fail(where, "hot_battery_c", "must be a number of degrees Celsius.")
    name = data.get("name", file.resolve().parent.name)
    if not (isinstance(name, str) and name):
        _fail(where, "name", "must be a text.")

    profile = {
        "schema": SCHEMA,
        "name": name,
        "packages": packages,
        "launcher_activity": _launcher(data.get("launcher_activity"), packages, where),
        "hosts": _hosts_block(data["hosts"], where),
        "http_patterns": _http_block(data.get("http_patterns", {}), where),
        "http_tags": http_tags,
        "open": _open_block(data.get("open", {}), where),
        "snapshot": snapshot,
        "hot_battery_c": battery,
        "codesoul": _codesoul_block(data.get("codesoul"), where),
        "source": _source_block(data.get("source"), where),
        "_file": str(file),
        "_folder": str(file.parent),
    }
    profile.update(lists)
    return profile


def _entry_list(entry, key, where, ident, shape):
    value = entry.get(key, shape)
    if not isinstance(value, dict) or set(value) - {"ids", "texts"}:
        _fail(where, f"{ident}.{key}", "must be an object with ids and texts lists.")
    return {k: _text_list(value.get(k, []), where, f"{ident}.{key}.{k}") for k in ("ids", "texts")}


def _check_entry(raw, index, where, links):
    if not isinstance(raw, dict):
        _fail(where, f"screens[{index}]", "must be an object.")
    ident = raw.get("id") if isinstance(raw.get("id"), str) and raw.get("id") else f"screens[{index}]"
    _check_unknown(raw, ENTRY_KEYS, where, f"{ident}.")
    if ident.startswith("screens["):
        _fail(where, f"{ident}.id", "is missing or empty.")
    entry = copy.deepcopy(raw)
    entry.setdefault("name", ident)
    if not isinstance(entry["name"], str):
        _fail(where, f"{ident}.name", "must be a text.")
    opening = entry.get("open")
    if not isinstance(opening, dict) or opening.get("kind") not in OPEN_KINDS:
        _fail(where, f"{ident}.open.kind", f"must be one of {', '.join(OPEN_KINDS)}.")
    if opening["kind"] == "activity" and not (isinstance(opening.get("activity"), str) and _CLASS.fullmatch(opening["activity"])):
        _fail(where, f"{ident}.open.activity", "must be an activity class name when open.kind is \"activity\".")
    if opening["kind"] == "deeplink" and not links.get("entry_activity"):
        _fail(where, f"{ident}.open", "a deeplink needs the profile's open.entry_activity, the activity it is sent to.")
    if opening["kind"] == "deeplink" and not (opening.get("url") or links.get("deeplink_template")):
        _fail(where, f"{ident}.open.url", "is needed when the profile has no open.deeplink_template.")
    _check_unknown(opening, ("kind", "url", "activity", "extras"), where, f"{ident}.open.")
    if "url" in opening and not isinstance(opening["url"], str):
        _fail(where, f"{ident}.open.url", "must be a text.")
    extras = opening.get("extras", {})
    if not isinstance(extras, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in extras.items()):
        _fail(where, f"{ident}.open.extras", "must map names to texts.")
    if opening["kind"] != "app" and not (isinstance(entry.get("expectedActivity"), str) and entry["expectedActivity"]):
        _fail(where, f"{ident}.expectedActivity", "is needed for a screen that is not \"app\".")
    entry["keywords"] = _text_list(entry.get("keywords", []), where, f"{ident}.keywords")
    entry["alsoActivities"] = _text_list(entry.get("alsoActivities", []), where, f"{ident}.alsoActivities")
    entry["marker"] = _entry_list(entry, "marker", where, ident, {})
    entry["blocked"] = _entry_list(entry, "blocked", where, ident, {})
    gates = entry.get("gatedBy", [])
    if not isinstance(gates, list) or not all(isinstance(g, dict) and isinstance(g.get("flag"), str)
                                              and isinstance(g.get("default"), bool) for g in gates):
        _fail(where, f"{ident}.gatedBy", "must be a list of {flag, default}, default true or false.")
    for gate in gates:
        _check_unknown(gate, ("flag", "default"), where, f"{ident}.gatedBy.")
    entry["gatedBy"] = gates
    if not isinstance(entry.get("noCapture", False), bool):
        _fail(where, f"{ident}.noCapture", "must be true or false.")
    entry["noCapture"] = entry.get("noCapture", False)
    confirm = entry.get("confirm", "unconfirmed")
    if confirm not in CONFIRMS:
        _fail(where, f"{ident}.confirm", f"must be one of {', '.join(CONFIRMS)}.")
    if confirm == "marker" and not (entry["marker"]["ids"] or entry["marker"]["texts"]):
        _fail(where, f"{ident}.marker", "needs ids or texts when confirm is \"marker\".")
    entry["confirm"] = confirm
    if "source" in entry and entry["source"] not in SOURCES:
        _fail(where, f"{ident}.source", f"must be one of {', '.join(SOURCES)}.")
    return entry


def load_catalogue(profile):
    """The reviewed screens of a profile (catalogue.json next to profile.json)."""
    file = Path(profile["_folder"]) / CATALOGUE_FILE
    where = str(file)
    data = _read_json(file, "catalogue")
    if data is None:
        raise Refused(f"{where}: there is no screen catalogue. Build one with "
                      f"`strata profile build {profile['name']} --repo <app source folder>`, "
                      "review catalogue.proposed.json and copy it to catalogue.json.")
    if not isinstance(data, dict) or not isinstance(data.get("screens"), list):
        raise Refused(f"{where}: screens: the catalogue must be an object with a screens list. "
                      "Rebuild it with `strata profile build`.")
    if data.get("schema", SCHEMA) != SCHEMA:
        _fail(where, "schema", f"must be \"{SCHEMA}\".")
    screens, seen = [], {}
    for index, raw in enumerate(data["screens"]):
        entry = _check_entry(raw, index, where, profile.get("open") or {})
        folded = entry["id"].casefold()
        if folded in seen:
            _fail(where, entry["id"], f"has the same id as \"{seen[folded]}\" apart from letter case "
                  "(the app looks screens up without case); keep one.")
        seen[folded] = entry["id"]
        screens.append(entry)
    return screens


def _fold(text):
    return unicodedata.normalize("NFC", str(text)).casefold()


def search(screens, text):
    """Screens whose id, name or a keyword holds the text (any letter case, Arabic included)."""
    needle = _fold(text or "").strip()
    if not needle:
        return list(screens)
    return [s for s in screens
            if any(needle in _fold(field) for field in [s["id"], s.get("name", "")] + list(s.get("keywords", [])))]
