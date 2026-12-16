"""Backend class from the hosts the app really calls (FR-S2). Unknown is never treated as test."""
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from strata import detectors

TEST, PRODUCTION, UNKNOWN = "test", "production", "unknown"
KINDS = ("production", "test", "neutral", "unlisted")

NOTE = (
    "Only calls through the app's logged HTTP client are seen; calls from web views, "
    "Flutter and image loading are not seen."
)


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


def call_host(line: str, profile: dict) -> Optional[str]:
    """The host a request or response line names, or None for any other line.

    The patterns are tried on the whole line first, then on the message part of a threadtime
    line: loaded profiles anchor them with `^` and expect the message. A line that matches
    neither gives None, never a guess.
    """
    patterns = profile.get("http_patterns") or {}
    text = line.rstrip("\r\n")
    host = _host_in(text, patterns)
    if host is not None:
        return host
    parsed = detectors.parse_line(text)
    if parsed is not None and parsed.msg != text:
        return _host_in(parsed.msg, patterns)
    return None


def classify(lines, profile: Optional[dict]) -> Backend:
    profile = profile or {}
    hosts_by_kind = {kind: [] for kind in KINDS}
    evidence = []
    for line in lines:
        host = call_host(line, profile)
        if host is None:
            continue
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
        host = call_host(line, self.profile)
        if host is None:
            return None
        kind = host_kind(host, self.profile)
        if kind in ("production", "unlisted"):
            self.cls = PRODUCTION
            self.trigger = (host, kind)
            return "stop"
        return None
