"""Strata's command line against a simulated phone (`tests/simulator`): the whole program, as a person starts it."""
import json
import os
import shutil
import signal
import subprocess
import time
import unittest

from tests.simulator import HOME, Simulator, supported

CRASHING = {"HomeActivity": (("Save", 100, 700, 980, 850, "crash:draft is null"), HOME[2])}  # one button to tap, and "Pay now"


@unittest.skipUnless(supported(), "the simulated phone needs a POSIX shell")
class EndToEndTest(unittest.TestCase):
    def phone(self, **options):
        phone = Simulator(**options)
        self.addCleanup(phone.close)
        self.before = phone.settings()
        return phone

    def run_arguments(self, phone, *more, recipe="taps", events=16):
        return ["run", "--profile", str(phone.profile), "--screen", "Home", "--recipe", recipe, "--events", str(events), "--seed", "7", "--yes"] + list(more)

    def start_with_a_changed_font(self, phone, **options):
        """A run that is going, after the stressor that changed the font of the phone."""
        process = phone.start(*self.run_arguments(phone, recipe=phone.recipe(stressors={"font_size": 1}), events=400), **options)
        self.addCleanup(process.kill)
        phone.wait_for(lambda: phone.settings()["system/font_scale"] != "1.0")
        return process

    def assertPutBack(self, phone):
        self.assertEqual(phone.settings(), self.before)
        self.assertEqual((phone.pending(), phone.left_over()), ({}, []))

    def test_every_stressor_is_applied_and_the_phone_is_put_back(self):
        phone = self.phone()
        names = ("rotation", "large_screen", "process_death", "background", "dark_mode", "font_size", "offline", "permission_revoke")
        recipe = phone.recipe(stressors=dict.fromkeys(names, 1))
        code, out, err = phone.strata(*self.run_arguments(phone, recipe=recipe, events=18))
        self.assertEqual((code, err), (0, ""), out)
        test = phone.results()["tests"][0]
        self.assertEqual({s["name"]: s["effect"] for s in test["stressors"]}, dict.fromkeys(names, "applied"))
        self.assertEqual((test["state"], phone.taps()), ("passed", []))  # a no-tap recipe
        self.assertEqual([s["detail"] for s in test["stressors"] if s["name"] in ("process_death", "background")],
                         ["killed with am kill, started again: back in com.example.app.HomeActivity", "back in com.example.app.HomeActivity"])
        self.assertEqual([b["cut"] for b in test["bursts"] if "cut" in b], [])
        self.assertPutBack(phone)
        self.assertTrue((phone.run_folder() / "report.html").is_file())

    def test_a_crash_is_found_with_its_stack_and_a_replay_brings_it_back(self):
        phone = self.phone(screens=CRASHING)
        code, out, err = phone.strata(*self.run_arguments(phone, events=6))
        self.assertEqual((code, err), (1, ""), out)
        test = phone.results()["tests"][0]
        self.assertEqual(test["state"], "found")  # Monkey stops at a crash: that is a finding, not an error of Strata
        self.assertEqual({b["stoppedBy"]["kind"] for b in test["bursts"] if b["stoppedBy"]}, {"crash"})
        self.assertEqual(len(test["recoveries"]), len(phone.taps()))  # it went on after each one
        found = {f["kind"]: f for f in phone.results()["findings"]}
        self.assertEqual(found["crash"]["signature"], "java.lang.IllegalStateException|com.example.app.ui.HomeActivity.onClick(HomeActivity.kt)")
        self.assertIn("java.lang.IllegalStateException: draft is null", found["crash"]["stack"])
        self.assertNotIn(975, [y for _, _, y in phone.taps()])  # "Pay now" is never tapped
        self.assertPutBack(phone)
        first = phone.run_folder()
        code, out, err = phone.strata("replay", found["crash"]["id"], "--run", "latest", "--profile", str(phone.profile), "--yes")
        self.assertIn("Came back: yes", out + err)
        self.assertEqual(json.loads((first / "results.json").read_text())["findings"][0]["replay"]["reproduced"], {"times": 1, "of": 1})
        self.assertPutBack(phone)

    def check(self, phone, *arguments):
        return phone.strata("check", *arguments, "--profile", str(phone.profile), "--yes")

    def test_check_taps_each_button_once_and_the_next_one_begins_with_the_new_ones(self):
        phone = self.phone()
        code, out, err = self.check(phone, "Home")
        self.assertEqual(code, 1, out + err)  # "Refresh" makes a call that fails: a finding, and the screen is still fine
        self.assertIn("Also seen: http-error ? /v1/items 500", out)
        self.assertIn("Home   ok   3 of 3 buttons, 3 for the first time   rotated, closed and reopened\n", out)
        test = phone.results()["tests"][0]
        self.assertEqual((test["reason"], test["reopens"], test["coverage"]["complete"]), ("every button was tapped", 0, True))
        self.assertEqual([b["cut"] for b in test["bursts"] if "cut" in b], [])  # "Details" opened another screen: Back, no restart
        self.assertEqual([y for _, _, y in phone.taps()][:3], [575, 775, 1175])
        self.assertEqual({name for name, _, _ in phone.taps()}, {"HomeActivity"})
        self.assertNotIn(975, [y for _, _, y in phone.taps()])  # "Pay now"
        self.assertPutBack(phone)
        phone.set_screens({"HomeActivity": HOME + (("New", 100, 1300, 980, 1450, "none"),)})
        phone.write("taps", "")
        phone.write("front", "app\n")
        phone.write("stack", "com.example.app/com.example.app.HomeActivity\n")
        code, out, err = self.check(phone, "--here", "--json")
        self.assertEqual((code, err), (1, ""), out)
        self.assertEqual({key: json.loads(out)[key] for key in ("screen", "verdict", "restored")}, {"screen": "Home", "verdict": "ok", "restored": True})
        self.assertEqual(phone.taps()[0][2], 1375)

    def test_check_names_the_button_and_the_line_of_a_crash(self):
        phone = self.phone(screens=CRASHING)
        code, out, err = self.check(phone, "Home")
        self.assertEqual(code, 1, out + err)
        for part in ("Home   BROKEN", "IllegalStateException: draft is null", "HomeActivity.kt:42", 'After tapping "Save"', "strata replay F-0001"):
            self.assertIn(part, out)
        self.assertPutBack(phone)
        code, out, err = phone.strata("replay", "F-0001", "--run", "latest", "--until-first", "--profile", str(phone.profile), "--yes")
        self.assertIn("Came back: yes", out + err)
        self.assertPutBack(phone)

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_check_says_who_changed_the_line_and_leaves_out_what_is_known(self):
        phone = self.phone(screens=CRASHING)
        source = phone.home / "app" / "src" / "com" / "example" / "app" / "ui"
        source.mkdir(parents=True)
        (source / "HomeActivity.kt").write_text("line\n" * 60)
        subprocess.run(["git", "init", "-q"], cwd=str(phone.home / "app"), check=True)
        code, out, err = self.check(phone, "Home", "--repo", str(phone.home / "app"))
        self.assertEqual(code, 1, out + err)
        self.assertIn("src/com/example/app/ui/HomeActivity.kt:42  in a new file, not committed", out)
        self.assertEqual(phone.strata("known", "F-0001", "--note", "APP-12")[0], 0)
        code, out, err = self.check(phone, "Home")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Known: CRASH IllegalStateException: draft is null (APP-12)", out)
        for command in (("findings", "latest"), ("history", "--findings"), ("known",)):
            self.assertRegex(phone.strata(*command)[1], r"known since .*APP-12|\(known\)|APP-12")
        name = json.loads(phone.strata("known", "--json")[1])["known"][0]["id"]
        for arguments, expected in (((name,), 2), ((name, "--forget"), 0), ((name, "--forget"), 2), (("F-0099",), 2), (("--forget",), 2)):
            with self.subTest(arguments):
                self.assertEqual(phone.strata("known", *arguments)[0], expected)
        self.assertEqual(json.loads(phone.strata("known", "--json")[1])["known"], [])

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_check_without_a_screen_checks_the_ones_the_change_affects(self):
        phone = self.phone(screens={"HomeActivity": (("Save", 100, 700, 980, 850, "crash:draft is null"),), "DetailsActivity": (("Title", 100, 300, 980, 450, "none"),)})
        subprocess.run(["git", "init", "-q"], cwd=str(phone.home), check=True)
        said = {"files": [{"path": "Row.kt", "kind": "modified"}], "notPlaced": [], "screens": [
            {"hops": 2, "activities": ["com.example.app.HomeActivity"]}, {"hops": 1, "activities": ["com.example.app.DetailsActivity"]}]}
        program = phone.sim / "bin" / "codesoul"
        program.write_text("#!/bin/sh\necho '%s'\n" % json.dumps(said))
        program.chmod(0o755)
        code, out, err = self.check(phone)
        self.assertEqual(code, 1, out + err)
        self.assertTrue(out.startswith("Changed: 1 file. Screens that use it: Details, Home.\n"), out)
        self.assertLess(out.index("Details   ok"), out.index("Home   BROKEN"))
        answer = json.loads(self.check(phone, "--json")[1])
        self.assertEqual(([one["verdict"] for one in answer["checks"]], answer["exitCode"], answer["changed"]["screens"]), (["ok", "broken"], 1, ["Details", "Home"]))
        self.assertPutBack(phone)
        phone.unplug()
        code, out, err = self.check(phone)
        self.assertEqual((code, err.count("No device is connected"), err.count("Checking ")), (2, 1, 1), err)  # the next screen is not tried
        program.write_text("#!/bin/sh\necho '%s'\n" % json.dumps(dict(said, files=[], screens=[])))
        code, out, err = self.check(phone)
        self.assertEqual((code, out), (0, "Nothing is changed that is not committed.\n"))

    def test_check_refuses_with_one_reason_and_changes_nothing(self):
        phone = self.phone(host="api.example.com")  # a production server
        for arguments, reason in ((("--here",), "com.android.launcher is in front"), (("Hom",), "Close: Home"), ((), "--here"), (("Home", "--here"), "not both"),
                                  (("Home",), "--allow-production-backend")):
            for more in ((), ("--json",)):
                with self.subTest(arguments + more):
                    code, out, err = self.check(phone, *arguments, *more)
                    self.assertEqual(code, 2, out + err)
                    self.assertIn(reason, json.loads(out)["error"] if more else err)
        self.assertEqual(phone.taps(), [])
        self.assertPutBack(phone)

    def test_a_theme_switched_by_hand_is_not_touched(self):
        phone = self.phone()
        phone.write("night", "auto\n")
        phone.write("override", "true/false\n")
        self.before = phone.settings()
        code, out, err = phone.strata(*self.run_arguments(phone, recipe=phone.recipe(stressors={"dark_mode": 1}), events=4))
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("left alone", phone.results()["tests"][0]["stressors"][0]["detail"])
        self.assertPutBack(phone)

    def test_a_radio_that_comes_back_late_is_waited_for(self):
        """`svc` answers before the radio has changed. A network that is still coming back is neither lost nor an escape."""
        phone = self.phone()
        phone.write("radio_takes", "1.2")
        code, out, err = phone.strata(*self.run_arguments(phone, recipe=phone.recipe(stressors={"offline": 1}), events=8))
        self.assertEqual((code, err), (0, ""), out)
        test = phone.results()["tests"][0]
        self.assertEqual([s["effect"] for s in test["stressors"]], ["applied"])
        self.assertEqual([b["escaped"] for b in test["bursts"] if b["escaped"]], [])
        self.assertPutBack(phone)

    def test_a_cable_pulled_during_a_run_loses_nothing(self):
        phone = self.phone()
        process = self.start_with_a_changed_font(phone)
        phone.unplug()
        phone.wait_for(lambda: any(e["type"] == "test-ended" for e in phone.events()))
        process.send_signal(signal.SIGINT)  # do not wait the whole minute for the phone to come back
        code, out, err = phone.finish(process)
        self.assertEqual(code, 4, out + err)
        results = phone.results()
        self.assertEqual((results["restored"], results["tests"][0]["state"]), (False, "aborted"))
        self.assertTrue((phone.run_folder() / "report.html").is_file())
        self.assertEqual(phone.pending()["settings system font_scale"]["original"], "1.0")  # the true value, never ""
        code, out, err = phone.strata("restore")
        self.assertEqual(code, 2, out + err)  # no phone: refused, and the journal stays
        self.assertIn("settings system font_scale", phone.pending())
        phone.plug_in()
        code, out, err = phone.strata("restore")
        self.assertEqual((code, err), (0, ""), out)
        self.assertPutBack(phone)

    def test_a_closed_terminal_and_kill_put_the_phone_back_and_write_the_report(self):
        for number in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(number):
                phone = self.phone()
                process = self.start_with_a_changed_font(phone)
                if number == signal.SIGHUP:  # the terminal is gone: nothing can be written to it either
                    process.stdout.close()
                    process.stderr.close()
                    process.stdout = process.stderr = None
                process.send_signal(number)
                self.assertEqual(process.wait(timeout=30), 3)
                process.communicate()
                results = phone.results()
                self.assertEqual((results["status"], results["reason"], results["restored"]), ("stopped", "stopped at once", True))
                self.assertTrue((phone.run_folder() / "report.html").is_file())
                self.assertPutBack(phone)

    def test_ctrl_c_in_a_terminal_reaches_strata_only_and_the_phone_is_put_back(self):
        """A terminal sends it to every program of the group. adb must outlive it: it is what puts the phone back."""
        phone = self.phone()
        process = self.start_with_a_changed_font(phone, start_new_session=True)
        for _ in range(4):  # one asks to finish, the next one stops at once, the others come while the phone is put back
            os.killpg(process.pid, signal.SIGINT)
            time.sleep(0.05)
        code, out, err = phone.finish(process)
        self.assertEqual(code, 3, out + err)
        self.assertTrue(phone.results()["restored"])
        self.assertPutBack(phone)

    def test_one_ctrl_c_finishes_the_burst(self):
        phone = self.phone()
        phone.write("monkey_takes", "0.4")
        process = self.start_with_a_changed_font(phone, start_new_session=True)
        phone.wait_for(phone.monkey_runs)  # in the middle of a step
        os.killpg(process.pid, signal.SIGINT)
        code, out, err = phone.finish(process)
        self.assertEqual(code, 3, out + err)
        results = phone.results()
        self.assertEqual((results["status"], results["tests"][0]["reason"], results["stratErrors"]), ("stopped", "stopped on request", []))
        self.assertPutBack(phone)

    def test_a_cable_that_comes_back_costs_one_test(self):
        phone = self.phone()
        process = phone.start(*self.run_arguments(phone, "--screen", "Details", recipe=phone.recipe(stressors={"font_size": 1}), events=8))
        self.addCleanup(process.kill)
        phone.wait_for(lambda: phone.settings()["system/font_scale"] != "1.0")
        phone.unplug()
        phone.wait_for(lambda: any(e.get("reason") == "device disconnected" for e in phone.events()))  # now it waits for the phone
        phone.plug_in()
        code, out, err = phone.finish(process)
        self.assertEqual(code, 3, out + err)
        self.assertEqual([(t["state"], t["reason"]) for t in phone.results()["tests"]], [("aborted", "device disconnected"), ("passed", None)])
        self.assertPutBack(phone)

    def test_a_run_after_a_killed_one_puts_back_what_the_phone_had_before_both(self):
        phone = self.phone()
        recipe = phone.recipe(stressors={"large_screen": 1})
        process = phone.start(*self.run_arguments(phone, recipe=recipe, events=400))
        self.addCleanup(process.kill)
        phone.wait_for(lambda: phone.settings()["density"] is not None)
        process.kill()  # nothing can catch this one
        process.communicate()
        self.assertIn("wm density", phone.pending())
        code, out, err = phone.strata(*self.run_arguments(phone, recipe=recipe, events=4))
        self.assertEqual((code, err), (0, ""), out)
        self.assertPutBack(phone)

    def test_on_production_only_aimed_taps_run_and_only_with_both_flags(self):
        phone = self.phone(host="api.example.com")
        both = ("--allow-production-backend", "--allow-production-taps")
        code, out, err = phone.strata(*self.run_arguments(phone, *both, recipe="fast"))
        self.assertEqual((code, phone.taps()), (2, []), out)
        self.assertIn("Taps at random points are never allowed on a production backend", err)
        code, out, err = phone.strata(*self.run_arguments(phone, *both, recipe="rotate", events=8))
        self.assertEqual((code in (0, 1), err), (True, ""), out)  # "Refresh" on this screen answers with a server error
        self.assertTrue(phone.taps())
        self.assertNotIn(975, [y for _, _, y in phone.taps()])  # "Pay now"
        self.assertPutBack(phone)

    def test_a_web_view_is_tapped_only_when_the_profile_says_it_is_safe(self):
        phone = self.phone(screens={"HomeActivity": (("Notes", 100, 500, 980, 650, "none"), ("web: the shop", 100, 900, 980, 1900, "none"))})
        recipe = phone.recipe(noTap=False, aim="elements", mix={"tap": 1}, burst=12)
        code, out, err = phone.strata(*self.run_arguments(phone, recipe=recipe, events=12))
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual({y for _, _, y in phone.taps()}, {575})
        self.assertTrue(any("safe_web_views" in note for note in phone.results()["tests"][0]["notes"]))
        file = phone.profile / "profile.json"
        file.write_text(json.dumps(dict(json.loads(file.read_text()), safe_web_views=[".HomeActivity"])))
        phone.write("taps", "")
        code, out, err = phone.strata(*self.run_arguments(phone, recipe=recipe, events=12))
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual({y for _, _, y in phone.taps()}, {575, 1400})

    def test_a_production_backend_is_refused_before_any_input(self):
        phone = self.phone(host="api.example.com")
        code, out, err = phone.strata(*self.run_arguments(phone))
        self.assertEqual(code, 2, out)
        self.assertIn("--allow-production-backend", err)
        self.assertEqual(phone.taps(), [])
        self.assertPutBack(phone)

    def test_a_host_the_profile_does_not_know_is_named_in_the_refusal(self):
        """The way out is to add it to the profile, not to allow production."""
        phone = self.phone(host="api.dev.example.org")
        code, out, err = phone.strata(*self.run_arguments(phone))
        self.assertEqual((code, phone.taps()), (2, []), out)
        self.assertIn("Host not in the profile: api.dev.example.org. Add it there under `hosts`", err)

    def test_doctor_and_a_dry_run_change_nothing(self):
        phone = self.phone()
        for arguments in (("doctor", "--profile", str(phone.profile), "--json"), self.run_arguments(phone, "--dry-run", "--json")):
            code, out, err = phone.strata(*arguments)
            self.assertIn(code, (0, 2), err)
            json.loads(out)
        self.assertPutBack(phone)
        self.assertFalse(phone.runs.exists())


if __name__ == "__main__":
    unittest.main()
