import unittest
from pathlib import Path

from strata.adb import DeviceTimeout
from strata.guard import GUARD_SETTINGS, SETTLE_S, Guard, guard_command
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
AIRPLANE_BASELINE = ["1", "1", "0", "1", "1", "128", "0"]
AIRPLANE_ON = ["0", "1", "1", "0", "1", "128", "0"]


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.device = FakeDevice(answers={COMMAND: fixture("guard-before.txt")})
        self.slept = []
        self.guard = Guard(self.device, sleep=self.slept.append)

    def timeout(self, command):
        def hang():
            raise DeviceTimeout(command)
        self.device.on(command, hang)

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
        ]
        for index, baseline, command, other, other_command in cases:
            for base, expected, changed in ((baseline, command, other), (other, other_command, baseline)):
                with self.subTest(setting=GUARD_SETTINGS[index], baseline=base):
                    device = FakeDevice()
                    values = list(BEFORE)
                    values[index] = base
                    device.answers[COMMAND] = answer(*values)
                    guard = Guard(device, sleep=lambda seconds: None)
                    guard.baseline()
                    values[index] = changed
                    device.answers[COMMAND] = answer(*values)
                    escapes = guard.check()
                    self.assertEqual(device.log[2], expected)
                    if (index, changed) == (4, "1"):  # Monkey's own auto-rotate on: put back, not an escape (D9)
                        self.assertEqual(escapes, [])
                        continue
                    self.assertEqual(escapes[0]["setting"], GUARD_SETTINGS[index])
                    self.assertEqual((escapes[0]["before"], escapes[0]["after"]), (base, changed))

    def rotation_guard(self, baseline):
        """A guard whose baseline reads auto-rotate `baseline`."""
        values = list(BEFORE)
        values[4] = baseline
        self.device.answers[COMMAND] = answer(*values)
        self.guard.baseline()
        self.device.log.clear()

    def with_rotation(self, value, **others):
        values = list(BEFORE)
        values[4] = value
        for index, other in others.items():
            values[int(index[1:])] = other
        return answer(*values)

    def test_monkeys_auto_rotate_on_is_put_back_without_an_escape(self):
        # D9, R2-1: Monkey turns auto-rotate on when it ends
        self.rotation_guard("0")
        put_back = "settings put system accelerometer_rotation 0"
        self.device.answers[COMMAND] = self.with_rotation("1")
        self.device.on(put_back, lambda: self.device.answers.update({COMMAND: self.with_rotation("0")}))
        self.assertEqual(self.guard.check(), [])
        self.assertEqual(self.device.log, [COMMAND, put_back, COMMAND])
        notes = self.guard.take_notes()
        self.assertEqual(len(notes), 1)
        self.assertIn("Monkey turns auto-rotate on when it ends (system accelerometer_rotation 1)", notes[0])
        self.assertIn("put it back to 0", notes[0])
        self.assertIn("not an input escape", notes[0])
        self.device.answers[COMMAND] = self.with_rotation("1")
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [])
        self.assertIn(put_back, self.device.log)
        self.assertEqual(self.guard.take_notes(), [])

    def test_auto_rotate_turned_off_is_still_an_escape(self):
        self.rotation_guard("1")
        self.device.answers[COMMAND] = self.with_rotation("0")
        escapes = self.guard.check()
        self.assertEqual([(e["setting"], e["before"], e["after"]) for e in escapes],
                         [("system accelerometer_rotation", "1", "0")])
        self.assertFalse(any("Monkey" in note for note in self.guard.take_notes()))

    def test_a_monkey_put_back_that_does_not_take_is_held_and_not_an_escape(self):
        self.rotation_guard("0")
        self.device.answers[COMMAND] = self.with_rotation("1")
        self.assertEqual(self.guard.check(), [])
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [])
        self.assertEqual(self.device.log, [COMMAND])

    def test_other_settings_changed_with_it_are_still_escapes(self):
        self.rotation_guard("0")
        self.device.answers[COMMAND] = self.with_rotation("1", i0="0")
        escapes = self.guard.check()
        self.assertEqual([e["setting"] for e in escapes], ["global wifi_on"])
        self.assertIn("svc wifi enable", self.device.log)
        self.assertIn("settings put system accelerometer_rotation 0", self.device.log)

    def test_do_not_disturb_is_put_back_to_its_own_mode(self):
        # review R1: zen 0 off, 1 priority, 2 total silence, 3 alarms only; "on" would be total silence
        commands = {"0": "cmd notification set_dnd off", "1": "cmd notification set_dnd priority",
                    "2": "cmd notification set_dnd none", "3": "cmd notification set_dnd alarms"}
        for start, command in commands.items():
            other = "2" if start != "2" else "1"
            with self.subTest(start=start):
                device = FakeDevice()
                values = list(BEFORE)
                values[6] = start
                device.answers[COMMAND] = answer(*values)
                guard = Guard(device, sleep=lambda seconds: None)
                guard.baseline()
                values[6] = other
                device.answers[COMMAND] = answer(*values)
                device.on(command, lambda: device.answers.update({COMMAND: answer(*BEFORE[:6], start)}))
                escapes = guard.check()
                self.assertEqual(device.log[2], command)
                self.assertEqual(escapes, [{"setting": "global zen_mode", "before": start, "after": other, "putBack": True}])

    def test_a_put_back_that_does_not_take_is_reported_once_and_then_held(self):
        # review R2, R10: no second command, no second report; the baseline is kept and the value seen is held
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.assertEqual(len(self.guard.check()), 1)
        notes = self.guard.take_notes()
        self.assertEqual(len(notes), 1)
        self.assertIn("global wifi_on", notes[0])
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [])
        self.assertEqual(self.device.log, [COMMAND])
        self.assertEqual(self.guard.take_notes(), [])
        self.device.answers[COMMAND] = fixture("guard-before.txt")
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [])
        self.assertEqual(self.device.log, [COMMAND])
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [{"setting": "global wifi_on", "before": "1", "after": "0", "putBack": False}])
        self.assertIn("svc wifi enable", self.device.log)

    def test_a_put_back_that_took_late_is_not_undone_at_the_next_check(self):
        # review R10: the radio came up after the read-back; Strata must not turn it off again
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.assertFalse(self.guard.check()[0]["putBack"])
        self.device.answers[COMMAND] = fixture("guard-before.txt")
        self.device.log.clear()
        self.assertEqual(self.guard.check(), [])
        self.assertEqual(self.device.log, [COMMAND])

    def test_a_read_back_that_timed_out_keeps_the_baseline(self):
        # review R10: after an unknown read-back the baseline stays the device's own value
        for name, later in (("radio came up", "guard-before.txt"), ("still off", "guard-wifi-off.txt")):
            with self.subTest(name):
                device = FakeDevice(answers={COMMAND: fixture("guard-before.txt")})
                guard = Guard(device, sleep=lambda seconds: None)
                guard.baseline()
                device.answers[COMMAND] = fixture("guard-wifi-off.txt")
                calls = []

                def second_read_hangs():
                    calls.append(1)
                    if len(calls) == 2:
                        raise DeviceTimeout("settings")
                device.on(COMMAND, second_read_hangs)
                escapes = guard.check()
                self.assertEqual(escapes, [{"setting": "global wifi_on", "before": "1", "after": "0", "putBack": False}])
                device.answers[COMMAND] = fixture(later)
                device.log.clear()
                self.assertEqual(guard.check(), [])
                self.assertEqual(device.log, [COMMAND])

    def test_a_held_setting_that_changes_to_a_third_value_is_a_new_escape(self):
        # review R10
        device = FakeDevice(answers={COMMAND: answer(*BEFORE)})
        guard = Guard(device, sleep=lambda seconds: None)
        guard.baseline()
        device.answers[COMMAND] = answer(*BEFORE[:6], "2")
        self.assertEqual(guard.check(), [{"setting": "global zen_mode", "before": "0", "after": "2", "putBack": False}])
        device.log.clear()
        self.assertEqual(guard.check(), [])
        self.assertEqual(device.log, [COMMAND])
        device.answers[COMMAND] = answer(*BEFORE[:6], "3")
        device.log.clear()
        self.assertEqual(guard.check(), [{"setting": "global zen_mode", "before": "0", "after": "3", "putBack": False}])
        self.assertIn("cmd notification set_dnd off", device.log)

    def test_rebaseline_drops_held_settings(self):
        # review R10
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.assertFalse(self.guard.check()[0]["putBack"])
        self.device.answers[COMMAND] = fixture("guard-before.txt")
        self.guard.rebaseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.device.log.clear()
        self.assertEqual(len(self.guard.check()), 1)
        self.assertIn("svc wifi enable", self.device.log)

    def airplane_guard(self):
        device = FakeDevice(answers={COMMAND: answer(*AIRPLANE_BASELINE)})
        guard = Guard(device, sleep=lambda seconds: None)
        guard.baseline()
        device.answers[COMMAND] = answer(*AIRPLANE_ON)
        return device, guard

    def test_airplane_put_back_that_did_not_take_reports_only_airplane_mode(self):
        # review R11: radios are off because airplane mode is on; they are not escapes and get no command
        device, guard = self.airplane_guard()
        device.log.clear()
        self.assertEqual(guard.check(), [{"setting": "global airplane_mode_on", "before": "0", "after": "1", "putBack": False}])
        self.assertEqual(device.log, [COMMAND, "cmd connectivity airplane-mode disable", COMMAND])
        device.log.clear()
        self.assertEqual(guard.check(), [])
        self.assertEqual(device.log, [COMMAND])
        device.answers[COMMAND] = answer(*AIRPLANE_BASELINE)
        device.log.clear()
        self.assertEqual(guard.check(), [])
        self.assertEqual(device.log, [COMMAND])

    def test_airplane_read_back_timeout_reports_only_airplane_mode(self):
        # review R11
        device, guard = self.airplane_guard()
        calls = []

        def second_read_hangs():
            calls.append(1)
            if len(calls) == 2:
                raise DeviceTimeout("settings")
        device.on(COMMAND, second_read_hangs)
        escapes = guard.check()
        self.assertEqual(escapes, [{"setting": "global airplane_mode_on", "before": "0", "after": "1", "putBack": False}])
        self.assertFalse([line for line in device.log if line.startswith("svc")])
        device.log.clear()
        self.assertEqual(guard.check(), [])
        self.assertEqual(device.log, [COMMAND])

    def test_radios_are_judged_once_airplane_mode_is_back(self):
        # review R11
        device, guard = self.airplane_guard()
        guard.check()
        device.answers[COMMAND] = answer("0", "1", "0", "1", "1", "128", "0")
        device.on("svc wifi enable", lambda: device.answers.update({COMMAND: answer(*AIRPLANE_BASELINE)}))
        self.assertEqual(guard.check(), [{"setting": "global wifi_on", "before": "1", "after": "0", "putBack": True}])

    def test_other_settings_are_put_back_while_airplane_mode_is_not_back(self):
        # review R11
        device, guard = self.airplane_guard()
        device.answers[COMMAND] = answer("0", "0", "1", "0", "1", "200", "0")
        device.on("settings put system screen_brightness 128",
                  lambda: device.answers.update({COMMAND: answer("0", "0", "1", "0", "1", "128", "0")}))
        device.log.clear()
        escapes = guard.check()
        self.assertEqual([(e["setting"], e["putBack"]) for e in escapes],
                         [("global airplane_mode_on", False), ("system screen_brightness", True)])
        self.assertEqual(device.log, [COMMAND, "cmd connectivity airplane-mode disable", COMMAND,
                                      "settings put system screen_brightness 128", COMMAND])

    def test_a_put_back_command_that_timed_out_but_took_counts_as_put_back(self):
        # review R13: the read-back is the proof
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")

        def took_then_hangs():
            self.device.answers[COMMAND] = fixture("guard-before.txt")
            raise DeviceTimeout("svc wifi enable")
        self.device.on("svc wifi enable", took_then_hangs)
        escapes = self.guard.check()
        self.assertEqual(escapes, [{"setting": "global wifi_on", "before": "1", "after": "0", "putBack": True}])
        notes = self.guard.take_notes()
        self.assertEqual(len(notes), 1)
        self.assertIn("did not answer", notes[0])
        self.assertNotIn("could not be put back", notes[0])

    def test_the_read_back_waits_a_settle_time_after_the_put_back(self):
        # review R3: svc and airplane-mode answer before they have finished
        guard = Guard(self.device, sleep=lambda seconds: self.device.log.append(f"sleep {seconds}"))
        guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.device.log.clear()
        guard.check()
        self.assertEqual(self.device.log, [COMMAND, "svc wifi enable", f"sleep {SETTLE_S}", COMMAND])
        self.assertGreater(SETTLE_S, 0)

    def test_airplane_mode_is_put_back_first_and_its_side_effects_are_not_escapes(self):
        # review R3: airplane mode on also turns Wi-Fi and Bluetooth off; one escape, one command
        values = ["1", "1", "0", "1", "1", "128", "0"]
        self.device.answers[COMMAND] = answer(*values)
        self.guard.baseline()
        self.device.answers[COMMAND] = answer("0", "1", "1", "0", "1", "128", "0")
        self.device.on("cmd connectivity airplane-mode disable",
                       lambda: self.device.answers.update({COMMAND: answer(*values)}))
        self.device.log.clear()
        escapes = self.guard.check()
        self.assertEqual(escapes, [{"setting": "global airplane_mode_on", "before": "0", "after": "1", "putBack": True}])
        self.assertEqual(self.device.log, [COMMAND, "cmd connectivity airplane-mode disable", COMMAND])
        self.assertEqual(self.slept, [SETTLE_S])

    def test_a_setting_still_changed_after_the_airplane_put_back_is_put_back_next(self):
        # review R3: the other settings are re-read after airplane mode, not trusted from the first read
        values = ["1", "1", "0", "1", "1", "128", "0"]
        self.device.answers[COMMAND] = answer(*values)
        self.guard.baseline()
        self.device.answers[COMMAND] = answer("0", "1", "1", "1", "1", "128", "0")
        self.device.on("cmd connectivity airplane-mode disable",
                       lambda: self.device.answers.update({COMMAND: answer("0", "1", "0", "1", "1", "128", "0")}))
        self.device.on("svc wifi enable", lambda: self.device.answers.update({COMMAND: answer(*values)}))
        self.device.log.clear()
        escapes = self.guard.check()
        self.assertEqual([(e["setting"], e["putBack"]) for e in escapes],
                         [("global wifi_on", True), ("global airplane_mode_on", True)])
        self.assertEqual(self.device.log, [COMMAND, "cmd connectivity airplane-mode disable", COMMAND,
                                           "svc wifi enable", COMMAND])
        self.assertEqual(self.slept, [SETTLE_S, SETTLE_S])

    def test_a_put_back_that_times_out_still_reports_the_escape(self):
        # review R4
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        self.timeout("svc wifi enable")
        escapes = self.guard.check()
        self.assertEqual(escapes, [{"setting": "global wifi_on", "before": "1", "after": "0", "putBack": False}])
        self.assertTrue(self.guard.take_notes())

    def test_a_read_back_that_times_out_still_reports_the_escape(self):
        # review R4
        self.guard.baseline()
        self.device.answers[COMMAND] = fixture("guard-wifi-off.txt")
        calls = []

        def second_read_hangs():
            calls.append(1)
            if len(calls) == 2:
                raise DeviceTimeout("settings")
        self.device.on(COMMAND, second_read_hangs)
        escapes = self.guard.check()
        self.assertEqual(escapes, [{"setting": "global wifi_on", "before": "1", "after": "0", "putBack": False}])
        self.assertTrue(self.guard.take_notes())


if __name__ == "__main__":
    unittest.main()
