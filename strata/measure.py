"""Frames, CPU, memory and start time, read only at burst boundaries (FR-M1 to M4, M6, M7, NFR-3).

One shell call per boundary reads frames, CPU and RSS together; nothing runs between
boundaries (no thread, no timer). A figure that cannot be read is None with a note, never 0.
"""

import re
from typing import Dict, List, Optional, Sequence, Tuple

SEPARATOR = "---strata---"
PS_COMMAND = "ps -A -o PID,RSS,NAME"
PACKAGE_NAME = re.compile(r"[A-Za-z]\w*(\.[A-Za-z]\w*)+", re.ASCII)
CLK_TCK = 100
HOT_BATTERY_C = 40
COMPARE_NOTE = "Numbers compare only on the same device and build type; debug builds are slower than release."

_CAUSES = (
    ("missedVsync", "Missed Vsync"),
    ("highInputLatency", "High input latency"),
    ("slowUiThread", "Slow UI thread"),
    ("slowBitmapUploads", "Slow bitmap uploads"),
    ("slowDraw", "Slow issue draw commands"),
)
_PERCENTILES = (("p50Ms", 50), ("p90Ms", 90), ("p95Ms", 95), ("p99Ms", 99))


def _search(pattern: str, text: str):
    return re.search(pattern, text, re.M)


def parse_gfxinfo(text: str) -> Optional[dict]:
    """Figures of the first process section in `dumpsys gfxinfo`; None when there are no frame counters.

    Another process of the package (`pkg:name`) is not read; the Meter follows the main process only.
    """
    total = _search(r"^\s*Total frames rendered:\s*(\d+)", text)
    janky = _search(r"^\s*Janky frames:\s*(\d+)(?:\s*\(([\d.]+)%\))?", text)
    if not total or not janky:
        return None
    legacy = _search(r"^\s*Janky frames \(legacy\):\s*(\d+)(?:\s*\(([\d.]+)%\))?", text)
    pid = _search(r"Graphics info for pid (\d+)", text)
    histogram_line = _search(r"^\s*HISTOGRAM:(.*)$", text)
    histogram = {}  # type: Dict[int, int]
    if histogram_line:
        histogram = {int(ms): int(n) for ms, n in re.findall(r"(\d+)ms=(\d+)", histogram_line.group(1))}
    causes = {}
    for key, label in _CAUSES:
        found = _search(r"^\s*Number " + re.escape(label) + r":\s*(\d+)", text)
        causes[key] = int(found.group(1)) if found else None
    return {
        "pid": int(pid.group(1)) if pid else None,
        "total": int(total.group(1)),
        "janky": int(janky.group(1)),
        "janky_pct": float(janky.group(2)) if janky.group(2) else None,
        "janky_legacy": int(legacy.group(1)) if legacy else None,
        "janky_legacy_pct": float(legacy.group(2)) if legacy and legacy.group(2) else None,
        "causes": causes,
        "histogram": histogram,
    }


def parse_proc_lives(text: str) -> Dict[int, Tuple[Optional[int], int]]:
    """`{pid: (starttime, utime + stime)}` from `/proc/<pid>/stat` lines; other lines are skipped.

    `starttime` is field 22 (clock ticks after boot) and tells two processes with the same pid apart;
    it is None when the field is not a number. Ticks are in clock ticks.
    """
    lives = {}
    for line in text.splitlines():
        end = line.rfind(")")
        head = line[:end].split(" ", 1)
        if end < 0 or not head[0].isdigit():
            continue
        rest = line[end + 1 :].split()
        if len(rest) < 13 or not (rest[11].isdigit() and rest[12].isdigit()):
            continue
        start = int(rest[19]) if len(rest) > 19 and rest[19].isdigit() else None
        lives[int(head[0])] = (start, int(rest[11]) + int(rest[12]))
    return lives


def parse_proc_stat(text: str) -> Dict[int, int]:
    """`{pid: utime + stime}` in clock ticks, from one or more `/proc/<pid>/stat` lines; other lines are skipped."""
    return {pid: ticks for pid, (_, ticks) in parse_proc_lives(text).items()}


def _ps_rows(text: str) -> Dict[int, Tuple[int, str]]:
    """`{pid: (RSS in KB, name)}` for every well-formed row of `ps -A -o PID,RSS,NAME`; the header and noise are skipped."""
    rows = {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[0].isdigit() and fields[1].isdigit():
            rows[int(fields[0])] = (int(fields[1]), fields[2])
    return rows


def parse_ps_rss(text: str, package: str) -> Dict[int, int]:
    """`{pid: RSS in KB}` for the package's own processes (`pkg` and `pkg:name`) in `ps -A -o PID,RSS,NAME`."""
    return {pid: rss for pid, (rss, name) in _ps_rows(text).items()
            if name == package or name.startswith(package + ":")}


def app_pids(device, package: str) -> List[int]:
    """Pids of the package's own processes (`pkg` and `pkg:name`), from one `ps` call; step 5 passes them to `start_test`."""
    return sorted(parse_ps_rss(device.shell(PS_COMMAND), package))


def parse_meminfo_pss(text: str) -> Optional[int]:
    """Total PSS in KB from `dumpsys meminfo <pkg>`, or None."""
    found = _search(r"TOTAL PSS:\s*(\d+)", text) or _search(r"^\s*TOTAL\s+(\d+)", text)
    return int(found.group(1)) if found else None


def parse_launch_ms(text: str) -> Optional[int]:
    """`TotalTime` of `am start -W`; None when the app was not started (TotalTime 0) or there is none."""
    found = _search(r"^\s*TotalTime:\s*(\d+)", text)
    return int(found.group(1)) if found and int(found.group(1)) > 0 else None


def _stat_files(pids: Sequence[int]) -> str:
    return " ".join(f"/proc/{int(pid)}/stat" for pid in pids) or "/dev/null"


def start_command(package: str, pids: Sequence[int] = ()) -> str:
    """The one shell call of a test start (NFR-3): reset the frame counters, read CPU ticks, read total PSS."""
    return f"dumpsys gfxinfo {package} reset; echo {SEPARATOR}; cat {_stat_files(pids)}; echo {SEPARATOR}; dumpsys meminfo {package}"


def boundary_command(package: str, pids: Sequence[int], pss: bool = False) -> str:
    """The one shell call of a burst boundary (NFR-3)."""
    stat = _stat_files(pids)
    command = f"dumpsys gfxinfo {package}; echo {SEPARATOR}; cat {stat}; echo {SEPARATOR}; {PS_COMMAND}"
    if pss:
        command += f"; echo {SEPARATOR}; dumpsys meminfo {package}"
    return command


def _percentile(histogram: Dict[int, int], percent: int) -> Optional[int]:
    total = sum(histogram.values())
    if total <= 0:
        return None
    needed, seen = total * percent / 100, 0
    for ms in sorted(histogram):
        seen += histogram[ms]
        if seen >= needed:
            return ms
    return None


def _mb(kb: Optional[float]) -> Optional[float]:
    return None if kb is None else round(kb / 1024, 1)


def noise(heap_dumped: bool, temp_start_c: Optional[float], temp_end_c: Optional[float], hot_c: float = HOT_BATTERY_C) -> List[str]:
    """FR-M7: flags that say frames and CPU of this test are skewed. Hot means at or above `hot_c`."""
    flags = []
    if heap_dumped:
        flags.append("heap-dump")
    if any(t is not None and t >= hot_c for t in (temp_start_c, temp_end_c)):
        flags.append("hot-device")
    return flags


def context(
    build_type: Optional[str],
    version_code: Optional[int],
    backend: str,
    temp_start_c: Optional[float],
    temp_end_c: Optional[float],
    model: Optional[str] = None,
) -> dict:
    """FR-M6: what a number was measured on, and the sentence that says it compares only to the same."""
    notes = {}
    for key, value in (("batteryTempStartC", temp_start_c), ("batteryTempEndC", temp_end_c)):
        if value is None:
            notes[key] = "battery temperature not available"
    return {
        "device": model,
        "buildType": build_type,
        "versionCode": version_code,
        "backend": backend,
        "batteryTempStartC": temp_start_c,
        "batteryTempEndC": temp_end_c,
        "note": COMPARE_NOTE,
        "notes": notes,
    }


class Meter:
    """Measures one test. Reads the device only inside `start_test` and `boundary`."""

    def __init__(self, device, package: str, clk_tck: int = CLK_TCK):
        if not isinstance(package, str) or not PACKAGE_NAME.fullmatch(package):
            raise ValueError(f"not a package name: {package!r} (letters, digits and underscores in dotted parts)")
        self.device = device
        self.package = package
        self.clk_tck = clk_tck if clk_tck and clk_tck > 0 else CLK_TCK
        self._reset()

    def _reset(self) -> None:
        self._lives = []  # type: List[dict]
        self._current = None  # type: Optional[dict]
        self._ticks = {}  # type: Dict[Tuple[int, Optional[int]], int]  # (pid, starttime) -> last ticks
        self._base = {}  # type: Dict[Tuple[int, Optional[int]], int]  # ticks at test start
        self._life = {}  # type: Dict[int, Optional[int]]  # pid -> starttime of the life seen last
        self._pids = []  # type: List[int]
        self._start_failed = None  # type: Optional[str]
        self._last_pids = set()  # type: set
        self._cpu_lost = False
        self._events = 0
        self._rss = []  # type: List[float]
        self._pss_start = None  # type: Optional[int]
        self._pss_end = None  # type: Optional[int]
        self._launches = []  # type: List[Optional[int]]
        self._noise = []  # type: List[str]
        self._why = {}  # type: Dict[str, str]
        self._ran = False

    def _ask(self, command: str, figures: Sequence[str]) -> str:
        try:
            return self.device.shell(command)
        except Exception as error:  # a failed read loses a figure, never the run
            for figure in figures:
                self._why[figure] = f"device call failed: {error}"
            return ""

    def start_test(self, pids: Sequence[int] = ()) -> None:
        """New test: in one call reset the frame counters, read the starting CPU ticks of `pids` and total PSS.

        CPU of a test is the ticks a process gained since this reading; a process first seen later counts from 0.
        """
        self._reset()
        self._ran = True
        output = self._ask(start_command(self.package, pids), ("frames", "cpu", "pssStartMb"))
        if "frames" in self._why:  # the call failed: no reset, no starting reading
            self._start_failed = self._why["frames"]
        parts = output.split(SEPARATOR)
        parts += [""] * (3 - len(parts))
        lives = parse_proc_lives(parts[1])
        self._base = {(pid, start): ticks for pid, (start, ticks) in lives.items()}
        self._life = {pid: start for pid, (start, _) in lives.items()}
        self._last_pids = set(lives)
        self._pss_start = parse_meminfo_pss(parts[2])
        if self._pss_start is None:
            self._why.setdefault("pssStartMb", "total PSS not found in dumpsys meminfo")

    def boundary(self, pids: Sequence[int], events: int, pss: bool = False) -> dict:
        """Read frames, CPU and RSS in one call; `events` is how many events the burst sent."""
        self._ran = True
        self._events += events
        figures = ("frames", "cpu", "rssPeakMb") + (("pssEndMb",) if pss else ())
        output = self._ask(boundary_command(self.package, pids, pss), figures)
        parts = output.split(SEPARATOR)
        parts += [""] * (4 - len(parts))
        gfx, stat, ps, meminfo = parts[:4]
        self._take_frames(gfx)
        self._take_cpu(stat, pids)
        rss = self._take_rss(ps)
        if pss:
            self._pss_end = parse_meminfo_pss(meminfo)
            if self._pss_end is None:
                self._why.setdefault("pssEndMb", "total PSS not found in dumpsys meminfo")
        return {"rssMb": rss, "pssMb": _mb(self._pss_end) if pss else None}

    def _take_frames(self, text: str) -> None:
        figures = parse_gfxinfo(text)
        if figures is None:
            self._why.setdefault("frames", "no frame counters in dumpsys gfxinfo (is the app running?)")
            return
        current = self._current
        if current and (current["pid"] != figures["pid"] or figures["total"] < current["total"]):
            self._lives.append(current)
        self._current = figures

    def _take_cpu(self, text: str, pids: Sequence[int]) -> None:
        lives = parse_proc_lives(text)
        if not lives:
            self._why.setdefault("cpu", "no /proc/<pid>/stat could be read")
        if (self._last_pids | set(pids)) - set(lives):
            self._cpu_lost = True
        for pid, (start, value) in lives.items():
            known = self._life.get(pid)
            new_life = False
            if start is None:
                start = known  # unreadable now: the life seen last, not a new process that counts all its ticks
                last = max(self._ticks.get((pid, known), 0), self._base.get((pid, known), 0))
                if known is not None and value < last:  # ticks only grow: this is a reused pid of unknown start
                    start, new_life = None, True
                    self._cpu_lost = True
            if start is not None and known is not None and start != known:
                self._cpu_lost = True  # the pid is a new process: the old one keeps its ticks, the new one counts from 0
            key = (pid, start)
            if start is not None and known is None and ((pid, None) in self._ticks or (pid, None) in self._base):
                # the start time is readable again after an unreadable one: the ticks held without it are this life's
                for held in (self._ticks, self._base):
                    if (pid, None) in held:
                        held[key] = max(held.get(key, 0), held.pop((pid, None)))
            if value < self._base.get(key, 0):  # no start time to tell: it fell, so the pid was reused; count from 0
                del self._base[key]
            self._ticks[key] = max(value, self._ticks.get(key, 0))
            if start is not None or pid not in self._life or new_life:
                self._life[pid] = start
        self._last_pids = set(lives)

    def _take_rss(self, text: str) -> Optional[float]:
        rows = parse_ps_rss(text, self.package)
        if not rows:
            self._why.setdefault("rssPeakMb", "no process of the package in ps")
            if _ps_rows(text):  # ps worked and the app is not in it: it died, its old pids are gone
                self._pids = []
            return None  # no row at all: the call failed, the pids seen before stay
        self._pids = sorted(rows)
        mb = _mb(sum(rows.values()))
        self._rss.append(mb)
        return mb

    @property
    def pids(self) -> List[int]:
        """Sorted pids of the package in the last `ps` that showed any process; [] before one.

        A `ps` with rows but none of the package (the app died) sets []; a `ps` with no well-formed row at all
        (the call failed) keeps the pids seen before.
        """
        return list(self._pids)

    def record_launch(self, am_start_output: str) -> None:
        """FR-M4: keep `TotalTime` of one `am start -W` (launch or reopen)."""
        ms = parse_launch_ms(am_start_output)
        if ms is None and "not started" in am_start_output:
            self.record_launch_ms(None, "launch time not available: the app was already running (Activity not started)")
        else:
            self.record_launch_ms(ms)

    def record_launch_ms(self, ms: Optional[int], why: Optional[str] = None) -> None:
        """FR-M4: keep a launch time read elsewhere; None is kept with a note."""
        self._ran = True
        if ms is None:
            self._why["launchMs"] = why or "launch time not available: no TotalTime in the am start output"
        self._launches.append(ms)

    def noise(self, heap_dumped: bool, temp_start_c: Optional[float], temp_end_c: Optional[float], hot_c: float = HOT_BATTERY_C) -> List[str]:
        self._noise = noise(heap_dumped, temp_start_c, temp_end_c, hot_c)
        return list(self._noise)

    def context(self, *args, **kwargs) -> dict:
        """FR-M6; same as the module function `context`."""
        return context(*args, **kwargs)

    def _frames(self) -> dict:
        lives = self._lives + ([self._current] if self._current else [])
        out = {key: None for key in ("total", "janky", "jankyPct", "jankyLegacy", "jankyLegacyPct", "p50Ms", "p90Ms", "p95Ms", "p99Ms")}
        out["causes"] = {key: None for key, _ in _CAUSES}
        if not lives:
            return out
        total = sum(life["total"] for life in lives)
        janky = sum(life["janky"] for life in lives)
        out["total"], out["janky"] = total, janky
        if total > 0:
            out["jankyPct"] = round(janky * 100 / total, 2)
        if all(life["janky_legacy"] is not None for life in lives):
            legacy = sum(life["janky_legacy"] for life in lives)
            out["jankyLegacy"] = legacy
            if total > 0:
                out["jankyLegacyPct"] = round(legacy * 100 / total, 2)
        histogram = {}  # type: Dict[int, int]
        for life in lives:
            for ms, n in life["histogram"].items():
                histogram[ms] = histogram.get(ms, 0) + n
        if all(life["histogram"] for life in lives):  # percentiles of part of the frames would be wrong
            for key, percent in _PERCENTILES:
                out[key] = _percentile(histogram, percent)
        for key, _ in _CAUSES:
            values = [life["causes"][key] for life in lives]
            out["causes"][key] = None if None in values else sum(values)
        return out

    def _cpu(self) -> dict:
        if not self._ticks:
            return {"seconds": None, "atLeast": False, "per1kEvents": None}
        gained = sum(value - self._base.get(pid, 0) for pid, value in self._ticks.items())
        seconds = gained / self.clk_tck
        per_1k = seconds * 1000 / self._events if self._events > 0 else None
        return {
            "seconds": round(seconds, 2),
            "atLeast": self._cpu_lost,
            "per1kEvents": None if per_1k is None else round(per_1k, 2),
        }

    def summary(self) -> Optional[dict]:
        """The `metrics` object of a test (docs/schema.md); None when nothing ran. Reads nothing from the device."""
        if not self._ran:
            return None
        frames, cpu = self._frames(), self._cpu()
        memory = {
            "pssStartMb": _mb(self._pss_start),
            "rssPeakMb": max(self._rss) if self._rss else None,
            "pssEndMb": _mb(self._pss_end),
            "rssTrendMb": round(self._rss[-1] - self._rss[0], 1) if len(self._rss) > 1 else None,
        }
        notes = {}
        for figure, value in (
            ("frames", frames["total"]),
            ("cpu", cpu["seconds"]),
            ("pssStartMb", memory["pssStartMb"]),
            ("rssPeakMb", memory["rssPeakMb"]),
            ("pssEndMb", memory["pssEndMb"]),
        ):
            if value is None:
                notes[figure] = self._why.get(figure, "the test ended before the boundary after its last burst; the end reading was not taken" if figure == "pssEndMb" else "not read")
        if frames["total"] and frames["p50Ms"] is None:
            notes["percentiles"] = "a process had no frame histogram, so percentiles are not available"
        missing = [key for key, value in frames["causes"].items() if value is None]
        if frames["total"] is not None and missing:
            notes["causes"] = "not read in every process: " + ", ".join(missing)
        if frames["total"] == 0:
            notes["frames"] = "no frames were rendered, so the janky share is not available"
        if self._start_failed:
            notes["frames"] = f"{self._start_failed}; counters may include frames before the test"
            notes["cpu"] = f"{self._start_failed}; no starting reading, CPU may include time before the test"
        elif cpu["seconds"] is not None and cpu["atLeast"]:
            notes["cpu"] = "at least: a process ended during a burst and the rest of its CPU time was lost"
        if None in self._launches:
            notes["launchMs"] = self._why.get("launchMs", "launch time not available")
        return {"frames": frames, "cpu": cpu, "memory": memory, "launchMs": list(self._launches), "noise": list(self._noise), "notes": notes}
