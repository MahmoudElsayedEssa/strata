import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from strata import backend, device as device_module, prepare
from strata.adb import AdbNotFound, DeviceTimeout
from strata.stressors import STRESSORS
from strata.errors import NotRestored, Refused
from strata.logline import CLOCK_COMMAND, parse
from strata.journal import STOP_MONKEY, Entry, Journal
from strata.lock import DeviceLock
from tests.fakes import FakeDevice, inline
from tests.test_device import fixture, phone_answers

FIXTURES = Path(__file__).parent / "fixtures"
ADB_LISTS = FIXTURES / "adb"
PREPARED = FIXTURES / "device" / "written" / "prepare"
SAMPLE = FIXTURES / "profiles" / "sample"
SERIAL = "rwjjs4emin5pqsuk"
PACKAGE = "com.etisalat"
ADB = "/sdk/platform-tools/adb"
SEP = "---strata---"
CLOCK_NOW = "12-16 17:08:48.123456789"
PS = "ps -A -o PID,RSS,NAME"
APP_PID = 4242
OTHER_PID = 999
PROFILE = {
    "schema": "strata/1",
    "name": "shop",
    "packages": [PACKAGE],
    "hosts": {"production": ["mab.etisalat.com.eg"], "test": ["stg.etisalat.eg"], "neutral": ["cdn.example.test"]},
    "open": {"entry_activity": ".SplashActivity", "deeplink_template": "https://example.test/?screen={id}"},
    "no_capture_screens": ["PinEntryActivity"],
}


def listing(name):
    return (ADB_LISTS / name).read_text(encoding="utf-8")


def environment_text():
    return (PREPARED / "env.txt").read_text(encoding="utf-8").strip()


def log_line(second, pid, message, tag="okhttp.OkHttpClient"):
    return "12-16 17:08:%02d.000 %5d %5d I %s: %s" % (second, pid, pid, tag, message)


def request(url):
    return "--> GET %s http/1.1" % url


class FakeRun:
    """`subprocess.run` for the adb command: answers from a table, records every call."""

    def __init__(self, listing_text=None, events=None, fail=None, start_fails=None):
        self.calls = []
        self.start_fails = start_fails
        self.events = events if events is not None else []
        self.listing = listing_text if listing_text is not None else listing("devices-one.txt")
        self.fail = fail

    def __call__(self, args, **options):
        self.calls.append((list(args), options))
        if self.fail:
            raise self.fail
        self.events.append("adb " + " ".join(args[1:]))
        if self.start_fails and args[1:2] == ["start-server"]:
            return SimpleNamespace(stdout=b"", stderr=self.start_fails.encode("utf-8"), returncode=1)
        text = self.listing if args[1:2] == ["devices"] else ""
        return SimpleNamespace(stdout=text.encode("utf-8"), stderr=b"", returncode=0)


class Clock:
    """A clock that only moves when something sleeps: no real waiting in tests."""

    def __init__(self):
        self.now = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class PrepareTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.profile_folder = self.tmp / "profile"
        self.profile_folder.mkdir()
        (self.profile_folder / "profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        shutil.copy(SAMPLE / "catalogue.json", self.profile_folder / "catalogue.json")
        self.journal_folder = self.tmp / "journal"
        self.lock_folder = self.tmp / "locks"
        self.consent_folder = self.tmp / "consent"
        self.events = []
        self.device = FakeDevice(answers=self.answers())

    def answers(self, **changes):
        answers = phone_answers()
        answers[prepare.ENV_COMMAND] = environment_text()
        answers.update(changes)
        return answers

    def open(self, device=None, run=None, listing_text=None, **options):
        device = device or self.device
        run = run or FakeRun(listing_text, self.events)
        made = []

        def make_device(path, serial):
            made.append((path, serial))
            self.events.append("device made")
            return device

        options.setdefault("adb_path", ADB)
        options.setdefault("journal_folder", self.journal_folder)
        return prepare.open_device(str(self.profile_folder), run=run, make_device=make_device, **options)

    def started(self, **options):
        """A Prepared whose device is the serial's one, with the launch command answered."""
        prepared = self.open(**options)
        self.device.answers[prepared.app.launch_command] = "Status: ok"
        return prepared

    def leftover_journal(self):
        """A journal file an earlier run left behind: a font scale of 1.5 over an original 1.0."""
        self.device.settings["system font_scale"] = "1.0"
        journal = Journal(self.device, SERIAL, self.journal_folder)
        journal.change("font", read="settings get system font_scale", apply="settings put system font_scale 1.5",
                       restore="settings put system font_scale {original}")
        self.device.log.clear()
        return journal

    # -- opening the device ---------------------------------------------------------------------

    def test_the_adb_server_is_started_before_the_device_is_read(self):
        run = FakeRun(events=self.events)
        self.open(run=run)
        self.assertEqual(run.calls[0][0], [ADB, "start-server"])
        self.assertEqual(self.events[0], "adb start-server")
        self.assertLess(self.events.index("adb start-server"), self.events.index("device made"))
        self.assertEqual(self.device.log[0], "getprop")  # nothing is read from the device before it was made

    def test_missing_adb_no_device_and_several_devices_are_refusals(self):
        with mock.patch("strata.prepare.adb.find_adb", side_effect=AdbNotFound("adb was not found. PATH")):
            with self.assertRaises(Refused) as caught:
                self.open(adb_path=None)
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertIn("adb was not found", str(caught.exception))
        for name, wanted in (("devices-unusable.txt", "No device is connected"), ("devices-two.txt", "2 devices are connected")):
            with self.subTest(name):
                with self.assertRaises(Refused) as caught:
                    self.open(listing_text=listing(name))
                self.assertEqual(caught.exception.exit_code, 2)
                self.assertIn(wanted, str(caught.exception))
        with self.subTest("a named device that is not ready"):
            with self.assertRaises(Refused) as caught:
                self.open(listing_text=listing("devices-one.txt"), serial="emulator-5554")
            self.assertIn("emulator-5554", str(caught.exception))
        with self.subTest("adb gives no answer"):
            with self.assertRaises(Refused) as caught:
                self.open(run=FakeRun(fail=subprocess.TimeoutExpired("adb", 30)))
            self.assertEqual(caught.exception.exit_code, 2)
            self.assertIn("adb", str(caught.exception))

    def test_a_device_that_stops_answering_while_it_is_read_is_a_refusal(self):
        for name, command in (("facts", "getprop"), ("packages", "pm list packages"),
                              ("app", "dumpsys package " + PACKAGE)):
            with self.subTest(name):
                device = FakeDevice(answers=self.answers())
                device.on(command, lambda: (_ for _ in ()).throw(DeviceTimeout("no answer to " + command)))
                with self.assertRaises(Refused) as caught:
                    self.open(device=device)
                self.assertEqual(caught.exception.exit_code, 2)
                self.assertIn("no answer", str(caught.exception))

    def test_adb_that_cannot_start_its_server_is_refused_with_what_it_said(self):
        with self.assertRaises(Refused) as caught:
            self.open(run=FakeRun(start_fails="error: cannot bind port 5037\nmore"))
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertIn("start-server", str(caught.exception))
        self.assertIn("cannot bind port 5037", str(caught.exception))

    def test_opening_the_device_changes_nothing_on_it(self):
        prepared = self.open()
        self.assertEqual((prepared.serial, prepared.adb_path), (SERIAL, ADB))
        self.assertEqual((prepared.app.package, prepared.facts.api), (PACKAGE, 37))
        self.assertEqual(prepared.profile["name"], "shop")
        self.assertTrue(prepared.catalogue)
        self.assertEqual(prepared.policy.no_capture_screens, ["PinEntryActivity"])
        self.assertIs(prepared.device, self.device)
        self.assertIsInstance(prepared.journal, Journal)
        self.assertEqual(prepared.journal.pending(), [])
        reads = ["getprop", "wm size", "wm density", "dumpsys battery", "pm list features", "pm list packages",
                 "dumpsys package " + PACKAGE, device_module.LAUNCHER_QUERY.format(PACKAGE), prepare.ENV_COMMAND]
        self.assertEqual(self.device.log, reads)  # an allowlist: exactly the reads, nothing else is sent
        self.assertFalse(self.journal_folder.exists())

    def test_a_build_that_is_not_debuggable_is_refused(self):
        release = fixture("dumpsys-package-com.etisalat.txt").replace("pkgFlags=[ DEBUGGABLE HAS_CODE", "pkgFlags=[ HAS_CODE")
        device = FakeDevice(answers=self.answers(**{"dumpsys package com.etisalat": release}))
        with self.assertRaises(Refused) as caught:
            self.open(device=device)
        self.assertIn("debuggable", str(caught.exception).lower())
        self.assertEqual(caught.exception.exit_code, 2)

    def test_the_environment_is_read_in_one_call(self):
        device = FakeDevice(answers={prepare.ENV_COMMAND: environment_text()})
        environment = prepare.read_environment(device)
        self.assertEqual(device.log, [prepare.ENV_COMMAND])
        self.assertEqual(environment, {"rotation": 90, "fontScale": 1.15, "darkMode": "auto", "language": "en-US",
                                       "navigation": "gestures", "deviceTime": "2026-12-16T17:08:48"})
        unreadable = "\n".join(["null", SEP, "Night mode: custom", SEP, "", SEP, "null", SEP, "", SEP, "not a date"])
        nothing = prepare.read_environment(FakeDevice(answers={prepare.ENV_COMMAND: unreadable}))
        self.assertEqual(nothing, {key: None for key in environment})
        silent = FakeDevice()
        silent.on(prepare.ENV_COMMAND, lambda: (_ for _ in ()).throw(DeviceTimeout("no answer")))
        self.assertEqual(prepare.read_environment(silent), nothing)
        for text, rotation in (("mCurrentRotation=ROTATION_270", 270), ("mCurrentRotation=1", 90), ("mCurrentRotation=ROTATION_0", 0)):
            with self.subTest(text):
                parts = environment_text().split(SEP)
                parts[4] = "\n" + text + "\n"
                one = prepare.read_environment(FakeDevice(answers={prepare.ENV_COMMAND: SEP.join(parts)}))
                self.assertEqual(one["rotation"], rotation)
        for word, kind in (("0", "3-button"), ("1", "2-button"), ("2", "gestures")):
            with self.subTest(word):
                parts = environment_text().split(SEP)
                parts[3] = "\n" + word + "\n"
                one = prepare.read_environment(FakeDevice(answers={prepare.ENV_COMMAND: SEP.join(parts)}))
                self.assertEqual(one["navigation"], kind)

    def test_connected_only_for_this_serial_in_state_device(self):
        states = {
            "ready": (listing("devices-one.txt"), True),
            "offline": ("List of devices attached\n%s\toffline transport_id:7\n" % SERIAL, False),
            "unauthorized": (listing("devices-unusable.txt"), False),
            "absent": ("List of devices attached\nemulator-5554\tdevice transport_id:9\n", False),
        }
        for name, (text, wanted) in states.items():
            with self.subTest(name):
                self.assertIs(prepare.connected(ADB, SERIAL, FakeRun(text)), wanted)
        with self.subTest("adb timeout"):
            self.assertIs(prepare.connected(ADB, SERIAL, FakeRun(fail=subprocess.TimeoutExpired("adb", 30))), False)

    # -- the lock, leftovers, consent -----------------------------------------------------------

    def test_the_lock_is_taken_before_leftovers_are_restored(self):
        self.leftover_journal()
        before = (self.journal_folder / (SERIAL + ".json")).read_bytes()
        prepared = self.open()
        DeviceLock(SERIAL, "run-other", self.lock_folder, alive=lambda pid: True).acquire()
        with self.assertRaises(Refused) as caught:
            prepare.take_device(prepared, "run-mine", self.lock_folder, alive=lambda pid: True)
        self.assertIn("run-other", str(caught.exception))
        self.assertEqual((self.journal_folder / (SERIAL + ".json")).read_bytes(), before)
        self.assertNotIn(STOP_MONKEY, self.device.log)
        self.assertEqual(self.device.settings["system font_scale"], "1.5")

    def test_leftover_changes_are_put_back_before_the_run(self):
        self.leftover_journal()
        prepared = self.open()
        self.device.log.clear()
        held = prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertIsInstance(held, DeviceLock)
        self.assertTrue(held.held)
        self.assertEqual(self.device.log[0], STOP_MONKEY)
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertFalse((self.journal_folder / (SERIAL + ".json")).exists())

    def test_a_phone_that_an_earlier_run_had_left_changed_is_described_as_it_is_now(self):
        """The facts go into the manifest, and a density that was a leftover must never be what is put back at the end."""
        self.leftover_journal()
        self.device.answers["wm density"] = "Physical density: 480\nOverride density: 240"
        prepared = self.open()
        self.assertEqual(prepared.facts.density_override, 240)
        self.device.answers["wm density"] = "Physical density: 480"  # as the restore leaves it
        prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertIsNone(prepared.facts.density_override)

    def test_a_device_that_is_refused_is_closed(self):
        """The page asks again after each change of its form: an open shell each time would pile up."""
        for name, answers, trouble in (("no such app", {"pm path com.none": ""}, Refused), ("odd", {}, ZeroDivisionError)):
            closed = []
            device = FakeDevice(answers=dict(self.device.answers, **answers))
            device.close = lambda: closed.append(1)
            with self.subTest(name), mock.patch.object(prepare.device_module, "read_app", side_effect=trouble("no")), self.assertRaises(trouble):
                self.open(device=device)
            self.assertEqual(closed, [1])

    def test_entries_written_while_waiting_for_the_lock_are_restored_not_lost(self):
        # run A holds the lock with E1, then journals E2 and dies; B loaded [E1] before it got the lock
        self.leftover_journal()
        prepared = self.open()
        self.assertEqual([e.key for e in prepared.journal.pending()], ["font"])
        other = FakeDevice({"system font_scale": "1.5", "global wifi_on": "0"})
        self.device.settings.update({"system font_scale": "1.5", "global wifi_on": "0"})
        real_acquire = DeviceLock.acquire

        def acquire(lock):
            held = real_acquire(lock)
            writer = Journal(other, SERIAL, self.journal_folder)  # run A journals E2 before it dies
            writer.entries.append(Entry("wifi", "settings get global wifi_on",
                                        "settings put global wifi_on {original}", "1"))
            writer.save()
            return held

        with mock.patch.object(DeviceLock, "acquire", acquire):
            held = prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertTrue(held.held)
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertEqual(self.device.settings["global wifi_on"], "1")
        self.assertFalse((self.journal_folder / (SERIAL + ".json")).exists())

    def test_a_corrupt_journal_found_after_the_lock_refuses_naming_the_file_and_frees_the_lock(self):
        prepared = self.open()
        path = self.journal_folder / (SERIAL + ".json")
        self.journal_folder.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(Refused) as caught:
            prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertIn(str(path), str(caught.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")
        self.assertEqual(list(self.lock_folder.glob("*.lock")), [])

    def test_leftovers_that_stay_refuse_with_exit_4_and_free_the_lock(self):
        self.leftover_journal()
        prepared = self.open()
        self.device.refuse.add("system font_scale")
        with self.assertRaises(NotRestored) as caught:
            prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertEqual(caught.exception.exit_code, 4)
        self.assertIsInstance(caught.exception, Refused)
        self.assertIn("entries not put back: font", str(caught.exception))
        self.assertIn("strata restore", str(caught.exception))
        self.assertEqual(list(self.lock_folder.glob("*.lock")), [])  # the lock was let go
        DeviceLock(SERIAL, "run-next", self.lock_folder).acquire()  # and the next run may take it

    def test_a_device_that_stops_answering_during_restore_is_not_restored_and_frees_the_lock(self):
        self.leftover_journal()
        prepared = self.open()
        self.device.on(STOP_MONKEY, lambda: (_ for _ in ()).throw(DeviceTimeout("no answer")))
        with self.assertRaises(NotRestored) as caught:
            prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertEqual(caught.exception.exit_code, 4)
        self.assertIn("font", str(caught.exception))
        self.assertIn("strata restore", str(caught.exception))
        self.assertEqual(list(self.lock_folder.glob("*.lock")), [])
        self.assertEqual([entry.key for entry in prepared.journal.pending()], ["font"])  # still pending for `strata restore`

    def test_take_device_names_the_entries_not_put_back(self):
        self.leftover_journal()
        prepared = self.open()
        self.device.on(STOP_MONKEY, lambda: (_ for _ in ()).throw(DeviceTimeout("no answer")))
        with self.assertRaises(NotRestored) as caught:
            prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertIn("entries not put back: font", str(caught.exception))
        self.assertNotIn("still in the journal", str(caught.exception))
        self.assertNotIn("still to put back", str(caught.exception))

    def test_adb_start_server_errors_are_redacted(self):
        with self.assertRaises(Refused) as caught:
            self.open(run=FakeRun(start_fails="error: token=abc123def"))
        self.assertNotIn("abc123def", str(caught.exception))
        self.assertIn("start-server", str(caught.exception))

    def test_a_journal_save_that_fails_during_restore_comes_out_as_refused_and_frees_the_lock(self):
        self.leftover_journal()
        prepared = self.open()
        with mock.patch.object(Journal, "save", side_effect=OSError("disk full")):
            with self.assertRaises(Refused) as caught:
                prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertNotIsInstance(caught.exception, OSError)
        self.assertEqual(list(self.lock_folder.glob("*.lock")), [])

    def test_a_failed_journal_save_names_exactly_the_entry_that_did_not_go_back(self):
        journal = self.leftover_journal()
        journal.change("wifi", read="settings get global wifi_on", apply="settings put global wifi_on 0",
                       restore="settings put global wifi_on {original}")
        prepared = self.open()
        self.device.refuse.add("global wifi_on")
        with mock.patch.object(Journal, "save", side_effect=OSError("disk full")):
            with self.assertRaises(NotRestored) as caught:
                prepare.take_device(prepared, "run-mine", self.lock_folder)
        self.assertEqual(caught.exception.exit_code, 4)
        self.assertIn("not put back: wifi", str(caught.exception))
        self.assertNotIn("font", str(caught.exception))
        self.assertNotIn("was put back", str(caught.exception))
        self.assertEqual(list(self.lock_folder.glob("*.lock")), [])

    def test_the_lock_is_freed_when_restore_fails_for_any_other_reason(self):
        for error in (RuntimeError("boom"), KeyboardInterrupt()):
            with self.subTest(type(error).__name__):
                self.leftover_journal()
                prepared = self.open()
                self.device.before.clear()
                self.device.on(STOP_MONKEY, lambda error=error: (_ for _ in ()).throw(error))
                with self.assertRaises(type(error)):
                    prepare.take_device(prepared, "run-mine", self.lock_folder)
                self.assertEqual(list(self.lock_folder.glob("*.lock")), [])

    def test_a_lock_folder_that_cannot_be_written_is_a_refusal_naming_it(self):
        prepared = self.open()
        blocker = self.tmp / "not-a-folder"
        blocker.write_text("x", encoding="utf-8")
        folder = blocker / "locks"
        with self.assertRaises(Refused) as caught:
            prepare.take_device(prepared, "run-mine", folder)
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertIn(str(folder), str(caught.exception))

    def test_setting_keys_name_only_the_stressors_the_plan_can_use(self):
        def test(**chances):
            return {"id": "t1", "recipe": {"name": "r", "stressors": chances}}

        tests = [test(rotation=0.5, dark_mode=0, process_death=0.3), test(font_size=1.0, offline=0.2)]
        self.assertEqual(prepare.setting_keys(tests, {"offline"}), ["auto-rotate and rotation", "font scale", "screen timeout"])
        self.assertEqual(prepare.setting_keys([test()], set()), ["screen timeout"])
        self.assertEqual(prepare.setting_keys([test(permission_revoke=1, large_screen=0.1)], set()),
                         ["app permissions", "screen size and density", "screen timeout"])
        self.assertEqual(prepare.setting_keys([test(dont_keep_activities=1)], set()), ["don't keep activities", "screen timeout"])

    def test_setting_keys_skip_a_chance_that_is_not_a_number(self):
        stressors = {name: True for name in STRESSORS}
        tests = [{"id": "t1", "recipe": {"name": "r", "stressors": stressors}}]
        self.assertEqual(prepare.setting_keys(tests, set()), ["screen timeout"])
        for bad in ("1", float("nan"), 10 ** 400, None, 0, -1):
            with self.subTest(chance=repr(bad)):
                tests = [{"id": "t1", "recipe": {"name": "r", "stressors": {"rotation": bad}}}]
                self.assertEqual(prepare.setting_keys(tests, set()), ["screen timeout"])

    def test_the_consent_question_is_never_asked_under_json_or_without_a_terminal(self):
        prepared = self.open()
        self.assertFalse(prepared.facts.emulator)
        tests = [{"id": "t1", "recipe": {"name": "r", "stressors": {"rotation": 0.5}}}]
        asked = []
        for json_mode, interactive in ((True, True), (False, False), (True, False)):
            with self.subTest(json=json_mode, terminal=interactive):
                with self.assertRaises(Refused) as caught:
                    prepare.ask_consent(prepared, tests, False, interactive, json_mode,
                                        ask=lambda question: asked.append(question) or "y", folder=self.consent_folder)
                self.assertEqual(caught.exception.exit_code, 2)
                self.assertIn("--yes", str(caught.exception))
        self.assertEqual(asked, [])
        self.assertFalse(self.consent_folder.exists())
        prepare.ask_consent(prepared, tests, True, False, True, folder=self.consent_folder)  # --yes goes ahead, remembers nothing
        self.assertFalse(self.consent_folder.exists())
        prepare.ask_consent(prepared, tests, False, True, False, ask=lambda question: asked.append(question) or "y",
                            folder=self.consent_folder)  # a person at a terminal is asked once
        self.assertEqual(len(asked), 1)
        self.assertIn("auto-rotate and rotation", asked[0])

    # -- the backend ----------------------------------------------------------------------------

    def cold(self, lines, wait_s=prepare.COLD_START_S, answers=None):
        """A cold start on a device whose app is process APP_PID; returns (prepared, result, clock)."""
        self.device.streams = [list(lines)]
        self.device.answers.update({CLOCK_COMMAND: CLOCK_NOW, PS: "PID RSS NAME\n%d 1000 %s" % (APP_PID, PACKAGE)})
        self.device.answers.update(answers or {})
        prepared = self.started()
        clock = Clock()
        result = prepare.cold_start(prepared, clock.clock, clock.sleep, inline, wait_s=wait_s)
        return prepared, result, clock

    def test_cold_start_decides_test_from_the_apps_own_lines(self):
        lines = [
            log_line(50, APP_PID, request("https://stg.etisalat.eg/api/profile")),
            log_line(50, APP_PID, request("https://stg.etisalat.eg/api/offers")),
            log_line(50, APP_PID, request("https://cdn.example.test/logo.png")),
            log_line(51, OTHER_PID, request("https://mab.etisalat.com.eg/other/app/call")),  # another app's call
        ]
        _, result, _ = self.cold(lines)
        self.assertEqual(result.backend.cls, "test")
        self.assertEqual(result.calls, {"stg.etisalat.eg": 2, "cdn.example.test": 1})
        self.assertEqual(sorted(host for host, _ in result.backend.evidence), ["cdn.example.test", "stg.etisalat.eg"])
        self.assertEqual(result.log_time, parse(lines[-1]).time)  # the observer reads the log on from here
        self.assertRegex(result.decided_at, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")

    def test_cold_start_stops_waiting_at_a_production_host(self):
        lines = [log_line(50, APP_PID, request("https://stg.etisalat.eg/a")),
                 log_line(51, APP_PID, request("https://mab.etisalat.com.eg/rest/account"))]
        _, result, clock = self.cold(lines)
        self.assertEqual(result.backend.cls, "production")
        self.assertLess(clock.now, prepare.COLD_START_S)
        self.assertEqual(result.calls["mab.etisalat.com.eg"], 1)

    def test_cold_start_does_not_read_a_non_http_tag_line_as_a_test_call(self):
        lines = [log_line(50, APP_PID, "--> GET https://stg.etisalat.eg/track", tag="Analytics")]
        _, result, _ = self.cold(lines)
        self.assertEqual(result.backend.cls, "unknown")
        self.assertEqual(result.backend.hosts_by_kind["test"], [])

    def test_cold_start_stops_at_a_production_host_from_any_tag(self):
        lines = [log_line(50, APP_PID, request("https://stg.etisalat.eg/a")),
                 log_line(51, APP_PID, "--> GET https://mab.etisalat.com.eg/x", tag="Network")]
        _, result, clock = self.cold(lines)
        self.assertEqual(result.backend.cls, "production")
        self.assertLess(clock.now, prepare.COLD_START_S)

    def test_passive_backend_does_not_read_a_non_http_tag_line_as_a_test_call(self):
        recent = log_line(50, APP_PID, "--> GET https://stg.etisalat.eg/track", tag="Analytics")
        self.device.answers.update({"logcat -d -t 2000": recent, PS: "PID RSS NAME\n%d 1000 %s" % (APP_PID, PACKAGE)})
        result = prepare.passive_backend(self.open())
        self.assertEqual(result.backend.cls, "unknown")

    def test_passive_backend_sees_a_production_host_from_any_tag(self):
        recent = "\n".join([log_line(50, APP_PID, request("https://stg.etisalat.eg/a")),
                            log_line(51, APP_PID, "--> GET https://mab.etisalat.com.eg/x", tag="Network")])
        self.device.answers.update({"logcat -d -t 2000": recent, PS: "PID RSS NAME\n%d 1000 %s" % (APP_PID, PACKAGE)})
        result = prepare.passive_backend(self.open())
        self.assertEqual(result.backend.cls, "production")

    def test_a_dry_run_guess_keeps_the_any_tag_sentence(self):
        recent = "\n".join([log_line(50, APP_PID, request("https://stg.etisalat.eg/a")),
                            log_line(51, APP_PID, "--> GET https://mab.etisalat.com.eg/x", tag="Analytics")])
        self.device.answers.update({"logcat -d -t 2000": recent, PS: "PID RSS NAME\n%d 1000 %s" % (APP_PID, PACKAGE)})
        result = prepare.passive_backend(self.open())
        self.assertEqual(result.backend.cls, "production")
        self.assertEqual(result.backend.note, prepare.PASSIVE_NOTE + "." + backend.ANY_TAG_NOTE)
        self.assertIn("a production or unlisted host was seen", result.backend.note.lower())
        with self.subTest("without such a line the note is the passive note alone"):
            recent = log_line(50, APP_PID, request("https://stg.etisalat.eg/a"))
            self.device.answers.update({"logcat -d -t 2000": recent})
            result = prepare.passive_backend(self.open())
            self.assertEqual(result.backend.note, prepare.PASSIVE_NOTE)

    def test_cold_start_ends_when_the_class_is_clear_and_the_app_is_quiet(self):
        for host, cls, whole in (("stg.etisalat.eg", "test", False), ("api.dev.example.org", "unknown", False), ("cdn.example.test", "unknown", True)):
            _, result, clock = self.cold([log_line(50, APP_PID, request("https://%s/a" % host))])
            with self.subTest(host):
                self.assertEqual(result.backend.cls, cls)
                # a host that is not in the profile will not become a test host; after a neutral one a test host may still come
                self.assertEqual(clock.now >= prepare.COLD_START_S, whole)
                self.assertGreaterEqual(clock.now, prepare.QUIET_S)

    def test_cold_start_with_no_calls_is_unknown(self):
        prepared, result, clock = self.cold([log_line(50, APP_PID, "onCreate", tag="MainActivity")])
        self.assertEqual(result.backend.cls, "unknown")
        self.assertEqual(result.calls, {})
        self.assertGreaterEqual(clock.now, prepare.COLD_START_S)  # waited the whole time, a second at a time
        self.assertIn("No calls were seen", result.backend.note)

    def test_cold_start_device_timeout_is_unknown_not_a_crash(self):
        def silent():
            raise DeviceTimeout("No answer from the device within 30 s: " + PS)

        self.device.on(PS, silent)
        _, result, _ = self.cold([log_line(50, APP_PID, request("https://stg.etisalat.eg/a"))])
        self.assertEqual(result.backend.cls, "unknown")
        self.assertIn("No answer from the device", result.backend.note)
        with self.subTest("an unreadable device clock closes the question without a log stream"):
            self.device.before.clear()
            self.device.log.clear()
            device = FakeDevice(answers=self.answers(**{CLOCK_COMMAND: "", PS: ""}))
            self.device = device
            prepared = self.started()
            clock = Clock()
            result = prepare.cold_start(prepared, clock.clock, clock.sleep, inline)
            self.assertEqual(result.backend.cls, "unknown")
            self.assertIn("device clock could not be read", result.backend.note)
            self.assertFalse([c for c in device.log if c.startswith("stream ")])

    def test_cold_start_force_stops_then_starts_the_log_then_launches(self):
        prepared, _, _ = self.cold([])
        log = self.device.log
        launch = log.index(prepared.app.launch_command)
        stream = next(i for i, c in enumerate(log) if c.startswith("stream logcat"))
        self.assertLess(log.index("am force-stop " + PACKAGE), log.index(CLOCK_COMMAND))
        self.assertLess(log.index(CLOCK_COMMAND), stream)
        self.assertLess(stream, launch)
        self.assertLess(launch, log.index(PS))  # the app's processes are read after it started
        self.assertIn("-T '12-16 17:08:48.123'", log[stream])

    def test_passive_backend_reads_recent_lines_without_launching(self):
        recent = "\n".join([log_line(50, APP_PID, request("https://stg.etisalat.eg/a")),
                            log_line(51, OTHER_PID, request("https://mab.etisalat.com.eg/other"))])
        self.device.answers.update({"logcat -d -t 2000": recent, PS: "PID RSS NAME\n%d 1000 %s" % (APP_PID, PACKAGE)})
        prepared = self.open()
        self.device.log.clear()
        result = prepare.passive_backend(prepared)
        self.assertEqual(result.backend.cls, "test")
        self.assertEqual(result.calls, {"stg.etisalat.eg": 1})
        self.assertIn("a run decides at its cold start", result.backend.note)
        self.assertEqual(sorted(self.device.log), sorted(["logcat -d -t 2000", PS]))
        self.assertFalse([c for c in self.device.log if c.startswith(("am ", "stream "))])


class AdbCommandTest(unittest.TestCase):
    def test_adb_command_runs_the_binary_and_gives_text(self):
        run = FakeRun(listing("devices-one.txt"))
        self.assertIn(SERIAL, prepare.adb_command(ADB, ["devices", "-l"], run=run, timeout=5))
        args, options = run.calls[0]
        self.assertEqual(args, [ADB, "devices", "-l"])
        self.assertEqual(options["timeout"], 5)

    def test_an_adb_that_does_not_answer_is_a_device_timeout(self):
        with self.assertRaises(DeviceTimeout):
            prepare.adb_command(ADB, ["devices"], run=FakeRun(fail=subprocess.TimeoutExpired("adb", 30)))


if __name__ == "__main__":
    unittest.main()
