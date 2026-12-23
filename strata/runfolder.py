"""The run folder: where one run keeps its files, and how to find, read and write them (FR-R1, FR-K5).

`<runs>/<YYYY-MM-DD_HH-MM-SS>/` holds `events.ndjson`, `results.json`, the reports, the run's request, its pid
file (removed once the final `results.json` is written) and its stop requests. Nothing here talks to a device. Every JSON file is written whole or not at all, so a
reader (the report, `status`, the web page) never sees half a file.
"""
import json
import math
import os
import re
from pathlib import Path

from strata.errors import Refused
from strata.files import make_private_folder, write_private

EVENTS = "events.ndjson"
RESULTS = "results.json"
REPORT = "report.html"
REPORT_SHAREABLE = "report-shareable.html"
REQUEST = "request.json"
PID = "run.pid"
STOP = "stop"
LOG = "strata.log"
TESTS = "tests"
INDEX = "index.json"
DEFAULT_RUNS = "strata-runs"

MAX_STOP_LEVEL = 2
TAIL_BYTES = 64 * 1024  # of the events: far more than one event

_RUN_ID = re.compile(r"run-([0-9]{4})([0-9]{2})([0-9]{2})-([0-9]{2})([0-9]{2})([0-9]{2})(-[0-9]+)?")  # as `run_id_of` makes it
TEST_ID = re.compile(r"t[0-9]+")
_FOLDER = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})_([0-9]{2})-([0-9]{2})-([0-9]{2})(?:-([0-9]+))?")


def run_id_of(folder_name):
    """`run-YYYYMMDD-HHMMSS[-n]` for a folder name made by `new_run`, else None."""
    found = _FOLDER.fullmatch(folder_name)
    if not found:
        return None
    year, month, day, hour, minute, second, suffix = found.groups()
    return "run-%s%s%s-%s%s%s%s" % (year, month, day, hour, minute, second, "-" + suffix if suffix else "")


def _sort_key(folder_name):
    found = _FOLDER.fullmatch(folder_name)
    return found.group(0)[:19], int(found.group(7) or 1)


def new_run(root, now):
    """Make the folder of a run started at `now` (a `datetime`); returns `(run_id, folder)`.

    A second run in the same second gets `-2` on the folder and the id, a third `-3`.
    """
    root = Path(root)
    make_private_folder(root)
    stamp = now.strftime("%Y-%m-%d_%H-%M-%S")
    number = 1
    while True:
        name = stamp if number == 1 else "%s-%d" % (stamp, number)
        folder = root / name
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            number += 1
            continue
        break
    make_private_folder(folder, root=root)
    return run_id_of(name), folder


def _is_run_folder(entry):
    """A real folder: not a symlink, and (Python 3.12+) not a junction.

    Before 3.12 `os.path.isjunction` does not exist, so a Windows junction is not seen (T7-3, T7-17).
    """
    isjunction = getattr(os.path, "isjunction", None)
    return entry.is_dir(follow_symlinks=False) and not (isjunction is not None and isjunction(entry.path))


def _runs(root):
    """The names of the run folders, oldest first; what each is comes with the listing, so nothing is asked per folder."""
    try:
        with os.scandir(root) as entries:
            names = [entry.name for entry in entries if _FOLDER.fullmatch(entry.name) and _is_run_folder(entry)]
    except OSError:
        return []
    return sorted(names, key=_sort_key)


def find_run(root, ref):
    """The folder of a run named by its id, its folder name or `latest`; `Refused` when there is none."""
    root = Path(root)
    if ref == "latest":
        names = _runs(root)
        if not names:
            raise Refused("There is no run in %s yet." % root)
        return root / names[-1]
    found = _RUN_ID.fullmatch(str(ref))
    name = "%s-%s-%s_%s-%s-%s%s" % (*found.groups()[:6], found[7] or "") if found else str(ref)
    folder = root / name
    if not _FOLDER.fullmatch(name) or folder.is_symlink() or not folder.is_dir() or getattr(os.path, "isjunction", lambda _: False)(folder):
        raise Refused("There is no run %r in %s." % (ref, root))
    return folder


def _finite(value):
    """`value` with every NaN and infinity (in dict values and lists, at any depth) turned into None."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item) for item in value]
    return value


def to_json(data) -> str:
    """`data` as JSON; a figure that is not a number (NaN, infinity) is null."""
    try:
        return json.dumps(data, ensure_ascii=False, allow_nan=False)
    except ValueError:  # there is one: look for it only then
        return json.dumps(_finite(data), ensure_ascii=False, allow_nan=False)


def write_json(path, data, **how):
    """`data` as JSON in a private file, whole or not at all (`files.write_private`). A figure that is not a number is null;
    one used as a dict key raises `ValueError` before anything is written (keys are never changed)."""
    write_private(path, to_json(data), **how)


def read_json(path):
    """The JSON in `path`; `Refused` naming the file when it is missing or not JSON."""
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise Refused("Strata could not read %s: %s" % (path, error))


def read_events(folder, start=0):
    """`(events, next)`: the events from byte `start` on, and the byte to ask from next time.

    Only the new part is read, so a page that asks every second costs the same at the end of a long run. A last line
    without its newline is still being written: it waits for the next call. A line that is not a JSON object is skipped.
    """
    try:
        with open(Path(folder) / EVENTS, "rb") as handle:
            handle.seek(start)
            data = handle.read()
    except OSError:
        return [], start
    data = data[:data.rfind(b"\n") + 1]
    events = []
    for line in data.split(b"\n")[:-1]:
        try:
            event = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events, start + len(data)


def last_events(folder, kinds):
    """The events from the last one of `kinds` on, read from the end of the file; all of them when there is none."""
    try:
        size = (Path(folder) / EVENTS).stat().st_size
    except OSError:
        return []
    for start in (max(0, size - TAIL_BYTES), 0):
        events, _ = read_events(folder, start)  # a start inside a line loses that line only
        places = [i for i, event in enumerate(events) if event.get("type") in kinds]
        if places or start == 0:
            return events[places[-1]:] if places else events
    return []


def write_pid(folder, pid=None):
    """`run.pid` = `{"pid": n}`: the pid of the launched process or of the run itself (this process unless `pid` is given).

    On Windows a venv launcher can be the first and the real interpreter the second; both live as long as the run.
    """
    write_json(Path(folder) / PID, {"pid": os.getpid() if pid is None else pid})


def clear_pid(folder):
    """Remove `run.pid` once the run's final `results.json` is written: a finished run must not look alive."""
    try:
        (Path(folder) / PID).unlink()
    except OSError:  # a missing file included
        pass  # best effort: `control.status` trusts final results over the pid file


def results_final(folder):
    """True when the `results.json` on disk has a final status (not missing, unreadable or `running`)."""
    try:
        return read_json(Path(folder) / RESULTS).get("status") not in (None, "running")
    except (Refused, AttributeError):
        return False


def read_pid(folder):
    """The pid in `run.pid`, or None when the file is missing or unreadable."""
    try:
        pid = read_json(Path(folder) / PID).get("pid")
    except (Refused, AttributeError):
        return None
    return pid if isinstance(pid, int) and not isinstance(pid, bool) else None


def request_stop(folder):
    """Add one stop request (one line in `stop`); returns the level: 1 finish the burst, 2 at once."""
    descriptor = os.open(Path(folder) / STOP, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "ab") as handle:
        handle.write(b"stop\n")
    return stop_level(folder)


def stop_level(folder):
    """0 no request, 1 one, 2 two or more."""
    try:
        data = (Path(folder) / STOP).read_bytes()
    except OSError:
        return 0
    return min(data.count(b"\n"), MAX_STOP_LEVEL)


def evidence_path(folder, test, name):
    """The absolute path of an evidence file, or None when anything could leave `tests/<test>` of the run.

    Neither `tests` nor `tests/<test>` may be a link, and the file's own resolved path must stay under `tests/<test>`."""
    if not isinstance(test, str) or not TEST_ID.fullmatch(test) or not isinstance(name, str):
        return None
    parts = name.replace("\\", "/").split("/")
    if any(part in ("", ".", "..") or ":" in part for part in parts):
        return None
    try:
        tests = Path(folder).resolve() / TESTS
        base = tests / test
        if os.path.islink(str(tests)) or os.path.islink(str(base)):
            return None
        path = base.joinpath(*parts).resolve()  # a link loop or a NUL byte raises here
        path.relative_to(base)
    except (OSError, ValueError, RuntimeError):
        return None
    return str(path)
