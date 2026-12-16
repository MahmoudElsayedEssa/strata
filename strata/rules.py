"""What each backend class may run (FR-S3) and the one question on a real phone (FR-S14, FR-C5)."""
import json
import os
import re
from pathlib import Path
from typing import List, Tuple

from strata.errors import Refused

NOT_ALLOWED = "not run: not allowed on this backend"
ACK_FLAG = "--allow-production-backend"


def allowed(tests: list, cls: str, acknowledged: bool, skip_refused: bool) -> Tuple[list, list]:
    """Return (to_run, not_run). Only the class "test" is trusted; any other value gets production rules."""
    if cls == "test":
        return list(tests), []
    if not acknowledged:
        raise Refused(
            "The backend is %s: only no-tap recipes may run, and only with %s. "
            "Add the flag if you know where you are." % (cls, ACK_FLAG)
        )
    to_run = [t for t in tests if t.get("no_tap") is True]
    refused = [t for t in tests if t.get("no_tap") is not True]
    if not refused:
        return to_run, []
    if skip_refused and to_run:
        return to_run, [(t, NOT_ALLOWED) for t in refused]
    names = ", ".join(str(t.get("name", "?")) for t in refused)
    raise Refused(
        "Recipe with taps is not allowed on a %s backend, even with %s: %s. "
        "Remove it from the plan%s." % (
            cls, ACK_FLAG, names,
            "" if skip_refused else ", or add --skip-refused to run the others",
        )
    )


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
    temp = path.with_name(path.name + ".tmp")
    try:
        before = set(json.loads(path.read_text(encoding="utf-8"))["settings"])
    except (OSError, ValueError, KeyError, TypeError):
        before = set()
    temp.write_text(json.dumps({"serial": serial, "settings": sorted(before | set(setting_keys))}), encoding="utf-8")
    os.replace(str(temp), str(path))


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
