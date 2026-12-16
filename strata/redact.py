"""Text evidence: keep little, then redact (FR-S7): secrets, tokens, phone numbers and device paths.
Best effort, never "safe"."""
import re

REDACTED = "<redacted>"

DEFAULT_HTTP_PATTERNS = {
    "request": r"^--> (?P<method>[A-Z]+) (?P<url>https?://\S+)",
    "response": r"^<-- (?P<status>\d{3})\b.*?(?P<url>https?://\S+?)(?: \((?P<ms>\d+)ms\))?\s*$",
}

HTTP_TAGS = ("okhttp", "httplogging", "retrofit")
SYSTEM_TAGS = ("ActivityTaskManager", "ActivityManager", "AndroidRuntime")

_LINE = re.compile(
    r"^\d\d-\d\d \d\d:\d\d:\d\d\.\d+\s+(?P<pid>\d+)\s+\d+\s+[VDIWEF]\s+(?P<tag>\S+?)\s*:\s?(?P<msg>.*)$")

# Device paths hold personal names (a file named after a user, a downloaded document): after the
# app's own folders and the shared storage only the root stays. The mask runs to the next `: `, ` (`,
# quote, comma, tab, `\r` or the end of the line, not to the first space, so a name with spaces
# (`Ahmed Salem CV.pdf`) is masked whole. Accepted gaps (best effort): a name that itself holds an
# apostrophe, a comma or ` (` (`Ahmed's CV.pdf`, `Salem, Ahmed.pdf`, `CV (Ahmed Salem).pdf`) ends the mask
# there and leaves the rest. `)`, `]`, `;`, `<` and `>` do not end it: that over-masks (a bracketed path
# loses its closing bracket and what follows on the line), so some evidence is lost and signatures differ
# from older runs once. `/system/...` and `/data/app/...` have no personal data and native frames need
# them, so they are left alone. The mask runs after the secret passes, so it cannot hide a `key: value`.
PATH_MASK = "<path>"
_PATH_ROOT = (r"/data/user/[0-9]+/[\w.]+/|/data/data/[\w.]+/|/data/user_de/[0-9]+/[\w.]+/|"
              r"/storage/emulated/[0-9]+/|/storage/self/primary/|/storage/[0-9A-F]{4}-[0-9A-F]{4}/|"
              r"/data/media/[0-9]+/|/mnt/sdcard/|/sdcard/")
_PATH_REST = r"(?:(?!: | \()[^\"',\n\r\t])+"
_APP_PATH = re.compile(r"(?<![\w.~-])(?P<root>" + _PATH_ROOT + r")" + _PATH_REST)
_COOKIE_TO_END = re.compile(r"(?P<key>\b(?:set-)?cookies?[\"']?[ \t]*[:=][ \t]*[\"']?).*$", re.I | re.M)
_DIGEST_TO_END = re.compile(r"(?P<key>\bDigest[ \t]+)(?=\w+=).*$", re.I | re.M)
_REPLACED_WHOLE = [
    re.compile(r"Bearer\s+[\w\-.~+/=]{6,}", re.I),
    re.compile(r"eyJ[\w\-]{5,}\.eyJ[\w\-]{5,}\.[\w\-]*"),
    re.compile(r"\+\d[\d \-]{8,14}\d"),
    re.compile(r"(?<!\d)00\d{10,13}(?!\d)"),
    re.compile(r"(?<!\d)0\d{2,3}[ -]\d{3,4}[ -]\d{4}(?!\d)"),
    re.compile(r"(?<!\d)0\d{9,10}(?!\d)"),
    re.compile(r"(?<!\d)(?:20)?1[0125]\d{8}(?!\d)"),
]
_KEY_NAME = (r"(?:\b\w*(?:token|api[_-]?key|password|passwd|pwd|secret(?:[_-]?key)?|private[_-]?key|"
             r"authorization|session[_-]?id|jsessionid)|\bsid|"
             r"\bpass(?![ \t]*:[ \t]*(?:\d|true\b|false\b|null\b)))")
# the key, its (possibly escaped) closing quote, the separator
_NAME_SEP_NO_BLANKS = _KEY_NAME + r"(?:\\?[\"'])?[ \t]*[:=]"
_KEY_SEP = _NAME_SEP_NO_BLANKS + r"[ \t]*"
# a value in quotes: up to the matching quote (an escaped character inside does not
# end it) or, when the quote never closes, to the end of the line
_QUOTED_VALUES = [
    re.compile(r"(?P<key>" + _KEY_SEP + q + r")(?:\\.|[^\\" + q + r"\n])*", re.I)
    for q in ('"', "'")
] + [
    # the value of a JSON string inside a string: ends at the first escaped quote
    # that is not itself preceded by a backslash
    re.compile(r"(?P<key>" + _KEY_SEP + r"\\[\"'])(?:.*?(?=(?<!\\)\\[\"'])|.*$)", re.I | re.M),
]
# a secret key whose value is a device path: redacted to the end of the path (a name may hold spaces),
# not to its first space, which `_KEY_THEN_VALUE` would do. The path stops before anything that looks like
# `key:` or `key=` (any shape: after a space, a dot, a bracket, a slash), so a later secret is left to
# `_KEY_THEN_VALUE` and is never swallowed here.
_KEY_AHEAD = _KEY_NAME + r"(?:\\?[\"'])?[ \t]*[:=]"
_KEY_THEN_PATH = re.compile(
    r"(?P<key>" + _KEY_SEP + r")[\[(]?(?:" + _PATH_ROOT + r")(?:(?!: | \()(?!" + _KEY_AHEAD + r")[^\"',\n\r\t])+", re.I)
# `<redacted>` (with the scheme before it) that is already the whole value is left alone: a second pass
# changes nothing, and the colon or dot after it (`token=<redacted>: open failed`) is not eaten. It is
# tested right after the separator, before any blank, so the blanks that follow cannot backtrack past it.
_ALREADY = r"(?![ \t]*(?:(?:Bearer|Basic|Token|Digest)[ \t]+)?" + re.escape(REDACTED) + r"(?=[:.]*(?:\s|$)))"
_VALUE_CHAR = r"(?:[^\s\"'&,;})\]\\]|\\(?![\"']))"
# a value ends before anything that looks like `key:` or `key=` (the next secret's name is not eaten);
# its first character is always taken, so `token=mytoken:x` is one value; key names met at the very
# start (`token: password: x`, an empty value) is redacted with the value after it (one name is over-masked,
# no secret is left)
_KEY_THEN_VALUE = re.compile(
    r"(?P<key>" + _NAME_SEP_NO_BLANKS + _ALREADY + r"[ \t]*(?:[\[(][ \t]*)?(?:\\?[\"'])?"
    r"(?:(?:Bearer|Basic|Token|Digest)[ \t]+)?)(?:" + _KEY_AHEAD + r"[ \t]*)*" + _VALUE_CHAR + r"(?:(?!" + _KEY_AHEAD + r")" + _VALUE_CHAR + r")*", re.I)


_QUOTE_THEN_SEP = re.compile(r"[\"'][ \t]*[:=]")
_KEY_ONLY = re.compile(_KEY_NAME, re.I)


def _redact_quoted(match):
    """A quoted value, unless it is only a key name followed by `:` or `=` (then the value pass takes it)."""
    quoted = match.group(0)[len(match.group("key")):]
    if _QUOTE_THEN_SEP.match(match.string, match.end()) and _KEY_ONLY.fullmatch(quoted):
        return match.group(0)
    return match.group("key") + REDACTED


def _redact_value(match):
    """`key` and `<redacted>`; a space keeps the redaction apart from the key the value stopped before
    (`token: abc{password: x` gives `token: <redacted> password: <redacted>`: the punctuation before a
    stopped-at key is dropped)."""
    after = match.string[match.end():match.end() + 1]
    key = match.group("key")
    # a quoted key name swallowed with the value (`token: "secret": x`): its closing quote goes back
    close = key[-1] if key[-1:] in ("\"", "'") and key[-1] in match.group(0)[len(key):] else ""
    return key + REDACTED + close + (" " if after.isalnum() or after == "_" else "")


def _mask_path(match):
    """The root and the mask; a colon or dot that ends the sentence (`: No such file`) stays outside."""
    rest = match.group(0)[len(match.group("root")):]
    tail = rest[len(rest.rstrip(": .")):]
    return match.group("root") + PATH_MASK + tail


def _redact_key_path(match):
    """`key` and the redacted path; a colon, space or dot that ends the sentence stays outside, as in
    `_mask_path`. When the path stopped before a following secret key, a space keeps the two apart so the
    next pass finds that key."""
    rest = match.group(0)[len(match.group("key")):]
    tail = rest[len(rest.rstrip(": .")):]
    after = match.string[match.end():match.end() + 1]
    if (after.isalnum() or after == "_") and not tail.endswith((" ", "\t")):
        tail += " "
    return match.group("key") + REDACTED + tail


def redact(text, extra_patterns=()):
    """Replace secret-looking parts with <redacted>. The profile's patterns are added.

    The order: cookie and digest, quoted values, a secret key's path value, key and value, whole tokens,
    the profile's `extra_patterns`, then the path mask. So a profile pattern sees the path as logged, never
    `<path>`."""
    out = _COOKIE_TO_END.sub(lambda m: m.group("key") + REDACTED, text)
    out = _DIGEST_TO_END.sub(lambda m: m.group("key") + REDACTED, out)
    for quoted in _QUOTED_VALUES:
        out = quoted.sub(_redact_quoted, out)
    out = _KEY_THEN_PATH.sub(_redact_key_path, out)
    out = _KEY_THEN_VALUE.sub(_redact_value, out)
    for pattern in _REPLACED_WHOLE:
        out = pattern.sub(REDACTED, out)
    for pattern in extra_patterns or ():
        out = re.sub(pattern, REDACTED, out)
    return _APP_PATH.sub(_mask_path, out)


def redaction_note():
    return ("Redaction is best effort and can miss secrets. Treat this evidence as "
            "private: it is not safe to share as it is.")


def _parse(line):
    return _LINE.match(line)


def _package_in(text, package):
    return re.search(r"(?<![\w.])" + re.escape(package) + r"(?![\w-]|\.\w)", text) is not None


def keep_line(line, app_pids, package):
    """Keep the app's own lines and the system's lines about the app; drop the rest."""
    m = _parse(line)
    if not m:
        return False
    if int(m.group("pid")) in {int(p) for p in app_pids}:
        return True
    return m.group("tag") in SYSTEM_TAGS and _package_in(m.group("msg"), package)


def is_http_tag(tag, http_tags=HTTP_TAGS):
    """True when the log tag contains one of the HTTP client tag names, ignoring case.

    The match is a substring: a short custom tag such as `net` also matches `NetworkAnalytics`.
    """
    return any(t.lower() in tag.lower() for t in http_tags)


def reduce_http(line, patterns):
    """Method, host, path (query names only), status, ms; None for anything else."""
    m = _parse(line)
    if not m:
        return None
    msg = m.group("msg")
    request = re.search(patterns["request"], msg)
    response = None if request else re.search(patterns["response"], msg)
    found = request or response
    if not found:
        return None
    groups = found.groupdict()
    url = re.match(r"(?:\w+://)?(?:[^/?#]*@)?(?P<host>[^/:?#]+)(?::\d+)?(?P<path>[^?#]*)(?:\?(?P<query>[^#]*))?",
                   groups["url"])
    if not url:
        return None
    path = url.group("path") or "/"
    if url.group("query") is not None:
        names = [p.split("=", 1)[0] for p in url.group("query").split("&") if "=" in p]
        path += "?" + "&".join(names)
    status = groups.get("status")
    ms = groups.get("ms")
    return {
        "method": groups.get("method"),
        "host": url.group("host"),
        "path": path,
        "status": int(status) if status else None,
        "ms": int(ms) if ms else None,
    }


def format_http(reduced):
    head = reduced["method"] if reduced["method"] else str(reduced["status"])
    text = f"{head} {reduced['host']}{reduced['path']}"
    if reduced["method"] and reduced["status"]:
        text = f"{reduced['status']} {text}"
    if reduced["ms"] is not None:
        text += f" ({reduced['ms']}ms)"
    return text


def evidence_line(line, app_pids, package, patterns, extra_patterns=(), http_tags=HTTP_TAGS):
    """What may be stored for one log line: reduced HTTP, redacted text, or None."""
    if not keep_line(line, app_pids, package):
        return None
    reduced = reduce_http(line, patterns)
    if reduced:
        return redact(format_http(reduced), extra_patterns)
    if is_http_tag(_parse(line).group("tag"), http_tags):
        return None
    return redact(line, extra_patterns)
