"""What each backend class may run (FR-S3) and the one question on a real phone (FR-S14, FR-C5)."""
import json
import re
from pathlib import Path
from typing import List, Tuple

from strata.errors import Refused
from strata.files import write_private

NOT_ALLOWED = "not run: not allowed on this backend"
ACK_FLAG = "--allow-production-backend"
TAPS_FLAG = "--allow-production-taps"
NO_TYPING = "not run: typing is not allowed on this backend"
RANDOM_TAPS = "not run: taps at random points are not allowed on this backend"
TAPS_KEYS = ("blocked_screens", "login_activities")


def _has_name(value) -> bool:
    return isinstance(value, list) and any(isinstance(v, str) and v.strip() for v in value)


def taps_missing(profile) -> list:
    """The profile keys that are empty or absent and that tap tests on production need (FR-S9)."""
    data = profile if isinstance(profile, dict) else {}
    return [key for key in TAPS_KEYS if not _has_name(data.get(key))]


def allowed(tests: list, cls: str, acknowledged: bool, skip_refused: bool, taps: bool = False,
            profile=None, why: str = "") -> Tuple[list, list]:
    """Return (to_run, not_run). Only the class "test" is trusted; any other value gets production rules. `why` is how the
    class was found: a person who reads the refusal may only have to add a host to the profile."""
    if cls == "test":
        return list(tests), []
    if acknowledged is not True:
        raise Refused(
            "The backend is %s%s: nothing may run without %s; recipes with taps also need %s. "
            "Add the flag if you know where you are." % (cls, " (%s)" % why.strip().rstrip(".") if why else "", ACK_FLAG, TAPS_FLAG)
        )
    to_run, not_run, typing, no_taps, random_taps = [], [], [], [], []
    for t in tests:
        if t.get("types") is True:
            typing.append(t)
            not_run.append((t, NO_TYPING))
        elif t.get("no_tap") is True or (taps is True and t.get("aimed") is True):
            to_run.append(t)
        elif taps is True:  # nobody looks where they land: no skip word, price or web view keeps them away
            random_taps.append(t)
            not_run.append((t, RANDOM_TAPS))
        else:
            no_taps.append(t)
            not_run.append((t, NOT_ALLOWED))
    if taps is True and any(t.get("no_tap") is not True for t in to_run):
        missing = taps_missing(profile)
        if missing:
            raise Refused(
                "Taps on a %s backend need the app profile to list %s; they are empty or missing. "
                "Fill them in, or run without %s." % (cls, " and ".join(missing), TAPS_FLAG)
            )
    if not not_run:
        return to_run, []
    if skip_refused and to_run:
        return to_run, not_run
    parts = []
    if no_taps:
        parts.append("Recipe with taps is not allowed on a %s backend without %s (and %s): %s." % (
            cls, TAPS_FLAG, ACK_FLAG, ", ".join(str(t.get("name", "?")) for t in no_taps)))
    if random_taps:
        parts.append("Taps at random points are never allowed on a %s backend, because nothing keeps them off a Pay button: %s. "
                     "Use a recipe with \"aim\": \"elements\"." % (cls, ", ".join(str(t.get("name", "?")) for t in random_taps)))
    if typing:
        parts.append("Recipe with typing is not allowed on a %s backend: %s." % (
            cls, ", ".join(str(t.get("name", "?")) for t in typing)))
    raise Refused("%s Remove %s from the plan%s." % (
        " ".join(parts), "them" if len(no_taps) + len(typing) + len(random_taps) > 1 else "it",
        "" if skip_refused else ", or add --skip-refused to run the others"))


def _consent_file(serial: str, folder) -> Path:
    return Path(folder) / ("consent-%s.json" % re.sub(r"[^A-Za-z0-9._-]", "_", serial))


def consent_needed(serial: str, is_emulator: bool, folder, setting_keys=()) -> bool:
    """True on a real phone unless a person agreed to at least these settings."""
    if is_emulator:
        return False
    try:
        data = json.loads(_consent_file(serial, folder).read_text(encoding="utf-8"))
        agreed = set(data["settings"])
    except (OSError, ValueError, KeyError, TypeError):
        return True
    return not set(setting_keys) <= agreed


def record_consent(serial: str, folder, setting_keys=()) -> None:
    path = _consent_file(serial, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        before = set(json.loads(path.read_text(encoding="utf-8"))["settings"])
    except (OSError, ValueError, KeyError, TypeError):
        before = set()
    write_private(path, json.dumps({"serial": serial, "settings": sorted(before | set(setting_keys))}))


def consent_question(setting_keys: List[str]) -> str:
    return (
        "Strata will change these settings on this phone and put them back afterwards: %s. "
        "Continue? [y/N] " % ", ".join(setting_keys)
    )


def ensure_consent(serial: str, is_emulator: bool, folder, setting_keys: List[str], yes: bool,
                   interactive: bool, json_mode: bool, ask=None) -> None:
    """Ask once per real phone and list of settings. Never ask under --json, --yes or without a terminal (FR-C5).
    --yes lets this run go ahead but records nothing: only a person answering yes in a terminal is remembered."""
    if not consent_needed(serial, is_emulator, folder, setting_keys):
        return
    if yes:
        return  # --yes covers this run only; it is never remembered
    if json_mode or not interactive:
        raise Refused(
            "This is a real phone and Strata has not asked you about it yet. "
            "Run it from a terminal to be asked, or pass --yes if you agree to these changes for this run. "
            "Settings it will change: %s." % ", ".join(setting_keys)
        )
    answer = (ask or input)(consent_question(setting_keys))
    if str(answer).strip().lower() not in ("y", "yes"):
        raise Refused("Not confirmed for this phone. Nothing was changed.")
    record_consent(serial, folder, setting_keys)
