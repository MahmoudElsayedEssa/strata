import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from strata.adb import DeviceTimeout
from strata.device import AppFacts, DeviceFacts
from strata.journal import Journal
from strata.screens import FRONT_COMMAND
from strata.stressors import STRESSORS
from strata.stress_app import SETTLE_S
from tests.fakes import FakeDevice

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written" / "stress-app"
PACKAGE = "com.etisalat"
LAUNCH = "am start -W -n com.etisalat/.view.MainActivity"
BACK = f"am start -W -n {PACKAGE}/.view.SplashActivity -d x"  # what the test that runs says brings the app back
HOME = "input keyevent KEYCODE_HOME"
PIDOF = f"pidof {PACKAGE}"
PERMISSIONS = f"dumpsys package {PACKAGE}"
CAMERA = "android.permission.CAMERA"
CAMERA_READ = f"dumpsys package {PACKAGE} | grep -m1 '{CAMERA}: granted'"
NETWORK = "dumpsys connectivity | grep -m1 -E 'Active default network'"
FINISH = "settings global always_finish_activities"


def fixture(name):
    return (WRITTEN / name).read_text(encoding="utf-8")


def front(activity, package=PACKAGE):
    return f"  mResumedActivity: ActivityRecord{{abc u0 {package}/{activity} t12}}"


def answer_in_turn(device, command, answers):
    """The device answers `command` with each of `answers` in turn, the last one for good."""
    queue = list(answers)

    def action():
        device.answers[command] = queue.pop(0) if len(queue) > 1 else queue[0]

    device.on(command, action)


class StressAppTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.device = FakeDevice(settings={"global wifi_on": "1", "global mobile_data": "1", "global always_finish_activities": "0"})
        self.sleeps = []
        self.facts = DeviceFacts(serial="s1", api=34, emulator=False, network_adb=False, telephony=True)
        self.session = SimpleNamespace(
            device=self.device, journal=Journal(self.device, "s1", Path(tmp.name)),
            app=AppFacts(PACKAGE, "88.8.8", 888, True, f"{PACKAGE}/.view.MainActivity"),
            facts=self.facts, sleep=self.sleeps.append, back=BACK)

    def apply(self, name, values=None):
        stressor = STRESSORS[name]
        return stressor["apply"](self.session, values if values is not None else stressor["pick"](random.Random(1), self.facts))

    def test_process_death_goes_home_kills_and_comes_back_as_it_was_left(self):
        self.device.answers[FRONT_COMMAND] = front(".view.PlanActivity")
        answer_in_turn(self.device, PIDOF, ["4242", "", "5151"])
        result = self.apply("process_death")
        self.assertEqual(self.device.log, [FRONT_COMMAND, HOME, PIDOF, f"am kill {PACKAGE}", PIDOF, BACK, FRONT_COMMAND, PIDOF])
        self.assertEqual((result["effect"], result["killed"], result["reopen"]), ("applied", True, False))
        self.assertIn("am kill", result["detail"])
        self.assertEqual(result["name"], "process_death")
        self.assertIn(SETTLE_S, self.sleeps)

    def test_process_death_uses_run_as_kill_when_am_kill_had_no_effect(self):
        answer_in_turn(self.device, PIDOF, ["4242", "4242", "", "5151"])
        result = self.apply("process_death")
        self.assertEqual(self.device.log, [FRONT_COMMAND, HOME, PIDOF, f"am kill {PACKAGE}", PIDOF, f"run-as {PACKAGE} kill -9 4242",
                                           PIDOF, BACK, FRONT_COMMAND, PIDOF])
        self.assertEqual((result["effect"], result["killed"]), ("applied", True))
        self.assertIn("run-as kill", result["detail"])

    def test_process_that_cannot_be_killed_is_no_effect(self):
        self.device.answers[PIDOF] = "4242"
        result = self.apply("process_death")
        self.assertEqual((result["effect"], result["killed"], result["reopen"]), ("no-effect", False, False))
        self.assertEqual(self.device.log[-3:], [BACK, FRONT_COMMAND, PIDOF])

    def test_background_goes_home_waits_and_returns(self):
        self.device.answers[FRONT_COMMAND] = front(".view.MainActivity")
        result = self.apply("background")
        self.assertEqual(self.device.log, [FRONT_COMMAND, HOME, BACK, FRONT_COMMAND])
        self.assertIn(5, self.sleeps)
        self.assertEqual((result["effect"], result["values"]), ("applied", {"waitS": 5}))
        self.assertIs(result["reopen"], False)

    def test_an_app_that_comes_back_on_another_screen_is_said_and_the_screen_is_opened_again(self):
        for name in ("background", "process_death"):
            with self.subTest(name):
                answer_in_turn(self.device, PIDOF, ["4242", "", "5151"])
                answer_in_turn(self.device, FRONT_COMMAND, [front(".view.PlanActivity"), front(".view.MainActivity")])
                result = self.apply(name)
                self.assertEqual((result["effect"], result["reopen"]), ("applied", True))
                self.assertIn("it was on com.etisalat.view.PlanActivity and came back on com.etisalat.view.MainActivity", result["detail"])

    def test_process_death_waits_for_an_app_that_starts_slowly(self):
        self.device.answers[FRONT_COMMAND] = front(".view.PlanActivity")
        answer_in_turn(self.device, PIDOF, ["4242", "", "", "", "5151"])
        result = self.apply("process_death")
        self.assertEqual((result["effect"], result["reopen"]), ("applied", False))

    def test_the_app_is_started_when_no_test_says_how_it_comes_back(self):
        self.session.back = None
        self.apply("background")
        self.assertIn(LAUNCH, self.device.log)

    def test_background_with_another_app_in_front_is_failed(self):
        self.device.answers[FRONT_COMMAND] = "  mResumedActivity: ActivityRecord{abc u0 com.android.launcher/.Home t3}"
        self.assertEqual(self.apply("background")["effect"], "failed")

    def test_background_decides_by_the_package_that_owns_the_front_activity(self):
        self.session.app = AppFacts("com.etisalat_testing", "88.8.8", 888, True, "com.etisalat_testing/com.etisalat.view.MainActivity")
        self.device.answers[FRONT_COMMAND] = front("com.etisalat.view.MainActivity", "com.etisalat_testing")
        result = self.apply("background")
        self.assertEqual(result["effect"], "applied")
        self.assertIn("com.etisalat.view.MainActivity", result["detail"])

    def test_background_with_another_app_whose_name_starts_like_this_one_is_failed(self):
        self.device.answers[FRONT_COMMAND] = front(".view.MainActivity", "com.etisalat.other")
        self.assertEqual(self.apply("background")["effect"], "failed")

    def test_dont_keep_activities_goes_through_the_journal(self):
        result = self.apply("dont_keep_activities")
        self.assertEqual(result["effect"], "applied")
        self.assertEqual(self.device.settings[FINISH.replace("settings ", "")], "1")
        self.assertEqual([e.key for e in self.session.journal.pending()], [FINISH])
        self.assertEqual(self.session.journal.restore(), [])
        self.assertEqual(self.device.settings["global always_finish_activities"], "0")
        self.assertNotIn("undo", STRESSORS["dont_keep_activities"])

    def test_dont_keep_activities_refused_by_the_device_is_no_effect(self):
        self.device.refuse = {"global always_finish_activities"}
        self.assertEqual(self.apply("dont_keep_activities")["effect"], "no-effect")

    def test_offline_turns_off_wifi_and_data_and_checks_for_no_network(self):
        self.device.answers[NETWORK] = fixture("connectivity-none.txt")
        result = self.apply("offline")
        self.assertIn("svc wifi disable", self.device.log)
        self.assertIn("svc data disable", self.device.log)
        self.assertLess(self.device.log.index("svc wifi disable"), self.device.log.index(NETWORK))
        self.assertEqual((result["effect"], result["values"]["method"]), ("applied", "wifi_and_data"))
        self.assertEqual(sorted(e.key for e in self.session.journal.pending()), ["settings global mobile_data", "settings global wifi_on"])
        self.session.journal.restore()
        self.assertIn("svc wifi enable", self.device.log)
        self.assertIn("svc data enable", self.device.log)

    def test_offline_with_a_network_still_up_is_no_effect(self):
        self.device.answers[NETWORK] = fixture("connectivity-wifi.txt")
        self.assertEqual(self.apply("offline")["effect"], "no-effect")

    def test_offline_never_turns_off_wifi_over_network_adb(self):
        self.facts.network_adb = True
        self.device.answers[NETWORK] = fixture("connectivity-none.txt")
        result = self.apply("offline")
        self.assertEqual(result["values"]["method"], "data_only")
        self.assertIn("svc data disable", self.device.log)
        self.assertFalse([c for c in self.device.log if "svc wifi" in c or "wifi_on" in c])
        self.apply("offline", {"method": "wifi_and_data"})  # a recorded method does not override the safety rule
        self.assertFalse([c for c in self.device.log if "svc wifi" in c])
        STRESSORS["offline"]["undo"](self.session, result["values"])
        self.assertFalse([c for c in self.device.log if "svc wifi" in c])

    def test_offline_turns_off_only_what_was_on_and_undo_turns_it_back(self):
        self.device.settings["global mobile_data"] = "0"
        self.device.answers[NETWORK] = fixture("connectivity-none.txt")
        result = self.apply("offline")
        self.assertIn("svc wifi disable", self.device.log)
        self.assertNotIn("svc data disable", self.device.log)
        del self.device.log[:]
        STRESSORS["offline"]["undo"](self.session, result["values"])
        self.assertEqual(self.device.log, ["svc wifi enable", "settings get global wifi_on"])

    def test_undoing_offline_waits_for_a_late_radio_and_says_when_it_stays_off(self):
        self.device.answers[NETWORK] = fixture("connectivity-none.txt")
        result = self.apply("offline")
        for answers, note in ((["0", "0", "1"], ""), (["0"], "wifi did not come back on")):
            answer_in_turn(self.device, "settings get global wifi_on", answers)
            self.device.log.clear()
            self.assertEqual(STRESSORS["offline"]["undo"](self.session, result["values"]), note)
            self.assertGreaterEqual(self.device.log.count("settings get global wifi_on"), 3)

    def test_offline_without_a_safe_method_is_failed(self):
        self.facts.network_adb, self.facts.telephony = True, False
        result = self.apply("offline")
        self.assertEqual(result["effect"], "failed")
        self.assertIn("no safe way to go offline here", result["detail"])
        self.assertFalse([c for c in self.device.log if c.startswith("svc")])

    def test_permission_revoke_picks_only_a_granted_permission_it_can_restore(self):
        self.device.answers[PERMISSIONS] = fixture("dumpsys-package-permissions.txt")
        for pick in (0, 1, 2, 999):
            del self.device.log[:]
            self.device.answers[CAMERA_READ] = f"{CAMERA}: granted=true, flags=[ USER_SET]"
            result = self.apply("permission_revoke", {"pick": pick})
            self.assertEqual(result["values"], {"permission": CAMERA})
            self.assertIn(f"pm revoke {PACKAGE} {CAMERA}", self.device.log)
        self.assertEqual(STRESSORS["permission_revoke"]["pick"](random.Random(3), self.facts)["pick"] in range(1000), True)

    def test_a_recorded_permission_that_is_eligible_is_revoked(self):
        self.device.answers[PERMISSIONS] = fixture("dumpsys-package-permissions.txt")
        self.device.answers[CAMERA_READ] = f"{CAMERA}: granted=true, flags=[ USER_SET]"
        self.device.on(f"pm revoke {PACKAGE} {CAMERA}", lambda: self.device.answers.__setitem__(CAMERA_READ, f"{CAMERA}: granted=false, flags=[ USER_SET]"))
        result = self.apply("permission_revoke", {"permission": CAMERA})
        self.assertEqual((result["effect"], result["values"]), ("applied", {"permission": CAMERA}))
        self.assertIn(f"pm revoke {PACKAGE} {CAMERA}", self.device.log)

    def test_permission_is_saved_before_revoke_and_restored_with_its_flags(self):
        self.device.answers[PERMISSIONS] = fixture("dumpsys-package-permissions.txt")
        original = f"{CAMERA}: granted=true, flags=[ USER_SET|USER_SENSITIVE_WHEN_GRANTED]"
        self.device.answers[CAMERA_READ] = original
        self.device.on(f"pm revoke {PACKAGE} {CAMERA}", lambda: self.device.answers.__setitem__(CAMERA_READ, f"{CAMERA}: granted=false, flags=[ USER_SET]"))
        result = self.apply("permission_revoke", {"pick": 0})
        self.assertEqual(result["effect"], "applied")
        entry = self.session.journal.pending()[0]
        self.assertEqual((entry.key, entry.original), (f"permission:{PACKAGE}:{CAMERA}", original))
        self.assertLess(self.device.log.index(CAMERA_READ), self.device.log.index(f"pm revoke {PACKAGE} {CAMERA}"))
        self.session.journal.restore()
        self.assertIn(f"pm grant {PACKAGE} {CAMERA}; pm set-permission-flags {PACKAGE} {CAMERA} user-set", self.device.log)
        self.assertNotIn("user-fixed", " ".join(self.device.log))

    def test_permission_not_granted_before_is_never_granted(self):
        self.device.answers[PERMISSIONS] = fixture("dumpsys-package-permissions.txt")
        for values in ({"permission": "android.permission.RECORD_AUDIO"}, {"permission": "android.permission.READ_SMS"},
                       {"permission": "android.permission.ACCESS_LOCAL_NETWORK"},
                       {"permission": "android.permission.ACCESS_FINE_LOCATION"}):
            self.assertEqual(self.apply("permission_revoke", values)["effect"], "no-effect")
        self.device.answers[PERMISSIONS] = "Packages:\n  runtime permissions:\n"
        result = self.apply("permission_revoke", {"pick": 5})
        self.assertEqual((result["effect"], result["killed"], result["reopen"]), ("no-effect", False, False))
        self.assertFalse([c for c in self.device.log if c.startswith("pm ")])
        self.assertEqual(self.session.journal.pending(), [])

    def test_permission_revoke_asks_for_the_app_to_be_brought_back(self):
        self.device.answers[PERMISSIONS] = fixture("dumpsys-package-permissions.txt")
        self.device.answers[CAMERA_READ] = f"{CAMERA}: granted=true, flags=[ USER_SET]"
        self.device.on(f"pm revoke {PACKAGE} {CAMERA}", lambda: self.device.answers.__setitem__(CAMERA_READ, f"{CAMERA}: granted=false, flags=[ USER_SET]"))
        result = self.apply("permission_revoke", {"pick": 0})
        self.assertEqual((result["killed"], result["reopen"]), (True, True))
        self.assertEqual(result["label"], f"permission revoke {CAMERA}")

    def test_process_death_with_no_process_at_the_start_is_no_effect(self):
        self.device.answers[PIDOF] = ""
        result = self.apply("process_death")
        self.assertEqual((result["effect"], result["killed"]), ("no-effect", False))
        self.assertEqual(result["detail"], "the app was not running")

    def test_offline_undo_never_raises_when_the_device_times_out(self):
        self.device.answers[NETWORK] = fixture("connectivity-none.txt")
        result = self.apply("offline")

        def timeout():
            raise DeviceTimeout("svc wifi enable")

        self.device.on("svc wifi enable", timeout)
        note = STRESSORS["offline"]["undo"](self.session, result["values"])
        self.assertIn("svc wifi enable", note)
        self.assertIn("svc data enable", self.device.log)  # the next radio is still tried

    def test_a_device_failure_is_failed_not_raised(self):
        def timeout():
            raise DeviceTimeout("pidof")

        self.device.on(PIDOF, timeout)
        result = self.apply("process_death")
        self.assertEqual(result["effect"], "failed")
        self.assertIn("pidof", result["detail"])



if __name__ == "__main__":
    unittest.main()
