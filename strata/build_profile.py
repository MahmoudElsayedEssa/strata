"""Build a proposed screen catalogue from an app's source files (FR-SC2, FR-SC10).

The app repo is only read. The result goes to catalogue.proposed.json in the profile folder; a person
reviews it and copies it to catalogue.json (this module never touches that file). Without Codesoul
(step 4d) markers and remote-config flags stay empty and the notes say so.
"""
import copy
import json
import os
import re
import tempfile
from pathlib import Path
from xml.sax.saxutils import unescape

from strata import profile as profiles
from strata.errors import Refused

PROPOSED_FILE = "catalogue.proposed.json"
DEFAULT_ENDPOINT = r'@(?P<method>GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\(\s*"(?P<path>[^"]*)"'
CODE_SUFFIXES = (".kt", ".java")
SKIPPED_DIRS = ("build", "node_modules")
STRING_RE = re.compile(r'<string\s+name="(?P<name>[^"]+)"(?P<attrs>[^>]*)>(?P<text>.*?)</string>', re.S)
PAIR_RE = re.compile(r'"([^"]*)"\s*(?:to|=>|:|=)\s*"([^"]*)"')
IMPORT_RE = re.compile(r"^\s*import\s+([\w.]+)\s*$", re.M)
PACKAGE_RE = re.compile(r"^\s*package\s+([\w.]+)", re.M)
APP_SCREEN = {"id": "app", "name": "App", "open": {"kind": "app"}, "confirm": "unconfirmed",
              "keywords": ["launch"], "marker": {"ids": [], "texts": []}, "gatedBy": [],
              "blocked": {"ids": [], "texts": []}, "noCapture": False, "source": "source-files"}


def _read(path, what, notes=None):
    """The text of a file. The registry (no notes) refuses when unreadable; any other file is skipped
    with a note, so one odd file never stops the build."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as err:
        if notes is None:
            raise Refused(f"{path}: cannot read the {what} ({err}).")
        notes.append(f"Skipped {path}: cannot read the {what} ({err}).")
        return None


def _line(text, offset):
    return text.count("\n", 0, offset) + 1


def _rel(path, repo):
    return path.relative_to(repo).as_posix()


def _walk(repo):
    for folder, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIPPED_DIRS)
        for name in sorted(files):
            yield Path(folder) / name


def _identifier_words(text):
    """'AddCard' and 'add_card' both give 'add card' (lower case), so a word is found at its start."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text).replace("_", " ")
    return spaced.casefold()


def _has_word(text, word):
    """A word of Latin letters matches at the start of a word in the text; any other script, anywhere."""
    word = word.casefold()
    if word.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(word), text.casefold()) is not None
    return word in text.casefold()


def _first_word(text, words):
    return next((w for w in words if _has_word(text, w)), None)


def _registry(profile, repo):
    source = profile.get("source") or {}
    missing = [f"source.{k}" for k in ("registry_file", "registry_pattern") if k not in source]
    if missing:
        raise Refused(f"{profile['_file']}: {' and '.join(missing)} {'are' if len(missing) > 1 else 'is'} "
                      "needed to build a catalogue from source files (the registry file, and a pattern "
                      "with groups id and cls).")
    file = repo / source["registry_file"]
    if not file.is_file():
        raise Refused(f"{file}: source.registry_file is not a file in the app source folder {repo}.")
    return file, source["registry_pattern"]


def _screens(profile, repo, notes):
    file, pattern = _registry(profile, repo)
    text = _read(file, "registry file")
    imports = {fqn.rsplit(".", 1)[1]: fqn for fqn in IMPORT_RE.findall(text)}
    package = (PACKAGE_RE.search(text) or [None, ""])[1]
    template = profile["open"]["deeplink_template"]
    screens, dropped, seen, guessed = [copy.deepcopy(APP_SCREEN)], [], {"app": "app"}, []
    for match in re.finditer(pattern, text):
        ident = match.group("id")
        where = f"{_rel(file, repo)}:{_line(text, match.start())}"
        if not ident or not match.group("cls"):
            notes.append(f"Skipped the registry entry at {where}"
                         f"{f' ({ident})' if ident else ''}: the pattern gave no "
                         f"{'id' if not ident else 'cls'}.")
            continue
        if ident.casefold() in seen:
            dropped.append(ident)
            notes.append(f"Dropped duplicate screen id \"{ident}\" at {where}: same as \"{seen[ident.casefold()]}\" "
                         "apart from letter case (the app looks screens up without case).")
            continue
        seen[ident.casefold()] = ident
        cls = match.group("cls")
        if "." not in cls:
            if cls in imports:
                cls = imports[cls]
            else:
                guessed.append(ident)
                cls = f"{package}.{cls}" if package else cls
        groups = match.groupdict()
        opening = ({"kind": "deeplink", "url": template.replace("{id}", ident)} if template
                   else {"kind": "activity", "activity": cls})
        extras = dict(PAIR_RE.findall(groups.get("extras") or ""))
        if extras:
            opening["extras"] = extras
        screens.append({"id": ident, "name": groups.get("name") or ident, "open": opening,
                        "expectedActivity": cls, "confirm": "activity", "keywords": [],
                        "marker": {"ids": [], "texts": []}, "gatedBy": [],
                        "blocked": {"ids": [], "texts": []}, "noCapture": False,
                        "source": "source-files", "evidence": where})
    if len(screens) == 1:
        raise Refused(f"{profile['_file']}: source.registry_pattern: found no screens in {file}. "
                      "Check the pattern against the file (groups id and cls).")
    shared = {}
    for screen in screens[1:]:
        shared.setdefault(screen["expectedActivity"], []).append(screen)
    for activity, group in shared.items():
        if len(group) > 1:
            for screen in group:
                screen["confirm"] = "unconfirmed"
            notes.append(f"Screens {', '.join(s['id'] for s in group)} share {activity}: the activity alone "
                         "proves nothing, so they stay unconfirmed until a person adds a marker.")
    if guessed:
        notes.append(f"No import found for the class of {', '.join(guessed)}: assumed the registry's own package.")
    return screens, dropped


def _language(folder_name):
    if folder_name == "values":
        return "en"
    if folder_name == "values-ar" or folder_name.startswith("values-ar-"):
        return "ar"
    return None


def _strings(repo, notes):
    """(language, name, text, evidence) for every translatable string in the XML files of values/ and values-ar*/."""
    for path in _walk(repo):
        lang = _language(path.parent.name)
        if not path.name.endswith(".xml") or lang is None:
            continue
        text = _read(path, "strings file", notes)
        if text is None:
            continue
        for match in STRING_RE.finditer(text):
            if 'translatable="false"' in match.group("attrs"):
                continue
            value = re.sub(r"<[^>]+>", "", match.group("text"))
            value = unescape(value, {"&apos;": "'", "&quot;": '"'}).replace("\\'", "'").replace('\\"', '"')
            yield lang, match.group("name"), value.strip(), f"{_rel(path, repo)}:{_line(text, match.start())}"


def _text_findings(repo, source, screens, notes):
    blocked, candidates = [], []
    words = source.get("blocked_words") or {}
    capture = source.get("no_capture_words") or []
    if not (words.get("en") or words.get("ar")):
        notes.append("The profile lists no source.blocked_words: no blocked texts were looked for.")
    for lang, name, value, where in _strings(repo, notes):
        if _first_word(value, words.get(lang, [])):
            blocked.append({"lang": lang, "name": name, "text": value, "evidence": where})
        word = _first_word(_identifier_words(name) + " " + value, capture)
        if word:
            candidates.append({"kind": "string", "id": name, "lang": lang, "word": word, "text": value,
                               "evidence": where})
    for screen in screens[1:]:
        label = " ".join(_identifier_words(t) for t in (screen["id"], screen["name"],
                                                         screen["expectedActivity"].rsplit(".", 1)[-1]))
        word = _first_word(label, capture)
        if word:
            candidates.append({"kind": "screen", "id": screen["id"], "word": word,
                               "evidence": screen["evidence"]})
    if blocked:
        notes.append("blockedTexts are only listed: nothing applies them. Copy the ones you want into the "
                     "blocked.texts of the right screens by hand.")
    if not capture:
        notes.append("The profile lists no source.no_capture_words: no no-capture candidates were looked for.")
    if candidates:
        notes.append("noCaptureCandidates are only listed: nothing is applied. A person decides which "
                     "screens go into the profile's no_capture_screens (FR-S12).")
    return blocked, candidates


def _endpoints(repo, source, notes):
    pattern = re.compile(source.get("endpoint_pattern") or DEFAULT_ENDPOINT)
    found = {}
    for path in _walk(repo):
        if not path.name.endswith(CODE_SUFFIXES):
            continue
        text = _read(path, "source file", notes)
        if text is None:
            continue
        for match in pattern.finditer(text):
            where = f"{_rel(path, repo)}:{_line(text, match.start())}"
            route, method = match.group("path"), match.group("method")
            if route is None or not method:
                notes.append(f"Skipped the endpoint at {where}: the pattern gave no "
                             f"{'path' if route is None else 'method'}.")
                continue
            route = route if route.startswith("/") else "/" + route
            found.setdefault((method.upper(), route), where)
    return [{"method": m, "path": p, "evidence": e} for (m, p), e in found.items()]


def build(profile, repo):
    """The proposed catalogue as a dict. Reads the repo, writes nothing."""
    repo = Path(repo)
    if not repo.is_dir():
        raise Refused(f"{repo}: the app source folder does not exist or is not a folder.")
    notes = ["Built from source files only: no Codesoul answers, so marker ids and texts and the "
             "remote-config flags (gatedBy) are empty. Review before copying to catalogue.json."]
    screens, dropped = _screens(profile, repo, notes)
    source = profile.get("source") or {}
    blocked, candidates = _text_findings(repo, source, screens, notes)
    endpoints = _endpoints(repo, source, notes)
    if not endpoints:
        notes.append("No endpoints were found in the source files.")
    return {"schema": profiles.SCHEMA, "screens": screens, "duplicatesDropped": dropped,
            "blockedTexts": blocked, "noCaptureCandidates": candidates, "endpoints": endpoints,
            "notes": notes}


def _same_file(path, other):
    try:
        return os.path.samefile(path, other)
    except OSError:
        return False


def write_proposed(profile, repo):
    """Build and write catalogue.proposed.json in the profile folder; returns its path."""
    folder = Path(profile["_folder"]).resolve()
    root = Path(repo).resolve()
    if any(_same_file(parent, root) for parent in (folder, *folder.parents)):
        raise Refused(f"{folder}: the profile folder is inside the app repo {root}; Strata never writes "
                      "into the app repo. Keep the profile outside it.")
    proposal = build(profile, repo)
    target = folder / PROPOSED_FILE
    fd, temp = tempfile.mkstemp(dir=str(folder), prefix=".proposed-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(proposal, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temp, target)
    except OSError as err:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise Refused(f"{target}: cannot write the proposed catalogue ({err}).")
    return target
