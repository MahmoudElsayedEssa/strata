"""HTTP errors, loops and the app's own network figures (FR-DT7, FR-M5).

The profile's patterns read the app's request, response and failed-call log lines. The
tracker is fed the lines of one test (the caller gives them, or gives `start` and `end`
device times and the tracker drops the others). Latency is the app's own figure from its
response line; with no duration in the line it is "not available", never zero.
"""
import re
import urllib.parse
from collections import deque
from typing import Dict, List

from . import detectors, redact
from .detectors import Detection

DEFAULT_FAILED = r"^<-- HTTP FAILED: (?P<error>.+)$"
LOOP_COUNT = 8
LOOP_SECONDS = 10
SLOWEST = 5
MAX_PENDING = 200
MAX_ENDPOINTS = 200
OTHER = "other"
LATENCY_NOTE = "latency not available: the app's response lines carry no duration"

_SCHEME_HOST = re.compile(r"^[A-Za-z][\w+.-]*://(?:[^/?#@]*@)?(?P<host>[^/:?#]*)(?::\d+)?")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_LONG_HEX = re.compile(r"^(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{8,}$")
_PHONE = re.compile(r"^\+[0-9]+$")
_JWT = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
_LONG_SEGMENT = re.compile(r"^[A-Za-z0-9_+=/.~-]{16,}$")
_NAME_STEM = re.compile(r"^[A-Za-z]+(?:[-_.][A-Za-z]+)*$")
_VERSION = re.compile(r"[Vv]?[0-9]{1,3}$")
_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_CONSONANTS = re.compile(r"[b-df-hj-np-tv-xz]{5,}", re.IGNORECASE)


def _host(url):
    found = _SCHEME_HOST.match(url or "")
    return found.group("host") if found else ""


def _decoded(part):
    """`part` percent-decoded until it stops changing (at most 3 rounds); `+` stays `+`."""
    for _ in range(3):
        more = urllib.parse.unquote(part)
        if more == part:
            break
        part = more
    return part


def _looks_like_name(core):
    """Readable words (`getHomePageCardsV2`, `user-profile-settings`), not a random token."""
    stem = _VERSION.sub("", core, count=1)
    if not _NAME_STEM.match(stem):
        return False
    words = _WORDS.findall(stem)
    if not words:
        return False
    if any(word.isupper() and len(word) > 4 for word in words):
        return False
    if any(_CONSONANTS.search(word) for word in words):
        return False
    return sum(map(len, words)) >= 3.5 * len(words)


def _is_id(part):
    """A path or query-name segment that is data, not a name. The rule, in order:

    1. Decode the segment (percent-encoding, up to 3 rounds; `+` stays `+`).
    2. Id: a number, a UUID, long hex, an e-mail (`@`, `%40`), a `+` phone number.
    3. Id: 6 or more digits anywhere in the segment (ids, cards, dates, `ORD-2024-000123`,
       version-like names such as `v1.20.300`).
    4. Id: a JWT of 20 or more characters (separated numbers such as `+971-50-123-4567` fall under 3).
    5. Id: anything `redact.redact` changes (`Bearer ...`, `sid=...`, the phone forms it knows).
    6. Long rule: 16 or more of `[A-Za-z0-9_+=/.~-]` (padding `=` ignored) is an id unless it
       reads as words (`getHomePageCardsV2`, `user-profile-settings`, `getUserProfile.json`).

    Accepted gaps, because a leak is the worse error but a rule cannot know every shape:
    tokens under 16 characters stay; letters-only tokens are kept about 1 in 60 at 16
    characters; lowercase-only tokens about 1 in 5 at 16 and 1 in 12 at 24 (long lowercase
    words are names); a raw `/` splits a token (standard base64 with a raw `/` was kept 22 to
    28% of the time); ids with 5 or fewer digits and a short prefix (`ORD-12345`) stay; an
    e-mail encoded 5 or more times (`john.doe%2525252540x.com`) stays; personal names in path
    segments (`/users/ahmed-salem/orders`) are not recognised. Some real names become
    `{id}` too (`getUserByIdAndType`): accepted false redaction."""
    text = _decoded(part)
    if not text:
        return False
    if text.isdigit() or _UUID.match(text) or _LONG_HEX.match(text):
        return True
    if "@" in text or "%40" in text.lower() or _PHONE.match(text):
        return True
    digits = sum(c.isdigit() for c in text)
    if digits >= 6:
        return True
    if _JWT.match(text) and len(text) >= 20:
        return True
    if redact.redact(text) != text:
        return True
    core = text.rstrip("=")
    return bool(_LONG_SEGMENT.match(core) and not _looks_like_name(core))


def _path_and_query(url):
    """Path with id-like parts replaced and the names (not the values) of the query."""
    text = _SCHEME_HOST.sub("", url or "", count=1).split("#", 1)[0]
    path, _, query = text.partition("?")
    parts = []
    for part in path.split("/"):
        part = part.split(";", 1)[0]  # matrix parameters (`;jsessionid=...`) can hold a session
        if _is_id(part):
            part = "{id}"
        parts.append(part)
    path = "/".join(parts) or "/"
    if not path.startswith("/"):
        path = "/" + path
    names = []
    for item in query.split("&"):
        name = item.split("=", 1)[0] if "=" in item else ""
        if name and _is_id(name):
            name = "{id}"
        if name and name not in names:
            names.append(name)
    return path + ("?" + "&".join(names) if names else "")


def endpoint(method, path):
    """`METHOD /path` with ids, e-mails, phone numbers and tokens as `{id}`, no matrix parameters, the query reduced to its names.

    `path` may also be a whole address; the host is dropped. A segment is `{id}` by the rule
    in `_is_id`: decoded up to 3 rounds; a number, UUID, hex, e-mail or phone; 6 or more
    digits anywhere (`v1.20.300` too); what `redact` catches; or 16 or more characters of
    `[A-Za-z0-9_+=/.~-]` that do not read as words. Accepted gaps: tokens under 16 characters;
    letters-only tokens kept about 1 in 60 at 16; lowercase-only about 1 in 5 at 16 and 1 in
    12 at 24; a raw `/` splits a token (standard base64 with a raw `/` kept 22 to 28%); ids
    with 5 or fewer digits and a short prefix (`ORD-12345`); an e-mail encoded 5 or more times;
    personal names in path segments (`/users/ahmed-salem/orders`); and some real names become `{id}` (`getUserByIdAndType`)."""
    return "%s %s" % ((method or "?").upper(), _path_and_query(path))


def _percentile(values, percent):
    """Nearest rank: the smallest value with at least `percent` per cent of the figures at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    rank = -(-len(ordered) * percent // 100)
    return ordered[max(rank, 1) - 1]


KILL_CAUSED = "SocketException: Socket closed"  # what the run 18-46-33 showed after the process_death stressor


class HttpTracker:
    def __init__(self, patterns, loop_count=LOOP_COUNT, loop_seconds=LOOP_SECONDS, start=None, end=None):
        self._request = re.compile(patterns["request"])
        self._response = re.compile(patterns["response"])
        self._failed = re.compile(patterns.get("failed") or DEFAULT_FAILED)
        self.loop_count = loop_count
        self.loop_seconds = loop_seconds
        self._start = detectors.seconds(start) if start else None
        self._end = detectors.seconds(end) if end else None
        self._pending = []  # unanswered requests, oldest first
        self._windows = {}  # endpoint -> deque of (seconds, time text)
        self._looping = set()
        self._stats = {}
        self._durations = {}
        self._requests = self._errors = self._loops = self._cancelled = self._killed = 0
        self._tracked = set()  # endpoints with their own entry (at most MAX_ENDPOINTS)
        self._overflow = False
        self.killed_by_stress = False  # set by the observer: event 1 of a burst after a stressor that killed the app

    def feed(self, line) -> List[Detection]:
        parsed = detectors.parse_line(line)
        if not parsed or not self._in_test(parsed.time):
            return []
        msg = parsed.msg.strip()
        found = self._failed.search(msg)
        if found:
            return self._on_failed(parsed, found.groupdict().get("error") or "")
        found = self._request.search(msg)
        if found:
            return self._on_request(parsed, found.groupdict())
        found = self._response.search(msg)
        if found:
            return self._on_response(parsed, found.groupdict())
        return []

    def _in_test(self, time):
        now = detectors.seconds(time)
        if self._start is not None and detectors.elapsed(self._start, now) < 0:
            return False
        return self._end is None or detectors.elapsed(self._end, now) <= 0

    def _slot(self, name):
        """The name figures are kept under: the endpoint itself, or `other` once MAX_ENDPOINTS are tracked."""
        if name in self._tracked:
            return name
        if len(self._tracked) < MAX_ENDPOINTS:
            self._tracked.add(name)
            return name
        self._overflow = True
        return OTHER

    def _entry(self, name):
        return self._stats.setdefault(self._slot(name), {"requests": 0, "errors": 0, "loops": 0, "cancelled": 0, "killedByStress": 0})

    def _on_request(self, line, groups):
        method = (groups.get("method") or "?").upper()
        url = groups.get("url") or ""
        name = endpoint(method, url)
        self._requests += 1
        self._entry(name)["requests"] += 1
        self._pending.append({"tid": line.tid, "name": name, "key": _path_and_query(url), "host": _host(url)})
        del self._pending[:-MAX_PENDING]
        return self._loop_check(line, name)

    def _loop_check(self, line, name):
        if self._slot(name) != name:
            return []  # past the endpoint cap: not watched for loops
        window = self._windows.setdefault(name, deque())
        now = detectors.seconds(line.time)
        window.append((now, line.time))
        while detectors.elapsed(window[0][0], now) > self.loop_seconds + 1e-6:
            window.popleft()
        if len(window) <= self.loop_count:
            self._looping.discard(name)
            return []
        if name in self._looping:
            return []
        self._looping.add(name)
        self._loops += 1
        self._entry(name)["loops"] += 1
        span = detectors.elapsed(window[0][0], now)
        detail = "%d requests in %.1f s (more than %d in %d s)" % (len(window), span, self.loop_count, self.loop_seconds)
        return [Detection("http-loop", name, name, [detail], window[0][1], line.pid, detail)]

    def _guess(self, url):
        """`? /path` for a response with no request, unless exactly one known endpoint has that path."""
        key = _path_and_query(url)
        same = [name for name in self._tracked if not name.startswith("? ") and name.split(" ", 1)[1] == key]
        return same[0] if len(same) == 1 else "? " + key

    def _take(self, tid, key=None):
        """The unanswered request this line belongs to: same thread first, then (for an address) any thread."""
        for index in range(len(self._pending) - 1, -1, -1):
            item = self._pending[index]
            if item["tid"] == tid and (key is None or item["key"] == key):
                return self._pending.pop(index)
        if key is not None:
            for index, item in enumerate(self._pending):
                if item["key"] == key:
                    return self._pending.pop(index)
        return None

    def _on_response(self, line, groups):
        try:
            status = int(groups.get("status"))
        except (TypeError, ValueError):
            return []
        url = groups.get("url") or ""
        pending = self._take(line.tid, _path_and_query(url))
        name = pending["name"] if pending else self._guess(url)
        try:
            duration = int(groups.get("ms"))
        except (TypeError, ValueError):
            duration = None
        if duration is not None and duration < 0:
            duration = None
        if duration is not None:  # no usable duration: not in the figures or the text
            self._durations.setdefault(self._slot(name), []).append(duration)
        if status < 400:
            return []
        self._errors += 1
        self._entry(name)["errors"] += 1
        host = pending["host"] if pending else _host(url)
        text = "%s -> %d" % (name, status) + (" (%dms)" % duration if duration is not None else "")
        detail = "HTTP %d" % status + (" from " + host if host else "")
        return [Detection("http-error", "%s %d" % (name, status), name, [text], line.time, line.pid, detail)]

    def _on_failed(self, line, error):
        pending = self._take(line.tid)
        if error.rstrip().endswith("IOException: Canceled"):  # the app closed the call itself (D13)
            self._cancelled += 1
            if pending:
                self._entry(pending["name"])["cancelled"] += 1
            return []
        if self.killed_by_stress and error.rstrip().endswith(KILL_CAUSED):  # Strata killed the app itself
            self._killed += 1
            if pending:
                self._entry(pending["name"])["killedByStress"] += 1
            return []
        self._errors += 1
        detail = "request failed: " + error
        if not pending:
            return [Detection("http-error", "unknown failed", "", [detail], line.time, line.pid, detail)]
        name = pending["name"]
        self._entry(name)["errors"] += 1
        return [Detection("http-error", name + " failed", name, ["%s -> failed: %s" % (name, error)],
                          line.time, line.pid, detail)]

    def stats(self) -> Dict:
        """The `metrics.http` block of docs/schema.md, with `timed`, `loops` and `endpoints` (per endpoint)."""
        every = [ms for values in self._durations.values() for ms in values]
        slowest = sorted(({"endpoint": name, "p90Ms": _percentile(values, 90)} for name, values in self._durations.items()),
                         key=lambda item: (-item["p90Ms"], item["endpoint"]))[:SLOWEST]
        return {
            "requests": self._requests,
            "errors": self._errors,
            "loops": self._loops,
            "cancelled": self._cancelled,
            "killedByStress": self._killed,
            "timed": len(every),
            "latencyP50Ms": _percentile(every, 50),
            "latencyP90Ms": _percentile(every, 90),
            "slowest": slowest,
            "latencyNote": None if every else LATENCY_NOTE,
            "endpoints": {name: dict(values) for name, values in self._stats.items()},
            "endpointsNote": ("more than %d endpoints: the rest are counted under '%s' and not checked for loops"
                              % (MAX_ENDPOINTS, OTHER)) if self._overflow else None,
        }
