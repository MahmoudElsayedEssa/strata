"""Put an event list on the device and run it with Monkey's script runner (FR-I1, FR-S4, FR-S8 b, FR-K3).

The script file goes through the recovery journal. A run never raises for a device problem: it reports `error`.
"""
import re
from dataclasses import dataclass
from typing import Optional

from strata import journal as journal_module
from strata.adb import DeviceTimeout

SCRIPT_FILE = "/data/local/tmp/strata-burst.mks"
SCRIPT_KEY = f"file:{SCRIPT_FILE}"
TIMEOUT_BASE_S = 30
TAIL_LINES = 10

_PACKAGE = re.compile(r"^[A-Za-z]\w*(\.[A-Za-z]\w*)+$")
_INJECTED = re.compile(r"Events injected:\s*(\d+)")
_CRASH = re.compile(r"//\s*CRASH:\s*(\S+)\s+\(pid\s+(\d+)\)")
_ANR = re.compile(r"//\s*NOT RESPONDING:\s*(\S+)\s+\(pid\s+(\d+)\)")
_SHORT_MESSAGE = re.compile(r"//\s*Short Msg:\s*(.*)")


@dataclass
class MonkeyResult:
    injected: int
    finished: bool
    crash: Optional[dict]
    anr: Optional[dict]
    error: Optional[str]
    tail: str


def put_script(device, journal, text: str):
    device.shell(f"rm -f {SCRIPT_FILE}")
    body = text if text.endswith("\n") else text + "\n"
    journal.change(
        SCRIPT_KEY,
        read=f"ls {SCRIPT_FILE} 2>/dev/null",
        apply=f"cat > {SCRIPT_FILE} <<'STRATA_EOF'\n{body}STRATA_EOF",
        restore=f"rm -f {SCRIPT_FILE}",
    )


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
    shown = [line for line in lines if line.strip()]
    tail = "\n".join(shown[-TAIL_LINES:])
    error = None
    if not injected and not crash and not anr:
        error = f"Monkey printed something unexpected: {shown[-1] if shown else ''}"
    return MonkeyResult(
        injected=int(injected.group(1)) if injected else 0,
        finished="// Monkey finished" in output,
        crash=crash,
        anr=anr,
        error=error,
        tail=tail,
    )


def run(device, package: str, throttle_ms: int, events: int, timeout: Optional[float] = None) -> MonkeyResult:
    if not _PACKAGE.match(package):
        raise ValueError(f"not a package name: {package!r}")
    if timeout is None:
        timeout = TIMEOUT_BASE_S + events * (throttle_ms + 100) / 1000
    command = f"monkey -p {package} -f {SCRIPT_FILE} --throttle {int(throttle_ms)} -v 1"
    try:
        result = parse(device.shell(command, timeout=timeout), package)
    except DeviceTimeout:
        device.shell(journal_module.STOP_MONKEY)
        result = MonkeyResult(0, False, None, None, f"Monkey did not finish within {timeout:g} s", "")
    finally:
        device.shell(f"rm -f {SCRIPT_FILE}")
    return result
