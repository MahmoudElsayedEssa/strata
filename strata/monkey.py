"""Run an event list with Monkey's script runner (FR-I1, FR-S8 b, FR-K3).

One shell command writes the list to the device, runs it and removes it. A run never raises for a device problem: it
reports `error`.
"""
import re
from dataclasses import dataclass, replace
from typing import Optional

from strata.adb import DeviceError
from strata.journal import CLEAN_UP, SCRIPT_FILE

TIMEOUT_BASE_S = 30
TAIL_LINES = 10
UNEXPECTED = "Monkey printed something unexpected"  # also what a Monkey that was stopped from outside looks like

_PACKAGE = re.compile(r"^[A-Za-z]\w*(\.[A-Za-z]\w*)+$")
_INJECTED = re.compile(r"Events injected:\s*(\d+)")
_CRASH = re.compile(r"//\s*CRASH:\s*(\S+)\s+\(pid\s+(\d+)\)")
_ANR = re.compile(r"//\s*NOT RESPONDING:\s*(\S+)\s+\(pid\s+(\d+)\)")
_OWN_LINE = re.compile(r"\*\*|##|:|Events injected:|//\s*Monkey ")  # what Monkey says after a report it copied
_SHORT_MESSAGE = re.compile(r"//\s*Short Msg:\s*(.*)")


@dataclass
class MonkeyResult:
    injected: int
    finished: bool
    crash: Optional[dict]
    anr: Optional[dict]
    error: Optional[str]
    tail: str


def _ours(process: str, package: str) -> bool:
    return process == package or process.startswith(package + ":")


def _first_ours(lines, pattern, package):
    for i, line in enumerate(lines):
        found = pattern.search(line)
        if found and _ours(found.group(1), package):
            return i, found.group(1), int(found.group(2))
    return None


def _detail(lines, start, pattern):
    for line in lines[start + 1 :]:
        if _CRASH.search(line) or _ANR.search(line):
            break
        found = pattern.search(line)
        if found:
            return found
    return None


def _own_words(lines):
    """What Monkey says itself, without the crash and ANR reports it copies: any app's may be there, and that text is not
    ours to keep (FR-S7). The first line of a report, which names the app, stays."""
    own, copied = [], False
    for line in lines:
        copied = copied and not _OWN_LINE.match(line)
        if line.strip() and not copied:
            own.append(line)
        copied = copied or bool(_CRASH.search(line) or _ANR.search(line))
    return own


def parse(output: str, package: str) -> MonkeyResult:
    lines = output.splitlines()
    injected = _INJECTED.search(output)
    crash = anr = None
    seen = _first_ours(lines, _CRASH, package)
    if seen:
        index, process, pid = seen
        message = _detail(lines, index, _SHORT_MESSAGE)
        crash = {"process": process, "pid": pid, "shortMsg": message.group(1).strip() if message else ""}
    seen = _first_ours(lines, _ANR, package)
    if seen:
        index, process, pid = seen
        reason = _detail(lines, index, re.compile(r"^\s*Reason:\s*(.*)"))
        anr_in = _detail(lines, index, re.compile(r"^(ANR in .*)"))
        found = reason or anr_in
        anr = {"process": process, "pid": pid, "reason": found.group(1).strip() if found else ""}
    shown = _own_words(lines)
    error = None
    if not injected and not crash and not anr:
        error = f"{UNEXPECTED}: {shown[-1] if shown else 'nothing; is the storage of the device full?'}"
    return MonkeyResult(
        injected=int(injected.group(1)) if injected else 0,
        finished="// Monkey finished" in output,
        crash=crash,
        anr=anr,
        error=error,
        tail="\n".join(shown[-TAIL_LINES:]),
    )


def run(device, package: str, throttle_ms: int, script: str, events: int, timeout: Optional[float] = None) -> MonkeyResult:
    """Send `script`, an event list as `strata.events` writes it; `events` is what Monkey will count in it."""
    if not _PACKAGE.match(package):
        raise ValueError(f"not a package name: {package!r}")
    if timeout is None:
        timeout = TIMEOUT_BASE_S + events * (throttle_ms + 100) / 1000
    body = script if script.endswith("\n") else script + "\n"
    # `2>&1`: Monkey prints a crash and an ANR of the app on its error output, and stops
    command = (f"cat > {SCRIPT_FILE} <<'STRATA_EOF' && monkey -p {package} -f {SCRIPT_FILE} --throttle {int(throttle_ms)} -v 1 2>&1; "
               f"rm -f {SCRIPT_FILE}\n{body}STRATA_EOF")
    try:
        result = parse(device.shell(command, timeout=timeout), package)
    except DeviceError as error:
        failed = MonkeyResult(0, False, None, None, f"Monkey did not finish: {error}", "")
        try:
            device.shell(CLEAN_UP)
        except DeviceError:
            return replace(failed, error=failed.error + "; stopping it failed too")
        return failed
    if result.error is None and result.injected == 0 and events > 0 and not result.crash and not result.anr:
        result = replace(result, error=f"Monkey injected no events although {events} were listed")
    return result
