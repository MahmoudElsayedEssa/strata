import unittest
from pathlib import Path

from strata.guard import GUARD_SETTINGS, Guard, guard_command
from tests.fakes import FakeDevice

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written" / "guard"
COMMAND = ("cmd statusbar collapse; echo ---strata---; settings get global wifi_on; settings get global mobile_data; "
           "settings get global airplane_mode_on; settings get global bluetooth_on; "
           "settings get system accelerometer_rotation; settings get system screen_brightness; "
           "settings get global zen_mode")


def fixture(name):
    return (WRITTEN / name).read_text(encoding="utf-8")


def answer(*values):
    return "---strata---\n" + "\n".join(values) + "\n"


BEFORE = ["1", "1", "0", "0", "1", "128", "0"]


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.device = FakeDevice(answers={COMMAND: fixture("guard-before.txt")})
        self.guard = Guard(self.device)

    def test_shade_is_collapsed_and_seven_settings_read_in_one_call(self):
        # FR-S8 c, NFR-3
        self.assertEqual(guard_command(), COMMAND)
        self.assertEqual(len(GUARD_SETTINGS), 7)
        self.guard.baseline()
        self.assertEqual(self.device.log, [COMMAND])

    def test_a_change_strata_did_not_make_is_put_back_and_reported(self):
        # FR-S8 c, FR-DT8: Wi-Fi went off during a burst
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.device.on("svc wifi enable", lambda: self.device.answers.update({COMMAND: fixture("guard-before.txt")}))
        self.device.log.clear()
        escapes = self.guard.check()
        self.assertEqual(escapes, [{"setting": "global wifi_on", "before": "1", "after": "0", "putBack": True}])
        self.assertEqual(self.device.log, [COMMAND, "svc wifi enable", COMMAND])
        self.assertEqual(self.guard.check(), [])

    def test_a_put_back_that_does_not_take_is_reported(self):
        # FR-S8 c: the read-back still shows the changed value
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        escapes = self.guard.check()
        self.assertEqual(escapes, [{"setting": "global wifi_on", "before": "1", "after": "0", "putBack": False}])
        self.assertIn("svc wifi enable", self.device.log)

    def test_strata_own_change_is_not_an_escape_after_a_new_baseline(self):
        # FR-S8 c: a stressor turned Wi-Fi off on purpose; 5g calls rebaseline()
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.guard.rebaseline()
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [])
        self.assertEqual(self.device.log, [COMMAND])

    def test_unreadable_setting_is_not_guarded_and_noted(self):
        self.device.answers[COMMAND] = answer("1", "1", "0", "null", "1", "128", "0")
        self.guard.baseline()
        notes = self.guard.take_notes()
        self.assertEqual(len(notes), 1)
        self.assertIn("global bluetooth_on", notes[0])
        self.assertEqual(self.guard.take_notes(), [])
        self.device.answers[COMMAND] = answer("1", "1", "0", "1", "1", "128", "0")
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [])  # not guarded: no put-back, no second call
        self.assertEqual(self.device.log, [COMMAND])

    def test_a_short_or_empty_answer_guards_nothing_and_does_not_raise(self):
        self.device.answers[COMMAND] = ""
        self.guard.baseline()
        self.assertEqual(len(self.guard.take_notes()), 7)
        self.assertEqual(self.guard.check(), [])

    def test_nothing_changed_means_one_call_only(self):
        # NFR-3
        self.guard.baseline()
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [])
        self.assertEqual(self.device.log, [COMMAND])

    def test_each_setting_has_its_own_put_back_command(self):
        cases = [
            (0, "0", "svc wifi disable", "1", "svc wifi enable"),
            (1, "0", "svc data disable", "1", "svc data enable"),
            (2, "1", "cmd connectivity airplane-mode enable", "0", "cmd connectivity airplane-mode disable"),
            (3, "1", "svc bluetooth enable", "0", "svc bluetooth disable"),
            (4, "0", "settings put system accelerometer_rotation 0", "1", "settings put system accelerometer_rotation 1"),
            (5, "200", "settings put system screen_brightness 200", "50", "settings put system screen_brightness 50"),
            (6, "0", "cmd notification set_dnd off", "1", "cmd notification set_dnd on"),
        ]
        for index, baseline, command, other, other_command in cases:
            for base, expected, changed in ((baseline, command, other), (other, other_command, baseline)):
                with self.subTest(setting=GUARD_SETTINGS[index], baseline=base):
                    device = FakeDevice()
                    values = list(BEFORE)
                    values[index] = base
                    device.answers[COMMAND] = answer(*values)
                    guard = Guard(device)
                    guard.baseline()
                    values[index] = changed
                    device.answers[COMMAND] = answer(*values)
                    escapes = guard.check()
                    self.assertEqual(device.log[2], expected)
                    self.assertEqual(escapes[0]["setting"], GUARD_SETTINGS[index])
                    self.assertEqual((escapes[0]["before"], escapes[0]["after"]), (base, changed))


if __name__ == "__main__":
    unittest.main()
