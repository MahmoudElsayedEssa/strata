import tempfile
import unittest
from pathlib import Path

from strata.adb import DeviceTimeout
from strata.boundary import Boundary
from strata.captures import CapturePolicy
from strata.guard import Guard
from strata.journal import Journal
from tests.fakes import FakeDevice

SCREENS = Path(__file__).parent / "fixtures" / "device" / "written" / "screens"
GUARD = Path(__file__).parent / "fixtures" / "device" / "written" / "guard"
FRONT = "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity:'"
LOCK = "dumpsys window | grep -E 'mKeyguardShowing|isKeyguardShowing'"
GUARD_COMMAND = ("cmd statusbar collapse; echo ---strata---; settings get global wifi_on; settings get global mobile_data; "
                 "settings get global airplane_mode_on; settings get global bluetooth_on; "
                 "settings get system accelerometer_rotation; settings get system screen_brightness; "
                 "settings get global zen_mode")
DUMP_FILE = "/data/local/tmp/strata-ui.xml"
DUMP_APPLY = f"uiautomator dump {DUMP_FILE}"
DUMP_CAT = f"cat {DUMP_FILE}"
BACK = "input keyevent KEYCODE_BACK"
MAIN = "com.etisalat.view.MainActivity"
LAUNCHER = ("  topResumedActivity=ActivityRecord{1a2b3c4 u0 com.miui.home/com.miui.home.launcher.Launcher t1}\n"
            "    ResumedActivity: ActivityRecord{1a2b3c4 u0 com.miui.home/com.miui.home.launcher.Launcher t1}\n")
LOOKALIKE = ("  topResumedActivity=ActivityRecord{1a2b3c4 u0 com.etisalat.partner/com.etisalat.view.MainActivity t9}\n"
             "    ResumedActivity: ActivityRecord{1a2b3c4 u0 com.etisalat.partner/com.etisalat.view.MainActivity t9}\n")
LOGIN = ("  topResumedActivity=ActivityRecord{1a2b3c4 u0 com.etisalat/com.etisalat.view.login.LoginActivity t312}\n"
         "    ResumedActivity: ActivityRecord{1a2b3c4 u0 com.etisalat/com.etisalat.view.login.LoginActivity t312}\n")


def read(folder, name):
    return (folder / name).read_text(encoding="utf-8")


def main_entry(**extra):
    entry = {"id": "Main", "name": "Main", "open": {"kind": "activity", "activity": MAIN},
             "expectedActivity": MAIN, "confirm": "activity"}
    entry.update(extra)
    return entry


def card_entry(**extra):
    entry = main_entry(id="CardList", confirm="marker", marker={"ids": ["AdminTool.CardList"], "texts": []})
    entry.update(extra)
    return entry


class BoundaryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.device = FakeDevice(answers={
            FRONT: read(SCREENS, "activities-main.txt"),
            LOCK: read(SCREENS, "window-unlocked.txt"),
            GUARD_COMMAND: read(GUARD, "guard-before.txt"),
            DUMP_CAT: read(SCREENS, "ui-dump-card-list.xml"),
        })
        self.device.on(DUMP_APPLY, lambda: self.device.answers.update({f"ls {DUMP_FILE} 2>/dev/null": DUMP_FILE}))
        self.journal = Journal(self.device, "phone-1", Path(tmp.name))
        self.guard = Guard(self.device, sleep=lambda seconds: None)
        self.guard.baseline()
        self.profile = {"login_activities": ["com.etisalat.view.login.LoginActivity"],
                        "blocked_screens": ["com.etisalat.view.pin.PinEntryActivity"]}
        self.policy = CapturePolicy([], False)
        self.device.log.clear()

    def boundary(self, entry=None, stay=True, policy=None, marker_every=5):
        return Boundary(self.device, self.journal, self.profile, "com.etisalat", policy or self.policy,
                        entry or main_entry(), stay, self.guard, marker_every)

    def front(self, name):
        self.device.answers[FRONT] = read(SCREENS, f"activities-{name}.txt") if name else ""

    def test_stay_asks_for_a_reopen_when_another_activity_is_in_front(self):
        # FR-I4
        boundary = self.boundary()
        result = boundary.check(1)
        self.assertEqual((result["reopen"], result["signal"], result["front"]), (False, None, MAIN))
        self.front("usage")
        result = boundary.check(2)
        self.assertTrue(result["reopen"])
        self.assertEqual(result["front"], "com.etisalat.view.usage.UsageActivity")

    def test_an_activity_listed_as_part_of_the_screen_counts_as_the_screen(self):
        # FR-I4: alsoActivities
        self.front("usage")
        entry = main_entry(alsoActivities=["com.etisalat.view.usage.UsageActivity"])
        self.assertFalse(self.boundary(entry).check(1)["reopen"])
        self.front("home")
        self.assertTrue(self.boundary(entry).check(1)["reopen"])

    def test_roam_reopens_only_when_the_app_left_the_front(self):
        # FR-I4
        boundary = self.boundary(stay=False)
        self.front("usage")
        self.assertFalse(boundary.check(1)["reopen"])
        self.device.answers[FRONT] = LAUNCHER
        result = boundary.check(2)
        self.assertTrue(result["reopen"])
        self.assertIsNone(result["signal"])

    def test_in_front_means_the_package_owning_the_activity_not_a_name_prefix(self):
        # review item c (5d R1): another package whose class name starts like ours is not our app
        self.device.answers[FRONT] = LOOKALIKE
        self.assertTrue(self.boundary(stay=False).check(1)["reopen"])
        self.assertTrue(self.boundary(stay=True).check(1)["reopen"])

    def test_marker_is_checked_every_fifth_boundary_on_a_marker_screen(self):
        # FR-I4, FR-SC4, NFR-3: dumps at calls 5 and 10 of 10
        boundary = self.boundary(card_entry())
        results = [boundary.check(n) for n in range(1, 11)]
        self.assertEqual([r["markerChecked"] for r in results], [n in (5, 10) for n in range(1, 11)])
        self.assertEqual(self.device.log.count(DUMP_APPLY), 2)
        self.assertFalse(any(r["reopen"] for r in results))
        self.device.answers[DUMP_CAT] = read(SCREENS, "ui-dump-home.xml")
        self.assertFalse(any(boundary.check(n)["reopen"] for n in range(11, 15)))
        self.assertTrue(boundary.check(15)["reopen"])  # the marker is gone

    def test_a_marker_read_that_times_out_gives_a_note_not_a_reopen(self):
        # review item a: DeviceTimeout from check_marker
        def hang():
            raise DeviceTimeout("cat")
        self.device.on(DUMP_CAT, hang)
        result = self.boundary(card_entry(), marker_every=1).check(1)
        self.assertFalse(result["reopen"])
        self.assertTrue(any("marker" in note for note in result["notes"]))

    def test_marker_check_is_withheld_on_a_no_capture_screen(self):
        # FR-S12: no dump, no reopen
        for entry, policy in ((card_entry(noCapture=True), self.policy), (card_entry(), CapturePolicy([MAIN], False))):
            self.device.log.clear()
            result = self.boundary(entry, policy=policy, marker_every=1).check(1)
            self.assertNotIn(DUMP_APPLY, self.device.log)
            self.assertFalse(result["reopen"])
            self.assertFalse(result["markerChecked"])

    def test_login_screen_in_front_signals_logged_out(self):
        # FR-SC7, FR-SC8: nothing else is done
        self.device.answers[FRONT] = LOGIN
        result = self.boundary().check(1)
        self.assertEqual(result["signal"], "logged-out")
        self.assertFalse(result["reopen"])
        self.assertFalse(result["back"])
        self.assertNotIn(LOCK, self.device.log)

    def test_app_gone_and_keyguard_up_signals_locked(self):
        # FR-D9
        self.device.answers[FRONT] = LAUNCHER
        self.device.answers[LOCK] = read(SCREENS, "window-locked.txt")
        result = self.boundary(stay=False).check(1)
        self.assertEqual(result["signal"], "locked")
        self.assertFalse(result["reopen"])

    def test_lock_is_not_read_while_the_app_is_in_front(self):
        # NFR-3
        self.boundary().check(1)
        self.front("usage")
        self.boundary(stay=False).check(2)
        self.assertNotIn(LOCK, self.device.log)

    def test_blocked_screen_is_left_with_back(self):
        # FR-S9, review R12: the blocked screen was the screen at this boundary, so a stay asks for a reopen
        self.front("pin")
        self.device.on(BACK, lambda: self.front("main"))
        result = self.boundary(stay=False).check(1)
        self.assertTrue(result["back"])
        self.assertEqual(result["blocked"], "com.etisalat.view.pin.PinEntryActivity")
        self.assertIn(BACK, self.device.log)
        self.assertFalse(result["reopen"])
        self.front("pin")
        result = self.boundary(stay=True).check(2)
        self.assertTrue(result["back"])
        self.assertEqual(result["blocked"], "com.etisalat.view.pin.PinEntryActivity")
        self.assertTrue(result["reopen"])
        self.front("usage")
        self.device.log.clear()
        result = self.boundary(stay=False).check(3)
        self.assertEqual((result["back"], result["blocked"]), (False, None))
        self.assertNotIn(BACK, self.device.log)

    def test_back_that_did_not_leave_the_blocked_screen_asks_for_a_reopen_in_both_modes(self):
        # review R6: the front is read once more after Back
        self.front("pin")
        for stay in (False, True):
            with self.subTest(stay=stay):
                self.device.log.clear()
                result = self.boundary(stay=stay).check(1)
                self.assertTrue(result["back"])
                self.assertTrue(result["reopen"])
                self.assertEqual(self.device.log.count(FRONT), 2)

    def test_back_that_left_the_app_asks_for_a_reopen_in_roam_mode(self):
        # review R6: Back on the first screen leaves the app
        self.front("pin")
        self.device.on(BACK, lambda: self.device.answers.update({FRONT: LAUNCHER}))
        self.assertTrue(self.boundary(stay=False).check(1)["reopen"])

    def test_a_back_that_times_out_is_noted_and_asks_for_a_reopen(self):
        # review R7
        self.front("pin")

        def hang():
            raise DeviceTimeout("input")
        self.device.on(BACK, hang)
        result = self.boundary(stay=False).check(1)
        self.assertTrue(result["reopen"])
        self.assertTrue(any("Back" in note for note in result["notes"]))

    def test_a_front_read_after_back_that_times_out_asks_for_a_reopen(self):
        # review R6, fail closed
        self.front("pin")
        reads = []

        def second_read_hangs():
            reads.append(1)
            if len(reads) == 2:
                raise DeviceTimeout("dumpsys")
        self.device.on(FRONT, second_read_hangs)
        result = self.boundary(stay=False).check(1)
        self.assertTrue(result["reopen"])
        self.assertTrue(result["notes"])

    def test_a_lock_read_that_times_out_counts_as_locked_and_is_noted(self):
        # review R5: fail closed like ready.screen_locked; 5g waits for the unlock
        self.device.answers[FRONT] = LAUNCHER

        def hang():
            raise DeviceTimeout("dumpsys")
        self.device.on(LOCK, hang)
        result = self.boundary(stay=False).check(1)
        self.assertEqual(result["signal"], "locked")
        self.assertFalse(result["reopen"])
        self.assertTrue(any("lock" in note for note in result["notes"]))

    def test_unreadable_front_counts_as_not_the_screen(self):
        # fail closed
        self.front(None)
        result = self.boundary().check(1)
        self.assertTrue(result["reopen"])
        self.assertIsNone(result["front"])
        self.front(None)
        self.assertTrue(self.boundary(stay=False).check(2)["reopen"])

    def test_a_front_read_that_times_out_counts_as_not_the_screen_and_is_noted(self):
        def hang():
            raise DeviceTimeout("dumpsys")
        self.device.on(FRONT, hang)
        result = self.boundary().check(1)
        self.assertTrue(result["reopen"])
        self.assertTrue(result["notes"])

    def test_a_guard_escape_is_reported_and_a_rebaseline_forgets_it(self):
        # FR-S8 c: the guard runs first
        self.device.answers[GUARD_COMMAND] = read(GUARD, "guard-wifi-off.txt")
        boundary = self.boundary()
        self.assertEqual(boundary.check(1)["escapes"][0]["setting"], "global wifi_on")
        self.assertEqual(self.device.log[0], GUARD_COMMAND)
        boundary.rebaseline()
        self.assertEqual(boundary.check(2)["escapes"], [])

    def test_monkeys_auto_rotate_gives_no_escape_at_the_boundary(self):
        # D9: Monkey's end of run turns auto-rotate on; the boundary reports no escape, only the note
        self.device.answers[GUARD_COMMAND] = "---strata---\n1\n1\n0\n0\n0\n128\n0\n"
        self.guard.baseline()
        boundary = self.boundary()
        self.device.answers[GUARD_COMMAND] = "---strata---\n1\n1\n0\n0\n1\n128\n0\n"
        self.device.on("settings put system accelerometer_rotation 0", lambda: self.device.answers.update(
            {GUARD_COMMAND: "---strata---\n1\n1\n0\n0\n0\n128\n0\n"}))
        result = boundary.check(1)
        self.assertEqual(result["escapes"], [])
        self.assertEqual(len(result["notes"]), 1)
        self.assertIn("Monkey turns auto-rotate on", result["notes"][0])

    def test_guard_notes_are_passed_on_once(self):
        self.device.answers[GUARD_COMMAND] = "---strata---\n1\n1\n0\nnull\n1\n128\n0\n"
        self.guard.baseline()
        boundary = self.boundary()
        self.assertEqual(len(boundary.check(1)["notes"]), 1)
        self.assertEqual(boundary.check(2)["notes"], [])


if __name__ == "__main__":
    unittest.main()
