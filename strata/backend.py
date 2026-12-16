"""Backend class from the hosts the app really calls (FR-S2). Unknown is never treated as test."""
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from strata import detectors, redact

TEST, PRODUCTION, UNKNOWN = "test", "production", "unknown"
KINDS = ("production", "test", "neutral", "unlisted")

NOTE = (
    "Only calls through the app's logged HTTP client are seen; calls from web views, "
    "Flutter and image loading are not seen."
)
ANY_TAG_NOTE = " A production or unlisted host was seen in a log line that is not an HTTP client line; it still counts."


@dataclass(frozen=True)
class Backend:
    cls: str
    hosts_by_kind: Dict[str, List[str]]
    evidence: List[Tuple[str, str]]
    note: str = NOTE


def _bare(host: str) -> str:
    host = host.strip().lower().rstrip(".")
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _matches(host: str, entry: str) -> bool:
    entry = _bare(entry)
    return bool(entry) and (host == entry or host.endswith("." + entry))


def host_kind(host: str, profile: dict) -> str:
    """production, test, neutral or unlisted. Production is checked first."""
    hosts = profile.get("hosts") or {}
    for kind in ("production", "test", "neutral"):
        if any(_matches(host, entry) for entry in hosts.get(kind) or []):
            return kind
    return "unlisted"


def _host_in(text: str, patterns: dict) -> Optional[str]:
    for key in ("request", "response"):
        pattern = patterns.get(key)
        match = re.search(pattern, text) if pattern else None
        if not match:
            continue
        try:
            host = urlsplit(match.group("url")).hostname
        except ValueError:
            return None
        return host.lower().rstrip(".") if host else None
    return None


def call_host(line: str, profile: dict, any_tag: bool = False) -> Optional[str]:
    """The host a request or response line names, or None for any other line.

    A threadtime line counts only when its tag is an HTTP client tag (`http_tags` of the profile, else
    `redact.HTTP_TAGS`; a profile's list REPLACES the defaults, it does not add to them): another tag in
    the app's process that logs `--> GET https://...` is not a call the app's HTTP client made, and
    unknown is never treated as test. With `any_tag=True` the tag check is skipped: use it only to look
    for evidence that points away from test (see `counted_host`). The patterns are then tried on the
    whole line, then on its message part (loaded profiles anchor them with `^` and expect the message).
    A bare message, not a threadtime line, is matched as it is. A line that matches nothing gives None.

    The caller (the observer, step 7i, and 7m) must feed `classify` and `BackendWatch.see` only
    the app's own lines: filter by pid first, as prepare.py does with `redact.keep_line`.
    """
    patterns = profile.get("http_patterns") or {}
    text = line.rstrip("\r\n")
    parsed = detectors.parse_line(text)
    if not any_tag and parsed is not None and not redact.is_http_tag(parsed.tag, profile.get("http_tags") or redact.HTTP_TAGS):
        return None
    host = _host_in(text, patterns)
    if host is not None:
        return host
    if parsed is not None and parsed.msg != text:
        return _host_in(parsed.msg, patterns)
    return None


def _counted(line: str, profile: dict) -> Tuple[Optional[str], bool]:
    """(host, True when only the any-tag rule counted it)."""
    host = call_host(line, profile)
    if host is not None:
        return host, False
    host = call_host(line, profile, any_tag=True)
    if host is not None and host_kind(host, profile) in ("production", "unlisted"):
        return host, True
    return None, False


def counted_host(line: str, profile: dict) -> Optional[str]:
    """The host of a line that counts as evidence. The tag filter only holds back evidence that points
    toward test (test and neutral hosts): a production or unlisted host counts from ANY tag of the app's
    lines, so a second client under another tag can still pull the class away from test."""
    return _counted(line, profile)[0]


def classify(lines, profile: Optional[dict]) -> Backend:
    profile = profile or {}
    hosts_by_kind = {kind: [] for kind in KINDS}
    evidence = []
    tagged, any_only = set(), set()
    for line in lines:
        host, via_any_tag = _counted(line, profile)
        if host is None:
            continue
        (any_only if via_any_tag else tagged).add(host)
        kind = host_kind(host, profile)
        if host not in hosts_by_kind[kind]:
            hosts_by_kind[kind].append(host)
            evidence.append((host, kind))
    if hosts_by_kind["production"]:
        cls = PRODUCTION
    elif hosts_by_kind["unlisted"] or not hosts_by_kind["test"]:
        cls = UNKNOWN
    else:
        cls = TEST
    note = NOTE
    if not evidence:
        note = "No calls were seen. " + NOTE
    if any_only - tagged:
        note += ANY_TAG_NOTE
    return Backend(cls, hosts_by_kind, evidence, note)


class BackendWatch:
    """Watches the log for the whole run. Under test, a production or unlisted host stops input."""

    def __init__(self, backend: Backend, profile: Optional[dict]):
        self.cls = backend.cls
        self.profile = profile or {}
        self.trigger = None  # (host, kind) that ended the test class

    def see(self, line: str) -> Optional[str]:
        if self.cls != TEST:
            return None
        host = counted_host(line, self.profile)
        if host is None:
            return None
        kind = host_kind(host, self.profile)
        if kind in ("production", "unlisted"):
            self.cls = PRODUCTION
            self.trigger = (host, kind)
            return "stop"
        return None
