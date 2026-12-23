"""Findings a person marked as known, so that new ones stand out: `known.json` beside the runs (docs/future.md, stage 2).

A finding is the same one in every run by its kind and signature (`history.finding_key`), so moving its line changes nothing.
"""
import datetime
import hashlib
import json
from pathlib import Path

from strata import SCHEMA
from strata.errors import Refused
from strata.files import make_private_folder, write_private
from strata.history import finding_key

FILE = "known.json"
NOTE_MAX = 200


def short(key) -> str:
    """The name of a known finding in the list, and what `--forget` takes."""
    return "K-" + hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:8]


def _read(root):
    path = Path(root) / FILE
    try:
        known = json.loads(path.read_text(encoding="utf-8"))["known"]
        return {key: entry for key, entry in known.items() if isinstance(entry, dict)}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        raise Refused("%s cannot be read (%s). Fix it or move it away; Strata does not replace what you wrote." % (path, type(error).__name__))


def load(root):
    """`{finding key: {kind, signature, note, since, runId}}`"""
    return _read(root)


def load_or_nothing(root):
    """As `load`; a file that cannot be read marks nothing: a crash is then shown, never hidden."""
    try:
        return _read(root)
    except Refused:
        return {}


def mark(root, finding, note, run_id, today=None):
    """Remember this finding; its key. A second time only the note changes."""
    known, key = _read(root), finding_key(finding)
    before = known.get(key) or {}
    known[key] = {"kind": finding.get("kind"), "signature": finding.get("signature"),
                  "note": " ".join(note.split())[:NOTE_MAX] if note is not None else before.get("note") or "",
                  "since": before.get("since") or (today or datetime.date.today()).isoformat(), "runId": before.get("runId") or run_id}
    _write(root, known)
    return key


def forget(root, key):
    known = _read(root)
    if key not in known:
        raise Refused("That finding is not marked as known. `strata known` lists the ones that are.")
    del known[key]
    _write(root, known)


def _write(root, known):
    make_private_folder(str(root))
    write_private(Path(root) / FILE, json.dumps({"schema": SCHEMA, "known": known}, indent=1, ensure_ascii=False))
