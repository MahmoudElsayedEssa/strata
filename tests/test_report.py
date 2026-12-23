import copy
import html
import json
import os
import re
import stat
import tempfile
import time
import unittest
from pathlib import Path

from strata import redact, report

RUNS = Path(__file__).resolve().parent.parent / "design" / "prototype" / "fixtures" / "runs"


def fixture(run):
    return json.loads((RUNS / ("run-%s.json" % run)).read_text(encoding="utf-8"))


def escaped(text):
    return html.escape(text)


def text_of(page):
    """The visible words of a page: tags dropped, entities decoded, white space squeezed."""
    without_style = re.sub(r"<style.*?</style>", " ", page, flags=re.S)
    plain = html.unescape(re.sub(r"<[^>]+>", " ", without_style))
    return re.sub(r"\s+", " ", plain)


def small(**changes):
    results = {
        "schema": "strata/1", "runId": "run-20261216-1000", "folder": "2026-12-16_10-00", "status": "completed",
        "exitCode": 0, "restored": True, "startedAt": "2026-12-16T10:00:00", "endedAt": "2026-12-16T10:05:30",
        "device": {"model": "Pixel 8", "android": "15", "api": 35, "serial": "emulator-5554"},
        "app": {"package": "com.example", "versionName": "1.2", "versionCode": 12, "buildType": "debug"},
        "backend": {"class": "test", "evidence": [{"host": "stg.example.com", "kind": "test", "calls": 4}]},
        "plan": {"name": None, "tests": 1}, "tests": [], "findings": [], "skipped": [], "notes": [], "stratErrors": [],
    }
    results.update(changes)
    return results


def full_metrics(**changes):
    metrics = {
        "frames": {"total": 900, "jankyPct": 6.5, "p50Ms": 9.1, "p90Ms": 27.4, "p95Ms": 31.0, "p99Ms": 70.0},
        "cpu": {"seconds": 12.5, "atLeast": False},
        "memory": {"pssStartMb": 200, "rssPeakMb": 280, "pssEndMb": 250},
        "launchMs": [600, 700], "noise": [],
        "http": {"requests": 40, "errors": 2, "latencyP50Ms": 150, "latencyP90Ms": 800, "slowest": [], "latencyNote": None},
    }
    metrics.update(changes)
    return metrics


def one_test(**changes):
    test = {
        "id": "t1", "n": 1, "screen": {"id": "MyUsage", "confirmed": "confirmed"}, "recipe": {"name": "taps", "noTap": False},
        "seed": 4242, "events": {"planned": 100, "sent": 100}, "state": "passed", "reason": None, "bursts": [],
        "metrics": full_metrics(), "findingIds": [],
    }
    test.update(changes)
    return test


def finding(**changes):
    entry = {
        "id": "F-0001", "kind": "crash", "signature": "NullPointerException: x on null", "frame": "at com.example.A.b(A.kt:9)",
        "stack": ["java.lang.NullPointerException", "at com.example.A.b(A.kt:9)"], "count": 2, "tests": ["t1"],
        "first": {"test": "t1", "burst": 3, "event": 241, "after": "Process death"},
        "last": {"test": "t1", "burst": 8, "event": 650},
        "history": {"state": "new"},
        "evidence": {"capture": {"state": "kept", "offsetS": 1.2, "screen": "Home"}, "log": ["E AndroidRuntime: FATAL EXCEPTION: main"]},
        "replay": {"command": "strata replay F-0001 --until-first", "class": "same-input", "differs": [], "reproduced": {"times": 2, "of": 2}},
    }
    entry.update(changes)
    return entry


class ReportTest(unittest.TestCase):
    def test_report_is_one_file_that_fetches_nothing(self):
        for run in ("0939", "0942", "1403", "1555"):
            for shareable in (False, True):
                page = report.render(fixture("20261216-" + run), shareable)
                for forbidden in ("<script", "<link", "@import", "src=", "url(", "<iframe", "<img", "<object", "<embed"):
                    self.assertNotIn(forbidden, page, (run, shareable))
                for target in re.findall(r'href="([^"]*)"', page):
                    self.assertFalse(re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:|^//", target), target)
                self.assertIn("<style>", page)
        page = report.render(fixture("20261216-1403"))
        outside_log_text = re.sub(r'<li class="log-line">.*?</li>', "", page, flags=re.S)
        self.assertNotIn("http://", outside_log_text)
        self.assertNotIn("https://", outside_log_text)
        self.assertNotIn("http://", report.render(fixture("20261216-1403"), True))
        self.assertNotIn("https://", report.render(fixture("20261216-1403"), True))

    def test_summary_shows_status_device_app_backend_plan_duration_and_counts(self):
        words = text_of(report.render(fixture("20261216-1403")))
        self.assertRegex(words, r"completed")
        self.assertIn("Pixel 8", words)
        self.assertIn("37.6.0", words)
        self.assertIn("10789", words)
        self.assertRegex(words, r"Build type:? debug")
        self.assertRegex(words, r"Backend:? test")
        for host, kind, calls in (("stg.etisalat.eg", "test", 14), ("10.195.5.179", "test", 2), ("analytics.etisalat.eg", "neutral", 3)):
            self.assertRegex(words, re.escape(host) + r"\W+" + kind + r"\W+" + str(calls))
        self.assertIn("smoke", words)
        self.assertIn("38 min 44 s", words)
        self.assertRegex(words, r"passed 2")
        self.assertRegex(words, r"found 3")
        self.assertRegex(words, r"aborted 1")
        self.assertRegex(words, r"crash 1")
        self.assertRegex(words, r"anr 1")
        self.assertRegex(words, r"leak 1")
        production = text_of(report.render(fixture("20261216-0942")))
        self.assertIn("production backend, no-tap recipes", production)
        self.assertRegex(production, r"Backend:? production")
        self.assertRegex(production, r"mab\.etisalat\.com\.eg\W+production\W+9")

    def test_unconfirmed_screens_are_counted(self):
        words = text_of(report.render(fixture("20261216-1403")))
        self.assertRegex(words, r"Screens opened but not confirmed:? 1 \(SubscribedServices\)")
        none = text_of(report.render(small(tests=[one_test()])))
        self.assertRegex(none, r"Screens opened but not confirmed:? 0")

    def test_tests_table_has_every_column(self):
        results = small(tests=[one_test(
            bursts=[{"n": 1, "stressor": {"name": "rotation", "label": "Rotation", "effect": "applied"}},
                    {"n": 2, "stressor": {"name": "bigtext", "label": "Big text", "effect": "no-effect", "detail": "x"}},
                    {"n": 3, "recovery": True}],
            reopens=2, findingIds=["F-0001"])], findings=[finding()])
        page = report.render(results)
        header = re.findall(r"<th(?: [^>]*)?>(.*?)</th>", page, flags=re.S)
        headers = [text_of(cell).strip() for cell in header]
        for column in ("Screen", "Recipe", "Seed", "Events", "Stressors", "No effect", "Recoveries", "Reopens", "Findings",
                       "Janky %", "p90 frame ms", "CPU s", "Memory start MB", "Memory peak MB", "Memory end MB", "HTTP requests",
                       "HTTP errors", "Launch ms", "Noise"):
            self.assertIn(column, headers)
        row = text_of(re.search(r"<tr[^>]*id=\"test-t1\".*?</tr>", page, flags=re.S).group(0))
        for value in ("MyUsage", "confirmed", "taps", "4242", "100", "6.5", "27.4", "12.5", "200", "280", "250", "40", "600", "F-0001"):
            self.assertIn(value, row)
        cells = [text_of(cell).strip() for cell in re.findall(r"<td[^>]*>(.*?)</td>", re.search(r"<tr[^>]*id=\"test-t1\".*?</tr>", page, flags=re.S).group(0), flags=re.S)]
        self.assertEqual(cells[headers.index("Stressors")], "1")
        self.assertEqual(cells[headers.index("No effect")], "1")
        self.assertEqual(cells[headers.index("Recoveries")], "1")
        self.assertEqual(cells[headers.index("Reopens")], "2")

    def test_at_least_noise_and_missing_figures_are_marked_never_zero(self):
        results = small(tests=[
            one_test(id="t1", metrics=full_metrics(cpu={"seconds": 37.6, "atLeast": True}, noise=["heap-dump"])),
            one_test(id="t2", metrics=full_metrics(
                frames={"total": 0, "jankyPct": None, "p50Ms": None, "p90Ms": None},
                cpu={"seconds": None, "atLeast": False},
                memory={"pssStartMb": None, "rssPeakMb": 280, "pssEndMb": None},
                http=None,
                notes={"frames": "no frames were rendered, so the janky share is not available", "cpu": "cpu not read",
                       "pssStartMb": "meminfo failed"})),
            one_test(id="t3", state="aborted", metrics=None),
        ])
        page = report.render(results)
        row = lambda test: re.search(r"<tr[^>]*id=\"test-%s\".*?</tr>" % test, page, flags=re.S).group(0)
        headers = [text_of(cell).strip() for cell in re.findall(r"<th(?: [^>]*)?>(.*?)</th>", page, flags=re.S)]
        cells = lambda test: [text_of(cell).strip() for cell in re.findall(r"<td[^>]*>(.*?)</td>", row(test), flags=re.S)]
        self.assertTrue(cells("t1")[headers.index("CPU s")].startswith("≥"))
        self.assertIn("37.6", cells("t1")[headers.index("CPU s")])
        self.assertIn("heap-dump", cells("t1")[headers.index("Noise")])
        for column in ("Janky %", "p90 frame ms", "CPU s", "Memory start MB", "Memory end MB", "HTTP requests", "HTTP errors"):
            value = cells("t2")[headers.index(column)]
            self.assertTrue(value.startswith("n/a"), (column, value))
            self.assertNotIn(" 0", " " + value)
        self.assertIn("no frames were rendered", cells("t2")[headers.index("Janky %")])
        self.assertIn("cpu not read", cells("t2")[headers.index("CPU s")])
        self.assertIn("meminfo failed", cells("t2")[headers.index("Memory start MB")])
        self.assertIn("280", cells("t2")[headers.index("Memory peak MB")])
        for column in ("Janky %", "CPU s", "Memory peak MB", "HTTP requests"):
            self.assertTrue(cells("t3")[headers.index(column)].startswith("n/a"), column)
        self.assertEqual(cells("t1")[headers.index("Janky %")], "6.5")

    def test_findings_come_first_with_stack_evidence_and_replay_command(self):
        page = report.render(fixture("20261216-1403"))
        self.assertLess(page.index('id="findings"'), page.index('id="tests"'))
        words = text_of(page)
        self.assertLess(words.index("F-0007"), words.index("F-0008"))
        section = text_of(re.search(r'<section id="finding-F-0007".*?</section>', page, flags=re.S).group(0))
        for part in ("crash", "NullPointerException: getConsumption() on a null object reference", "ConsumptionActivity.kt:212",
                     "t2", "burst 3", "event 241", "Process death", "callActivityOnResume", "strata replay F-0007 --until-first",
                     "same-input"):
            self.assertIn(part, section)
        self.assertRegex(section, r"2 of 2")
        self.assertIn("new", section)
        self.assertIn("FATAL EXCEPTION: main", section)
        self.assertIn('href="tests/t2/evidence/F-0007.png"', page)
        seen = text_of(re.search(r'<section id="finding-F-0008".*?</section>', page, flags=re.S).group(0))
        self.assertRegex(seen, r"4 times")
        self.assertIn("run-20261212-1630", seen)
        kinds = re.findall(r'<h3 class="kind">(.*?)</h3>', page)
        self.assertEqual(kinds, sorted(set(kinds), key=kinds.index))

    def test_findings_in_one_kind_list_new_before_seen(self):
        seen = finding(id="F-0001", signature="seen one", history={"state": "seen", "seenCount": 3, "firstRun": "run-1"})
        fresh = finding(id="F-0002", signature="fresh one", history={"state": "new"})
        page = report.render(small(findings=[seen, fresh]))
        self.assertLess(page.index("fresh one"), page.index("seen one"))

    def test_a_withheld_or_blocked_capture_shows_its_reason_not_an_image(self):
        page = report.render(fixture("20261216-1403"))
        self.assertNotIn("<img", page)
        withheld = text_of(re.search(r'<section id="finding-F-0008".*?</section>', page, flags=re.S).group(0))
        self.assertIn("withheld", withheld)
        self.assertIn("OTP screen is in no_capture_screens", withheld)
        self.assertNotIn("F-0008.png", page)
        blocked = finding(id="F-0003", evidence={"capture": {"state": "blocked", "reason": "the app blocks screenshots"}, "log": []})
        words = text_of(report.render(small(findings=[blocked])))
        self.assertIn("blocked", words)
        self.assertIn("the app blocks screenshots", words)
        self.assertNotIn("F-0003.png", report.render(small(findings=[blocked])))
        off = text_of(re.search(r'<section id="finding-F-0010".*?</section>', page, flags=re.S).group(0))
        self.assertIn("Leaks have no picture", off)

    def test_skipped_and_no_effect_stressors_and_strata_errors_are_listed(self):
        page = report.render(fixture("20261216-0942"))
        words = text_of(page)
        self.assertIn("largescreen", words)
        self.assertIn("Window stayed under 600dp on this phone (no effect)", words)
        self.assertRegex(words, r"t2 burst 2 rotation no-effect Screen is locked to portrait on a phone")
        results = small(tests=[one_test()], stratErrors=[{"test": "t1", "detail": "report <b>failed</b>", "t": 12.5}])
        listed = report.render(results)
        self.assertIn("report &lt;b&gt;failed&lt;/b&gt;", listed)
        self.assertIn("Strata errors", text_of(listed))
        self.assertNotIn("Strata errors: none", text_of(listed))
        self.assertRegex(text_of(report.render(small())), r"Strata errors:? none")

    def test_redaction_and_capture_notes_and_never_safe_to_share(self):
        for results in (fixture("20261216-1403"), fixture("20261216-0942"), small()):
            for shareable in (False, True):
                page = report.render(results, shareable)
                words = text_of(page)
                self.assertIn(redact.redaction_note(), words)
                self.assertIn("Numbers compare only on the same device and build type; debug builds are slower than release.", words)
                self.assertNotRegex(words.lower(), r"(?<!not )(?<!never )safe to share")
                self.assertNotRegex(words.lower(), r"\bfixed\b")
        words = text_of(report.render(fixture("20261216-1403")))
        self.assertIn("Text evidence is redacted on a best-effort basis.", words)

    def test_a_run_not_restored_lists_the_changes_left(self):
        results = small(status="interrupted", exitCode=4, restored=False, reason="Device disconnected",
                        problems=[{"key": "airplane_mode_on", "expected": "0", "actual": "1"},
                                  {"key": "font_scale", "expected": "1.0", "actual": "1.3", "test": "t2"}])
        page = report.render(results)
        words = text_of(page)
        self.assertIn("Device not restored", words)
        self.assertRegex(words, r"airplane_mode_on expected 0 found 1")
        self.assertRegex(words, r"font_scale expected 1\.0 found 1\.3 \(t2\)")
        self.assertLess(page.index("Device not restored"), page.index('id="findings"'))
        self.assertNotIn("Device not restored", text_of(report.render(small())))
        without_list = text_of(report.render(fixture("20261216-0942")))
        self.assertIn("Device not restored", without_list)

    def test_interrupted_and_refused_runs_render(self):
        interrupted = text_of(report.render(fixture("20261216-0942")))
        self.assertIn("interrupted", interrupted)
        self.assertIn("Device disconnected (8a7b2c1d) and did not come back within 60 s", interrupted)
        self.assertRegex(interrupted, r"notrun 1")
        self.assertIn("Run interrupted: device lost", interrupted)
        refused = text_of(report.render(fixture("20261216-0939")))
        self.assertIn("refused", refused)
        self.assertIn("Recipe taps is not allowed on a production backend.", refused)
        self.assertRegex(refused, r"mab\.etisalat\.com\.eg\W+production\W+9")
        self.assertNotIn("Device not restored", refused)
        running = text_of(report.render(fixture("20261216-1555")))
        self.assertIn("running", running)

    def test_the_header_says_taps_were_sent_to_production(self):
        both = text_of(report.render(small(acknowledged="--allow-production-backend --allow-production-taps")))
        self.assertIn("Taps", both)
        self.assertIn("taps were sent to a production backend at the owner's risk; blocked screens lower the "
                      "risk, they do not remove it.", both)
        only = text_of(report.render(small(acknowledged="--allow-production-backend")))
        self.assertNotIn("taps were sent", only)
        self.assertNotRegex(only, r"\bTaps\b")
        self.assertNotIn("taps were sent", text_of(report.render(small())))

    def test_log_text_is_escaped(self):
        evil = "<script>alert(1)</script>"
        results = small(findings=[finding(stack=[evil], signature=evil, frame=evil,
                                          evidence={"capture": {"state": "off", "reason": evil}, "log": [evil]},
                                          replay={"command": evil, "class": "same-input", "differs": [evil]})],
                        stratErrors=[{"test": "t1", "detail": evil}], notes=[evil], skipped=[{"stressor": evil, "reason": evil}],
                        reason=evil, acknowledged=evil)
        page = report.render(results)
        self.assertNotIn("<script", page)
        self.assertIn("&lt;script&gt;", page)

    def test_the_shareable_copy_has_no_capture_ui_dump_or_raw_log_line(self):
        results = fixture("20261216-1403")
        results["findings"][0]["evidence"]["uiDump"] = {"state": "kept", "file": "evidence/F-0007.ui.xml"}
        results["findings"][0]["evidence"]["logOmitted"] = 5
        results["tests"][3]["capture"] = {"state": "kept", "file": "evidence/aborted.png"}
        normal = report.render(results)
        self.assertIn("evidence/F-0007.png", normal)
        self.assertIn('href="tests/t2/evidence/F-0007.ui.xml"', normal)
        self.assertIn('href="tests/t4/evidence/aborted.png"', normal)
        shareable = report.render(results, shareable=True)
        for forbidden in ("<img", "data:", "evidence/", ".png", "ui.xml", "FATAL EXCEPTION", "14:09:31", "ActivityTaskManager", "okhttp",
                          "LeakCanary"):
            self.assertNotIn(forbidden, shareable)
        words = text_of(shareable)
        for kept in ("NullPointerException: getConsumption() on a null object reference", "callActivityOnResume",
                     "strata replay F-0007 --until-first", "same-input", "ANR in MainActivity", "Janky %"):
            self.assertIn(kept, words)
        self.assertRegex(words, r"leaves out (the )?captures")
        self.assertRegex(words, r"raw log lines")
        self.assertNotIn("logged-in account", words)

    def test_a_report_with_captures_says_it_shows_a_logged_in_account(self):
        words = text_of(report.render(small(findings=[finding()], tests=[one_test()])))
        self.assertIn("shows a logged-in account", words)
        without = text_of(report.render(small(findings=[finding(evidence={"capture": {"state": "off", "reason": "Captures off"}, "log": []})])))
        self.assertNotIn("logged-in account", without)
        aborted = text_of(report.render(small(tests=[one_test(state="aborted", capture={"state": "kept", "file": "evidence/aborted.png"})])))
        self.assertIn("shows a logged-in account", aborted)

    def test_the_header_shows_battery_temperature_at_start_and_end(self):
        both = {"start": 31.5, "end": 36.0}
        tests = [one_test(metrics=full_metrics(batteryC=both))]
        words = text_of(report.render(small(tests=tests)))
        self.assertRegex(words, r"Battery start 31\.5 .?C, end 36\.0 .?C")
        missing = full_metrics(batteryC={"start": None, "end": None}, notes={"batteryC": "device call failed: gone"})
        words = text_of(report.render(small(tests=[one_test(metrics=missing)])))
        self.assertRegex(words, r"Battery start n/a, end n/a \(device call failed: gone\)")
        words = text_of(report.render(small(tests=[one_test()])))
        self.assertRegex(words, r"Battery start n/a, end n/a \(battery temperature not available\)")
        device = {"model": "Pixel 8", "battery": {"level": 80, "tempC": 29.0}}
        words = text_of(report.render(small(device=device, tests=[one_test()])))
        self.assertRegex(words, r"Battery start 29\.0 .?C, end n/a")

    def test_the_start_temperature_comes_from_the_first_test_that_has_one(self):
        first = one_test(id="t1", metrics=full_metrics(batteryC={"start": None, "end": None}))
        second = one_test(id="t2", n=2, metrics=full_metrics(batteryC={"start": 30.0, "end": 35.0}))
        third = one_test(id="t3", n=3, metrics=full_metrics(batteryC={"start": 31.0, "end": 38.0}))
        fourth = one_test(id="t4", n=4, metrics=full_metrics(batteryC={"start": 32.0, "end": None}))
        words = text_of(report.render(small(tests=[first, second, third, fourth])))
        self.assertRegex(words, r"Battery start 30\.0 .?C, end 38\.0 .?C")

    def test_the_compare_note_is_the_one_measure_owns(self):
        from strata import measure
        self.assertIs(report.COMPARE_NOTE, measure.COMPARE_NOTE)
        self.assertIn(escaped(measure.COMPARE_NOTE), report.render(small()))

    def test_the_shareable_copy_says_redaction_is_best_effort_and_drops_serial_and_hosts(self):
        results = small(findings=[finding()], tests=[one_test()],
                        backend={"class": "test", "reason": "host stg.example.com looks like staging",
                                 "evidence": [{"host": "10.1.2.3", "kind": "test", "calls": 4}], "notSeen": "no host 10.9.9.9"})
        shareable = report.render(results, shareable=True)
        words = text_of(shareable)
        self.assertIn("Redaction is best effort", words)
        self.assertIn("may still hold personal data", words)
        for private in ("emulator-5554", "stg.example.com", "10.1.2.3", "10.9.9.9"):
            self.assertNotIn(private, shareable)
        private_copy = report.render(results)
        for kept in ("emulator-5554", "stg.example.com", "10.1.2.3"):
            self.assertIn(kept, private_copy)

    def test_a_backend_host_in_a_test_reason_is_left_out_of_the_shareable_copy(self):
        tests = [one_test(state="aborted", reason="backend changed: 10.1.2.3"),
                 one_test(id="t2", n=2, state="aborted", reason="backend changed: api.shop.example.com"),
                 one_test(id="t3", n=3, state="error", reason="could not reach stg.internal and 192.168.0.7 in time"),
                 one_test(id="t4", n=4, state="error", reason="Crash in MainActivity.kt line 4")]
        results = small(tests=tests)
        private = report.render(results)
        for shown in ("backend changed: 10.1.2.3", "backend changed: api.shop.example.com", "stg.internal", "192.168.0.7"):
            self.assertIn(shown, private)
        shareable = report.render(results, shareable=True)
        for hidden in ("10.1.2.3", "api.shop.example.com", "stg.internal", "192.168.0.7"):
            self.assertNotIn(hidden, shareable)
        words = text_of(shareable)
        self.assertIn("backend changed: a host not on the test list", words)
        self.assertIn("Crash in MainActivity.kt line 4", words)

    def test_the_shareable_copy_does_not_say_whose_folder_the_runs_are_in(self):
        command = "strata replay F-0001 --run run-20261216-101112 --until-first"
        for folder in ("/Users/ahmed/ClientX/strata-runs", "/home/ahmed/ClientX/strata-runs", '"C:\\Users\\Ahmed Salem\\ClientX\\strata-runs"',
                       "'/Volumes/Work/Client X/runs'"):
            with self.subTest(folder=folder):
                results = small(findings=[finding(replay={"command": command + " --runs " + folder, "class": "same-input"})],
                                stratErrors=[{"test": "t1", "detail": "cannot write %s" % folder.strip("'\"")}] if "Volumes" not in folder else [])
                self.assertIn("ClientX", report.render(results).replace("Client X", "ClientX"))
                shareable = text_of(report.render(results, shareable=True))
                self.assertIn(command, shareable)
                self.assertNotIn("--runs", shareable)
                self.assertNotRegex(shareable, r"(?i)ahmed|salem|Client X")

    def test_the_device_serial_is_left_out_of_the_shareable_copy_wherever_it_is_named(self):
        results = fixture("20261216-0942")
        serial = results["device"]["serial"]
        self.assertIn(serial, report.render(results))
        results["tests"][0]["reason"] = "gone: %s" % serial
        results["notes"].append("Serial %s was used." % serial)
        results["stratErrors"] = [{"test": "t1", "detail": "adb -s %s failed" % serial}]
        results["findings"] = [finding(signature="crash on %s" % serial)]
        shareable = report.render(results, shareable=True)
        self.assertNotIn(serial, shareable)
        self.assertIn("Device disconnected", text_of(shareable))
        plain = small(reason="lost emulator-5554 and 192.168.1.5:5555", device={"model": "Pixel 8"})
        page = report.render(plain, shareable=True)
        self.assertNotIn("emulator-5554", page)
        self.assertNotIn("192.168.1.5:5555", page)

    def test_a_backend_host_the_run_saw_is_left_out_of_every_text_of_the_shareable_copy(self):
        stack = ["java.net.UnknownHostException: Unable to resolve host \"MAB.etisalat.com.eg\": No address associated with hostname",
                 "at com.example.A.b(A.kt:9)"]
        stressors = [{"burst": 1, "name": "offline", "effect": "no effect", "detail": "no route to api.stg.etisalat.eg:8443"}]
        results = small(
            backend={"class": "test", "evidence": [{"host": "mab.etisalat.com.eg", "kind": "production", "calls": 3},
                                                   {"host": "stg.etisalat.eg", "kind": "test", "calls": 9}]},
            findings=[finding(stack=stack, signature="UnknownHostException: mab.etisalat.com.eg")],
            tests=[one_test(stressors=stressors, notes=["slow answer from Stg.Etisalat.eg"])],
            reason="stopped after calling mab.etisalat.com.eg", notes=["the app called mab.etisalat.com.eg:443 first"],
            stratErrors=[{"test": "t1", "detail": "probe of stg.etisalat.eg failed"}],
            skipped=[{"stressor": "offline", "reason": "cannot resolve MAB.ETISALAT.COM.EG"}])
        shareable = report.render(results, shareable=True)
        page = shareable.lower()
        self.assertNotIn("etisalat.com.eg", page)
        self.assertNotIn("stg.etisalat.eg", page)
        words = text_of(shareable)
        self.assertIn("[host]", words)
        self.assertIn("java.net.UnknownHostException", words)
        private = report.render(results).lower()
        self.assertIn("mab.etisalat.com.eg", private)
        self.assertIn("stg.etisalat.eg", private)

    def test_hosts_named_in_the_backend_reason_or_a_backend_change_are_left_out_everywhere(self):
        results = small(
            backend={"class": "unknown", "reason": "Host not in the profile: eand.eg.", "notSeen": "no call to 10.20.30.40 seen"},
            tests=[one_test(state="aborted", reason="backend changed: pay.eg")],
            notes=["retry to pay.eg and eand.eg failed"],
            findings=[finding(stack=["java.net.ConnectException: connect to 10.20.30.40 failed", "at com.example.A.b(A.kt:9)"])])
        shareable = report.render(results, shareable=True)
        for hidden in ("pay.eg", "eand.eg", "10.20.30.40"):
            self.assertNotIn(hidden, shareable)
        self.assertIn("backend changed: a host not on the test list", text_of(shareable))

    def test_unknown_host_names_are_guessed_but_package_and_class_names_stay(self):
        kept = ["front not in the package com.etisalat.app", "java.net.UnknownHostException", "Strata error: OSError: disk full",
                "at com.etisalat.view.Foo.bar(Foo.kt:42)", "androidx.compose.ui.Foo", "MainActivity.kt line 4", "R.id.home", "v1.20.300"]
        results = small(backend={"class": "test", "evidence": []},
                        notes=["calls to stg.etisalat.eg, app.eand.com.eg, api.shop.example.com and stg.internal"],
                        tests=[one_test(state="error", reason=kept[0]), one_test(id="t2", n=2, state="error", reason=kept[2])],
                        findings=[finding(stack=[kept[1], kept[3], kept[4], kept[5], kept[6], kept[7]])])
        shareable = report.render(results, shareable=True)
        for hidden in ("stg.etisalat.eg", "app.eand.com.eg", "api.shop.example.com", "stg.internal"):
            self.assertNotIn(hidden, shareable)
        words = text_of(shareable)
        for word in kept:
            self.assertIn(word, words)
        self.assertIn("[host]", words)

    def test_a_known_host_joined_to_a_word_is_still_left_out(self):
        results = small(backend={"class": "test", "evidence": [{"host": "mab.etisalat.com.eg", "kind": "test", "calls": 3},
                                                               {"host": "stg.etisalat.eg", "kind": "test", "calls": 1}]})
        texts = ("x_mab.etisalat.com.eg", "my_svc.stg.etisalat.eg", "\u0645\u0635\u0631mab.etisalat.com.eg",
                 "stg.etisalat.eg_x", "stg.etisalat.eg\u0645\u0635\u0631", "mab.etisalat.com.eg_prod",
                 "a.b.c.d.e.f.g.h.i.j.k.mab.etisalat.com.eg")
        for text in texts:
            with self.subTest(text=text):
                shareable = report.render(dict(results, notes=["called %s twice" % text]), shareable=True)
                mine = shareable.lower().split("<ul><li>called", 1)[1].split("</li>", 1)[0]
                self.assertNotIn("etisalat", mine)
                self.assertNotIn(".eg", mine)
                self.assertIn("[host]", text_of(shareable))
        long_prefix = "a.b.c.d.e.f.g.h.i.j.k.mab.etisalat.com.eg"
        self.assertEqual(report._without_private_names(dict(results, notes=["called %s twice" % long_prefix]))["notes"],
                         ["called a.b.c.[host] twice"])

    def test_a_known_host_followed_by_a_hyphen_is_left_out(self):
        results = small(backend={"class": "test", "evidence": [{"host": "mab.etisalat.com.eg", "kind": "test", "calls": 3},
                                                               {"host": "stg.etisalat.eg", "kind": "test", "calls": 1}]})
        scrubbed = report._without_private_names(dict(results, notes=["mab.etisalat.com.eg-cert.pem", "see stg.etisalat.eg-old"]))
        self.assertEqual(scrubbed["notes"], ["[host]-cert.pem", "see [host]-old"])

    def test_a_long_dotted_string_is_scrubbed_without_a_blow_up(self):
        results = small(backend={"class": "test", "evidence": [{"host": "mab.etisalat.com.eg", "kind": "test", "calls": 3}]})
        for text in ("a." * 8000 + "_", "a." * 8000, "a." * 8000 + "mab.etisalat.com.eg"):
            with self.subTest(length=len(text)):
                started = time.monotonic()
                for _ in range(3):
                    scrubbed = report._without_private_names(dict(results, notes=[text]))
                self.assertLess(time.monotonic() - started, 2.0)
                self.assertIn("notes", scrubbed)
        leak = report._without_private_names(dict(results, notes=["x_mab.etisalat.com.eg"]))
        self.assertNotIn("etisalat", leak["notes"][0])

    def test_an_address_with_a_port_is_a_host_and_only_the_devices_is_the_serial(self):
        results = small(device={"model": "Pixel 8", "serial": "192.168.1.5:5555"},
                        notes=["lost 192.168.1.5:5555 once"],
                        findings=[finding(stack=["java.net.ConnectException: connect to 10.1.2.3:8443 failed", "at com.example.A.b(A.kt:9)"])])
        shareable = report.render(results, shareable=True)
        words = text_of(shareable)
        self.assertNotIn("192.168.1.5", shareable)
        self.assertNotIn("10.1.2.3", shareable)
        self.assertIn("lost [serial] once", words)
        self.assertIn("connect to [host] failed", words)
        self.assertNotIn("connect to [serial]", words)

    def test_ip_addresses_v4_and_v6_are_left_out_but_times_and_code_stay(self):
        results = small(notes=["tried 2001:db8::1, [fe80::1]:443, fe80::1%wlan0 and 10.0.2.2 at 12-16 10:00:00.123 then a 12:30:45 b in Foo::bar"])
        shareable = report.render(results, shareable=True)
        for hidden in ("2001:db8::1", "[fe80::1]:443", "fe80::1%wlan0", "10.0.2.2"):
            self.assertNotIn(hidden, shareable)
        words = text_of(shareable)
        for kept in ("12-16 10:00:00.123", "a 12:30:45 b", "Foo::bar"):
            self.assertIn(kept, words)

    def test_the_serial_is_left_out_in_any_letter_case_and_a_short_one_is_kept(self):
        results = small(device={"model": "Pixel 8", "serial": "R58N20ABCD"},
                        notes=["lost r58n20abcd twice", "then R58N20ABCD once"])
        shareable = report.render(results, shareable=True)
        self.assertNotIn("r58n20abcd", shareable.lower())
        self.assertIn("[serial]", text_of(shareable))
        short = small(device={"model": "Pixel 8", "serial": "ab1"}, notes=["lab1 ready"])
        self.assertIn("lab1 ready", text_of(report.render(short, shareable=True)))

    def test_the_app_block_and_run_names_are_not_taken_for_hosts(self):
        results = small(app={"package": "com.etisalat.app", "versionName": "37.6.0.1", "versionCode": 1, "buildType": "debug"})
        shareable = report.render(results, shareable=True)
        words = text_of(shareable)
        self.assertIn("37.6.0.1", words)
        self.assertIn("com.etisalat.app", words)
        self.assertIn(escaped(results["runId"]), shareable)
        self.assertNotIn("[host]", words.replace("a host not on the test list", ""))

    def test_a_long_stack_is_cut_at_200_lines(self):
        lines = ["at com.example.A.f%d(A.kt:%d)" % (n, n) for n in range(1000)]
        page = report.render(small(findings=[finding(stack=lines)]))
        shown = re.search(r"<pre>(.*?)</pre>", page, flags=re.S).group(1).split("\n")
        self.assertEqual(len(shown), 200)
        self.assertIn("800 more stack lines left out", text_of(page))
        short = report.render(small(findings=[finding(stack=lines[:200])]))
        self.assertNotIn("more stack lines", short)
        self.assertLess(len(page), 100000)

    def test_hostile_values_do_not_break_out_of_attributes_or_links(self):
        from html.parser import HTMLParser
        evil = "x\"'><b onmouseover=alert(1) x=\""

        class Tags(HTMLParser):
            def __init__(self):
                super().__init__()
                self.found = []

            def handle_starttag(self, tag, attrs):
                self.found.append((tag, attrs))

        results = small(
            status=evil,
            tests=[one_test(id=evil, state=evil, findingIds=[evil])],
            findings=[finding(id=evil, tests=[evil], first={"test": evil})])
        for shareable in (False, True):
            page = report.render(results, shareable)
            parser = Tags()
            parser.feed(page)
            tags = {tag for tag, _ in parser.found}
            self.assertNotIn("b", tags)
            allowed = {"id", "class", "href", "lang", "charset", "name", "content", "scope", "colspan"}
            for tag, attrs in parser.found:
                for name, value in attrs:
                    self.assertIn(name, allowed, (tag, name))
                    if name == "href":
                        self.assertTrue(value.startswith("#") or value.startswith("tests/"), value)

    def test_hostile_capture_files_make_no_link(self):
        for file in ("javascript:alert(1)", "//host/x.png", "/abs/x.png", "../x.png", "a/../../x.png", "C:\\x.png", "..\\x.png"):
            with self.subTest(file=file):
                capture = {"state": "kept", "file": file}
                page = report.render(small(findings=[finding(evidence={"capture": capture, "log": []})],
                                           tests=[one_test(state="aborted", capture=capture)]))
                for href in re.findall(r"href=\"([^\"]*)\"", page):
                    self.assertTrue(href.startswith("#") or href.startswith("tests/t1/"), href)
                    self.assertNotIn("..", href)
                    self.assertFalse(href.lower().startswith(("javascript", "data:")), href)
                    self.assertNotIn("//", href)

    def test_the_shareable_copy_drops_only_the_known_capture_note(self):
        other = "The device was a logged-in test phone."
        results = small(notes=[report.ACCOUNT_NOTE, report.CAPTURE_NOTE, other])
        shareable = text_of(report.render(results, shareable=True))
        self.assertNotIn("logged-in account", shareable)
        self.assertIn(other, shareable)
        self.assertIn(other, text_of(report.render(results)))

    def test_bidi_controls_are_shown_not_applied_and_arabic_is_kept(self):
        arabic = "تعذر تحميل الاستهلاك"
        page = report.render(small(reason="a\u202eb\u2066c\u2069d\u200e\u200f\u061c " + arabic))
        for code in ("\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069",
                     "\u200e", "\u200f", "\u061c"):
            self.assertNotIn(code, page)
        self.assertIn("a\\u202eb\\u2066c\\u2069d\\u200e\\u200f\\u061c", page)
        self.assertIn(arabic, page)
        only_arabic = report.render(small(reason=arabic))
        self.assertIn(arabic, only_arabic)
        self.assertNotIn("\\u0", only_arabic)

    def test_a_test_capture_sits_inline_in_the_details_list(self):
        page = report.render(small(tests=[one_test(state="aborted", capture={"state": "kept", "file": "evidence/aborted.png"})]))
        item = re.search(r"<li><strong>t1</strong>:.*?</li>", page, flags=re.S).group(0)
        self.assertIn('href="tests/t1/evidence/aborted.png"', item)
        self.assertNotIn("<p>", item)

    def test_the_report_is_rebuilt_from_results_json(self):
        with tempfile.TemporaryDirectory() as folder:
            results = fixture("20261216-1403")
            (Path(folder) / "results.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
            path = report.write(folder)
            self.assertEqual(path, Path(folder) / "report.html")
            self.assertEqual(path.read_text(encoding="utf-8"), report.render(results))
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            results["status"] = "stopped"
            (Path(folder) / "results.json").write_text(json.dumps(results), encoding="utf-8")
            report.write(folder)
            self.assertIn("stopped", text_of(path.read_text(encoding="utf-8")))
            shared = report.write(folder, shareable=True)
            self.assertEqual(shared, Path(folder) / "report-shareable.html")
            self.assertEqual(shared.read_text(encoding="utf-8"), report.render(results, True))
            given = report.write(folder, results=small())
            self.assertIn("run-20261216-1000", given.read_text(encoding="utf-8"))
            self.assertEqual(sorted(os.listdir(folder)), ["report-shareable.html", "report.html", "results.json"])

    def test_a_missing_results_file_is_refused_naming_it(self):
        from strata.errors import Refused
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(Refused) as caught:
                report.write(folder)
            self.assertIn("results.json", str(caught.exception))

    def test_latency_not_available_is_said(self):
        note = "latency not available: the app's response lines carry no duration"
        http = {"requests": 10, "errors": 0, "latencyP50Ms": None, "latencyP90Ms": None, "slowest": [], "latencyNote": note}
        results = small(tests=[one_test(metrics=full_metrics(http=http))])
        page = report.render(results)
        self.assertIn(escaped(note), page)
        self.assertEqual(page.count(escaped(note)), 1)
        row = re.search(r"<tr[^>]*id=\"test-t1\".*?</tr>", page, flags=re.S).group(0)
        headers = [text_of(cell).strip() for cell in re.findall(r"<th(?: [^>]*)?>(.*?)</th>", page, flags=re.S)]
        cells = [text_of(cell).strip() for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)]
        self.assertTrue(cells[headers.index("HTTP p90 ms")].startswith("n/a"))
        self.assertNotIn(escaped(note), report.render(small(tests=[one_test()])))

    def test_render_does_not_change_its_input_and_survives_missing_keys(self):
        results = fixture("20261216-1403")
        before = copy.deepcopy(results)
        report.render(results)
        report.render(results, True)
        self.assertEqual(results, before)
        for bare in ({}, {"status": "completed"}, {"tests": [{}], "findings": [{}], "device": None, "backend": None}):
            self.assertIn("<html", report.render(bare))
            self.assertIn("<html", report.render(bare, True))


def flow_test(**changes):
    flow = {
        "maxLevel": 1,
        "screens": [
            {"activity": "Browser", "screen": None, "level": 1, "visits": 0, "steps": 0, "events": 0, "left": {}, "tree": None},
            {"activity": "ConsumptionActivity", "screen": "MyUsage", "level": 0, "visits": 2, "steps": 5, "events": 40,
             "left": {"budget": 1}, "tree": "screens/s1.ui.xml"},
            {"activity": "MobileInternetActivity", "screen": None, "level": 1, "visits": 1, "steps": 2, "events": 9,
             "left": {}, "tree": None},
        ],
        "moves": [{"from": "ConsumptionActivity", "to": "MobileInternetActivity", "level": 1, "count": 3, "by": "tap",
                   "via": ["Mobile Internet"], "outcome": "followed"}],
    }
    return one_test(flow=flow, **changes)


class FlowSectionTest(unittest.TestCase):
    def test_each_test_lists_screens_and_moves(self):
        page = report.render(small(tests=[flow_test()]))
        words = text_of(page)
        self.assertIn("Screens reached", words)
        self.assertIn("ConsumptionActivity MyUsage 0 2 5 40 budget 1", words)
        self.assertIn("ConsumptionActivity \u2192 MobileInternetActivity tap Mobile Internet 3 1 followed", words)
        self.assertIn('href="tests/t1/screens/s1.ui.xml"', page)

    def test_screens_never_visited_come_last_marked_passed_through(self):
        words = text_of(report.render(small(tests=[flow_test()])))
        self.assertLess(words.index("MobileInternetActivity 1 1 2"), words.index("Browser"))
        self.assertIn("Browser passed through", words)

    def test_results_without_flow_render(self):
        for test in (one_test(), one_test(flow=None), one_test(flow={"screens": "x", "moves": [3]})):
            page = report.render(small(tests=[test]))
            self.assertNotIn("Screens reached", page)

    def test_the_shareable_copy_leaves_labels_and_tree_links_out(self):
        page = report.render(small(tests=[flow_test()]), shareable=True)
        self.assertNotIn("Mobile Internet<", page)
        self.assertNotIn("screens/s1.ui.xml", page)
        self.assertIn("MobileInternetActivity", page)

    def test_flow_text_is_escaped(self):
        test = flow_test()
        test["flow"]["screens"][1]["activity"] = "<script>x</script>"
        test["flow"]["moves"][0]["via"] = ["<b>y</b>"]
        page = report.render(small(tests=[test]))
        self.assertNotIn("<script>x", page)
        self.assertNotIn("<b>y", page)
        self.assertIn("&lt;b&gt;y", page)

    def test_hostile_text_in_every_flow_field_is_escaped(self):  # 6a R5
        test = flow_test()
        hostile = "<i>z</i>"
        screen = test["flow"]["screens"][1]
        screen.update(screen=hostile, level=hostile, visits=hostile, left={hostile: hostile})
        test["flow"]["moves"][0].update({"from": hostile, "to": hostile, "by": hostile, "outcome": hostile, "level": hostile})
        page = report.render(small(tests=[test]))
        self.assertNotIn("<i>z", page)

    def test_a_tree_path_with_a_parent_segment_is_not_linked(self):  # 6a R3
        for tree in ("../../x.xml", "trees/../../x.xml", "trees\\..\\x.xml", "\\x.xml"):
            with self.subTest(tree):
                test = flow_test()
                test["flow"]["screens"][1]["tree"] = tree
                self.assertNotIn("href=", report.render(small(tests=[test])).split("Screens reached")[1])

    def test_only_a_screens_tree_name_is_linked(self):  # R5
        for tree in ("trees/s1.xml", "screens/a b.ui.xml", "screens/x.ui.xml.html", "screens/x.ui.xml\n"):
            test = flow_test()
            test["flow"]["screens"][1]["tree"] = tree
            self.assertNotIn("href=", report.render(small(tests=[test])).split("Screens reached")[1])
        test = flow_test()
        test["flow"]["screens"][1]["tree"] = "screens/Main-2.ui.xml"
        self.assertIn('href="tests/t1/screens/Main-2.ui.xml"', report.render(small(tests=[test])))

    def test_the_shareable_copy_has_no_empty_via_column(self):  # 6a R4
        page = report.render(small(tests=[flow_test()]), shareable=True)
        self.assertNotIn(">Via<", page)
        self.assertIn(">Outcome<", page)
        self.assertIn(">Via<", report.render(small(tests=[flow_test()])))


class CancelledTest(unittest.TestCase):
    def test_cancelled_calls_are_shown(self):
        metrics = full_metrics()
        metrics["http"]["cancelled"] = 7
        words = text_of(report.render(small(tests=[one_test(metrics=metrics)])))
        self.assertIn("7 cancelled", words)

    def test_no_cancelled_figure_when_absent(self):
        self.assertNotIn("cancelled", text_of(report.render(small(tests=[one_test()]))))


if __name__ == "__main__":
    unittest.main()
