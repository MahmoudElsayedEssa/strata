import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata import doctor
from strata import device as device_module
from strata.adb import AdbNotFound, DeviceTimeout
from strata.logline import CLOCK_COMMAND
from strata.journal import STOP_MONKEY, Journal
from strata.journal import file_name as journal_file_name
from strata.lock import DeviceLock
from strata.measure import PS_COMMAND
from strata.screens import FRONT_COMMAND
from tests.fakes import FakeDevice
from tests.test_device import fixture, phone_answers
from strata import prepare
from tests.test_prepare import ADB, ADB_LISTS, CLOCK_NOW, PACKAGE, SERIAL, Clock, FakeRun, inline, listing, log_line, request

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written"
DOCTOR = WRITTEN / "doctor"
APP_PID = 4242
RECENT = "logcat -d -t 2000"
STORAGE = "df /data/local/tmp"
PROFILE = {
    "schema": "strata/1",
    "name": "shop",
    "packages": [PACKAGE],
    "hosts": {"production": ["mab.etisalat.com.eg"], "test": ["stg.etisalat.eg"], "neutral": ["cdn.example.test"]},
    "open": {"entry_activity": ".SplashActivity", "deeplink_template": "https://example.test/?screen={id}"},
    "login_activities": ["com.etisalat.view.login.LoginActivity"],
}
IDS = ["adb", "device", "app", "logged-in", "logs", "backend", "pending", "busy", "storage", "codesoul"]
CHANGING = re.compile(
    r"^(settings put\b|am |svc |input |monkey |pkill |rm |cmd uimode night \S|wm (size|density) \S|"
    r"pm (grant|revoke|clear|disable|enable|install|uninstall)|stream )")


def written(name):
    return (DOCTOR / name).read_text(encoding="utf-8")


def screen(name):
    return (WRITTEN / "screens" / name).read_text(encoding="utf-8")


class DoctorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.profile_folder = self.tmp / "profile"
        self.profile_folder.mkdir()
        (self.profile_folder / "profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        self.journal_folder = self.tmp / "journal"
        self.lock_folder = self.tmp / "locks"
        self.device = FakeDevice(answers=self.answers())
        self.made = []

    def answers(self, **changes):
        answers = phone_answers()
        answers.update({
            FRONT_COMMAND: screen("activities-home.txt"),
            PS_COMMAND: "PID RSS NAME\n%d 1000 %s" % (APP_PID, PACKAGE),
            RECENT: written("logcat-recent.txt"),
            STORAGE: written("df.txt"),
        })
        answers.update(changes)
        return answers

    def check(self, device=None, listing_text=None, which=None, **options):
        device = device or self.device
        run = FakeRun(listing_text)

        def make_device(path, serial):
            self.made.append((path, serial))
            return device

        options.setdefault("adb_path", ADB)
        options.setdefault("journal_folder", self.journal_folder)
        options.setdefault("lock_folder", self.lock_folder)
        options.setdefault("which", which or (lambda name: "/usr/bin/" + name))
        return doctor.check(str(self.profile_folder), run=run, make_device=make_device, **options)

    def by_id(self, result):
        return {entry["id"]: entry for entry in result["checks"]}

    def states(self, result):
        return {entry["id"]: entry["state"] for entry in result["checks"]}

    def leftover_journal(self):
        self.device.settings["system font_scale"] = "1.0"
        journal = Journal(self.device, SERIAL, self.journal_folder)
        journal.change("font", read="settings get system font_scale", apply="settings put system font_scale 1.5",
                       restore="settings put system font_scale {original}")
        self.device.log.clear()

    # -- the checks, in order ---------------------------------------------------------------------

    def test_all_good_gives_ok_checks_in_order(self):
        result = self.check()
        self.assertEqual([entry["id"] for entry in result["checks"]], IDS)
        for entry in result["checks"]:
            with self.subTest(entry["id"]):
                self.assertEqual(entry["state"], "ok")
                self.assertEqual(set(entry), {"id", "state", "title", "detail", "fix"})
                self.assertTrue(entry["title"])
        self.assertIs(result["ok"], True)
        self.assertEqual(result["device"]["serial"], SERIAL)
        self.assertEqual((result["device"]["model"], result["device"]["api"]), ("25080RABDG", 37))
        self.assertEqual(result["app"]["package"], PACKAGE)
        self.assertIs(result["app"]["debuggable"], True)
        self.assertEqual(result["backend"]["class"], "test")
        self.assertEqual(result["pending"], [])
        self.assertEqual(self.made, [(ADB, SERIAL)])

    def test_missing_adb_is_one_failure_with_how_to_fix(self):
        with mock.patch("strata.doctor.adb.find_adb", side_effect=AdbNotFound("adb was not found. Put platform-tools on PATH.")):
            result = self.check(adb_path=None)
        failures = [entry for entry in result["checks"] if entry["state"] == "failure"]
        self.assertEqual([entry["id"] for entry in failures], ["adb"])
        self.assertIn("platform-tools", failures[0]["fix"])
        for left_out in ("device", "app", "logged-in", "logs", "backend", "pending", "busy", "storage"):
            self.assertIn(left_out, failures[0]["detail"])
        self.assertEqual([entry["id"] for entry in result["checks"]], ["adb", "codesoul"])  # only what needs no adb is left
        self.assertIs(result["ok"], False)
        self.assertEqual((result["device"], result["app"], result["backend"], result["pending"]), (None, None, None, []))
        self.assertEqual(self.made, [])
        with self.subTest("an adb that gives no answer is the same failure"):
            run = FakeRun(fail=subprocess.TimeoutExpired("adb", 60))
            again = doctor.check(str(self.profile_folder), adb_path=ADB, run=run, which=lambda name: None,
                                 journal_folder=self.journal_folder, lock_folder=self.lock_folder)
            self.assertEqual(self.states(again)["adb"], "failure")
            self.assertEqual([entry["id"] for entry in again["checks"]], ["adb", "codesoul"])
        with self.subTest("an adb whose server does not start is the same failure, never an exception"):
            broken = doctor.check(str(self.profile_folder), adb_path=ADB, run=FakeRun(start_fails="error: cannot bind port 5037\nmore"),
                                  which=lambda name: None, journal_folder=self.journal_folder, lock_folder=self.lock_folder)
            self.assertEqual([entry["id"] for entry in broken["checks"]], ["adb", "codesoul"])
            adb_check = self.by_id(broken)["adb"]
            self.assertEqual(adb_check["state"], "failure")
            self.assertIn("cannot bind port 5037", adb_check["detail"])
            self.assertTrue(adb_check["fix"])
            self.assertIn("storage", adb_check["detail"])
            self.assertEqual(self.states(broken)["codesoul"], "warning")
            self.assertIs(broken["ok"], False)

    def test_several_devices_lists_them_and_stops_there(self):
        result = self.check(listing_text=listing("devices-two.txt"))
        self.assertEqual([entry["id"] for entry in result["checks"]], ["adb", "device", "codesoul"])
        device = self.by_id(result)["device"]
        self.assertEqual(device["state"], "failure")
        for wanted in (SERIAL, "emulator-5554", "25080RABDG"):
            self.assertIn(wanted, device["detail"])
            self.assertNotIn(wanted, device["fix"])  # the list is shown once
        self.assertEqual(device["fix"], "Choose one with --device <serial>.")
        for left_out in ("app", "logged-in", "pending"):
            self.assertIn(left_out, device["detail"])
        self.assertEqual(self.made, [])  # no device was opened
        self.assertEqual(self.device.log, [])
        with self.subTest("no device"):
            none = self.check(listing_text=(ADB_LISTS / "devices-unusable.txt").read_text(encoding="utf-8"))
            self.assertEqual(self.states(none)["device"], "failure")
            self.assertIn("No device", self.by_id(none)["device"]["detail"])
            self.assertIs(none["ok"], False)
        with self.subTest("a named device that is not there"):
            named = self.check(serial="emulator-5554")
            self.assertEqual(self.states(named)["device"], "failure")
            self.assertIn("emulator-5554", self.by_id(named)["device"]["detail"])

    def test_an_app_not_installed_or_not_debuggable_is_a_failure(self):
        release = fixture("dumpsys-package-com.etisalat.txt").replace("pkgFlags=[ DEBUGGABLE HAS_CODE", "pkgFlags=[ HAS_CODE")
        missing = self.answers(**{"pm list packages": "package:com.android.settings"})
        for name, answers, wanted in (("not debuggable", self.answers(**{"dumpsys package com.etisalat": release}), "debuggable"),
                                      ("not installed", missing, "installed")):
            with self.subTest(name):
                device = FakeDevice(answers=answers)
                result = self.check(device=device)
                app = self.by_id(result)["app"]
                self.assertEqual(app["state"], "failure")
                self.assertIn(wanted, app["detail"])
                self.assertTrue(app["fix"])
                self.assertEqual([entry["id"] for entry in result["checks"]],
                                 ["adb", "device", "app", "pending", "busy", "storage", "codesoul"])
                for left_out in ("logged-in", "logs", "backend"):
                    self.assertIn(left_out, app["detail"])
                self.assertNotIn(FRONT_COMMAND, device.log)
                self.assertIs(result["app"], None)
                self.assertIs(result["ok"], False)
        with self.subTest("a profile package that is asked for but is not in the profile"):
            result = self.check(package="com.other")
            self.assertEqual(self.states(result)["app"], "failure")
            self.assertIn("com.other", self.by_id(result)["app"]["detail"])

    def test_logged_out_is_a_failure_and_app_not_in_front_a_warning(self):
        out = self.check(device=FakeDevice(answers=self.answers(**{FRONT_COMMAND: written("activities-login.txt")})))
        self.assertEqual(self.by_id(out)["logged-in"]["state"], "failure")
        self.assertIn("log in", self.by_id(out)["logged-in"]["fix"].lower())
        self.assertIs(out["ok"], False)
        away = self.check(device=FakeDevice(answers=self.answers(**{FRONT_COMMAND: written("activities-launcher.txt")})))
        self.assertEqual(self.by_id(away)["logged-in"]["state"], "warning")
        self.assertIn("open the app", self.by_id(away)["logged-in"]["fix"].lower())
        self.assertIs(away["ok"], True)
        with self.subTest("nothing readable in front"):
            nothing = self.check(device=FakeDevice(answers=self.answers(**{FRONT_COMMAND: ""})))
            self.assertEqual(self.by_id(nothing)["logged-in"]["state"], "warning")
        with self.subTest("the other checks still run after a login failure"):
            self.assertEqual([entry["id"] for entry in out["checks"]], IDS)

    def test_debug_logs_not_visible_is_a_failure(self):
        hidden = self.check(device=FakeDevice(answers=self.answers(**{RECENT: written("logcat-other-apps-only.txt")})))
        logs = self.by_id(hidden)["logs"]
        self.assertEqual(logs["state"], "failure")
        self.assertIn("debug logs are not visible on this device", logs["detail"])
        self.assertTrue(logs["fix"])
        self.assertIs(hidden["ok"], False)
        with self.subTest("the app is not running: a warning, not a failure"):
            stopped = self.check(device=FakeDevice(answers=self.answers(**{PS_COMMAND: "PID RSS NAME\n999 1000 system_server"})))
            self.assertEqual(self.by_id(stopped)["logs"]["state"], "warning")
            self.assertIn("not running", self.by_id(stopped)["logs"]["detail"])
            self.assertIs(stopped["ok"], True)
        with self.subTest("running in the background and idle, no lines of its own: a warning, not a failure"):
            idle = self.check(device=FakeDevice(answers=self.answers(**{
                RECENT: written("logcat-other-apps-only.txt"), FRONT_COMMAND: written("activities-launcher.txt")})))
            logs = self.by_id(idle)["logs"]
            self.assertEqual(logs["state"], "warning")
            self.assertIn("running", logs["detail"])
            self.assertIn("open the app", logs["fix"].lower())
            self.assertIs(idle["ok"], True)
        with self.subTest("a line of a secondary process of the app counts"):
            both = "PID RSS NAME\n%d 1000 %s\n5000 900 %s:push" % (APP_PID, PACKAGE, PACKAGE)
            lines = "12-16 17:08:48.101  5000  5000 D Push: ready\n12-16 17:08:50.500   999   999 D Wifi: scan"
            ok = self.check(device=FakeDevice(answers=self.answers(**{PS_COMMAND: both, RECENT: lines})))
            self.assertEqual(self.by_id(ok)["logs"]["state"], "ok")
        with self.subTest("the logs and the backend guess share one logcat read"):
            device = FakeDevice(answers=self.answers())
            self.check(device=device)
            self.assertEqual([c for c in device.log if c.startswith("logcat")], [RECENT])

    def test_the_backend_shows_each_piece_of_evidence(self):
        result = self.check()
        backend = self.by_id(result)["backend"]
        self.assertEqual(backend["state"], "ok")
        self.assertEqual(sorted((e["host"], e["kind"], e["calls"]) for e in result["backend"]["evidence"]),
                         [("cdn.example.test", "neutral", 1), ("stg.etisalat.eg", "test", 2)])
        for host, kind in (("stg.etisalat.eg", "test"), ("cdn.example.test", "neutral")):
            self.assertRegex(backend["detail"], r"%s.*%s" % (re.escape(host), kind))
        self.assertIn("recent log", backend["detail"])
        self.assertIsNone(result["backend"]["decidedAt"])
        with self.subTest("production is a warning that names the host"):
            lines = written("logcat-recent.txt") + log_line(51, APP_PID, request("https://mab.etisalat.com.eg/rest/account")) + "\n"
            production = self.check(device=FakeDevice(answers=self.answers(**{RECENT: lines})))
            self.assertEqual(production["backend"]["class"], "production")
            self.assertEqual(self.by_id(production)["backend"]["state"], "warning")
            self.assertIn("mab.etisalat.com.eg", self.by_id(production)["backend"]["detail"])
            self.assertIs(production["ok"], True)
            fix = self.by_id(production)["backend"]["fix"]
            self.assertIn("--allow-production-taps", fix)
            self.assertNotIn("Only no-tap recipes run", fix)
        with self.subTest("nothing seen is unknown, a warning, never test"):
            unknown = self.check(device=FakeDevice(answers=self.answers(**{RECENT: ""})))
            self.assertEqual(unknown["backend"]["class"], "unknown")
            self.assertEqual(self.by_id(unknown)["backend"]["state"], "warning")
            self.assertEqual(unknown["backend"]["evidence"], [])
            self.assertIn("launch", self.by_id(unknown)["backend"]["fix"])

    def test_launch_is_the_only_thing_that_starts_the_app_and_it_takes_the_lock(self):
        plain = self.check()
        self.assertEqual([c for c in self.device.log if CHANGING.match(c)], [])
        self.assertFalse(self.lock_folder.exists())  # nothing was locked: nothing was changed
        self.assertIsNone(plain["backend"]["decidedAt"])
        seen = []
        answers = self.answers(**{CLOCK_COMMAND: CLOCK_NOW})
        device = FakeDevice(answers=answers, streams=[[log_line(50, APP_PID, request("https://stg.etisalat.eg/api/profile"))]])
        app_launch = prepare_launch(device)
        device.on(app_launch, lambda: seen.append(sorted(p.name for p in self.lock_folder.glob("*.lock"))))
        clock = Clock()
        result = self.check(device=device, launch=True, clock=clock.clock, sleep=clock.sleep, spawn=inline)
        self.assertIn("am force-stop " + PACKAGE, device.log)
        self.assertIn(app_launch, device.log)
        self.assertEqual(seen, [[SERIAL + ".lock"]])  # the lock was held while the app was started
        self.assertEqual(list(self.lock_folder.glob("*.lock")), [])  # and let go after
        self.assertEqual(result["backend"]["class"], "test")
        self.assertRegex(result["backend"]["decidedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
        self.assertEqual(self.states(result)["backend"], "ok")
        self.assertIn("cold start", self.by_id(result)["backend"]["detail"])
        with self.subTest("a run holding the device: the app is not started and the check says why"):
            DeviceLock(SERIAL, "run-other", self.lock_folder, alive=lambda pid: True).acquire()
            busy = FakeDevice(answers=answers, streams=[[]])
            result = self.check(device=busy, launch=True, clock=clock.clock, sleep=clock.sleep, spawn=inline)
            self.assertEqual([c for c in busy.log if c.startswith(("am ", "stream "))], [])
            self.assertEqual(self.states(result)["backend"], "warning")
            self.assertIn("run-other", self.by_id(result)["backend"]["detail"])

    def test_after_a_launch_the_app_is_judged_as_the_launch_left_it(self):
        ps = "PID RSS NAME\n999 1000 system_server"
        answers = self.answers(**{CLOCK_COMMAND: CLOCK_NOW, FRONT_COMMAND: written("activities-launcher.txt"), PS_COMMAND: ps,
                                  RECENT: written("logcat-other-apps-only.txt")})
        device = FakeDevice(answers=answers, streams=[[log_line(50, APP_PID, request("https://stg.etisalat.eg/api/profile"))]])

        def starts():
            device.answers.update({key: value for key, value in self.answers().items() if key in (FRONT_COMMAND, PS_COMMAND, RECENT)})

        device.on(prepare_launch(device), starts)
        clock = Clock()
        result = self.check(device=device, launch=True, clock=clock.clock, sleep=clock.sleep, spawn=inline)
        self.assertEqual({id: self.states(result)[id] for id in ("logged-in", "logs", "backend")},
                         {"logged-in": "ok", "logs": "ok", "backend": "ok"})
        self.assertEqual([entry["id"] for entry in result["checks"]], IDS)  # shown in the same order as without a launch

    def test_a_cold_start_that_fails_is_a_backend_warning(self):
        device = FakeDevice(answers=self.answers(**{CLOCK_COMMAND: CLOCK_NOW}), streams=[[]])
        held = []

        def fails(*args):
            held.append(sorted(p.name for p in self.lock_folder.glob("*.lock")))
            raise RuntimeError("boom")

        with mock.patch.object(prepare, "cold_start", side_effect=fails):
            result = self.check(device=device, launch=True, spawn=inline)
        backend = self.by_id(result)["backend"]
        self.assertEqual(backend["state"], "warning")
        self.assertEqual(backend["title"], "Backend not read")
        self.assertEqual(backend["detail"], "The app was started but its calls could not be read: RuntimeError: boom")
        self.assertEqual(backend["fix"], "Run `strata doctor --launch` again; if it repeats, report it.")
        self.assertEqual([entry["id"] for entry in result["checks"]], IDS)
        self.assertEqual(held, [[SERIAL + ".lock"]])  # the lock was held while the cold start ran
        self.assertEqual(list(self.lock_folder.glob("*.lock")), [])  # and let go after
        self.assertEqual(result["backend"]["class"], "unknown")  # never a guess that says test
        self.assertEqual(result["backend"]["source"], "a cold start that failed")
        self.assertIn("cold start failed", result["backend"]["note"])
        self.assertIsNone(result["backend"]["decidedAt"])
        with self.subTest("a second failure on the way: no guess is read, check() still returns"):
            with mock.patch.object(prepare, "cold_start", side_effect=OSError("adb is gone")), \
                    mock.patch.object(prepare, "passive_backend", side_effect=OSError("too many open files")) as guess:
                result = self.check(device=device, launch=True, spawn=inline)
            guess.assert_not_called()
            self.assertEqual(self.states(result)["backend"], "warning")
            self.assertEqual(self.by_id(result)["backend"]["title"], "Backend not read")
            self.assertEqual(result["backend"]["class"], "unknown")
        with self.subTest("the message is redacted and the home folder is shortened"):
            home = os.path.expanduser("~")
            error = OSError("cannot run %s/Library/Android/sdk/adb token=abc123def" % home)
            with mock.patch.object(prepare, "cold_start", side_effect=error):
                result = self.check(device=device, launch=True, spawn=inline)
            detail = self.by_id(result)["backend"]["detail"]
            self.assertIn("OSError: cannot run ~/Library/Android/sdk/adb", detail)
            self.assertNotIn(home + "/", detail)
            self.assertNotIn("abc123def", detail)
        with self.subTest("an empty message shows only the type"):
            with mock.patch.object(prepare, "cold_start", side_effect=RuntimeError()):
                result = self.check(device=device, launch=True, spawn=inline)
            self.assertTrue(self.by_id(result)["backend"]["detail"].endswith("could not be read: RuntimeError"))

    def test_an_error_that_cannot_be_printed_shows_its_type(self):
        class Unprintable(Exception):
            def __str__(self):
                raise ValueError("no text")

        self.assertEqual(doctor._error_text(Unprintable()), "Unprintable")

    def test_the_home_folder_is_shortened_only_at_a_path_boundary(self):
        cases = [
            ("posix", "/Users/ahmed", "cannot run /Users/ahmed/sdk", "OSError: cannot run ~/sdk"),
            ("posix", "/Users/ahmed", "cannot run /Users/ahmedsalem/sdk", "OSError: cannot run /Users/ahmedsalem/sdk"),
            ("posix", "/Users/ahmed", "home is /Users/ahmed", "OSError: home is ~"),
            ("nt", "C:\\Users\\Ahmed", "cannot run c:\\users\\ahmed\\sdk", "OSError: cannot run ~\\sdk"),
            ("nt", "C:\\Users\\Ahmed", "cannot run C:\\Users\\Ahmed2\\x", "OSError: cannot run C:\\Users\\Ahmed2\\x"),
        ]
        for os_name, home, message, expected in cases:
            with self.subTest(os_name=os_name, message=message):
                self.assertEqual(doctor._error_text(OSError(message), home=home, os_name=os_name), expected)
        with self.subTest("POSIX matching is case sensitive"):
            self.assertEqual(doctor._error_text(OSError("at /users/ahmed/x"), home="/Users/ahmed", os_name="posix"),
                             "OSError: at /users/ahmed/x")
        with self.subTest("a home of one character is left alone"):
            self.assertEqual(doctor._error_text(OSError("at /x"), home="/", os_name="posix"), "OSError: at /x")

    def test_launch_with_a_lock_folder_that_cannot_be_made_falls_back_to_the_guess(self):
        blocker = self.tmp / "not-a-folder"
        blocker.write_text("a file where the lock folder should be", encoding="utf-8")
        device = FakeDevice(answers=self.answers(**{CLOCK_COMMAND: CLOCK_NOW}), streams=[[]])
        result = self.check(device=device, launch=True, lock_folder=blocker, spawn=inline)
        self.assertEqual([c for c in device.log if c.startswith(("am ", "stream "))], [])
        backend = self.by_id(result)["backend"]
        self.assertEqual(backend["state"], "warning")
        self.assertIn(str(blocker), backend["detail"])
        self.assertIn("not started", backend["detail"])
        self.assertEqual(result["backend"]["class"], "test")
        self.assertIsNone(result["backend"]["decidedAt"])
        self.assertEqual([entry["id"] for entry in result["checks"]], IDS)

    def test_launch_waits_while_changes_from_an_earlier_run_are_pending(self):
        self.leftover_journal()
        device = self.device
        device.answers.update({CLOCK_COMMAND: CLOCK_NOW})
        device.streams.append([])
        result = self.check(device=device, launch=True, spawn=inline)
        self.assertEqual([c for c in device.log if c.startswith(("am ", "stream "))], [])
        self.assertFalse(self.lock_folder.exists())
        backend = self.by_id(result)["backend"]
        self.assertEqual(backend["state"], "warning")
        self.assertIn("font", backend["detail"])
        self.assertIn("strata restore", backend["detail"] + backend["fix"])
        self.assertEqual(result["backend"]["class"], "test")  # the passive guess
        self.assertIsNone(result["backend"]["decidedAt"])
        self.assertEqual(result["pending"], [{"key": "font", "original": "1.0"}])
        with self.subTest("a journal that cannot be read holds the launch back too"):
            (self.journal_folder / (SERIAL + ".json")).write_text("{not json", encoding="utf-8")
            broken = FakeDevice(answers=self.answers(**{CLOCK_COMMAND: CLOCK_NOW}), streams=[[]])
            again = self.check(device=broken, launch=True, spawn=inline)
            self.assertEqual([c for c in broken.log if c.startswith(("am ", "stream "))], [])
            self.assertEqual(self.states(again)["backend"], "warning")

    def test_a_change_journaled_while_the_lock_is_taken_holds_the_launch_back(self):
        device = self.device
        device.answers.update({CLOCK_COMMAND: CLOCK_NOW})
        device.streams.append([])
        original = DeviceLock.acquire
        other = FakeDevice(answers=self.answers())

        def acquire_after_a_run_journaled(lock):
            other.settings["system font_scale"] = "1.0"
            Journal(other, SERIAL, self.journal_folder).change(
                "font", read="settings get system font_scale", apply="settings put system font_scale 1.5",
                restore="settings put system font_scale {original}")
            return original(lock)

        with mock.patch.object(DeviceLock, "acquire", acquire_after_a_run_journaled):
            result = self.check(device=device, launch=True, spawn=inline)
        self.assertEqual([c for c in device.log if c.startswith(("am ", "stream "))], [])
        self.assertEqual(list(self.lock_folder.glob("*")) if self.lock_folder.exists() else [], [])  # the lock was let go
        backend = self.by_id(result)["backend"]
        self.assertEqual(backend["state"], "warning")
        self.assertIn("not started", backend["detail"])
        self.assertIn("font", backend["detail"])
        self.assertIn("strata restore", backend["detail"] + backend["fix"])
        self.assertEqual(result["backend"]["source"], "recent log lines")
        self.assertIsNone(result["backend"]["decidedAt"])
        with self.subTest("a journal that turns unreadable in that moment holds it back too"):
            for name in self.journal_folder.glob("*.json"):
                name.unlink()

            def acquire_after_a_bad_write(lock):
                self.journal_folder.mkdir(exist_ok=True)
                (self.journal_folder / (SERIAL + ".json")).write_text("{not json", encoding="utf-8")
                return original(lock)

            broken = FakeDevice(answers=self.answers(**{CLOCK_COMMAND: CLOCK_NOW}), streams=[[]])
            with mock.patch.object(DeviceLock, "acquire", acquire_after_a_bad_write):
                again = self.check(device=broken, launch=True, spawn=inline)
            self.assertEqual([c for c in broken.log if c.startswith(("am ", "stream "))], [])
            self.assertEqual(list(self.lock_folder.glob("*")), [])
            self.assertEqual(self.states(again)["backend"], "warning")
            self.assertIn("cannot be read", self.by_id(again)["backend"]["detail"])

    def test_the_backend_check_hands_prepare_a_real_prepared(self):
        seen = []

        def passive(prepared):
            seen.append(prepared)
            return prepare.ColdStart(prepare.backend.classify([], PROFILE), {}, None)

        with mock.patch("strata.doctor.prepare.passive_backend", side_effect=passive):
            self.check()
        self.assertEqual(len(seen), 1)
        self.assertIsInstance(seen[0], prepare.Prepared)
        self.assertEqual((seen[0].serial, seen[0].app.package, seen[0].adb_path), (SERIAL, PACKAGE, ADB))
        self.assertEqual(seen[0].profile["name"], "shop")

    def test_pending_changes_are_listed_not_restored(self):
        self.leftover_journal()
        before = (self.journal_folder / (SERIAL + ".json")).read_bytes()
        result = self.check()
        pending = self.by_id(result)["pending"]
        self.assertEqual(pending["state"], "warning")
        self.assertIn("font", pending["detail"])
        self.assertIn("strata restore", pending["fix"])
        self.assertEqual(result["pending"], [{"key": "font", "original": "1.0"}])
        self.assertIs(result["ok"], True)
        self.assertEqual((self.journal_folder / (SERIAL + ".json")).read_bytes(), before)
        self.assertEqual(self.device.settings["system font_scale"], "1.5")
        self.assertNotIn(STOP_MONKEY, self.device.log)
        with self.subTest("a journal that cannot be read is a failure"):
            (self.journal_folder / (SERIAL + ".json")).write_text("{not json", encoding="utf-8")
            broken = self.check()
            self.assertEqual(self.states(broken)["pending"], "failure")
            self.assertIn(SERIAL + ".json", self.by_id(broken)["pending"]["detail"])
            self.assertIn("Strata does not delete it", self.by_id(broken)["pending"]["detail"])
            self.assertIn("Fix the file or move it away; Strata does not delete it", self.by_id(broken)["pending"]["fix"])
            self.assertNotIn("delete the file", self.by_id(broken)["pending"]["fix"])

    def test_a_journal_that_cannot_be_read_is_named_by_its_real_file_name(self):
        odd = "192.168.1.5:5555"
        text = (ADB_LISTS / "devices-one.txt").read_text(encoding="utf-8").replace(SERIAL, odd)
        self.journal_folder.mkdir()
        new_name = journal_file_name(odd)
        (self.journal_folder / new_name).write_text("{not json", encoding="utf-8")
        broken = self.check(listing_text=text)
        detail = self.by_id(broken)["pending"]["detail"]
        self.assertEqual(self.states(broken)["pending"], "failure")
        self.assertIn(new_name, detail)
        with self.subTest("a serial the journal refuses as a file name never raises"):
            for odd_serial in ("a/b", "..\\x", "/abs"):
                listing_odd = (ADB_LISTS / "devices-one.txt").read_text(encoding="utf-8").replace(SERIAL, odd_serial)
                (self.journal_folder / journal_file_name(odd_serial)).write_text("{not json", encoding="utf-8")
                result = self.check(listing_text=listing_odd)
                self.assertEqual(self.states(result)["pending"], "failure", odd_serial)
                self.assertIn(journal_file_name(odd_serial), self.by_id(result)["pending"]["detail"])

    def test_when_the_device_facts_fail_the_checks_that_need_no_device_still_run(self):
        self.leftover_journal()
        DeviceLock(SERIAL, "run-other", self.lock_folder).acquire()
        old = phone_answers()["getprop"].replace("[ro.build.version.sdk]: [37]", "[ro.build.version.sdk]: [25]")
        self.assertNotEqual(old, phone_answers()["getprop"])
        for name, device in (("API 25", FakeDevice(answers=self.answers(getprop=old))), ("no answer", self.timing_out())):
            with self.subTest(name):
                result = self.check(device=device)
                self.assertEqual([entry["id"] for entry in result["checks"]], ["adb", "device", "codesoul"])
                self.assertEqual(self.states(result)["device"], "failure")
                # the journal and the lock carry a name that only the device can say: never "nothing is waiting" on a guess
                for left_out in ("app", "logged-in", "logs", "backend", "pending", "busy", "storage"):
                    self.assertIn(left_out, self.by_id(result)["device"]["detail"])

    def timing_out(self):
        device = FakeDevice(answers=self.answers())

        def give_no_answer():
            raise DeviceTimeout("no answer")

        device.on("getprop", give_no_answer)
        return device

    def test_a_run_going_on_the_device_is_a_warning(self):
        DeviceLock(SERIAL, "run-20261216-171000", self.lock_folder).acquire()  # this process is alive
        result = self.check()
        busy = self.by_id(result)["busy"]
        self.assertEqual(busy["state"], "warning")
        self.assertIn("run-20261216-171000", busy["detail"])
        self.assertIs(result["ok"], True)
        with self.subTest("a lock of a run that is gone is not a run going on"):
            with mock.patch("strata.doctor.pid_alive", return_value=False):
                gone = self.check()
            self.assertEqual(self.states(gone)["busy"], "ok")
        with self.subTest("a lock file nobody can read is a warning, the file is named"):
            (self.lock_folder / (SERIAL + ".lock")).write_text("garbage", encoding="utf-8")
            unreadable = self.check()
            self.assertEqual(self.states(unreadable)["busy"], "warning")
            self.assertIn(SERIAL + ".lock", self.by_id(unreadable)["busy"]["detail"])

    def test_low_storage_is_a_warning(self):
        small = FakeDevice(answers=self.answers(**{STORAGE: written("df-low.txt")}))
        low = self.check(device=small)
        storage = self.by_id(low)["storage"]
        self.assertEqual(storage["state"], "warning")
        self.assertIn("50 MB", storage["detail"])
        self.assertTrue(storage["fix"])
        self.assertIs(low["ok"], True)
        self.assertEqual([c for c in small.log if c.startswith("df")], [STORAGE])
        device = FakeDevice(answers=self.answers())
        ok = self.check(device=device)
        self.assertEqual([c for c in device.log if c.startswith("df")], [STORAGE])  # one call
        self.assertIn("GB", self.by_id(ok)["storage"]["detail"])
        with self.subTest("an answer that cannot be read is a warning too"):
            odd = self.check(device=FakeDevice(answers=self.answers(**{STORAGE: "df: not found"})))
            self.assertEqual(self.states(odd)["storage"], "warning")
        with self.subTest("a df in 512-byte blocks is not read as 1K blocks"):
            blocks = "Filesystem 512-blocks Used Available Use%% Mounted on\n/dev/x 459000000 1000 %d 1%% /data\n" % 167523380
            small = self.check(device=FakeDevice(answers=self.answers(**{STORAGE: blocks})))
            self.assertEqual(self.states(small)["storage"], "warning")
            self.assertIn("cannot be read", self.by_id(small)["storage"]["detail"])

    def test_codesoul_missing_is_a_warning_never_a_failure(self):
        result = self.check(which=lambda name: None)
        codesoul = self.by_id(result)["codesoul"]
        self.assertEqual(codesoul["state"], "warning")
        self.assertIn("Codesoul", codesoul["title"])
        self.assertIs(result["ok"], True)
        self.assertEqual([state for entry, state in self.states(result).items() if state != "ok"], ["warning"])
        found = self.check(which=lambda name: "/opt/bin/codesoul" if name == "codesoul" else None)
        self.assertEqual(self.states(found)["codesoul"], "ok")
        self.assertIn("/opt/bin/codesoul", self.by_id(found)["codesoul"]["detail"])

    def test_doctor_never_changes_the_device(self):
        self.leftover_journal()
        DeviceLock(SERIAL, "run-other", self.lock_folder).acquire()
        journal = (self.journal_folder / (SERIAL + ".json")).read_bytes()
        lock = (self.lock_folder / (SERIAL + ".lock")).read_bytes()
        self.check()
        self.assertEqual([c for c in self.device.log if CHANGING.match(c)], [])
        reads = re.compile(
            r"^(getprop|wm size|wm density|dumpsys (battery|package \S+)|pm list (packages|features)|cmd package query-activities .*|"
            r"ps -A -o PID,RSS,NAME|logcat -d -t \d+|df /data/local/tmp|dumpsys activity activities .*)$")
        self.assertEqual([c for c in self.device.log if not reads.match(c)], [])
        self.assertEqual((self.journal_folder / (SERIAL + ".json")).read_bytes(), journal)
        self.assertEqual((self.lock_folder / (SERIAL + ".lock")).read_bytes(), lock)
        self.assertEqual(self.device.settings["system font_scale"], "1.5")


def prepare_launch(device):
    """The launch command the app facts of this device give."""
    return device_module.read_app(device, PACKAGE, None).launch_command


if __name__ == "__main__":
    unittest.main()
