"""Control of a run from outside: start it detached, ask how it is, wait for it, stop it (FR-C6, FR-K4, FR-R9, FR-U7).

Everything here reads and writes the run folder (ADR 0003); nothing talks to a device. A run is its own process:
`detach` starts it, `status` and `wait` read its files, `stop` and `StopSource` carry a stop request through a file.
"""
import os
import subprocess
import sys
from pathlib import Path

from strata import lock, runfolder
from strata.errors import Refused

_WINDOWS_FLAGS = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
_BREAKAWAY = 0x01000000  # CREATE_BREAKAWAY_FROM_JOB: a job with kill-on-close (IDE terminal, CI) must not take the run with it

INTERRUPTED_EXIT = 3
_INTERRUPTED = ("The run process (pid %d) ended without closing the run; "
                "run `strata restore` if the device was not put back.")
_MEANING = {1: "finish the current step, put the device back, write the report",
            2: "stop at once; the device is still put back"}


def detach(folder, popen=subprocess.Popen, os_name=os.name, executable=sys.executable):
    """Start `strata run --from-request <folder>` as its own process and return its pid at once.

    Its output is appended to `<folder>/strata.log` (private); it has no stdin, no terminal and, on Windows, no window.
    `run.pid` holds the pid of the launched process or of the run itself, written before this returns (the run writes
    its own pid again at its start): on Windows a venv launcher can be the first and the real interpreter the second;
    both live as long as the run. A child that dies before writing anything reads `interrupted`. Accepted race: the child may finish and remove `run.pid` before the parent writes it; status then trusts the final results. On Windows the child breaks away from the job its parent
    is in; where the job forbids that, it starts without breaking away.
    """
    folder = Path(folder)
    argv = [executable, "-m", "strata", "run", "--from-request", str(folder.resolve())]
    options = {"stdin": subprocess.DEVNULL}
    if os_name == "nt":
        options.update(creationflags=_WINDOWS_FLAGS | _BREAKAWAY, close_fds=True)
    else:
        options["start_new_session"] = True
    descriptor = os.open(str(folder / runfolder.LOG), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "ab") as log:
        try:
            process = popen(argv, stdout=log, stderr=log, **options)
        except OSError:
            if os_name != "nt":
                raise
            options["creationflags"] = _WINDOWS_FLAGS
            process = popen(argv, stdout=log, stderr=log, **options)
    try:
        runfolder.write_pid(folder, process.pid)
    except OSError as error:
        raise Refused("The run started as process %s, but Strata could not write %s: %s. Stop it with `strata stop %s`."
                      % (process.pid, folder.resolve() / runfolder.PID, error, runfolder.run_id_of(folder.name)))
    return process.pid


def _current(events):
    """`{test, burst}` of the test that has begun and not ended, else None; burst is the last one finished."""
    current = None
    for event in events:
        kind = event.get("type")
        if kind == "test-started":
            current = {"test": event.get("test"), "burst": None}
        elif kind == "burst" and current is not None and event.get("test") == current["test"]:
            current["burst"] = event.get("burst")
        elif kind == "test-ended" and current is not None and event.get("test") == current["test"]:
            current = None
    return current


def _counts(items, key):
    counts = {}
    for item in items or []:
        name = item.get(key) if isinstance(item, dict) else None
        if name is not None:
            counts[name] = counts.get(name, 0) + 1
    return counts


def _results(folder):
    try:
        data = runfolder.read_json(Path(folder) / runfolder.RESULTS)
    except Refused:
        return None
    return data if isinstance(data, dict) else None


def status(root, ref, alive=lock.pid_alive):
    """The state of a run, from its files: `results.json`, `events.ndjson`, `run.pid`, `stop`. `Refused` for an unknown run.

    `status` is the run's own while it says so; a run that was not closed (no `run-ended`) whose process is gone is
    `interrupted`, exit 3, `restored` None. No `run.pid` and no results yet: `running`, reason "starting". A run that
    wrote `run-ended` but whose process still lives (it is writing `results.json` and the report) is `running`, reason
    "finishing". Accepted gap: a pid that another process now uses reads alive (as `lock.pid_alive` counts a
    `PermissionError` as alive, on purpose); `wait --timeout` ends such a wait.
    """
    folder = runfolder.find_run(root, ref)
    results = _results(folder)
    events, _ = runfolder.read_events(folder)
    ended = next((e for e in reversed(events) if e.get("type") == "run-ended"), None)
    data = {
        "runId": (results or {}).get("runId") or runfolder.run_id_of(folder.name), "folder": folder.name,
        "status": "running", "reason": None, "exitCode": None, "restored": None,
        "tests": _counts((results or {}).get("tests"), "state"),
        "findings": _counts((results or {}).get("findings"), "kind"),
        "current": None, "alive": False, "stopRequested": runfolder.stop_level(folder),
    }
    if results is not None and results.get("status") not in (None, "running"):
        data.update({key: results.get(key) for key in ("status", "reason", "exitCode", "restored")})
        return data
    pid = runfolder.read_pid(folder)
    if ended is not None:
        if pid is not None and alive(pid):
            data.update(reason="finishing: writing results and the report", alive=True)
            return data
        data.update(status=ended.get("status"), reason=ended.get("reason"), exitCode=ended.get("exitCode"))
        return data
    data["current"] = _current(events)
    if pid is None:
        if results is None:
            data["reason"] = "starting"
        return data
    if alive(pid):
        data["alive"] = True
    else:
        data.update(status="interrupted", reason=_INTERRUPTED % pid, exitCode=INTERRUPTED_EXIT, restored=None)
    return data


def wait(root, ref, timeout, clock, sleep, poll=1.0, alive=lock.pid_alive):
    """Read the run's files every `poll` seconds until it is not `running`; at `timeout` seconds return it with `waited`."""
    started = clock()
    while True:
        current = status(root, ref, alive)
        if current["status"] != "running":
            return current
        if timeout is None:
            sleep(poll)
            continue
        elapsed = clock() - started
        if elapsed >= timeout:
            current["waited"] = "timeout"
            return current
        sleep(min(poll, timeout - elapsed))


def stop(root, ref):
    """Ask a running run to stop: the first request finishes the step, the second stops at once. `Refused` if it ended."""
    current = status(root, ref)
    if current["status"] != "running":
        raise Refused("Run %s has already ended (%s)." % (current["runId"], current["status"]))
    try:
        level = runfolder.request_stop(runfolder.find_run(root, ref))
    except OSError as error:
        raise Refused("Strata could not ask run %s to stop: %s." % (current["runId"], error))
    return {"runId": current["runId"], "level": level, "meaning": _MEANING[level]}


class StopSource:
    """The run's stop level for the engine: the larger of the `stop` file and Ctrl-C (0 go on, 1 finish, 2 at once)."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self._level = 0

    def __call__(self):
        return max(runfolder.stop_level(self.folder), self._level)

    def interrupted(self):
        """Ctrl-C: the first asks to finish; the second raises `KeyboardInterrupt`, the engine's "at once"."""
        if self._level >= 1:
            self._level = 2
            raise KeyboardInterrupt
        self._level = 1

    def install(self, signal_module):
        """Handle SIGINT (and SIGBREAK where it exists); returns the function that puts the old handlers back."""
        numbers = [signal_module.SIGINT]
        if hasattr(signal_module, "SIGBREAK"):
            numbers.append(signal_module.SIGBREAK)
        old = {number: signal_module.getsignal(number) for number in numbers}

        def handler(number, frame):
            self.interrupted()

        for number in numbers:
            signal_module.signal(number, handler)

        def restore():
            for number, previous in old.items():
                signal_module.signal(number, signal_module.SIG_DFL if previous is None else previous)

        return restore
