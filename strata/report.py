"""report.html: the run as one static page (FR-R2, FR-R3, FR-R4, FR-R7, FR-S13).

The page is built from `results.json` alone, holds its own CSS, loads nothing, and escapes every value. A shareable copy
(FR-S13) leaves out captures, UI dumps and raw log lines.
"""

import html
import ipaddress
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from strata import redact, rules
from strata.errors import Refused
from strata.measure import COMPARE_NOTE

ACCOUNT_NOTE = "This report holds captures; each one shows a logged-in account."
# The line results.json notes carry; the shareable copy drops these two only. Step 7m's results writer must write exactly
# CAPTURE_NOTE (or import it): any other wording stays in the shareable copy.
CAPTURE_NOTE = "Captures show a logged-in account."
HOST_LEFT_OUT = "a host not on the test list"
HOST_MARK = "[host]"
SHAREABLE_NOTE = ("This shareable copy leaves out captures, UI dumps, raw log lines, the device serial and the backend hosts the run saw; "
                  "other host names are left out where Strata recognises them. "
                  "It keeps redacted stacks, signatures, statistics and replay commands. "
                  "Redaction is best effort: stacks, signatures and notes may still hold personal data; "
                  "read it before you send it.")
TAPS_SENT = ("random taps were sent to a production backend at the owner's risk; blocked screens lower the risk, "
             "they do not remove it.")
BATTERY_NOTE = "battery temperature not available"
STACK_LINES = 200
NOISE_NOTE = "A test flagged with noise had a heap dump or a hot device: its frame and CPU figures are skewed."
NOT_AVAILABLE = "n/a"
REPORT_NAME = "report.html"
SHAREABLE_NAME = "report-shareable.html"
RESULTS_NAME = "results.json"

STATUS_MARKS = {"completed": "✓", "stopped": "■", "interrupted": "⚠", "refused": "✕", "running": "…"}
STATE_MARKS = {"passed": "✓", "found": "!", "aborted": "■", "error": "✕", "notrun": "–"}
STATE_ORDER = ("passed", "found", "aborted", "error", "notrun")
KIND_ORDER = ("crash", "native-crash", "anr", "process-death", "leak", "strictmode", "http-error", "http-loop", "input-escaped")
HISTORY_ORDER = ("new", "seen")

COLUMNS = ("Test", "Screen", "Recipe", "Seed", "Events", "Stressors", "No effect", "Recoveries", "Reopens", "Findings",
           "Janky %", "p90 frame ms", "CPU s", "Memory start MB", "Memory peak MB", "Memory end MB", "HTTP requests",
           "HTTP errors", "HTTP p90 ms", "Launch ms", "Noise")

STYLE = """
:root{--ground:#f3f1ec;--surface:#fbfaf7;--sunken:#e9e5de;--line:#d8d2c8;--ink:#1b1916;--muted:#5b554d;--pass:#08684e;
--pass-soft:#d9ede5;--found:#a33a06;--found-soft:#f6e0d3;--aborted:#765200;--aborted-soft:#f2e8cc;--error:#8f3368;
--error-soft:#f2dfe9;--notrun-soft:#e6e2db;--test:#175d86;--test-soft:#d9e9f3;--hazard:#e8b400}
*{box-sizing:border-box}
body{margin:0;background:var(--ground);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:19px;margin:32px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}
h3{font-size:16px;margin:20px 0 8px;text-transform:none}h4{font-size:15px;margin:0 0 6px;word-break:break-word}
.muted{color:var(--muted)}.small{font-size:13px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 16px;margin:8px 0}dt{color:var(--muted)}dd{margin:0}
.banner{border:1px solid var(--hazard);border-left:6px solid var(--hazard);background:var(--aborted-soft);padding:8px 12px;margin:12px 0}
.banner.bad{border-color:var(--error);background:var(--error-soft)}
.status{display:inline-block;padding:0 8px;border-radius:3px;font-weight:600;background:var(--sunken)}
.status.completed,.state.passed{background:var(--pass-soft);color:var(--pass)}
.status.refused,.state.error{background:var(--error-soft);color:var(--error)}
.status.interrupted,.status.stopped,.state.aborted{background:var(--aborted-soft);color:var(--aborted)}
.state.found{background:var(--found-soft);color:var(--found)}.state.notrun{background:var(--notrun-soft)}
.state{display:inline-block;padding:0 6px;border-radius:3px;font-weight:600}
.finding{background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:12px 16px;margin:8px 0}
pre,code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px}
pre{background:var(--sunken);padding:8px 12px;overflow-x:auto;margin:8px 0;white-space:pre-wrap;word-break:break-word}
ul{margin:4px 0;padding-left:20px}ul.log{list-style:none;padding:0;background:var(--sunken)}ul.log li{padding:0 8px}
.table-wrap{overflow-x:auto}table{border-collapse:collapse;background:var(--surface);width:100%;font-size:13px}
th,td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}th{background:var(--sunken)}
a{color:var(--test)}
"""


def render(results, shareable=False):
    results = results if isinstance(results, dict) else {}
    if shareable:
        results = _without_private_names(results)
    body = [
        _header(results, shareable),
        _findings(results, shareable),
        _tests(results, shareable),
        _stressors(results),
        _strata_errors(results),
        _notes(results, shareable),
    ]
    run_id = _text(results.get("runId")) or "run"
    title = "Strata report %s%s" % (run_id, " (shareable)" if shareable else "")
    return ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            "<title>%s</title>\n<style>%s</style>\n</head>\n<body>\n<main>\n%s\n</main>\n</body>\n</html>\n"
            % (_e(title), STYLE, "\n".join(body)))


def write(folder, results=None, shareable=False):
    folder = Path(folder)
    if results is None:
        results = _read_results(folder / RESULTS_NAME)
    path = folder / (SHAREABLE_NAME if shareable else REPORT_NAME)
    _write_private(path, render(results, shareable))
    return path


def _read_results(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as problem:
        raise Refused("Cannot read %s: %s" % (path, problem)) from problem
    if not isinstance(data, dict):
        raise Refused("Cannot read %s: it is not a results file" % path)
    return data


def _write_private(path, text):
    descriptor, temp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


# Bidirectional controls and direction marks would reorder the words around them: show them as text (Arabic letters are
# untouched, NFR-4).
_BIDI = re.compile("[\u202a-\u202e\u2066-\u2069\u200e\u200f\u061c]")

# Shareable copy (FR-S13): the device serial and the backend hosts are left out of every text, best effort.
# Known gaps, named on purpose: (1) only hosts the run saw are known (results.json does not carry the profile's hosts, FR-R7),
# so a 2-label host the run never saw (foo.eg) is not guessed and can leak; (2) dict keys are never scrubbed, only values;
# (3) a serial under 4 characters is not scrubbed: too likely to hit ordinary words; (4) the guess takes a package whose root
# is a country code (eg.etisalat.app) and R8-obfuscated frames (c.b.a.dk) for hosts and replaces them, on purpose.
# An address with a port is the serial only when it is the device's own (the serial pattern); any other is a host (IPv4 rule),
# but in the no-guess fields (app, runId, folder, dates) it is scrubbed only when it is the serial or a seen host.
# (5) A name after "_" or after a letter outside ASCII is read as a name of its own, so my_config.json.gz can be taken for a
# host; a known host joined to such text is left out all the same. A prefix before a known host is at most 8 labels (bounded
# on purpose: a longer dotted string would take quadratic time), so labels beyond the 8th stay
# (a.b.c.d.e.f.g.h.i.j.k.mab.etisalat.com.eg gives a.b.c.[host]). A hyphen after a known host does not hide it.
_SERIAL_FORMS = re.compile(r"emulator-[0-9]+")
_IPV4 = re.compile(r"(?<![0-9.])[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?::[0-9]+)?(?![0-9])")
_IPV6 = re.compile(r"\[[0-9A-Fa-f:.]+\](?::[0-9]{1,5})?|(?<![\w:.])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![\w:])")
_NAME_TOKEN = re.compile(r"(?<![A-Za-z0-9-])(?:[A-Za-z0-9-]+\.)+[A-Za-z0-9-]+(?::[0-9]{1,5})?(?![A-Za-z0-9-])")
_BACKEND_CHANGED = re.compile(r"(backend changed: ).*")
_BACKEND_CHANGED_HOST = re.compile(r"backend changed: ([^\s,;]+)")
SERIAL_LEFT_OUT = "[serial]"
_PACKAGE_ROOTS = frozenset({"com", "org", "net", "io", "java", "javax", "android", "androidx", "kotlin", "kotlinx", "dalvik",
                            "libcore", "sun", "okhttp3", "retrofit2", "dagger"})
_GENERIC_TLDS = frozenset({"com", "net", "org", "info", "biz", "dev", "app", "local", "internal", "test", "example"})
# Parts of results.json that are never hosts: a versionName such as 37.6.0.1 is not an address.
_NO_GUESS_KEYS = frozenset({"schema", "runId", "folder", "startedAt", "endedAt", "app"})


def _looks_like_host(token):
    labels = token.split(":")[0].lower().split(".")
    if labels[0] in _PACKAGE_ROOTS:
        return False
    if labels[-1] in _GENERIC_TLDS:
        return True
    return len(labels) >= 3 and len(labels[-1]) == 2 and labels[-1].isalpha()


def _known_hosts(results):
    """The hosts this run saw: backend evidence, hosts named in the backend reason and notSeen, and a backend change."""
    backend = _dict(results.get("backend"))
    found = []
    for entry in _dicts(backend.get("evidence")):
        if isinstance(entry.get("host"), str) and entry["host"].strip():
            found.append(entry["host"].strip().lower().rstrip("."))
    for text in (backend.get("reason"), backend.get("notSeen")):
        if not isinstance(text, str):
            continue
        found += [match.group(0).split(":")[0] for match in _IPV4.finditer(text)]
        for match in _NAME_TOKEN.finditer(text):
            labels = match.group(0).split(":")[0].lower().split(".")
            if len(labels) >= 2 and len(labels[-1]) >= 2 and labels[0] not in _PACKAGE_ROOTS:
                found.append(".".join(labels))
    for test in _dicts(results.get("tests")):
        if isinstance(test.get("reason"), str):
            for match in _BACKEND_CHANGED_HOST.finditer(test["reason"]):
                host = match.group(1).rstrip(".)").lower()
                if "." in host or ":" in host:
                    found.append(host)
    return list(dict.fromkeys(found))


def _known_pattern(hosts):
    if not hosts:
        return None
    names = "|".join(re.escape(host) for host in sorted(hosts, key=len, reverse=True))
    return re.compile(r"(?<![A-Za-z0-9-])(?:[A-Za-z0-9-]+\.){0,8}(?:%s)(?::[0-9]{1,5})?(?![A-Za-z0-9])" % names, re.IGNORECASE)


def _ipv6_part(match):
    text = match.group(0)
    core = text[1:text.index("]")] if text.startswith("[") else text
    try:
        ipaddress.IPv6Address(core)
    except ValueError:
        return text
    return HOST_MARK


def _name_part(match):
    return HOST_MARK if _looks_like_host(match.group(0)) else match.group(0)


def _scrub_text(text, serial_pattern, known, guess):
    if serial_pattern:
        text = serial_pattern.sub(SERIAL_LEFT_OUT, text)
    text = _SERIAL_FORMS.sub(SERIAL_LEFT_OUT, text)
    text = _BACKEND_CHANGED.sub(lambda match: match.group(1) + HOST_LEFT_OUT, text)
    if guess:
        text = _IPV4.sub(HOST_MARK, _IPV6.sub(_ipv6_part, text))
    if known:
        text = known.sub(HOST_MARK, text)
    if guess:
        text = _NAME_TOKEN.sub(_name_part, text)
    return text


def _scrub(value, serial_pattern, known, guess):
    """New containers with every string scrubbed; dict keys stay as they are; numbers, bools and None pass through."""
    if isinstance(value, str):
        return _scrub_text(value, serial_pattern, known, guess)
    if isinstance(value, list):
        return [_scrub(item, serial_pattern, known, guess) for item in value]
    if isinstance(value, dict):
        return {key: _scrub(item, serial_pattern, known, guess) for key, item in value.items()}
    return value


def _without_private_names(results):
    """A copy of the results for the shareable page: the serial and the hosts replaced in every text."""
    serial = _text(_dict(results.get("device")).get("serial"))
    serial_pattern = re.compile(re.escape(serial), re.IGNORECASE) if len(serial) >= 4 else None
    known = _known_pattern(_known_hosts(results))
    return {key: _scrub(value, serial_pattern, known, key not in _NO_GUESS_KEYS) for key, value in results.items()}


def _e(value):
    return html.escape(_BIDI.sub(lambda match: "\\u%04x" % ord(match.group(0)), _text(value)))


def _text(value):
    return "" if value is None else str(value)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _dicts(value):
    return [item for item in _list(value) if isinstance(item, dict)]


def _row(label, value_html):
    return "<dt>%s</dt><dd>%s</dd>" % (_e(label), value_html)


def _header(results, shareable):
    status = _text(results.get("status")) or "unknown"
    mark = STATUS_MARKS.get(status, "?")
    parts = ["<h1>Strata report</h1>", "<p class=\"muted\">%s</p>" % _e(results.get("runId"))]
    if shareable:
        parts.append("<p class=\"banner\">%s</p>" % _e(SHAREABLE_NOTE))
    elif _holds_capture(results):
        parts.append("<p class=\"banner\">%s</p>" % _e(ACCOUNT_NOTE))
    if results.get("restored") is False:
        parts.append(_not_restored(results))
    rows = [_row("Status", "<span class=\"status %s\">%s %s</span>%s" % (_e(status), mark, _e(status), _exit_code(results)))]
    if results.get("reason"):
        rows.append(_row("Reason", _e(results.get("reason"))))
    rows += [
        _row("Device", _e(_device_words(_dict(results.get("device")), shareable))),
        _row("App", _e(_app_words(_dict(results.get("app"))))),
        _row("Build type", _e(_dict(results.get("app")).get("buildType") or NOT_AVAILABLE)),
        _row("Backend", _backend(_dict(results.get("backend")), shareable)),
        _row("Battery", _e(_battery_words(results))),
    ]
    if results.get("acknowledged"):
        rows.append(_row("Acknowledged", _e(results.get("acknowledged"))))
        if rules.TAPS_FLAG in str(results.get("acknowledged")):
            rows.append(_row("Taps", _e(TAPS_SENT)))
    rows += [
        _row("Plan", _e(_plan_words(_dict(results.get("plan"))))),
        _row("Duration", _e(_duration(results.get("startedAt"), results.get("endedAt")))),
        _row("Tests by end state", _e(_state_counts(_dicts(results.get("tests"))))),
        _row("Screens opened but not confirmed", _e(_unconfirmed(_dicts(results.get("tests"))))),
        _row("Findings by kind", _e(_kind_counts(_dicts(results.get("findings"))))),
    ]
    parts.append("<dl>%s</dl>" % "".join(rows))
    return "<header>\n%s\n</header>" % "\n".join(parts)


def _exit_code(results):
    code = results.get("exitCode")
    return "" if code is None else " <span class=\"muted\">exit code %s</span>" % _e(code)


def _not_restored(results):
    problems = _dicts(results.get("problems"))
    if not problems:
        items = "<p>Strata could not confirm that every device change was put back. Check the device settings.</p>"
    else:
        lines = []
        for problem in problems:
            line = "%s expected %s found %s" % (_text(problem.get("key")), _text(problem.get("expected")), _text(problem.get("actual")))
            if problem.get("test"):
                line += " (%s)" % _text(problem.get("test"))
            lines.append("<li>%s</li>" % _e(line))
        items = "<ul>%s</ul>" % "".join(lines)
    return "<div class=\"banner bad\"><strong>Device not restored</strong>%s</div>" % items


def _device_words(device, shareable=False):
    if not device:
        return NOT_AVAILABLE
    name = " ".join(part for part in (_text(device.get("manufacturer")), _text(device.get("model"))) if part)
    if device.get("manufacturer") and device.get("model") and _text(device["model"]).startswith(_text(device["manufacturer"])):
        name = _text(device["model"])
    words = [name or NOT_AVAILABLE]
    if device.get("android") is not None:
        words.append("Android %s%s" % (device["android"], " (API %s)" % device["api"] if device.get("api") is not None else ""))
    if device.get("emulator") is not None:
        words.append("emulator" if device["emulator"] else "physical device")
    if device.get("serial") and not shareable:
        words.append("serial %s" % device["serial"])
    return ", ".join(words)


def _app_words(app):
    if not app:
        return NOT_AVAILABLE
    words = [_text(app.get("package")) or NOT_AVAILABLE]
    if app.get("versionName") is not None:
        words.append("version %s" % app["versionName"])
    if app.get("versionCode") is not None:
        words.append("code %s" % app["versionCode"])
    return ", ".join(words)


def _backend(backend, shareable=False):
    if not backend:
        return NOT_AVAILABLE
    parts = ["<strong>%s</strong>" % _e(backend.get("class") or NOT_AVAILABLE)]
    if backend.get("decidedAt"):
        parts.append(" <span class=\"muted\">decided at %s</span>" % _e(backend["decidedAt"]))
    if shareable:
        return "".join(parts)  # the reason, evidence hosts and notSeen can name hosts and internal addresses (FR-S13)
    if backend.get("reason"):
        parts.append(" <span class=\"muted\">%s</span>" % _e(backend["reason"]))
    items = []
    for entry in _dicts(backend.get("evidence")):
        calls = entry.get("calls")
        items.append("<li>%s: %s%s</li>" % (_e(entry.get("host")), _e(entry.get("kind")),
                                            ", %s calls" % _e(calls) if calls is not None else ""))
    if items:
        parts.append("<ul>%s</ul>" % "".join(items))
    if backend.get("notSeen"):
        parts.append("<div class=\"muted small\">%s</div>" % _e(backend["notSeen"]))
    return "".join(parts)


def _battery_words(results):
    """FR-M6: battery temperature at the start and the end of the tests, n/a with its note when the device did not say."""
    contexts = [_dict(_dict(test.get("metrics")).get("context")) for test in _dicts(results.get("tests"))]
    starts = [c.get("batteryTempStartC") for c in contexts if c.get("batteryTempStartC") is not None]
    ends = [c.get("batteryTempEndC") for c in contexts if c.get("batteryTempEndC") is not None]
    start = starts[0] if starts else _dict(_dict(results.get("device")).get("battery")).get("tempC")
    end = ends[-1] if ends else None
    words = "start %s, end %s" % tuple("%s °C" % value if value is not None else NOT_AVAILABLE for value in (start, end))
    if start is None or end is None:
        notes = [_text(note) for c in contexts for note in _dict(c.get("notes")).values() if note]
        words += " (%s)" % (notes[0] if notes else BATTERY_NOTE)
    return words


def _plan_words(plan):
    name = plan.get("name") or "no plan file"
    return "%s, %s tests" % (name, plan["tests"]) if plan.get("tests") is not None else name


def _duration(started, ended):
    try:
        seconds = int((datetime.fromisoformat(ended) - datetime.fromisoformat(started)).total_seconds())
    except (TypeError, ValueError):
        return "not ended" if started and not ended else NOT_AVAILABLE
    seconds = max(seconds, 0)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return "%d h %d min %d s" % (hours, minutes, secs)
    if minutes:
        return "%d min %d s" % (minutes, secs)
    return "%d s" % secs


def _state_counts(tests):
    counts = {}
    for test in tests:
        state = _text(test.get("state")) or "unknown"
        counts[state] = counts.get(state, 0) + 1
    order = [state for state in STATE_ORDER if state in counts] + sorted(state for state in counts if state not in STATE_ORDER)
    return ", ".join("%s %d" % (state, counts[state]) for state in order) or "none"


def _unconfirmed(tests):
    screens = [_text(_dict(test.get("screen")).get("id")) for test in tests
               if _dict(test.get("screen")).get("confirmed") == "unconfirmed"]
    return "%d (%s)" % (len(screens), ", ".join(screens)) if screens else "0"


def _kind_counts(findings):
    counts = {}
    for found in findings:
        kind = _text(found.get("kind")) or "unknown"
        counts[kind] = counts.get(kind, 0) + 1
    return ", ".join("%s %d" % (kind, counts[kind]) for kind in _kinds_in_order(counts)) or "none"


def _kinds_in_order(kinds):
    return [kind for kind in KIND_ORDER if kind in kinds] + sorted(kind for kind in kinds if kind not in KIND_ORDER)


def _holds_capture(results):
    for found in _dicts(results.get("findings")):
        if _dict(_dict(found.get("evidence")).get("capture")).get("state") == "kept":
            return True
    return any(_dict(test.get("capture")).get("state") == "kept" for test in _dicts(results.get("tests")))


def _findings(results, shareable):
    findings = _dicts(results.get("findings"))
    parts = ["<section id=\"findings\">", "<h2>Findings</h2>"]
    if not findings:
        parts.append("<p>No findings.</p>")
    groups = {}
    for found in findings:
        groups.setdefault(_text(found.get("kind")) or "unknown", []).append(found)
    for kind in _kinds_in_order(groups):
        parts.append("<h3 class=\"kind\">%s</h3>" % _e(kind))
        ordered = sorted(groups[kind], key=_history_rank)
        parts.extend(_finding(found, shareable) for found in ordered)
    parts.append("</section>")
    return "\n".join(parts)


def _history_rank(found):
    state = _dict(found.get("history")).get("state")
    return HISTORY_ORDER.index(state) if state in HISTORY_ORDER else len(HISTORY_ORDER)


def _finding(found, shareable):
    ident = _text(found.get("id"))
    parts = ["<section id=\"finding-%s\" class=\"finding\">" % _e(ident),
             "<h4>%s %s</h4>" % (_e(ident), _e(found.get("signature")))]
    parts.append("<p>Kind: %s</p>" % _e(found.get("kind")))
    if found.get("frame"):
        parts.append("<p>Frame: <code>%s</code></p>" % _e(found["frame"]))
    facts = []
    if found.get("count") is not None:
        facts.append("seen %s times in this run" % found["count"])
    if _list(found.get("tests")):
        facts.append("tests %s" % ", ".join(_text(test) for test in found["tests"]))
    if facts:
        parts.append("<p>%s</p>" % _e("; ".join(facts)))
    for label, place in (("First", found.get("first")), ("Last", found.get("last"))):
        words = _place(_dict(place))
        if words:
            parts.append("<p>%s: %s</p>" % (label, _e(words)))
    history = _history(_dict(found.get("history")))
    if history:
        parts.append("<p>History: %s</p>" % _e(history))
    stack = [_text(line) for line in _list(found.get("stack"))]
    if stack:
        parts.append("<pre>%s</pre>" % _e("\n".join(stack[:STACK_LINES])))
        if len(stack) > STACK_LINES:
            parts.append("<p class=\"muted small\">%s more stack lines left out.</p>" % (len(stack) - STACK_LINES))
    if not shareable:
        parts.extend(_evidence(found))
    parts.extend(_replay(_dict(found.get("replay"))))
    parts.append("</section>")
    return "\n".join(parts)


def _place(place):
    parts = []
    if place.get("test"):
        parts.append(_text(place["test"]))
    if place.get("burst") is not None:
        parts.append("burst %s" % place["burst"])
    if place.get("event") is not None:
        parts.append("event %s" % place["event"])
    if place.get("after"):
        parts.append("after %s" % place["after"])
    if place.get("approximate"):
        parts.append(_text(place["approximate"]))
    if place.get("time"):
        parts.append("at %s" % place["time"])
    return ", ".join(parts)


def _history(history):
    state = history.get("state")
    if state == "new":
        return "new (not seen in an earlier run)"
    if state == "seen":
        words = "seen (%s times in earlier runs" % history.get("seenCount", "several")
        if history.get("firstRun"):
            words += ", first in %s" % history["firstRun"]
        return words + ")"
    if state == "quiet":
        return "quiet (not seen in the last %s runs)" % history.get("quietRuns", "several")
    if state == "uncovered":
        return "uncovered (not tested since %s)" % history.get("since", "a while")
    return ""


def _evidence(found):
    evidence = _dict(found.get("evidence"))
    ident = _text(found.get("id"))
    test = _text(_dict(found.get("first")).get("test")) or next((_text(t) for t in _list(found.get("tests"))), "")
    parts = [_capture_line("Capture", _dict(evidence.get("capture")), test, "evidence/%s.png" % ident, detail=_capture_detail(evidence))]
    dump = _dict(evidence.get("uiDump"))
    if dump:
        parts.append(_capture_line("UI dump", dump, test, "evidence/%s.ui.xml" % ident))
    lines = [_text(line) for line in _list(evidence.get("log"))]
    if lines:
        items = "".join("<li class=\"log-line\"><code>%s</code></li>" % _e(line) for line in lines)
        parts.append("<p>Log lines (redacted, best effort):</p><ul class=\"log\">%s</ul>" % items)
        omitted = evidence.get("logOmitted")
        if omitted:
            parts.append("<p class=\"muted small\">%s more log lines in the window were left out.</p>" % _e(omitted))
    return parts


def _capture_detail(evidence):
    capture = _dict(evidence.get("capture"))
    words = []
    if capture.get("screen"):
        words.append(_text(capture["screen"]))
    if capture.get("offsetS") is not None:
        words.append("%s s before the finding" % capture["offsetS"])
    return ", ".join(words)


def _capture_line(label, capture, test, default_file, detail="", inline=False):
    def wrap(words):
        return " %s" % words if inline else "<p>%s</p>" % words

    state = capture.get("state")
    if not capture:
        return wrap("%s: none taken." % _e(label))
    if state == "kept":
        link = _evidence_link(test, capture.get("file") or default_file)
        words = "<a href=\"%s\">%s</a>%s" % (_e(link), _e(label.lower()), " (%s)" % _e(detail) if detail else "") if link \
            else "%s kept" % _e(label.lower())
        return wrap("%s: %s" % (_e(label), words))
    reason = _text(capture.get("reason"))
    return wrap("%s %s%s" % (_e(label), _e(state or "not available"), ": %s" % _e(reason) if reason else ""))


def _evidence_link(test, file):
    folder, name = _text(test), _text(file)
    parts = name.replace("\\", "/").split("/")
    if not folder or not name or name.startswith("/") or ".." in parts or "/" in folder or folder in (".", ".."):
        return ""
    return "tests/%s/%s" % (quote(folder), "/".join(quote(part) for part in parts))


def _replay(replay):
    if not replay:
        return []
    parts = []
    if replay.get("command"):
        parts.append("<p>Replay: <code>%s</code></p>" % _e(replay["command"]))
    facts = []
    if replay.get("class"):
        facts.append("class %s" % replay["class"])
    reproduced = _dict(replay.get("reproduced"))
    if reproduced.get("of") is not None:
        facts.append("reproduced %s of %s" % (reproduced.get("times", 0), reproduced["of"]))
    if facts:
        parts.append("<p>%s</p>" % _e(", ".join(facts)))
    differs = [_text(item) for item in _list(replay.get("differs"))]
    if differs:
        parts.append("<p>Differs from the original run: %s</p>" % _e("; ".join(differs)))
    return parts


def _tests(results, shareable):
    tests = _dicts(results.get("tests"))
    parts = ["<section id=\"tests\">", "<h2>Tests</h2>"]
    if not tests:
        parts.append("<p>No tests ran.</p>")
    else:
        head = "".join("<th scope=\"col\">%s</th>" % _e(column) for column in COLUMNS)
        rows = "\n".join(_test_row(test) for test in tests)
        parts.append("<div class=\"table-wrap\"><table>\n<thead><tr>%s</tr></thead>\n<tbody>\n%s\n</tbody></table></div>" % (head, rows))
        parts.extend(_test_details(tests, shareable))
    parts.append("</section>")
    return "\n".join(parts)


def _test_row(test):
    metrics = _dict(test.get("metrics"))
    notes = _dict(metrics.get("notes"))
    frames, cpu, memory, http = (_dict(metrics.get(key)) for key in ("frames", "cpu", "memory", "http"))
    stressors = _stressors_of(test)
    applied = sum(1 for item in stressors if item["effect"] == "applied")
    state = _text(test.get("state")) or "unknown"
    first = "<a href=\"#test-%s\">%s</a> <span class=\"state %s\">%s %s</span>" % (
        _e(test.get("id")), _e(test.get("id")), _e(state), STATE_MARKS.get(state, "?"), _e(state))
    if test.get("reason"):
        first += "<div class=\"muted small\">%s</div>" % _e(test["reason"])
    screen = _dict(test.get("screen"))
    recipe = _dict(test.get("recipe"))
    cells = [
        first,
        "%s <span class=\"muted\">%s</span>" % (_e(screen.get("id")), _e(screen.get("confirmed"))),
        _e(recipe.get("name")) + (" <span class=\"muted\">no-tap</span>" if recipe.get("noTap") else ""),
        _e(test.get("seed")),
        _events(_dict(test.get("events"))),
        str(applied),
        str(len(stressors) - applied),
        str(_recoveries(test)),
        _figure(test.get("reopens")),
        _finding_links(test),
        _figure(frames.get("jankyPct"), notes.get("frames")),
        _figure(frames.get("p90Ms"), notes.get("percentiles") or notes.get("frames")),
        _cpu(cpu, notes.get("cpu")),
        _figure(memory.get("pssStartMb"), notes.get("pssStartMb")),
        _figure(memory.get("rssPeakMb"), notes.get("rssPeakMb")),
        _figure(memory.get("pssEndMb"), notes.get("pssEndMb")),
        _figure(http.get("requests")),
        _figure(http.get("errors")),
        _figure(http.get("latencyP90Ms"), "see notes" if http.get("latencyNote") else None),
        _launch(metrics.get("launchMs"), notes.get("launchMs")),
        _e(", ".join(_text(item) for item in _list(metrics.get("noise"))) or "none"),
    ]
    return "<tr id=\"test-%s\">%s</tr>" % (_e(test.get("id")), "".join("<td>%s</td>" % cell for cell in cells))


def _figure(value, note=None):
    if value is None:
        return NOT_AVAILABLE + (" <span class=\"muted small\">(%s)</span>" % _e(note) if note else "")
    return _e(value)


def _cpu(cpu, note):
    seconds = cpu.get("seconds")
    if seconds is None:
        return _figure(None, note)
    return ("≥" if cpu.get("atLeast") else "") + _e(seconds)


def _launch(values, note):
    shown = [_e(value) if value is not None else NOT_AVAILABLE for value in _list(values)]
    return ", ".join(shown) if shown else _figure(None, note)


def _events(events):
    sent, planned = events.get("sent"), events.get("planned")
    if sent is None:
        return _figure(None)
    return _e(sent) if planned in (None, sent) else "%s of %s" % (_e(sent), _e(planned))


def _recoveries(test):
    if isinstance(test.get("recoveries"), list):
        return len(test["recoveries"])
    return sum(1 for burst in _dicts(test.get("bursts")) if burst.get("recovery"))


def _finding_links(test):
    ids = [_text(item) for item in _list(test.get("findingIds"))]
    return ", ".join("<a href=\"#finding-%s\">%s</a>" % (_e(item), _e(item)) for item in ids) or "none"


def _stressors_of(test):
    listed = _dicts(test.get("stressors"))
    items = []
    if listed:
        for entry in listed:
            items.append(_stressor(test, entry.get("burst"), entry))
        return items
    for burst in _dicts(test.get("bursts")):
        if isinstance(burst.get("stressor"), dict):
            items.append(_stressor(test, burst.get("n"), burst["stressor"]))
    return items


def _stressor(test, burst, entry):
    return {"test": _text(test.get("id")), "burst": burst, "name": _text(entry.get("name") or entry.get("label")),
            "effect": _text(entry.get("effect")) or "applied", "detail": _text(entry.get("detail"))}


def _test_details(tests, shareable):
    items = []
    for test in tests:
        words = []
        if test.get("signal"):
            words.append("signal %s" % test["signal"])
        words.extend(_text(note) for note in _list(test.get("notes")))
        capture = _dict(test.get("capture"))
        capture_html = ""
        if capture and not shareable:
            capture_html = _capture_line("Capture", capture, _text(test.get("id")), "evidence/aborted.png", inline=True)
        cancelled = _dict(_dict(test.get("metrics")).get("http")).get("cancelled")
        if cancelled:
            words.append("%s cancelled HTTP calls (not errors)" % _text(cancelled))
        killed = _dict(_dict(test.get("metrics")).get("http")).get("killedByStress")
        if killed:
            words.append("%s HTTP calls ended by a stressor (not errors)" % _text(killed))
        if words or capture_html:
            items.append("<li><strong>%s</strong>: %s%s</li>" % (_e(test.get("id")), _e("; ".join(words)),
                                                                capture_html))
    flows = [part for test in tests for part in _flow(test, shareable)]
    if not items:
        return flows
    return ["<h3>Test details</h3>", "<ul>%s</ul>" % "".join(items)] + flows


def _flow(test, shareable):
    flow = _dict(test.get("flow"))
    screens = _dicts(flow.get("screens"))
    moves = _dicts(flow.get("moves"))
    if not screens and not moves:
        return []
    test_id = _text(test.get("id"))
    # Screens that were seen come first; those with no visit (other apps' activities) come last.
    screens = sorted(screens, key=lambda item: not (isinstance(item.get("visits"), int) and item["visits"] > 0))
    rows = []
    for item in screens:
        visited = isinstance(item.get("visits"), int) and item["visits"] > 0
        left = ", ".join("%s %s" % (_text(reason), _text(count)) for reason, count in _dict(item.get("left")).items())
        name = _e(item.get("activity"))
        tree = _text(item.get("tree"))
        segments = tree.replace("\\", "/").split("/")
        if tree and not shareable and not tree.startswith(("/", "\\")) and ".." not in segments and ":" not in tree:
            name = "<a href=\"tests/%s/%s\">%s</a>" % (_e(test_id), _e(tree), name)
        if not visited:
            name += " <span class=\"muted\">passed through</span>"
        cells = [name, _e(item.get("screen")), _figure(item.get("level")), _figure(item.get("visits")),
                 _figure(item.get("steps")), _figure(item.get("events")), _e(left)]
        rows.append("<tr>%s</tr>" % "".join("<td>%s</td>" % cell for cell in cells))
    out = ["<h3>Screens reached, %s</h3>" % _e(test_id)]
    if rows:
        head = "".join("<th scope=\"col\">%s</th>" % name for name in ("Screen", "Id", "Level", "Visits", "Steps", "Events", "Left"))
        out.append("<div class=\"table-wrap\"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>" % (head, "".join(rows)))
    move_rows = []
    for move in moves:
        via = ", ".join(_text(label) for label in _list(move.get("via")))
        cells = ["%s \u2192 %s" % (_e(move.get("from")), _e(move.get("to"))), _e(move.get("by"))]
        if not shareable:
            cells.append(_e(via))
        cells += [_figure(move.get("count")), _figure(move.get("level")), _e(move.get("outcome"))]
        move_rows.append("<tr>%s</tr>" % "".join("<td>%s</td>" % cell for cell in cells))
    if move_rows:
        names = ("Move", "By", "Times", "Level", "Outcome") if shareable else ("Move", "By", "Via", "Times", "Level", "Outcome")
        head = "".join("<th scope=\"col\">%s</th>" % name for name in names)
        out.append("<div class=\"table-wrap\"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>" % (head, "".join(move_rows)))
    return out


def _stressors(results):
    tests = _dicts(results.get("tests"))
    skipped = _dicts(results.get("skipped"))
    parts = ["<section id=\"stressors\">", "<h2>Stressors skipped or without effect</h2>", "<h3>Skipped</h3>"]
    if skipped:
        parts.append("<ul>%s</ul>" % "".join("<li><span>%s</span> <span>%s</span></li>" % (_e(item.get("stressor")), _e(item.get("reason")))
                                             for item in skipped))
    else:
        parts.append("<p>none</p>")
    parts.append("<h3>Without effect</h3>")
    lines = []
    for test in tests:
        for item in _stressors_of(test):
            if item["effect"] != "applied":
                lines.append("<li><span>%s</span> <span>burst %s</span> <span>%s</span> <span>%s</span> <span>%s</span></li>" % (
                    _e(item["test"]), _e(item["burst"]), _e(item["name"]), _e(item["effect"]), _e(item["detail"])))
    parts.append("<ul>%s</ul>" % "".join(lines) if lines else "<p>none</p>")
    parts.append("</section>")
    return "\n".join(parts)


def _strata_errors(results):
    errors = _dicts(results.get("stratErrors"))
    parts = ["<section id=\"strata-errors\">", "<h2>Strata errors</h2>"]
    if errors:
        parts.append("<ul>%s</ul>" % "".join(
            "<li><span>%s</span> <span>%s</span></li>" % (_e(error.get("test") or "run"), _e(error.get("detail"))) for error in errors))
    else:
        parts.append("<p>none</p>")
    parts.append("</section>")
    return "\n".join(parts)


def _notes(results, shareable):
    tests = _dicts(results.get("tests"))
    texts = [_text(note) for note in _list(results.get("notes")) if _text(note)]
    if shareable:
        texts = [note for note in texts if note not in (ACCOUNT_NOTE, CAPTURE_NOTE)]
    texts += [redact.redaction_note(), COMPARE_NOTE]
    if any(_list(_dict(test.get("metrics")).get("noise")) for test in tests):
        texts.append(NOISE_NOTE)
    for test in tests:
        note = _dict(_dict(test.get("metrics")).get("http")).get("latencyNote")
        if note:
            texts.append(_text(note))
    unique = list(dict.fromkeys(texts))
    return "<section id=\"notes\">\n<h2>Notes</h2>\n<ul>%s</ul>\n</section>" % "".join("<li>%s</li>" % _e(note) for note in unique)
