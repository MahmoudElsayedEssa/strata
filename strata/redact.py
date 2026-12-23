"""Text evidence: keep little, then redact (FR-S7): secrets, tokens, phone and card numbers, e-mail addresses, one-time
codes and device paths. Best effort, never "safe".

Every pass has a cheap gate (a word or a sign without which it cannot match), because most text holds nothing to redact.
"""
import functools
import re
import xml.etree.ElementTree as ElementTree
from typing import Optional

from strata.logline import parse

REDACTED = "<redacted>"

DEFAULT_HTTP_PATTERNS = {
    "request": r"^--> (?P<method>[A-Z]+) (?P<url>https?://\S+)",
    "response": r"^<-- (?P<status>\d{3})\b.*?(?P<url>https?://\S+?)(?: \((?P<ms>\d+)ms\))?\s*$",
}

HTTP_TAGS = ("okhttp", "httplogging", "retrofit")  # a call to a test host counts only from these: see `backend.call_host`
SYSTEM_TAGS = ("ActivityTaskManager", "ActivityManager", "AndroidRuntime")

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
_BEARER = re.compile(r"Bearer\s+[\w\-.~+/=]{6,}", re.I)
_JWT = re.compile(r"eyJ[\w\-]{5,}\.eyJ[\w\-]{5,}\.[\w\-]*")
_PLUS_NUMBER = re.compile(r"\+\d[\d \-]{8,14}\d")
_EMAIL = re.compile(r"(?<![\w.%+-])[\w.%+-]+(?:@|%40)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_LONG_NUMBER = re.compile(r"\d{10}|\d{3}[ -]\d{3,6}[ -]\d{4}")  # the gate of the passes below: each needs one of the two
_NUMBERS = [
    re.compile(r"(?<!\d)00\d{10,13}(?!\d)"),
    re.compile(r"(?<!\d)0\d{2,3}[ -]\d{3,4}[ -]\d{4}(?!\d)"),
    re.compile(r"(?<!\d)0\d{9,10}(?!\d)"),
    re.compile(r"(?<!\d)(?:20)?1[0125]\d{8}(?!\d)"),
    re.compile(r"(?<!\d)971(?:5\d{8}|\d{8})(?!\d)"),
]
_CARD = re.compile(  # in one piece or as it is printed on the card; an expiry date or a full stop may follow
    r"(?<!\w)(?<!\d\.)(?:\d{15,19}|\d{4}([ -])\d{4}\1\d{4}\1\d{4}(?:\1\d{3})?|\d{4}([ -])\d{6}\2\d{5})(?!\w|\.\d)")
_CODE_WORDS = ("otp", "verification", "activation", "one-time", "one time", "رمز", "كود")
_ONE_TIME_CODE = re.compile(
    r"(?P<key>(?:\botp\b|(?:verification|activation|one[- ]time) (?:code|password)|رمز|كود)[^\d\n]{0,15})(?<!\d)\d{4,8}(?!\d)", re.I)

# The name of a secret. A search starts at the word itself and not at the start of the name that holds it: `accessToken`
# is found at `Token`, and what stands before it stays where it is.
_SECRET = (r"(?:token|api[_-]?key|password|passwd|pwd|secret(?:[_-]?key)?|private[_-]?key|authorization|session[_-]?id|jsessionid)")
_WHOLE_WORD = (r"(?:\bsid|\b(?:msisdn|otp|pin(?:[_-]?code)?|passcode|cvv2?|cvc)|"
               r"\bpass(?![ \t]*:[ \t]*(?:\d|true\b|false\b|null\b)))")
_KEY_WORDS = ("token", "api", "pass", "pwd", "secret", "private", "authori", "session", "sid", "msisdn", "otp", "pin", "cvv", "cvc")
_KEY_START = r"(?:" + _SECRET + r"|" + _WHOLE_WORD + r")"
_KEY_NAME = r"(?:\b\w*" + _SECRET + r"|" + _WHOLE_WORD + r")"  # the whole name, for where a value must stop before it
# the key, its (possibly escaped) closing quote, the separator
_NAME_SEP_NO_BLANKS = _KEY_START + r"(?:\\?[\"'])?[ \t]*[:=]"
_KEY_SEP = _NAME_SEP_NO_BLANKS + r"[ \t]*"
_ANY_KEY = re.compile(_NAME_SEP_NO_BLANKS, re.I)  # the gate of the passes for a key and its value: each starts with it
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
    r"(?:(?:Bearer|Basic|Token|Digest)[ \t]+)?)(?:" + _KEY_AHEAD + r"[ \t]*(?:(?:Bearer|Basic|Token|Digest)[ \t]+)?)*" + _VALUE_CHAR + r"(?:(?!" + _KEY_AHEAD + r")" + _VALUE_CHAR + r")*", re.I)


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


def _hide_card(match):
    """The number, hidden when its check digit is right (Luhn): about 1 in 10 other numbers of that length pass too."""
    digits = [int(c) for c in match.group(0) if c.isdigit()][::-1]
    total = sum(digits[0::2]) + sum(sum(divmod(2 * digit, 10)) for digit in digits[1::2])
    return match.group(0) if total % 10 else REDACTED


def _keep_key(match):
    return match.group("key") + REDACTED


def redact(text, extra_patterns=()):
    """Replace secret-looking parts with <redacted>. The profile's patterns are added.

    The order: cookie and digest, quoted values, a secret key's path value, key and value, one-time codes, whole tokens
    and numbers, the profile's `extra_patterns`, then the path mask. So a profile pattern sees the path as logged, never
    `<path>`."""
    # the patterns ignore case as `re` does: a Turkish dotless i and a long s count as i and s
    out, low = text, text.casefold().replace("\u0131", "i").replace("\u0307", "")
    if "cookie" in low:
        out = _COOKIE_TO_END.sub(_keep_key, out)
    if "digest" in low:
        out = _DIGEST_TO_END.sub(_keep_key, out)
    if any(word in low for word in _KEY_WORDS) and _ANY_KEY.search(out):
        for quoted in _QUOTED_VALUES:
            out = quoted.sub(_redact_quoted, out)
        out = _KEY_THEN_PATH.sub(_redact_key_path, out)
        out = _KEY_THEN_VALUE.sub(_redact_value, out)
    if any(word in low for word in _CODE_WORDS):
        out = _ONE_TIME_CODE.sub(_keep_key, out)
    if "bearer" in low:
        out = _BEARER.sub(REDACTED, out)
    if "eyJ" in out:
        out = _JWT.sub(REDACTED, out)
    if "@" in out or "%40" in out:
        out = _EMAIL.sub(REDACTED, out)
    if "+" in out:
        out = _PLUS_NUMBER.sub(REDACTED, out)
    if _LONG_NUMBER.search(out):
        for number in _NUMBERS:
            out = number.sub(REDACTED, out)
        out = _CARD.sub(_hide_card, out)
    for pattern in extra_patterns or ():
        out = re.sub(pattern, REDACTED, out)
    if "/data/" in out or "/storage/" in out or "/sdcard/" in out:
        out = _APP_PATH.sub(_mask_path, out)
    return out


# What a UI dump says about the shape of the screen: never about the person. Every other attribute is redacted.
_TREE_SHAPE = frozenset((
    "index", "class", "package", "checkable", "checked", "clickable", "enabled", "focusable", "focused",
    "scrollable", "long-clickable", "password", "selected", "bounds", "rotation", "drawing-order", "visible-to-user"))


def redact_tree(xml, extra_patterns=()) -> Optional[str]:
    """A `uiautomator dump` with its texts redacted, still a tree that can be read; None when `xml` is not one."""
    try:
        root = ElementTree.fromstring((xml or "").strip().encode("utf-8"))
    except (ElementTree.ParseError, ValueError, RecursionError):  # ValueError: a lone surrogate cannot be encoded
        return None
    for node in root.iter():
        for name, value in node.attrib.items():
            if name not in _TREE_SHAPE:
                node.set(name, redact(value, extra_patterns))
        if node.get("password") == "true":
            node.set("text", REDACTED)
    return ElementTree.tostring(root, encoding="unicode")


def redaction_note():
    return ("Redaction is best effort and can miss secrets. Treat this evidence as "
            "private: it is not safe to share as it is.")


@functools.lru_cache(maxsize=8)
def _name_of(package):
    return re.compile(r"(?<![\w.])" + re.escape(package) + r"(?![\w-]|\.\w)")


def keep_line(line, app_pids, package):
    """Keep the app's own lines and the system's lines about the app; drop the rest."""
    line = parse(line)
    if line is None:
        return False
    return line.pid in app_pids or (line.tag in SYSTEM_TAGS and _name_of(package).search(line.msg) is not None)


def is_http_tag(tag, http_tags=HTTP_TAGS):
    """True when the log tag contains one of the HTTP client tag names, ignoring case.

    The match is a substring: a short custom tag such as `net` also matches `NetworkAnalytics`.
    """
    low = tag.lower()
    return any(name.lower() in low for name in http_tags)


_URL = re.compile(r"(?:\w+://)?(?:[^/?#]*@)?(?P<host>[^/:?#]+)(?::\d+)?(?P<path>[^?#]*)(?:\?(?P<query>[^#]*))?")


def reduce_http(line, patterns):
    """Method, host, path (query names only), status, ms; None for anything else."""
    line = parse(line)
    if line is None:
        return None
    found = re.search(patterns["request"], line.msg) or re.search(patterns["response"], line.msg)
    url = _URL.match(found["url"]) if found else None
    if url is None:
        return None
    groups = found.groupdict()
    path = url["path"] or "/"
    if url["query"] is not None:
        path += "?" + "&".join(part.split("=", 1)[0] for part in url["query"].split("&") if "=" in part)
    status, ms = groups.get("status"), groups.get("ms")
    return {"method": groups.get("method"), "host": url["host"], "path": path,
            "status": int(status) if status else None, "ms": int(ms) if ms else None}


def format_http(reduced):
    head = reduced["method"] if reduced["method"] else str(reduced["status"])
    text = f"{head} {reduced['host']}{reduced['path']}"
    if reduced["method"] and reduced["status"]:
        text = f"{reduced['status']} {text}"
    if reduced["ms"] is not None:
        text += f" ({reduced['ms']}ms)"
    return text


def evidence_text(line, patterns, extra_patterns=(), http_tags=HTTP_TAGS):
    """What may be stored of a line of the app: reduced HTTP, redacted text, or None (what else an HTTP client logs)."""
    line = parse(line)
    if line is None:
        return None
    reduced = reduce_http(line, patterns)
    if reduced:
        return redact(format_http(reduced), extra_patterns)
    return None if is_http_tag(line.tag, http_tags) else redact(line.text, extra_patterns)
