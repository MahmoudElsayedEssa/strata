"""The run folder: where one run keeps its files, and how to find, read and write them (FR-R1, FR-K5).

`<runs>/<YYYY-MM-DD_HH-MM-SS>/` holds `events.ndjson`, `results.json`, the reports, the run's request, its pid
file (removed once the final `results.json` is written) and its stop requests. Nothing here talks to a device. Every JSON file is written whole or not at all, so a
reader (the report, `status`, the web page) never sees half a file.
"""
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path

from strata import captures
from strata.errors import Refused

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

MAX_STOP_LEVEL = 2
REPLACE_TRIES = 10  # on Windows, `os.replace` fails while another process (the page, `status`) has the file open
REPLACE_WAIT_S = 0.05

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
    captures.make_private_folder(root)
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
    captures.make_private_folder(folder, root=root)
    return run_id_of(name), folder


def _is_run_folder(path):
    """A real folder: not a symlink, and (Python 3.12+) not a junction.

    Before 3.12 `os.path.isjunction` does not exist, so a Windows junction is not seen (T7-3, T7-17).
    """
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None and isjunction(path):
        return False
    return path.is_dir() and not os.path.islink(path)


def _runs(root):
    try:
        names = os.listdir(root)
    except OSError:
        return []
    names = [n for n in names if _FOLDER.fullmatch(n) and _is_run_folder(Path(root) / n)]
    return sorted(names, key=_sort_key)


def find_run(root, ref):
    """The folder of a run named by its id, its folder name or `latest`; `Refused` when there is none."""
    root = Path(root)
    names = _runs(root)
    if ref == "latest":
        if not names:
            raise Refused("There is no run in %s yet." % root)
        return root / names[-1]
    for name in names:
        if ref == name or ref == run_id_of(name):
            return root / name
    raise Refused("There is no run %r in %s." % (ref, root))


def _finite(value):
    """`value` with every NaN and infinity (in dict values and lists, at any depth) turned into None."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item) for item in value]
    return value


def write_json(path, data, os_name=os.name, sleep=time.sleep):
    """Write `data` as UTF-8 JSON whole or not at all: a temp file beside it, then `os.replace`.

    The file is private (0600). A figure that is not a number (NaN, infinity) is written as null; a non-finite float
    used as a dict key raises `ValueError` (keys are never changed). On Windows a
    `PermissionError` from `os.replace` (another process has the file open) is tried again, `REPLACE_TRIES` times
    in all; elsewhere never. On any failure the old file stays, no temp file is left, the error is raised.
    """
    path = Path(path)
    # before anything is created: a bad value leaves no trace
    text = json.dumps(_finite(data), ensure_ascii=False, allow_nan=False)
    descriptor, temp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        tries = REPLACE_TRIES if os_name == "nt" else 1
        for attempt in range(1, tries + 1):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                if attempt == tries:
                    raise
                sleep(REPLACE_WAIT_S)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def read_json(path):
    """The JSON in `path`; `Refused` naming the file when it is missing or not JSON."""
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise Refused("Strata could not read %s: %s" % (path, error))


def read_events(folder, start=0):
    """`(events, next)`: the events from line `start` on, and the line to ask for next time.

    A last line without its newline is still being written: it waits for the next call. A line that is not a JSON
    object is skipped but counted in `next`, so the same line is never read twice.
    """
    try:
        with open(Path(folder) / EVENTS, "rb") as handle:
            data = handle.read()
    except OSError:
        return [], start
    lines = data.split(b"\n")[:-1]  # the piece after the last newline is empty or unfinished
    events = []
    for line in lines[start:]:
        try:
            event = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events, max(start, len(lines))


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
