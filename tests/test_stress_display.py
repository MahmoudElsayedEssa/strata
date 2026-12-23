import random
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from strata.adb import DeviceTimeout
from strata.device import AppFacts, DeviceFacts
from strata.journal import Journal
from strata.stress_display import CONFIG_COMMAND, OVERRIDE_COMMAND, SETTLE_S, parse_config
from strata.stressors import STRESSORS
from tests.fakes import FakeDevice

FIXTURES = Path(__file__).parent / "fixtures" / "device"
SHOWN = FIXTURES / "written" / "stress-display"
CONFIG = CONFIG_COMMAND.format(package="com.etisalat")


def shown(name):
    return (SHOWN / name).read_text(encoding="utf-8")


class DisplayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.device = FakeDevice(answers={CONFIG: shown("portrait.txt")})
        self.slept = []
        self.facts = DeviceFacts("S1", api=37, size="1280x2772", density=480)
        self.session = SimpleNamespace(
            device=self.device, journal=Journal(self.device, "S1", Path(tmp.name)),
            app=AppFacts("com.etisalat", "88", 88, True, "com.etisalat/.Main"), facts=self.facts,
            sleep=self.slept.append, clock=lambda: 0.0)

    def apply(self, name, values):
        return STRESSORS[name]["apply"](self.session, values)

    def after(self, command, fixture):
        self.device.on(command, lambda: self.device.answers.__setitem__(CONFIG, shown(fixture)))

    def sent(self, command):
        return self.device.log.index(command)


class ParseTest(DisplayTest):
    def test_app_configuration_is_read_from_the_recorded_window_dump(self):  # FR-ST2
        text = (FIXTURES / "xiaomi-25080RABDG-api37" / "largescreen.txt").read_text(encoding="utf-8")
        self.assertEqual(parse_config(text), {"fontScale": 1.5, "widthDp": 1706, "heightDp": 788,
                                              "orientation": "land", "night": True, "rotation": 90})
        self.assertEqual(parse_config(shown("portrait.txt"))["night"], False)
        self.assertEqual(parse_config(shown("portrait.txt"))["rotation"], 0)

    def test_unreadable_configuration_gives_none_and_a_failed_effect(self):  # FR-ST0
        none = {"fontScale": None, "widthDp": None, "heightDp": None, "orientation": None, "night": None,
                "rotation": None}
        self.assertEqual(parse_config(""), none)
        self.assertEqual(parse_config("nothing useful here"), none)
        self.device.answers[CONFIG] = ""
        result = self.apply("font_size", {"fontScale": 1.3})
        self.assertEqual(result["effect"], "failed")
        self.assertIn("could not read the app's configuration", result["detail"])


class RotationTest(DisplayTest):
    def setUp(self):
        super().setUp()
        self.device.settings.update({"system accelerometer_rotation": "1", "system user_rotation": "0"})

    def test_rotation_locks_auto_rotate_then_sets_the_rotation_through_the_journal(self):  # FR-ST1, FR-S4
        self.after("settings put system user_rotation 1", "landscape.txt")
        result = self.apply("rotation", {"rotation": 90})
        log = self.device.log
        for name in ("accelerometer_rotation", "user_rotation"):
            self.assertLess(self.sent(f"settings get system {name}"),
                            [i for i, c in enumerate(log) if c.startswith(f"settings put system {name}")][0])
        self.assertLess(self.sent("settings put system accelerometer_rotation 0"),
                        self.sent("settings put system user_rotation 1"))
        self.assertEqual(self.device.settings["system accelerometer_rotation"], "0")
        self.assertEqual(self.device.settings["system user_rotation"], "1")
        self.assertEqual({e.key: e.original for e in self.session.journal.pending()},
                         {"settings system accelerometer_rotation": "1", "settings system user_rotation": "0"})
        self.assertEqual((result["name"], result["label"], result["values"]), ("rotation", "rotation 90", {"rotation": 90}))
        self.assertIn(SETTLE_S, self.slept)
        self.assertEqual(self.session.journal.restore(), [])
        self.assertEqual(self.session.journal.pending(), [])
        self.assertEqual(self.device.settings["system accelerometer_rotation"], "1")
        self.assertEqual(self.device.settings["system user_rotation"], "0")

    def test_rotation_counts_only_when_the_app_turned(self):  # FR-ST0
        self.after("settings put system user_rotation 3", "landscape.txt")
        applied = self.apply("rotation", {"rotation": 270})
        self.assertEqual(applied["effect"], "applied")
        self.assertIn("settings put system user_rotation 3", self.device.log)
        self.device.answers[CONFIG] = shown("portrait.txt")
        locked = self.apply("rotation", {"rotation": 180})  # a portrait-locked screen stays as it is
        self.assertEqual(locked["effect"], "no-effect")
        for result in (applied, locked):
            self.assertEqual(set(result), {"name", "label", "values", "effect", "detail", "reopen", "killed"})
            self.assertFalse(result["killed"])

    def test_an_unset_setting_is_deleted_again_not_put_back_as_null(self):  # FR-S4
        class Deleting(FakeDevice):
            def shell(self, command, timeout=30):
                found = re.fullmatch(r"settings delete (\w+) (\S+)", command)
                if found:
                    self.log.append(command)
                    self.settings.pop(f"{found.group(1)} {found.group(2)}", None)
                    return ""
                return super().shell(command, timeout)
        device = Deleting(settings={"system accelerometer_rotation": "1"}, answers={CONFIG: shown("portrait.txt")})
        self.session.device = device
        self.session.journal = Journal(device, "S1", self.folder)
        self.apply("rotation", {"rotation": 90})
        self.assertEqual(self.session.journal.pending()[1].restore, "settings delete system user_rotation")
        self.assertEqual(device.settings["system user_rotation"], "1")
        self.assertEqual(self.session.journal.restore(), [])
        self.assertNotIn("system user_rotation", device.settings)
        self.assertEqual(device.settings["system accelerometer_rotation"], "1")

    def test_a_rotation_that_cannot_be_read_before_is_failed_never_applied(self):  # FR-ST0
        self.device.answers[CONFIG] = ""
        self.device.on("settings put system user_rotation 1",
                       lambda: self.device.answers.__setitem__(CONFIG, shown("portrait.txt")))
        result = self.apply("rotation", {"rotation": 90})
        self.assertEqual(result["effect"], "failed")
        self.assertIn("could not read the app's configuration", result["detail"])

    def test_a_replayed_rotation_outside_90_180_270_is_failed_before_any_device_change(self):  # FR-F3
        for bad in (360, 45, 0, "x", None):
            self.device.log.clear()
            result = self.apply("rotation", {"rotation": bad})
            self.assertEqual(result["effect"], "failed", bad)
            self.assertEqual(self.device.log, [], bad)
        self.assertEqual(self.session.journal.pending(), [])


class LargeScreenTest(DisplayTest):
    def setUp(self):
        super().setUp()
        self.device.answers["wm density"] = "Physical density: 480"

    def test_large_screen_density_gives_a_600dp_window(self):  # FR-ST2
        values = STRESSORS["large_screen"]["pick"](random.Random(1), self.facts)
        self.assertEqual(values, {"density": 284})  # 1280 * 160 // 720
        self.facts.size_override = "1080x2400"
        self.assertEqual(STRESSORS["large_screen"]["pick"](random.Random(1), self.facts), {"density": 240})
        self.facts.size_override = "300x500"  # a tiny screen: 300 * 160 // 720 = 66 is under the range
        self.assertEqual(STRESSORS["large_screen"]["pick"](random.Random(1), self.facts), {"density": 80})
        self.facts.size_override = "1080x2400"
        self.after("wm density 284", "tablet.txt")
        result = self.apply("large_screen", values)
        self.assertEqual((result["effect"], result["values"]), ("applied", {"density": 284}))
        self.assertLess(self.sent("wm density"), self.sent("wm density 284"))
        self.assertEqual(self.session.journal.pending()[0].restore, "wm density reset")
        self.session.journal.restore()
        self.assertIn("wm density reset", self.device.log)

    def test_large_screen_restore_puts_back_an_existing_override(self):  # FR-S4
        self.facts.density_override = 240  # read before the leftovers of a killed run went back: it never counts
        self.device.answers["wm density"] = "Physical density: 480\nOverride density: 420"
        self.apply("large_screen", {"density": 284})
        self.assertEqual(self.session.journal.pending()[0].restore, "wm density 420")
        self.session.journal.restore()
        self.assertIn("wm density 420", self.device.log[-3:])
        self.assertNotIn("wm density reset", self.device.log)

    def test_large_screen_on_a_window_under_600dp_is_no_effect(self):  # FR-ST0
        result = self.apply("large_screen", {"density": 284})  # the app keeps its 411dp window
        self.assertEqual(result["effect"], "no-effect")


class DarkAndFontTest(DisplayTest):
    def test_dark_mode_toggles_and_checks_the_app_configuration(self):  # FR-ST6
        self.assertEqual(STRESSORS["dark_mode"]["pick"](random.Random(1), self.facts), {"night": "toggle"})
        self.device.answers["cmd uimode night"] = "Night mode: no"
        self.after("cmd uimode night yes", "night.txt")
        result = self.apply("dark_mode", {"night": "toggle"})
        self.assertIn("cmd uimode night yes", self.device.log)
        self.assertEqual((result["effect"], result["values"]), ("applied", {"night": "yes"}))
        self.session.journal.restore()
        # the other way round: it was on, so it goes off
        self.device.log.clear()
        self.device.answers["cmd uimode night"] = "Night mode: yes"
        self.device.answers[CONFIG] = shown("night.txt")
        self.after("cmd uimode night no", "portrait.txt")
        result = self.apply("dark_mode", {"night": "toggle"})
        self.assertIn("cmd uimode night no", self.device.log)
        self.assertEqual((result["effect"], result["values"]), ("applied", {"night": "no"}))
        self.device.before.clear()  # the app keeps reporting night on: the change did not take
        self.device.answers[CONFIG] = shown("night.txt")
        self.assertEqual(self.apply("dark_mode", {"night": "no"})["effect"], "no-effect")

    def test_dark_mode_restore_puts_back_the_original_word(self):  # FR-S4
        self.device.answers["cmd uimode night"] = "Night mode: auto"
        self.after("cmd uimode night yes", "night.txt")
        self.apply("dark_mode", {"night": "toggle"})
        self.assertEqual(self.session.journal.pending()[0].restore, "cmd uimode night auto")
        self.session.journal.restore()
        self.assertEqual(self.device.log[-2], "cmd uimode night auto")

    def test_a_theme_switched_by_hand_in_an_automatic_mode_is_left_alone(self):
        """adb can set the mode and not the switch: "auto, but dark for now" came back as plain "auto" on a phone."""
        for mode, override, alone in (("auto", "true/false", True), ("custom_schedule", "false/true", True),
                                      ("auto", "false/false", False), ("no", "true/false", False)):
            with self.subTest(mode=mode, override=override):
                self.device.log.clear()
                self.device.answers["cmd uimode night"] = "Night mode: " + mode
                self.device.answers[OVERRIDE_COMMAND] = "mOverrideOn/Off=" + override
                self.after("cmd uimode night yes", "night.txt")
                result = self.apply("dark_mode", {"night": "toggle"})
                self.assertEqual("cmd uimode night yes" in self.device.log, not alone)
                self.assertEqual("left alone" in result["detail"], alone)
                self.assertEqual(len(self.session.journal.pending()), 0 if alone else 1)
                self.session.journal.restore()

    def test_an_app_that_draws_itself_again_is_waited_for(self):
        answers = [shown("portrait.txt"), "", "", shown("night.txt")]

        def reads():
            self.device.answers[CONFIG] = answers.pop(0) if len(answers) > 1 else answers[0]

        self.device.answers["cmd uimode night"] = "Night mode: no"
        answers.pop(0)
        self.device.on(CONFIG, reads)
        self.assertEqual(self.apply("dark_mode", {"night": "yes"})["effect"], "applied")

    def test_a_replayed_night_word_other_than_toggle_yes_no_is_failed_before_any_command(self):  # FR-F3
        self.device.answers["cmd uimode night"] = "Night mode: no"
        for bad in ("auto; reboot", "custom", "", "YES", None):
            self.device.log.clear()
            result = self.apply("dark_mode", {"night": bad})
            self.assertEqual(result["effect"], "failed", bad)
            self.assertEqual(self.device.log, [], bad)
        self.assertEqual(self.session.journal.pending(), [])
        self.device.answers[CONFIG] = shown("night.txt")  # the allowed words still work
        self.assertEqual(self.apply("dark_mode", {"night": "no"})["effect"], "no-effect")

    def test_non_ascii_digits_are_refused_as_replayed_values(self):  # FR-F3
        for bad in ("\u0669\u0660", "\u0661\u0668\u0660"):  # Arabic-Indic digits, no ASCII digit in them
            self.device.log.clear()
            self.assertEqual(self.apply("rotation", {"rotation": bad})["effect"], "failed", bad)
            self.assertEqual(self.device.log, [], bad)
            self.assertEqual(self.apply("large_screen", {"density": bad})["effect"], "failed", bad)
            self.assertEqual(self.device.log, [], bad)

    def test_a_replayed_font_scale_or_density_out_of_range_is_failed_before_any_device_change(self):  # FR-F3
        for bad in (0, -1.0, 99, "big", "1.3", None, float("nan"), float("inf"), 10 ** 400):
            self.device.log.clear()
            self.assertEqual(self.apply("font_size", {"fontScale": bad})["effect"], "failed", bad)
            self.assertEqual(self.device.log, [], bad)
        for bad in (0, -5, 5, 5000, "dense", None, "9" * 5000, "1" + "0" * 400, "0" * 5000 + "284"):
            self.device.log.clear()
            self.assertEqual(self.apply("large_screen", {"density": bad})["effect"], "failed", bad)
            self.assertEqual(self.device.log, [], bad)
        self.assertEqual(self.session.journal.pending(), [])

    def test_font_scale_is_set_and_checked(self):  # FR-ST7
        self.device.settings["system font_scale"] = "1.0"
        self.assertIn(STRESSORS["font_size"]["pick"](random.Random(3), self.facts)["fontScale"], (1.3, 1.5, 2.0))
        self.after("settings put system font_scale 1.3", "font-1.3.txt")
        result = self.apply("font_size", {"fontScale": 1.3})
        self.assertEqual((result["effect"], result["label"]), ("applied", "font 1.3"))
        self.assertEqual(self.session.journal.pending()[0].original, "1.0")
        self.assertEqual(self.apply("font_size", {"fontScale": 2.0})["effect"], "no-effect")


class ValuesTest(DisplayTest):
    def test_values_come_from_the_rng_and_are_recorded(self):  # NFR-6, FR-F3
        for name in ("rotation", "large_screen", "dark_mode", "font_size"):
            first = STRESSORS[name]["pick"](random.Random(42), self.facts)
            self.assertEqual(first, STRESSORS[name]["pick"](random.Random(42), self.facts))
        self.assertIn(STRESSORS["rotation"]["pick"](random.Random(1), self.facts)["rotation"], (90, 180, 270))
        self.device.settings["system user_rotation"] = "0"
        result = self.apply("rotation", {"rotation": 270})
        self.assertEqual(result["values"], {"rotation": 270})
        self.assertEqual(self.device.settings["system user_rotation"], "3")  # recorded values are used as given

    def test_device_timeout_during_a_stressor_is_failed_not_raised(self):  # FR-K3
        def fail():
            raise DeviceTimeout("adb timed out")
        self.device.on("settings put system font_scale 1.3", fail)
        result = self.apply("font_size", {"fontScale": 1.3})
        self.assertEqual(result["effect"], "failed")
        self.assertIn("adb timed out", result["detail"])
        self.assertEqual((result["name"], result["values"]), ("font_size", {"fontScale": 1.3}))
        self.device.on("wm density", fail)
        self.assertEqual(self.apply("large_screen", {"density": 284})["effect"], "failed")



if __name__ == "__main__":
    unittest.main()
