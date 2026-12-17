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
from strata import cli, plan, recipes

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
    """The source of one top-level `const name = ...;` line or `function name(...) {...}` block."""
    found = re.search(r"^(const %s = [^\n]*;|(?:async )?function %s\(.*?\n\})$" % (name, name), script, re.M | re.S)
    assert found, name
    return found.group(1)


def in_node(names, expression):
    """Run the named top-level pieces of app.js in node and print the JSON of `expression`."""
    script = read("app.js")
    program = "\n".join(snippet(script, name) for name in names) + "\nconsole.log(JSON.stringify(%s));" % expression
    done = subprocess.run(["node", "-e", program], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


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
        self.assertEqual(len(re.findall(r"coming in the next step", script)), 1)  # one text, shown by the three places
        for place in ("live", "runs", "findings"):
            self.assertRegex(script, r"coming\(.*'%s'" % place)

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
        refresh = re.search(r"async function refreshDevice\(launch\) \{(.*?)\n\}", script, re.S).group(1)
        self.assertIn("const before = backendClass();", refresh)
        self.assertRegex(refresh, r"if \(backendClass\(\) !== before\) S\.sel\.ack = false;")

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
        for table in ("BACKEND_WORD", "RULE_WORD", "CHECK_LOOK", "RUN_STATUS"):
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


def command_names():
    subparsers = next(a for a in cli.parser()._actions if a.choices and isinstance(a.choices, dict))
    return set(subparsers.choices)


if __name__ == "__main__":
    unittest.main()
