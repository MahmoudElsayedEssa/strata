"""The web page, part 1: top bar, Device, New run (FR-U1, FR-U2, FR-U6, FR-S3, FR-S10, FR-S14, NFR-1, NFR-7; step 7s).

The page is three files under `strata/web/`. The server's own tests (tests/test_web.py) cover what it serves; these
read the files and hold them to the rules the server's policy and the Contract set: nothing from another host, no
inline script, no markup built from text, every call a relative address, every flag one `strata run` accepts."""
import json
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

import strata
from strata import cli, history, plan, recipes

WEB = Path(strata.__file__).resolve().parent / "web"
FILES = ("index.html", "app.js", "app.css")
PLACES = ("device", "new-run", "live", "runs", "findings")


def read(name):
    return (WEB / name).read_text(encoding="utf-8")


class Tags(HTMLParser):
    """Every start tag of the page as (tag, attribute dict); a valueless attribute reads as ''."""

    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {key: value if value is not None else "" for key, value in attrs}))


def snippet(script, name):
    """The source of one top-level `const name = ...;` (one or more lines) or `function name(...) {...}` block."""
    found = re.search(r"^(const %s = .*?;|(?:async )?function %s\(.*?\n\})$" % (name, name), script, re.M | re.S)
    assert found, name
    return found.group(1)


def pieces(names):
    """The named top-level pieces of app.js, in the order the file has them (a const needs the ones before it)."""
    script = read("app.js")
    found = [snippet(script, name) for name in names]
    return "\n".join(sorted(set(found), key=script.index))


def run_node(program):
    done = subprocess.run(["node", "-e", program], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def in_node(names, expression):
    """Run the named top-level pieces of app.js in node and print the JSON of `expression`."""
    return run_node(pieces(names) + "\nconsole.log(JSON.stringify(%s));" % expression)


def in_node_async(names, body, before=""):
    """As `in_node`, for a body of statements that awaits and ends in `return value`; `before` sets up stubs first."""
    return run_node(before + "\n" + pieces(names) + "\n(async () => {\n%s\n})().then(v => console.log(JSON.stringify(v)), e => { console.error(e); process.exit(1); });" % body)


# A page of plain objects: enough of the DOM for `h()` to build elements whose text can be read back.
FAKE_DOM = """
class Node {}
class El extends Node {
  constructor(tag) { super(); this.tag = tag; this.kids = []; this.attrs = {}; this.style = {}; this.className = ''; }
  append(...kids) { this.kids.push(...kids); }
  replaceChildren() { this.kids = []; }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener() {}
  get text() { return this.kids.map(k => (typeof k === 'string' ? k : k.text)).join(' '); }
}
globalThis.Node = Node;
globalThis.document = { createElement: tag => new El(tag), createTextNode: text => String(text) };
"""


def tags(name="index.html"):
    return Tags(read(name)).tags


def strings(source):
    """The quoted texts of a script (single, double and backtick), with their escapes left as written."""
    return [m.group(2) for m in re.finditer(r"""(['"`])((?:\\.|(?!\1)[^\\\n])*)\1""", source)]


def command_flags(command):
    """The long option strings of one `strata` subcommand."""
    subparsers = next(a for a in cli.parser()._actions if a.choices and isinstance(a.choices, dict))
    return {flag for action in subparsers.choices[command]._actions for flag in action.option_strings
            if flag.startswith("--")}


class OtherHostsTest(unittest.TestCase):
    def test_the_page_loads_nothing_from_another_host(self):  # NFR-1, NFR-7
        for name in FILES:
            self.assertTrue((WEB / name).is_file(), name)
        for name in FILES:
            text = read(name)
            self.assertNotRegex(text, r"(?i)\b[a-z][a-z0-9+.-]*://", name)  # no http://, https://, ws:// or any scheme
            self.assertNotRegex(text, r"""['"`(=]\s*//[A-Za-z0-9]""", name)  # no protocol-relative address
        css = read("app.css")
        self.assertNotRegex(css, r"(?i)@import|url\(|@font-face|data:")  # nothing fetched, not even a font
        for tag, attrs in tags():
            for key in ("src", "href", "action", "poster", "srcset"):
                value = attrs.get(key)
                if value is None:
                    continue
                self.assertTrue(value.startswith("#") or value in ("app.js", "app.css"),
                                "%s %s=%r is not the page's own file or anchor" % (tag, key, value))
            self.assertNotIn(tag, ("iframe", "frame", "object", "embed", "img", "form", "base", "meta_refresh"))
        script = read("app.js")
        for word in ("XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "importScripts", "import(", "new URL",
                     "location.origin", "location.href", "window.open", "navigator.serviceWorker"):
            self.assertNotIn(word, script)
        sheets = [attrs["href"] for tag, attrs in tags() if tag == "link"]
        self.assertEqual(sheets, ["app.css"])
        self.assertEqual([attrs.get("src") for tag, attrs in tags() if tag == "script"], ["app.js"])

    def test_every_api_call_is_a_relative_address(self):  # FR-S10
        script = read("app.js")
        addresses = [text for text in strings(script) if "api/" in text]
        self.assertTrue(addresses)
        for text in addresses:
            self.assertTrue(text.startswith("api/"), "%r is not a relative api address" % text)
            self.assertNotIn("://", text)
        called = set(addresses)
        for route in ("api/device", "api/device/launch", "api/screens", "api/recipes", "api/plans", "api/estimate",
                      "api/runs", "api/restore"):
            self.assertTrue(any(text == route or text.startswith(route + "?") or text.startswith(route + "/")
                                for text in called), route + " is never called")
        calls = re.findall(r"\bfetch\(\s*([^,)\s]+)", script)
        self.assertTrue(calls)
        for argument in calls:  # the one wrapper takes the (relative) address it was given
            self.assertEqual(argument, "path")
        self.assertEqual(len(calls), 1)  # every call goes through it
        for text in strings(script):  # a literal that starts like a path from the root would drop the token
            self.assertFalse(re.match(r"/(api|app|index)", text), text)


class PlacesTest(unittest.TestCase):
    def test_the_five_places_exist(self):  # ux Navigation
        found = {}
        for tag, attrs in tags():
            if "id" in attrs:
                found.setdefault(attrs["id"], []).append(tag)
        links = [attrs["href"] for tag, attrs in tags() if tag == "a"]
        for place in PLACES:
            self.assertEqual(len(found.get(place, [])), 1, "id %s must be on exactly one element" % place)
            self.assertIn("#" + place, links, "the top bar has no link to " + place)
        script = read("app.js")
        for place in PLACES:
            self.assertIn("'%s'" % place, script)
        self.assertNotIn("coming in the next step", script)  # step 7t draws the last three places
        self.assertNotRegex(script, r"\bcoming\(")
        for place in ("live", "runs", "findings"):
            self.assertRegex(script, r"'%s': draw%s" % (place, place.capitalize()))

    def test_the_acknowledgement_keeps_start_disabled_on_a_production_or_unknown_backend(self):  # FR-S3
        script = read("app.js")
        body = re.search(r"function startReasons\(\) \{(.*?)\n\}", script, re.S)
        self.assertTrue(body, "startReasons is the one place that says why Start is disabled")
        self.assertRegex(body.group(1), r"restricted\(\)\s*&&\s*!S\.sel\.ack")
        self.assertRegex(script, r"disabled:\s*why\.length")  # Start is disabled whenever there is a reason
        self.assertRegex(script, r"allowProductionBackend:\s*restricted\(\)\s*&&\s*S\.sel\.ack")  # only the ticked box
        restricted = re.search(r"^const restricted = (.*);$", script, re.M)
        self.assertEqual(restricted.group(1), "() => !backendFacts() || backendFacts().class !== 'test'")  # missing = unknown
        self.assertIn("\n  if (deviceFacts() && restricted() && !S.sel.ack) why.push(", script)  # nothing else on the line
        self.assertIn("disabled: why.length > 0,", script)  # exactly: no way to loosen it
        for loosened in (r"restricted\(\)[^\n]*&&\s*false", r"\bfalse\s*&&[^\n]*restricted\(\)", r"!S\.sel\.ack\s*\|\|"):
            self.assertNotRegex(script, loosened)

    def test_the_taps_checkbox_is_its_own_and_needs_the_acknowledgement(self):  # D7
        script = read("app.js")
        self.assertRegex(script, r"id: 'taps'")
        self.assertRegex(script, r"checked: S\.sel\.taps")
        self.assertRegex(script, r"S\.sel\.taps = e\.target\.checked")
        self.assertRegex(script, r"allowProductionTaps:\s*restricted\(\)\s*&&\s*S\.sel\.ack\s*&&\s*S\.sel\.taps")
        self.assertIn("const refused = r => restricted() && r.noTap !== true && !S.sel.taps;", script)
        body = re.search(r"function startReasons\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertRegex(body, r"restricted\(\)\s*&&\s*!S\.sel\.ack")
        self.assertIn("--allow-production-taps", snippet(script, "buildCommand"))
        self.assertNotRegex(script, r"(?i)never (tap|sent)")
        self.assertNotIn("Strata never taps on production", script)
        self.assertIn("Also send random taps on this backend, this run only, at my own risk", script)

    def test_the_run_page_never_says_no_taps_on_a_taps_run(self):  # D6, R7
        script = read("app.js")
        self.assertIn("a production backend", script)  # the sent title names the class seen (asserted in full below)
        self.assertIn("--allow-production-taps", snippet(script, "runCallouts"))
        # 3 R1: the recipe hint follows the same condition as the command and the request body
        self.assertIn("(S.sel.ack && S.sel.taps) ? 'Taps on: at your own risk'", script)
        names = ["own", "BACKEND_WORD", "calloutBox", "h", "glyph", "badge", "labelOf", "PROPS", "append", "tapsState", "runCallouts"]
        program = FAKE_DOM + "\n" + pieces(names)
        def text(results):
            return run_node(program + "\nconsole.log(JSON.stringify(runCallouts('r', {status: 'completed'}, %s).map(c => c.text).join(' | ')));" % json.dumps(results))
        base = {"backend": {"class": "production"}}
        quiet = text(dict(base, acknowledged="--allow-production-backend"))
        self.assertIn("no taps were sent", quiet)
        sent = text(dict(base, acknowledged="--allow-production-backend --allow-production-taps"))
        self.assertIn("Taps were sent to a production backend", sent)
        self.assertNotIn("no taps were sent", sent)
        # the engine keeps the cold-start class: a run that switched backend reports class "test"
        started_test = {"backend": {"class": "test"}}
        switched = text(dict(started_test, acknowledged="--allow-production-backend --allow-production-taps"))
        self.assertIn("Taps were sent to a production or unknown backend", switched)
        self.assertNotIn("no taps were sent", switched)
        self.assertEqual(text(dict(started_test, acknowledged="")), "")  # a plain test run says nothing
        unknown = text({"backend": {"class": "unknown"}, "acknowledged": "--allow-production-backend --allow-production-taps"})
        self.assertIn("Taps were sent to an unknown backend", unknown)
        for changed in (dict(base, acknowledged="--allow-production-backend", notes=["backend changed: api.example.com (seen at the end of the run; no test was left to stop)"]),
                        dict(base, acknowledged="--allow-production-backend", tests=[{"signal": "backend", "state": "aborted"}]),
                        dict(started_test, acknowledged="--allow-production-backend", notes=["backend changed: api.example.com (seen at the end of the run; no test was left to stop)"]),
                        dict(started_test, acknowledged="--allow-production-backend", tests=[{"reason": "backend changed: api.example.com", "state": "aborted"}])):
            said = text(changed)
            self.assertNotIn("no taps were sent", said)
            self.assertIn("backend changed", said.lower())
            self.assertIn("cannot rule taps out", said)
        # 3 R2: a run that started on a test backend does not say "Backend: the backend changed"
        said = text(dict(started_test, acknowledged="--allow-production-backend", notes=["backend changed: api.example.com"]))
        self.assertIn("The backend changed during the run", said)
        self.assertNotIn("Backend: the backend changed", said)

    def test_the_page_never_sends_yes_and_asks_consent_only_through_the_dialog(self):  # FR-S14, FR-C5
        script = read("app.js")
        self.assertNotRegex(script, r"""(?i)['"]?\byes['"]?\s*:""")  # no `yes` key
        self.assertNotRegex(script, r"""['"`]yes['"`]""")
        self.assertEqual(len(re.findall(r"\bconsent\s*=\s*true\b", script)), 1)  # set in one place
        self.assertNotRegex(script, r"consent\s*:\s*true")
        start = re.search(r"async function startRun\(([^)]*)\) \{(.*?)\n\}", script, re.S)
        self.assertTrue(start)
        self.assertEqual(start.group(1).strip(), "consented, asked")
        self.assertRegex(start.group(2), r"if \(consented\) body\.consent = true;")
        # the repeat is the exact body the 409 answered, never rebuilt from the form as it is now
        self.assertIn("const body = Object.assign({}, consented ? asked : requestBody());", start.group(2))
        self.assertIn("if (consented && !asked) return;", start.group(2))
        self.assertEqual(len(re.findall(r"S\.asked = Object\.assign\(\{\}, body\);", start.group(2))), 1)
        self.assertLess(start.group(2).index("S.asked = Object.assign"), start.group(2).index("openConsent("))
        self.assertEqual(len(re.findall(r"requestBody\(\)", start.group(2))), 1)
        self.assertRegex(start.group(2), r"consentNeeded")  # a 409 opens the dialog, never a retry
        confirm = re.search(r"function confirmConsent\(\) \{(.*?)\n\}", script, re.S)
        self.assertTrue(confirm)
        self.assertEqual(len(re.findall(r"startRun\(true,", script)), 1)  # only the dialog's own button
        self.assertEqual(len(re.findall(r"startRun\(true\b", script)), 1)
        steps = confirm.group(1)  # the body is copied before the dialog closes: no dependence on when `close` fires
        self.assertLess(steps.index("const body = S.asked;"), steps.index(".close();"))
        self.assertLess(steps.index(".close();"), steps.index("startRun(true, body);"))
        opened = re.search(r"function openConsent\(keys\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("phoneName(deviceFacts())", opened)  # the person sees which phone they agree for
        # Escape closes the dialog too: the kept body goes with it, whichever way it closes (set once, at the start)
        self.assertEqual(script.count("$('#consent').addEventListener('close', () => { S.asked = null; });"), 1)
        self.assertRegex(script, r"startRun\(false\)")  # the Start button asks without it


class PlansAndStateTest(unittest.TestCase):
    def test_loading_a_plan_fills_the_name_field_and_save_writes_what_the_field_shows(self):  # FR-U6
        script = read("app.js")
        self.assertRegex(script, r"id: 'plan-name'")
        load = re.search(r"async function loadPlan\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("$('#plan-name').value = name;", load)
        save = re.search(r"async function savePlan\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("$('#plan-name').value.trim()", save)  # a typed name wins; the field is the one source
        self.assertNotIn("S.planName", save)

    def test_the_acknowledgement_does_not_outlive_a_run_or_a_backend_class(self):  # FR-S3
        script = read("app.js")
        start = re.search(r"async function startRun\(consented, asked\) \{(.*?)\n\}", script, re.S).group(1)
        done = start[start.index("S.lastRun = r.data.runId;"):]
        self.assertIn("S.sel.ack = false;", done)  # the next run needs its own tick
        self.assertIn("S.sel.taps = false;", done)  # and its own taps tick (D7)
        refresh = re.search(r"async function refreshDevice\(launch\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("const before = backendClass();", refresh)
        self.assertRegex(refresh, r"if \(backendClass\(\) !== before\) \{\s*S\.sel\.ack = false;\s*S\.sel\.taps = false;\s*\}")

    def test_a_loaded_plan_says_what_the_page_did_with_it(self):  # FR-U6
        script = read("app.js")
        load = re.search(r"async function loadPlan\(\) \{(.*?)\n\}", script, re.S).group(1)
        for needle in ("planLines().length", "is not a plain grid", "left out", "do not carry over",
                       "Seeds are drawn again"):
            self.assertIn(needle, load)
        self.assertIn("'Loaded the plan ' + name + ': ' + plural(shown, 'test', 'tests')", load)  # the card's count, not the file's

    def test_show_command_says_when_profile_and_runs_must_be_added(self):  # ux principle 6
        script = read("app.js")
        self.assertIn("If you started strata ui with --profile or --runs, add the same to this command.", script)

    def test_a_restore_waits_while_a_run_is_going(self):  # FR-S13
        script = read("app.js")
        banner = re.search(r"function drawBanner\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("\n  const going = S.running.length > 0;\n", banner)
        self.assertIn("A run is going", banner)
        self.assertIn("disabled: S.restoring || S.running.length > 0", banner)
        self.assertIn("disabled: S.restoring || S.running.length > 0", re.search(r"function pendingSection\(\) \{(.*?)\n\}", script, re.S).group(1))
        restore = re.search(r"async function restoreNow\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertTrue(restore.lstrip().startswith("if (S.restoring || S.running.length) return;"))
        refresh = re.search(r"async function refreshRuns\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("drawBanner();", refresh)

    def test_when_the_last_run_ends_the_device_is_read_again_and_the_pending_heading_follows_it(self):  # FR-R9
        script = read("app.js")
        refresh = re.search(r"async function refreshRuns\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("if (before > 0 && S.running.length === 0) refreshDevice(false);", refresh)
        pending = re.search(r"function pendingSection\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("S.running.length ? 'While a run is going' : 'From a run that ended without restoring'", pending)

    def test_a_number_that_is_not_in_range_is_said_and_stops_start(self):  # FR-U2
        script = read("app.js")
        for hint in ("'Use a whole number from 1 to ' + MAX_EVENTS + '.'", "'Use a whole number from 0 to ' + MAX_SEED + '.'",
                     "'Use a number above 0, at most ' + MAX_MINUTES + '.'"):
            self.assertIn(hint, script)  # said with the bound the plan and the recipes use
        reasons = re.search(r"function startReasons\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("\n  if (badNumbers()) why.push('Events, seed and time limit need numbers in range: see the hints under them.');", "\n" + reasons)
        self.assertEqual(snippet(script, "badNumbers"), "function badNumbers() {\n  return !eventsOk(S.sel.events) || !seedOk(S.sel.seed) || !limitOk(S.sel.limit);\n}")
        self.assertIn("    const ok = key === 'seed' ? seedOk : key === 'limit' ? limitOk : eventsOk;\n    const bad = !ok(S.sel[key]);\n", script)
        # the bounds are the plan's and the recipes' own
        self.assertIn("const MAX_SEED = %d;" % (2 ** 53 - 1), script)
        self.assertIn("const MAX_EVENTS = %d;" % recipes.MAX_EVENTS, script)
        self.assertIn("const MAX_MINUTES = %d;" % recipes.MAX_MINUTES, script)
        self.assertEqual(plan.MAX_SEED, 2 ** 53 - 1)
        self.assertNotIn("1e9", script)
        for name in ("wholeNumber", "minutesValue", "eventsValue", "seedValue"):  # the command and the request read the number
            self.assertIn(name, script)
        self.assertNotIn("Number(S.sel.limit)", script)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_one_rule_for_numbers_and_a_loaded_plan_fills_only_what_it_has(self):  # FR-U6, FR-U2
        names = ["MAX_SEED", "MAX_EVENTS", "MAX_MINUTES", "wholeNumber", "eventsValue", "seedValue", "minutesValue", "eventsOk", "seedOk",
                 "limitOk", "planFields"]
        rules = in_node(names, "[eventsValue('0000000001'), eventsValue('0'), eventsValue('1000000'), eventsValue('1000001'), eventsOk(''), "
                               "seedValue('0'), seedValue('1834567123'), seedValue('9007199254740991'), seedValue('9007199254740992'), "
                               "seedValue('12345678901234567'), seedValue('1.5'), seedValue('-1'), "
                               "minutesValue('2.5'), minutesValue('0'), minutesValue('10080'), minutesValue('10081'), minutesValue('.5'), minutesValue('1.2.3'), limitOk('')]")
        self.assertEqual(rules, [1, None, 1000000, None, True, 0, 1834567123, 9007199254740991, None, None, None, None,
                                 2.5, None, 10080, None, 0.5, None, True])
        bare = in_node(names, "planFields({tests: [{screen: 'A', recipe: 'taps'}, {screen: 'B', recipe: 'taps'}]}, null)")
        self.assertEqual((bare["events"], bare["seed"], bare["limit"], bare["differ"]), ("", "", "", False))
        shared = in_node(names, "planFields({tests: [{screen: 'A', recipe: 'x', events: 100, seed: 7}, {screen: 'B', recipe: 'x', events: 100, seed: 7}]}, 20)")
        self.assertEqual((shared["events"], shared["seed"], shared["limit"], shared["differ"]), ("100", "7", "20", False))
        mixed = in_node(names, "planFields({tests: [{screen: 'A', recipe: 'x', events: 100, seed: 7}, {screen: 'B', recipe: 'x', events: 50, seed: 8}]}, null)")
        self.assertEqual((mixed["events"], mixed["seed"], mixed["differ"]), ("", "", True))
        planned = in_node(names, "planFields({seed: 42, tests: [{screen: 'A', recipe: 'x'}]}, null)")
        self.assertEqual(planned["seed"], "42")
        # a plan-level seed is for tests that have none; tests that all carry their own seed keep theirs
        own = in_node(names, "planFields({seed: 5, tests: [{screen: 'A', recipe: 'x', seed: 1}, {screen: 'B', recipe: 'x', seed: 2}]}, null)")
        self.assertEqual((own["seed"], own["differ"]), ("", True))
        half = in_node(names, "planFields({seed: 5, tests: [{screen: 'A', recipe: 'x', seed: 1}, {screen: 'B', recipe: 'x'}]}, null)")
        self.assertEqual(half["seed"], "5")
        drawn = in_node(names, "planFields({tests: [{screen: 'A', recipe: 'x', seed: 1834567123, events: 1000000}]}, 2.5)")
        self.assertEqual((drawn["seed"], drawn["events"], drawn["limit"]), ("1834567123", "1000000", "2.5"))
        top = in_node(names, "planFields({tests: [{screen: 'A', recipe: 'x', seed: 9007199254740991, events: 0}]}, 10081)")
        self.assertEqual((top["seed"], top["events"], top["limit"]), ("9007199254740991", "", ""))
        past = in_node(names, "planFields({tests: [{screen: 'A', recipe: 'x', seed: 9007199254740992, events: 1000001}]}, 0)")
        self.assertEqual((past["seed"], past["events"], past["limit"]), ("", "", ""))
        negative = in_node(names, "planFields({tests: [{screen: 'A', recipe: 'x', seed: -3, events: 1.5}]}, null)")
        self.assertEqual((negative["seed"], negative["events"]), ("", ""))
        minutes = in_node(names, "[planFields({tests: [{screen: 'A', recipe: 'x'}]}, null).perTestMinutes, "
                                 "planFields({tests: [{screen: 'A', recipe: 'x', maxMinutes: 3}]}, null).perTestMinutes]")
        self.assertEqual(minutes, [False, True])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_phone_is_named_even_when_the_device_has_no_model(self):  # FR-S14
        names = ["phoneName"]
        got = in_node(names, "[phoneName({model: 'Pixel 7', serial: 'R58M'}), phoneName({model: null, serial: 'R58M'}), "
                             "phoneName({model: '', serial: ''}), phoneName({model: 'Pixel 7'}), phoneName(null)]")
        self.assertEqual(got, ["Pixel 7 (R58M)", "(R58M)", "the connected phone", "Pixel 7", "the connected phone"])

    def test_a_loaded_plan_names_a_time_limit_on_single_tests(self):  # FR-U6
        script = read("app.js")
        load = re.search(r"async function loadPlan\(\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("fields.perTestMinutes", load)
        self.assertIn("time limits on single tests", load)


class HelperTest(unittest.TestCase):
    def test_the_element_helper_refuses_event_and_style_attributes(self):  # FR-S10
        script = read("app.js")
        helper = re.search(r"function h\(tag, attrs, \.\.\.kids\) \{(.*?)\n\}", script, re.S).group(1)
        on_guard = "      if (/^on./i.test(key) && key !== 'on') throw new Error('An element gets no event attribute: ' + key);\n"
        style_guard = "      if (key === 'style') throw new Error('An element gets no style attribute.');\n"
        self.assertIn(on_guard, helper)  # each guard is its own line with its own throw
        self.assertIn(style_guard, helper)
        for guard in (on_guard, style_guard):
            self.assertLess(helper.index(guard), helper.index("setAttribute"))  # before anything is set
        self.assertEqual(helper.count("throw new Error("), 2)
        for number, line in enumerate(script.splitlines(), 1):  # no handler or style key in any object
            code = line.split("//")[0]
            self.assertNotRegex(code, r"[{,]\s*on[a-z]+\s*:", "line %d" % number)
            self.assertNotRegex(code, r"[{,]\s*['\"]?style['\"]?\s*:", "line %d" % number)

    def test_a_word_looked_up_from_server_text_never_reads_the_prototype(self):  # FR-S10
        script = read("app.js")
        self.assertIn("Object.prototype.hasOwnProperty.call", script)
        for table in ("BACKEND_WORD", "RULE_WORD", "CHECK_LOOK", "RUN_STATUS", "REPLAY_CLASS", "EXIT_WORD", "FINISHED", "STRESSOR_NAME"):
            self.assertNotRegex(script, table + r"\[", table + " is read with a key from outside")


class NoInjectionTest(unittest.TestCase):
    def test_no_inline_script_or_event_attribute(self):  # FR-S10: the policy is script-src 'self'
        for tag, attrs in tags():
            for key, value in attrs.items():
                self.assertFalse(key.startswith("on"), "%s has an event attribute %s" % (tag, key))
                self.assertNotEqual(key, "style", "%s has an inline style (blocked by the policy)" % tag)
                self.assertFalse(value.lower().startswith("javascript:"), tag)
            self.assertNotEqual(tag, "style")
            if tag == "script":
                self.assertEqual(attrs.get("src"), "app.js")
        self.assertFalse(re.search(r"<script[^>]*>\s*[^<\s]", read("index.html")), "script text inside the page")
        script = read("app.js")
        for word in ("eval(", "new Function", "javascript:", "setAttribute('style'", 'setAttribute("style"'):
            self.assertNotIn(word, script)
        self.assertNotRegex(script, r"""setAttribute\(\s*['"]on""")  # no event attribute made at run time
        self.assertNotRegex(script, r"""\bon[a-z]+\s*=\s*(function|\(|[a-z_]+\s*=>)""")  # nor a handler property
        self.assertNotRegex(script, r"""set(Timeout|Interval)\(\s*['"`]""")  # no string of code
        for text in strings(script):
            self.assertNotRegex(text, r"<[a-z][^>]*\son[a-z]+\s*=")  # no markup with a handler in a string

    def test_no_inner_html_anywhere(self):  # log text must never become markup
        for name in FILES:
            text = read(name).lower()
            for word in ("innerhtml", "outerhtml", "insertadjacenthtml", "document.write", "createcontextualfragment",
                         "domparser", "srcdoc", "dangerouslyset", "iframe"):
                self.assertNotIn(word, text, "%s holds %s" % (name, word))
        script = read("app.js")
        for text in strings(script):  # a string that is markup would be built to be inserted as markup
            self.assertNotRegex(text, r"</?[a-z][a-z0-9]*[\s>/]", "markup in a string: %r" % text)
        self.assertIn("textContent", script)
        self.assertIn("createElement", script)


class ShowCommandTest(unittest.TestCase):
    def test_the_show_command_uses_the_command_line_flags(self):  # ux principle 6
        script = read("app.js")
        run = command_flags("run")
        used = set()
        for text in strings(script):
            flags = re.findall(r"(?<![\w-])--[a-z][a-z-]*", text)
            if not flags:
                continue
            named = re.search(r"\bstrata (\w+)", text)
            allowed = command_flags(named.group(1)) if named and named.group(1) in command_names() else run
            for flag in flags:
                self.assertIn(flag, allowed, "%r in %r is not an option of that command" % (flag, text))
            if not named:
                used.update(flags)
        # the page builds `strata run` from these, one for each thing the form sets
        for flag in ("--screen", "--recipe", "--events", "--seed", "--max-minutes", "--no-captures",
                     "--allow-production-backend"):
            self.assertIn(flag, run)
            self.assertIn(flag, used, flag + " is never written")
        for flag in used:  # nothing the form cannot send is shown as a flag, and `--yes` never is
            self.assertNotEqual(flag, "--yes")
        self.assertRegex(script, r"'strata run'")


def visible_text():
    """Everything the person can read: the texts of app.js and the text and labels of index.html (never the stylesheet)."""
    class Words(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts, self.skip = [], 0

        def handle_starttag(self, tag, attrs):
            self.skip += tag in ("script", "style")
            self.parts += [value for key, value in attrs if key in ("title", "alt", "aria-label") and value]

        def handle_endtag(self, tag):
            self.skip -= tag in ("script", "style")

        def handle_data(self, data):
            if not self.skip:
                self.parts.append(data)

    words = Words()
    words.feed(read("index.html"))
    return words.parts + strings(read("app.js"))


STATE_WORDS = ["completed", "stopped", "interrupted", "refused", "passed", "found", "aborted", "error", "notrun", "new",
               "seen", "quiet", "uncovered"]
LIVE_NAMES = ["own", "MAX_ROWS", "newModel", "testOf", "burstOf", "foldEvents", "takeEvents", "safeId", "runPath", "eventsPath"]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class LiveTest(unittest.TestCase):
    def test_live_reads_events_from_the_last_index(self):  # FR-U3, FR-U7
        script = read("app.js")
        self.assertIn("const LIVE_POLL_MS = 1000;", script)  # every second
        poll = snippet(script, "pollLive")
        self.assertIn("api(eventsPath(LV.id, LV.next))", poll)  # from where the last answer said to go on
        self.assertIn("takeEvents(LV, ", poll)
        self.assertNotRegex(script, r"eventsPath\([^)]*,\s*(0|'0')\)")  # never from the start again
        self.assertEqual(script.count("/events?from="), 1)
        self.assertIn("setTimeout(() => pollLive(seq), LIVE_POLL_MS)", poll)
        self.assertIn("S.running[0]", snippet(script, "watched"))  # reopening the page shows the run that goes on (FR-U7)
        batch = ("[{type:'run-started',t:0,runId:'run-1',tests:2},{type:'test-started',t:1,test:'t1',screen:'Home',recipe:'taps',bursts:3},"
                 "{type:'stressor',t:2,test:'t1',burst:1,name:'rotation',label:'Rotation',effect:'applied'},"
                 "{type:'burst',t:3,test:'t1',burst:1,events:100,rssMb:210,seed:5}]")
        later = ("[{type:'finding',t:4,test:'t1',burst:2,finding:'F-0001',kind:'crash',signature:'X',frame:'f'},"
                 "{type:'burst',t:5,test:'t1',burst:2,events:100,rssMb:230,seed:6},{type:'test-ended',t:6,test:'t1',state:'found',reason:null}]")
        got = in_node(LIVE_NAMES, "(() => { const live = {id: 'run-1', next: 0, model: newModel()}; const paths = [eventsPath(live.id, live.next)];"
                      "const a = takeEvents(live, {events: %s, next: 4}); paths.push(eventsPath(live.id, live.next));"
                      "const none = takeEvents(live, {events: [], next: 4}); paths.push(eventsPath(live.id, live.next));"
                      "const b = takeEvents(live, {events: %s, next: 7}); paths.push(eventsPath(live.id, live.next));"
                      "const back = takeEvents(live, {events: [], next: 2}); const m = live.model;"
                      "return {paths, a, none, b, back, next: live.next, total: m.total, t: m.t, tests: m.tests.length, bursts: m.tests[0].bursts.length,"
                      "stress: m.tests[0].bursts[0].stressor && m.tests[0].bursts[0].stressor.label, state: m.tests[0].state, rss: m.tests[0].bursts[1].rssMb,"
                      "findings: m.findings.map(f => f.id), marked: m.tests[0].bursts[1].findings}; })()" % (batch, later))
        self.assertEqual(got["paths"], ["api/runs/run-1/events?from=0", "api/runs/run-1/events?from=4", "api/runs/run-1/events?from=4",
                                        "api/runs/run-1/events?from=7"])
        self.assertEqual((got["a"], got["none"], got["b"], got["back"], got["next"]), (4, 0, 3, 0, 7))  # an old index never moves it back
        self.assertEqual((got["total"], got["t"], got["tests"], got["bursts"], got["stress"], got["state"], got["rss"]),
                         (2, 6, 1, 2, "Rotation", "found", 230))
        self.assertEqual((got["findings"], got["marked"]), (["F-0001"], ["F-0001"]))

    def test_every_status_state_and_history_word_has_a_label(self):  # FR-R9, FR-K6, FR-R5
        names = ["own", "said", "RUN_STATUS", "TEST_STATE", "HISTORY_WORD", "LOOKS", "labelOf"]
        got = in_node(names, "%s.concat(['running', 'toString', 'constructor', 'x', undefined, null, '']).map(labelOf)" % json.dumps(STATE_WORDS))
        css = read("app.css")
        labels = []
        for word, (kind, look, label) in zip(STATE_WORDS, got):
            self.assertTrue(label and label != word, word)  # a word for people, not the file's code word
            labels.append(label)
            if kind == "history":
                self.assertIn(".st-history-%s " % look, css, word)  # a drawn shape, not colour alone
            else:
                self.assertEqual(kind, "status", word)
                self.assertIn(".st-glyph-%s" % look, css, word)
                self.assertIn(".st-status-%s " % look, css, word)
        self.assertEqual(len(set(labels)), len(STATE_WORDS))  # no two words read the same
        running, *odd = got[len(STATE_WORDS):]
        self.assertEqual(running[:2], ["status", "running"])
        for word, (kind, look, label) in zip(("toString", "constructor", "x"), odd):  # a word nobody listed: shown as it came
            self.assertEqual((kind, look, label), ("status", "unknown", word))
        for kind, look, label in odd[3:]:  # a state the file did not give is said in words, never 'undefined' or 'null'
            self.assertEqual((kind, look, label), ("status", "unknown", "Not known"))
        looks = [look for kind, look, label in got[:len(STATE_WORDS)] if kind == "history"]
        self.assertEqual(len(set(looks)), len(looks))  # `uncovered` has its own shape, not the one of `quiet`
        self.assertIn(".st-glyph-unknown", css)
        script = read("app.js")
        for table in ("TEST_STATE", "HISTORY_WORD", "LOOKS"):
            self.assertNotRegex(script, table + r"\[", table + " is read with a key from outside")
        for word in STATE_WORDS:  # the page writes these words only through the tables
            self.assertNotRegex(script, r"""badge\(\s*['"]%s['"]\s*,\s*['"]%s['"]""" % (word, word.capitalize()))

    def test_stop_asks_once_and_the_second_press_stops_at_once(self):  # FR-U3, ux J3
        script = read("app.js")
        got = in_node(["stopStep"], "[stopStep(0), stopStep(1), stopStep(2), stopStep(undefined)]")
        first, second, last, unknown = got
        self.assertEqual(first["label"], "Stop")
        self.assertIn("Finish the current step and put the device back", first["note"])
        self.assertEqual((second["label"], second["disabled"]), ("Stop now", False))
        self.assertIn("Press again to stop at once", second["note"])
        self.assertTrue(last["disabled"])
        self.assertEqual(unknown, first)
        stop = snippet(script, "stopRun")
        self.assertEqual(stop.count("api("), 1)  # one request for each press
        self.assertIn("'/stop'", stop)
        self.assertIn("LV.stopBusy", stop)  # a double click is one press

    def test_a_server_name_becomes_an_address_only_when_it_is_a_plain_id(self):  # FR-S10
        got = in_node(LIVE_NAMES, "['run-20261216-1555', '2026-12-16_15-55', '../x', 'a/b', '-x', '', 'F-0007', 'a b', 5, null, 'x'.repeat(65)].map(safeId)")
        self.assertEqual(got, [True, True, False, False, False, False, True, False, False, False, False])
        self.assertEqual(in_node(LIVE_NAMES, "runPath('a b/c')"), "api/runs/a%20b%2Fc")


    def test_a_trend_follows_the_history_index_rules(self):  # FR-U5: as history._update_trends
        def test(screen, digest, state="passed", jank=None, cpu=None, rss=None):
            metrics = {"frames": {"jankyPct": jank}, "cpu": {"per1kEvents": cpu}, "memory": {"rssPeakMb": rss}}
            return {"screen": {"id": screen}, "recipe": {"name": "taps", "digest": digest}, "state": state, "metrics": metrics}

        def run(run_id, model, build, *tests):
            return {"runId": run_id, "device": {"model": model}, "app": {"buildType": build}, "tests": list(tests)}
        runs = [run("run-20261216-100000-2", "Pixel", "debug", test("Home", "d1", jank=7.25, cpu=1.5, rss=230)),
                run("run-20261216-100000", "Pixel", "debug", test("Home", "d1", jank=5.5, cpu=1.25, rss=220), test("Cart", "d1", jank=9),
                    test("Home", "d2", jank=40), test("Home", "d1", state="aborted", jank=99)),
                run("run-20261215-090000", "Pixel", "debug", test("Home", "d1", state="found", jank=5)),
                run("run-20261217-090000", "Other", "debug", test("Home", "d1", jank=30)),
                run("run-20261217-090000", "Pixel", "release", test("Home", "d1", jank=1)), {"tests": "odd"}, None]
        got = in_node(["said", "COVERING_STATES", "RUN_KEY", "runKey", "compareRuns", "finite", "trendsOf"], "trendsOf(%s)" % json.dumps(runs))
        self.assertEqual([(g["screen"], g["digest"], g["device"], g["build"], [p["runId"] for p in g["points"]]) for g in got],
                         [("Home", "d1", "Pixel", "debug", ["run-20261215-090000", "run-20261216-100000", "run-20261216-100000-2"])])
        series = got[0]["points"]  # ordered by run key, not by the order given; the aborted test and the other recipe are out
        self.assertEqual([p["jankyPct"] for p in series], [5, 5.5, 7.25])
        self.assertEqual([p["cpuPer1k"] for p in series], [None, 1.25, 1.5])
        self.assertEqual([p["rssPeakMb"] for p in series], [None, 220, 230])
        key = in_node(["RUN_KEY", "runKey", "compareRuns"], "['run-20261216-100000-2', 'run-20261216-100000', 'bad', 'run-20261216-100000-10', 'run-20261216-090000'].sort(compareRuns)")
        self.assertEqual(key, ["bad", "run-20261216-090000", "run-20261216-100000", "run-20261216-100000-2", "run-20261216-100000-10"])
        script = read("app.js")
        load = snippet(script, "loadFindings")
        self.assertIn(".sort(compareRuns).slice(-8)", load)  # bounded, and ordered by run key
        self.assertNotIn("startedAt", load)
        self.assertIn("const COVERING_STATES = ['passed', 'found'];", script)
        for state in history.COVERING_STATES:
            self.assertIn(state, in_node(["COVERING_STATES"], "COVERING_STATES"))

    POLL = ["own", "MAX_ROWS", "LIVE_POLL_MS", "newModel", "testOf", "burstOf", "foldEvents", "takeEvents", "runPath", "eventsPath", "LV",
            "captureState", "detailSignature", "waitingForDevice", "pollLive"]
    # Stubs for what pollLive reads: `answers` for the two reads and `where` for the page; `calls` records what it did.
    POLL_STUBS = """
const calls = [], timers = [], draws = [];
let here = 'live', reads = 0, onDraw = null, answers = {};
const place = () => here;
const errorText = r => 'error ' + r.status;
const keepFocus = draw => draw();
const drawLive = () => { draws.push(LV.next); if (onDraw) onDraw(); };
const setTimeout = (fn, ms) => { timers.push(ms); };
const api = async path => {
  calls.push(path);
  if (answers.beforeAnswer) answers.beforeAnswer();
  if (path.includes('/events')) { const n = reads++; return { ok: true, status: 200, data: answers.events[Math.min(n, answers.events.length - 1)] }; }
  return { ok: true, status: 200, data: { status: { status: answers.status, stopRequested: 0 }, results: null } };
};
"""

    def poll(self, body):
        return in_node_async(self.POLL, "LV.id = 'run-1'; const seq = LV.seq;\n" + body, before=self.POLL_STUBS)

    def test_the_poll_stops_when_the_page_leaves_live_and_a_stale_loop_does_nothing(self):  # FR-U3, FR-U7
        out = {"seq": "LV.seq", "polling": "LV.polling", "done": "LV.done", "next": "LV.next", "timers": "timers", "draws": "draws",
               "calls": "calls"}
        state = "({" + ", ".join("%s: %s" % item for item in out.items()) + "})"
        running = "answers = {status: 'running', events: [{events: [{type: 'run-started', t: 0, tests: 1}], next: 1}]};\n"
        left = self.poll(running + "here = 'runs'; await pollLive(seq); return " + state)
        self.assertEqual((left["polling"], left["timers"], left["draws"]), (False, [], []))  # left Live: no draw, no next read
        stale = self.poll(running + "answers.beforeAnswer = () => { LV.seq += 1; }; await pollLive(seq); return " + state)
        self.assertEqual((stale["next"], stale["timers"], stale["draws"], stale["done"]), (0, [], [], False))  # a newer run owns the state
        replaced = self.poll(running + "onDraw = () => { LV.seq += 1; LV.polling = false; }; await pollLive(seq); return " + state)
        self.assertEqual((replaced["draws"], replaced["timers"], replaced["done"]), ([1], [], False))  # drawing may start a newer watch
        going = self.poll(running + "await pollLive(seq); return " + state)
        self.assertEqual((going["polling"], going["timers"], going["next"], going["done"]), (True, [1000], 1, False))

    def test_the_poll_reads_events_once_more_after_the_run_ended_and_then_stops(self):  # FR-U3
        both = "answers = {status: 'completed', events: [{events: [{type: 'test-started', t: 1, test: 't1', screen: 'Home', recipe: 'taps', bursts: 1}], next: 1}, " \
               "{events: [{type: 'run-ended', t: 9, status: 'completed', exitCode: 0}], next: 2}]};\n"
        got = self.poll(both + "await pollLive(seq); return {calls, next: LV.next, ended: LV.model.ended, done: LV.done, polling: LV.polling, timers, draws}")
        self.assertEqual(got["calls"], ["api/runs/run-1", "api/runs/run-1/events?from=0", "api/runs/run-1/events?from=1"])  # one more, from the new index
        self.assertEqual((got["next"], got["done"], got["polling"], got["timers"]), (2, True, False, []))
        self.assertEqual(got["ended"]["status"], "completed")  # nothing written after the first read is lost
        self.assertEqual(got["draws"], [2])  # drawn once, with everything
        self.assertEqual(self.poll(both + "here = 'runs'; await pollLive(seq); return calls")[-1], "api/runs/run-1/events?from=0")  # not on another place
        late = self.poll(both + "answers.beforeAnswer = () => { if (calls.filter(c => c.includes('/events')).length === 2) LV.seq += 1; };\n"
                         "await pollLive(seq); return {done: LV.done, draws, next: LV.next}")
        self.assertEqual(late, {"done": False, "draws": [], "next": 1})  # a newer watch began during the last read: nothing of this loop is kept

    def test_a_replay_that_fails_after_the_dialog_is_shown_as_a_toast(self):  # FR-S14
        script = read("app.js")
        start = snippet(script, "startRun")
        self.assertIn("if (body.target) {\n      toast(errorText(r));", start)
        self.assertIn("toast((body.target ? 'Replay ' : 'Run ') + r.data.runId + ' started');", start)
        stubs = """
const toasts = [], sides = [];
const S = {starting: false, startError: null, asked: null, sel: {ack: true}, lastRun: null};
const requestBody = () => ({screens: ['A']});
const drawSide = () => sides.push(S.startError);
const toast = text => toasts.push(text);
const errorText = r => r.data.error;
const openConsent = () => {};
const refreshRuns = async () => {};
const drawPlace = () => {};
const location = {hash: ''};
let answer = null, sent = [];
const api = async (path, body) => { sent.push(path); return answer; };
"""
        body = ("answer = {ok: false, status: 409, data: {error: 'The phone is busy.'}};\n"
                "await startRun(true, {run: 'run-1', target: 'F-0001', untilFirst: true});\n"
                "const failed = {toasts: toasts.slice(), startError: S.startError, sent: sent.slice()};\n"
                "answer = {ok: true, status: 200, data: {runId: 'run-2'}};\n"
                "await startRun(true, {run: 'run-1', target: 'F-0001', untilFirst: true});\n"
                "const replayed = toasts.slice();\n"
                "answer = {ok: false, status: 409, data: {error: 'No device.'}};\n"
                "await startRun(false);\n"
                "return {failed, replayed, form: {toasts: toasts.slice(), startError: S.startError}, sent};")
        got = in_node_async(["startRun"], body, before=stubs)
        self.assertEqual(got["failed"], {"toasts": ["The phone is busy."], "startError": None, "sent": ["api/replay"]})  # seen, not drawn on a hidden form
        self.assertEqual(got["replayed"], ["The phone is busy.", "Replay run-2 started"])
        self.assertEqual(got["form"], {"toasts": ["The phone is busy.", "Replay run-2 started"], "startError": "No device."})  # a run keeps its form
        self.assertEqual(got["sent"], ["api/replay", "api/replay", "api/runs"])

    def test_a_part_a_file_did_not_give_is_said_in_words(self):  # FR-S10
        names = ["own", "said", "RUN_STATUS", "TEST_STATE", "HISTORY_WORD", "LOOKS", "labelOf", "PROPS", "append", "h", "glyph", "badge",
                 "stateBadge", "mono", "fmt", "plural", "cmd", "BACKEND_WORD", "backendBadge", "S", "SEVERE_KINDS", "KIND_ORDER", "HISTORY_ORDER",
                 "REPLAY_UNTIL", "untilFlag", "REPLAY_CLASS", "safeId", "runPath", "runLink", "kindTag", "historyLine", "captureView", "replayBox",
                 "findingDetail", "findingCard", "findingGroups", "quietRuns", "findingRow", "trendLine", "trendCard", "deviceLabel", "appLabel",
                 "calloutBox", "newModel", "testOf", "burstOf", "foldEvents", "MAX_ROWS", "modelName", "waitingForDevice", "loggedOutLine",
                 "WAIT_DEVICE_S", "LV", "liveNotices", "runRow", "finite"]
        expression = """(() => {
  const out = [];
  const add = el => out.push(el.text);
  out.push(labelOf(undefined)[2], labelOf(null)[2], deviceLabel({}), deviceLabel({model: 'Pixel'}), appLabel({}));
  add(findingCard({}, 'run-1', true));
  add(findingCard({kind: 'crash', replay: {reproduced: {}}, first: {}, evidence: {capture: {state: 'kept'}}}, 'run-1', true));
  add(findingGroups('run-1', {findings: [{}, {kind: 'crash'}, {replay: {reproduced: {times: 1}}}]}));
  add(findingRow({})); add(quietRuns({quiet: [{}, {runId: 'run-2', device: 'Pixel', build: 'app 1.2'}]})); add(runLink(null)); add(runLink(undefined));
  add(trendCard({points: [{runId: 'a', jankyPct: null, cpuPer1k: 1, rssPeakMb: null}, {runId: 'b', jankyPct: null, cpuPer1k: 2, rssPeakMb: null}]}));
  add(runRow({}));
  foldEvents(LV.model, [{type: 'strata-error'}, {type: 'strata-error', detail: ''}, {type: 'test-started', test: 't1', bursts: 1}, {type: 'test-ended', test: 't1', state: 'aborted', reason: 'logged out'}]);
  LV.error = null;
  liveNotices(true).forEach(add);
  return out;
})()"""
        got = run_node(FAKE_DOM + "\n" + pieces(names) + "\nconsole.log(JSON.stringify(%s));" % expression)
        for text in got:
            self.assertNotRegex(text, r"undefined|null|NaN|\[object|\bnull\b", text)
        self.assertEqual(got[:5], ["Not known", "Not known", "phone", "Pixel · phone", ""])
        self.assertTrue(any("Pixel, app 1.2" in text for text in got))  # the build beside the device
        self.assertTrue(any("no detail given" in text for text in got))
        self.assertTrue(any("that test ended because the app was logged out." in text for text in got))

    def test_the_wait_and_logged_out_notices_claim_nothing_the_events_did_not_say(self):  # FR-K7
        script = read("app.js")
        notices = snippet(script, "liveNotices")
        self.assertIn("Strata waits up to ' + WAIT_DEVICE_S + ' s for the device.", notices)
        self.assertNotIn("Date.now", script)  # no countdown: no event says the device is back
        self.assertNotIn("waitSince", script)
        self.assertNotRegex(notices, r"(?i)log in|start again|come back")
        names = ["own", "said", "RUN_STATUS", "TEST_STATE", "HISTORY_WORD", "LOOKS", "labelOf", "modelName", "loggedOutLine"]
        got = in_node(names, "(() => { const t = {id: 't1', screen: 'Home', recipe: 'taps'}, next = {id: 't2'};"
                             "return [loggedOutLine({tests: [t], ended: null}, t), loggedOutLine({tests: [t, next], ended: null}, t),"
                             "loggedOutLine({tests: [t], ended: {status: 'completed', reason: null}}, t),"
                             "loggedOutLine({tests: [t], ended: {status: 'interrupted', reason: 'device lost'}}, t)]; })()")
        self.assertEqual(got, ["Home · taps: that test ended because the app was logged out.",
                               "Home · taps: that test ended because the app was logged out. The run went on with the next test.",
                               "Home · taps: that test ended because the app was logged out. The run then ended as completed.",
                               "Home · taps: that test ended because the app was logged out. The run then ended as interrupted: device lost."])

    def test_the_watched_run_stays_until_another_one_goes_and_stop_needs_a_run_that_is_known_to_go(self):  # FR-U7, FR-U3
        names = ["safeId", "hashParts", "watched"]
        stubs = "const S = {running: [], lastRun: null}; const LV = {id: null}; const location = {hash: '#live'};"
        def pick(setup):
            return run_node(stubs + "\n" + pieces(names) + "\n" + setup + "\nconsole.log(JSON.stringify(watched()));")
        self.assertEqual(pick("S.lastRun = 'run-old'; LV.id = 'run-seen';"), "run-seen")  # a watched run is not replaced by the last started
        self.assertEqual(pick("S.running = [{runId: 'run-b'}]; S.lastRun = 'run-a'; LV.id = 'run-seen';"), "run-b")
        self.assertEqual(pick("S.running = [{runId: 'run-seen'}, {runId: 'run-b'}]; LV.id = 'run-seen';"), "run-seen")
        self.assertEqual(pick("location.hash = '#live/run-x'; LV.id = 'run-seen';"), "run-x")
        self.assertEqual(pick("S.lastRun = 'run-old';"), "run-old")
        script = read("app.js")
        self.assertIn("going && status ? h('button', { class: 'st-btn st-btn-stop'", script)  # no Stop before the status says running

    def test_replay_choices_are_kept_for_each_finding_and_replay_waits_for_its_request(self):  # FR-F3
        script = read("app.js")
        box = snippet(script, "replayBox")
        self.assertIn("S.untilBy[f.id] !== false", box)
        self.assertIn("S.untilBy[f.id] = event.target.checked;", box)
        self.assertNotIn("S.untilFirst", script)
        self.assertIn("const going = S.running.length > 0 || S.starting;", box)  # off while a request is on its way
        replay = snippet(script, "replayRun")
        self.assertLess(replay.index("S.starting = true;"), replay.index("keepFocus(drawPlace);"))
        self.assertLess(replay.index("keepFocus(drawPlace);"), replay.index("await api("))

    def test_the_run_page_is_read_once_for_each_change_of_the_runs_list(self):  # FR-U4
        script = read("app.js")
        load = snippet(script, "loadRun")
        self.assertIn("RV.key = runsKey();", load)
        view = snippet(script, "drawRunView")
        self.assertIn("const moved = RV.key !== runsKey();", view)
        self.assertIn("const stale = moved && (", view)  # a run that stays `running` is not read again and again
        self.assertIn("if (!RV.loading && (RV.id !== id || stale)) loadRun(id);", view)


class ReportTest(unittest.TestCase):
    def test_the_report_opens_in_a_new_tab_never_in_a_frame(self):  # D-A (7r): a policy for the report route only
        for name in FILES:
            text = read(name).lower()
            for word in ("iframe", "<frame", "<object", "<embed", "srcdoc", "window.open"):
                self.assertNotIn(word, text, "%s holds %s" % (name, word))
        self.assertFalse([tag for tag, attrs in tags() if tag in ("iframe", "frame", "object", "embed")])
        script = read("app.js")
        link = snippet(script, "reportLink")
        self.assertIn("target: '_blank'", link)
        self.assertIn("rel: 'noopener noreferrer'", link)
        self.assertIn("href: reportPath(id, false)", link)
        shareable = snippet(script, "shareableLink")  # the shareable file is offered as a download, nothing else
        self.assertIn("download: 'report-shareable.html'", shareable)
        self.assertIn("href: reportPath(id, true)", shareable)
        self.assertIn("rel: 'noopener noreferrer'", shareable)
        self.assertEqual(script.count("'/report'"), 1)  # the one place that writes the address
        self.assertNotRegex(script, r"api\(\s*reportPath")  # never fetched and put on the page
        self.assertNotRegex(script, r"""(?i)\.(href|src)\s*=""")
        if shutil.which("node"):
            got = in_node(["own", "safeId", "runPath", "reportPath"], "[reportPath('run-1', false), reportPath('run-1', true)]")
            self.assertEqual(got, ["api/runs/run-1/report", "api/runs/run-1/report?shareable=1"])


class WordsTest(unittest.TestCase):
    def test_the_page_never_says_fixed_or_safe_to_share(self):  # FR-R5, FR-S13: a quiet finding is not proof, a report is not safe
        text = visible_text()
        self.assertTrue(len(text) > 300)  # the whole page is read, not an empty list
        for piece in text:
            self.assertNotRegex(piece, r"(?i)\bfixed\b", piece)
            self.assertNotRegex(piece, r"(?i)safe\s+to\s+share|safe\s+for\s+sharing|safely\s+shar", piece)
            self.assertNotRegex(piece, r"(?i)\bresolved\b|\bno\s+longer\s+(happens|crashes)\b", piece)
        css = read("app.css")  # the stylesheet says `position: fixed` and is not text anyone reads
        self.assertIn("position: fixed", css)
        for piece in text:
            self.assertNotIn("position:", piece)
        joined = " ".join(text)
        self.assertIn("not proof", joined)  # what the page says about a finding it has not seen lately
        self.assertRegex(joined, r"(?i)best effort")  # and about redaction


class RunsAndFindingsTest(unittest.TestCase):
    def test_a_replay_asks_consent_through_the_same_dialog_and_never_sends_it_first(self):  # FR-S14
        script = read("app.js")
        replay = snippet(script, "replayRun")
        self.assertNotRegex(replay, r"\bconsent\b")  # the first request carries none; only the dialog's button repeats it
        self.assertIn("api('api/replay', body)", replay)
        self.assertIn("consentNeeded", replay)
        self.assertIn("openConsent(", replay)
        self.assertIn("S.asked = Object.assign({}, body);", replay)
        start = snippet(script, "startRun")
        self.assertIn("api(body.target ? 'api/replay' : 'api/runs', body)", start)  # the repeat goes to the replay route
        self.assertEqual(len(re.findall(r"\bconsent\s*=\s*true\b", script)), 1)
        self.assertEqual(len(re.findall(r"startRun\(true\b", script)), 1)
        self.assertIn("untilFirst:", replay)
        self.assertNotRegex(script, r"""['"]yes['"]""")

    def test_findings_show_a_capture_only_when_it_was_kept(self):  # FR-S12
        script = read("app.js")
        shot = snippet(script, "captureView")
        self.assertIn("'kept'", shot)
        for state in ("withheld", "blocked", "off"):
            self.assertIn(state, script)
        self.assertIn("alt:", shot)
        self.assertIn("safeId(", shot)  # test and finding ids are checked before they make an address
        self.assertNotRegex(script, r"""\.(src|href)\s*=""")


def command_names():
    subparsers = next(a for a in cli.parser()._actions if a.choices and isinstance(a.choices, dict))
    return set(subparsers.choices)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class WholeScriptTest(unittest.TestCase):
    def test_the_whole_script_parses(self):
        """The other tests run pieces of app.js; one stray bracket outside them still leaves the browser a blank page."""
        done = subprocess.run(["node", "--check", str(WEB / "app.js")], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class PageTextTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_backend_word_gets_the_right_article(self):
        self.assertEqual(in_node(["withArticle"], "['unknown', 'production', 'test'].map(withArticle)"),
                         ["an unknown", "a production", "a test"])
        self.assertIn("'Taps are not allowed on ' + withArticle(backendClass())", read("app.js"))

    def test_a_checkbox_never_shrinks_beside_a_long_label(self):
        rule = re.search(r"\.st-check-box \{([^}]*)\}", read("app.css")).group(1)
        self.assertIn("flex: none", rule)


FLOW = {"screens": [{"activity": "ConsumptionActivity", "screen": "s1", "level": 0, "visits": 2, "steps": 5, "events": 9, "left": {"cut": 1}, "tree": None},
                    {"activity": "MobileInternetActivity", "screen": None, "level": 1, "visits": 1, "steps": 2, "events": 3, "left": {}, "tree": None}],
        "moves": [{"from": "ConsumptionActivity", "to": "MobileInternetActivity", "level": 1, "count": 3, "by": "tap", "via": ["Buy <b>x</b>"], "outcome": "followed"}],
        "maxLevel": 1}


class FlowViewTest(unittest.TestCase):
    NAMES = ["own", "h", "append", "PROPS", "mono", "said", "fmt", "plural", "flowView"]

    def view(self, flow):
        return run_node(FAKE_DOM + "\n" + pieces(self.NAMES) + "\nconsole.log(JSON.stringify(flowView(%s).text));" % json.dumps(flow))

    def test_the_run_view_shows_screens_and_moves(self):
        text = self.view(FLOW)
        for part in ("ConsumptionActivity", "MobileInternetActivity", "followed", "tap", "x3"):
            self.assertIn(part, text)
        self.assertIn("Buy <b>x</b>", text)  # shown as text
        self.assertIn("testDetail", read("app.js"))
        self.assertIn("flowView(t.flow)", snippet(read("app.js"), "testDetail"))
        self.assertEqual(run_node(FAKE_DOM + "\n" + pieces(self.NAMES) + "\nconsole.log(JSON.stringify([flowView(undefined), flowView({})]));"), [None, None])

    def test_live_shows_the_last_screen_event(self):
        names = ["own", "MAX_ROWS", "newModel", "testOf", "burstOf", "foldEvents", "h", "append", "PROPS", "mono", "said", "fmt", "screenNow"]
        out = run_node(FAKE_DOM + "\n" + pieces(names) + """
const m = newModel();
foldEvents(m, [{type: 'screen', test: 't1', burst: 2, from: 'A', to: 'B', level: 1, outcome: 'cut', by: 'tap', via: ['Go']}, {type: 'screen', test: 't1', burst: 3, from: 'B', to: 'C', level: 2, outcome: 'followed', by: 'back', via: []}]);
console.log(JSON.stringify([screenNow(m).text, screenNow(newModel())]));""")
        self.assertIn("C", out[0])
        self.assertIn("followed", out[0])
        self.assertIsNone(out[1])

    def test_live_shows_via_and_forgets_the_screen_when_a_test_starts(self):  # 6b R1
        names = ["own", "MAX_ROWS", "newModel", "testOf", "burstOf", "foldEvents", "h", "append", "PROPS", "mono", "said", "fmt", "screenNow"]
        out = run_node(FAKE_DOM + "\n" + pieces(names) + """
const m = newModel();
foldEvents(m, [{type: 'screen', test: 't1', burst: 2, from: 'A', to: 'B', level: 1, outcome: 'cut', by: 'tap', via: ['Go']}]);
const shown = screenNow(m).text;
foldEvents(m, [{type: 'test-started', test: 't2', screen: 's', recipe: 'r', bursts: 1}]);
console.log(JSON.stringify([shown, screenNow(m)]));""")
        self.assertIn("Go", out[0])
        self.assertIsNone(out[1])

    def test_a_flow_with_screens_only_has_no_empty_moves_list(self):  # 6b R1
        names = FlowViewTest.NAMES
        out = run_node(FAKE_DOM + "\n" + pieces(names) + "\nconsole.log(JSON.stringify(flowView(%s).kids.filter(c => c && c.tag === 'ul').length));" % json.dumps({"screens": FLOW["screens"], "moves": []}))
        self.assertEqual(out, 1)

    def test_flow_labels_go_through_the_safe_element_helper(self):  # FR-S10
        script = read("app.js")
        for name in ("flowView", "screenNow"):
            body = snippet(script, name)
            self.assertNotRegex(body, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write")
            self.assertIn("h(", body)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class BurstTipTest(unittest.TestCase):
    def tip(self, burst):
        out = run_node(FAKE_DOM + "\n" + pieces(["h", "fmt", "escapedAny", "burstCell"])
                       + "\nconsole.log(JSON.stringify(burstCell(%s).attrs.title));" % json.dumps(burst))
        return json.loads(out)

    def burst(self, **more):
        return dict({"n": 1, "events": 10, "findings": [], "escaped": []}, **more)

    def test_burst_tip_names_finding_ids(self):
        tip = self.tip(self.burst(findings=[{"kind": "crash", "id": "F-0001", "signature": "x"}]))
        self.assertIn("F-0001", tip)
        self.assertNotIn("object", tip)

    def test_empty_escaped_is_not_input_escaped(self):
        self.assertNotIn("Input escaped", self.tip(self.burst()))

    def test_nonempty_escaped_is_input_escaped(self):
        self.assertIn("Input escaped", self.tip(self.burst(escaped=[{"x": 1}])))
        self.assertIn("Cut: late", self.tip(self.burst(cut="late")))


if __name__ == "__main__":
    unittest.main()
