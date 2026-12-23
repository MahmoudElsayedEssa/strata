import re
import unittest
from pathlib import Path

from strata.device import device_key, choose_package, find_launcher, read_app, read_facts
from strata.errors import Refused
from strata.ready import after_logout
from tests.fakes import FakeDevice

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written"
SERIAL = "R58N1234ABC"
LAUNCHER_QUERY = "cmd package query-activities --brief -a android.intent.action.MAIN -c android.intent.category.LAUNCHER {}"


def fixture(name):
    return (WRITTEN / name).read_text(encoding="utf-8").strip()


def phone_answers():
    return {
        "getprop": fixture("getprop.txt"),
        "wm size": fixture("wm-size.txt"),
        "wm density": fixture("wm-density.txt"),
        "dumpsys battery": fixture("dumpsys-battery.txt"),
        "pm list packages": fixture("pm-list-packages.txt"),
        "pm list features": fixture("pm-list-features.txt"),
        "dumpsys package com.etisalat": fixture("dumpsys-package-com.etisalat.txt"),
        LAUNCHER_QUERY.format("com.etisalat"): fixture("launcher-query-com.etisalat.txt"),
    }


def phone(**changes):
    answers = phone_answers()
    answers.update(changes)
    return FakeDevice(answers=answers)


def launcher_text(*activities):
    lines = [f"{len(activities)} activities found:"]
    for index, activity in enumerate(activities):
        lines += [f"  Activity #{index}:", "    priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false", f"    {activity}"]
    return "\n".join(lines)


class DeviceFactsTest(unittest.TestCase):
    def test_device_facts_are_read_for_the_report(self):
        facts = read_facts(phone(), SERIAL)
        self.assertEqual((facts.model, facts.manufacturer), ("25080RABDG", "Xiaomi"))
        self.assertEqual((facts.android, facts.api, facts.abi), ("17", 37, "arm64-v8a"))
        self.assertEqual((facts.size, facts.density), ("1280x2772", 480))
        self.assertEqual((facts.size_override, facts.density_override), (None, None))
        self.assertEqual((facts.battery_level, facts.battery_temp_c), (85, 31.0))
        self.assertTrue(facts.telephony)

    def test_a_size_and_density_override_is_reported(self):
        device = phone(**{"wm size": "Physical size: 1280x2772\nOverride size: 2560x1600", "wm density": "Physical density: 480\nOverride density: 240"})
        facts = read_facts(device, SERIAL)
        self.assertEqual((facts.size, facts.size_override), ("1280x2772", "2560x1600"))
        self.assertEqual((facts.density, facts.density_override), (480, 240))

    def test_emulator_and_network_connection_are_recognised(self):
        usb = read_facts(phone(), SERIAL)
        self.assertEqual((usb.emulator, usb.network_adb), (False, False))
        by_serial = read_facts(phone(), "emulator-5554")
        self.assertTrue(by_serial.emulator)
        by_property = read_facts(phone(getprop=fixture("getprop.txt") + "\n[ro.kernel.qemu]: [1]"), SERIAL)
        self.assertTrue(by_property.emulator)
        for serial in ("192.168.1.20:5555", "adb-R58N1234ABC-xYz._adb-tls-connect._tcp"):
            self.assertTrue(read_facts(phone(), serial).network_adb, serial)

    def test_emulator_is_recognised_by_boot_qemu_and_hardware(self):
        base = fixture("getprop.txt")
        for extra in ("[ro.boot.qemu]: [1]", "[ro.hardware]: [ranchu]", "[ro.hardware]: [goldfish]"):
            facts = read_facts(phone(getprop=base + "\n" + extra), "192.168.1.5:5555")
            self.assertTrue(facts.emulator, extra)
            self.assertTrue(facts.network_adb, extra)
        for extra in ("[ro.boot.qemu]: [0]", "[ro.hardware]: [qcom]", "[ro.hardware]: [ranchu_phone]",
                      "[ro.hardware]: [goldfish2]", "[ro.hardware]: [Ranchu]"):
            self.assertFalse(read_facts(phone(getprop=base + "\n" + extra), SERIAL).emulator, extra)
        xiaomi = read_facts(phone(), SERIAL)
        self.assertEqual((xiaomi.emulator, xiaomi.network_adb), (False, False))

    def test_missing_sdk_level_is_refused(self):
        # Pins behaviour that already exists, so it passes at once.
        no_sdk = "\n".join(line for line in fixture("getprop.txt").splitlines() if "ro.build.version.sdk" not in line)
        with self.assertRaises(Refused) as caught:
            read_facts(phone(getprop=no_sdk), SERIAL)
        self.assertIn(SERIAL, str(caught.exception))
        self.assertIn("API level", str(caught.exception))

    def test_device_below_api_26_is_refused(self):
        old = fixture("getprop.txt").replace("[37]", "[25]")
        with self.assertRaises(Refused) as caught:
            read_facts(phone(getprop=old), SERIAL)
        self.assertIn("25", str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_reading_facts_changes_nothing_on_the_device(self):
        device = phone()
        facts = read_facts(device, SERIAL)
        read_app(device, "com.etisalat")
        allowed = {"getprop", "wm size", "wm density", "dumpsys battery", "pm list packages", "pm list features", "dumpsys package com.etisalat", LAUNCHER_QUERY.format("com.etisalat")}
        self.assertTrue(device.log)
        self.assertEqual(set(device.log) - allowed, set())
        self.assertEqual(device.settings, {})
        self.assertEqual(facts.api, 37)


class PackageTest(unittest.TestCase):
    def test_the_installed_package_is_used(self):
        device = phone()
        self.assertEqual(choose_package(device, ["com.etisalat", "com.etisalat_testing"]), "com.etisalat")
        only_testing = phone(**{"pm list packages": "package:com.etisalat_testing\npackage:com.miui.home"})
        self.assertEqual(choose_package(only_testing, ["com.etisalat", "com.etisalat_testing"]), "com.etisalat_testing")
        prefix_only = phone(**{"pm list packages": "package:com.etisalat_testing"})
        with self.assertRaises(Refused):
            choose_package(prefix_only, ["com.etisalat"])

    def test_both_packages_installed_need_package_flag(self):
        both = phone(**{"pm list packages": "package:com.etisalat\npackage:com.etisalat_testing"})
        with self.assertRaises(Refused) as caught:
            choose_package(both, ["com.etisalat", "com.etisalat_testing"])
        message = str(caught.exception)
        self.assertTrue(re.search(r"\bcom\.etisalat\b(?!_)", message), message)
        for text in ("com.etisalat_testing", "--package"):
            self.assertIn(text, message)
        self.assertEqual(choose_package(both, ["com.etisalat", "com.etisalat_testing"], chosen="com.etisalat_testing"), "com.etisalat_testing")

    def test_package_flag_outside_the_profile_is_refused(self):
        other = phone(**{"pm list packages": "package:com.etisalat\npackage:com.other"})
        with self.assertRaises(Refused) as caught:
            choose_package(other, ["com.etisalat"], chosen="com.other")
        message = str(caught.exception)
        self.assertIn("com.other", message)
        self.assertIn("com.etisalat", message)
        self.assertIn("profile", message)

    def test_no_profile_package_installed_is_refused(self):
        with self.assertRaises(Refused) as caught:
            choose_package(phone(), ["com.example.none"])
        self.assertIn("com.example.none", str(caught.exception))


class AppTest(unittest.TestCase):
    def test_app_launcher_is_named_and_leakcanary_is_never_used(self):
        app = read_app(phone(), "com.etisalat")
        self.assertEqual(app.launcher, "com.etisalat/.IconDefault")
        self.assertEqual(app.launch_command, "am start -W -n com.etisalat/.IconDefault")
        profile_wins = read_app(phone(), "com.etisalat", launcher_activity="com.etisalat/.Splash")
        self.assertEqual(profile_wins.launcher, "com.etisalat/.Splash")
        two = launcher_text("com.etisalat/.IconDefault", "com.etisalat/.IconAlt")
        with self.assertRaises(Refused) as caught:
            read_app(phone(**{LAUNCHER_QUERY.format("com.etisalat"): two}), "com.etisalat")
        for text in (".IconDefault", ".IconAlt", "launcher_activity"):
            self.assertIn(text, str(caught.exception))

    def test_app_with_only_a_leakcanary_launcher_is_refused(self):
        only_leak = launcher_text("com.etisalat/leakcanary.internal.activity.LeakLauncherActivity")
        with self.assertRaises(Refused):
            read_app(phone(**{LAUNCHER_QUERY.format("com.etisalat"): only_leak}), "com.etisalat")

    def test_profile_launcher_of_another_package_or_leakcanary_is_refused(self):
        for activity, why in (("com.other/.Main", "package"), ("com.etisalat/leakcanary.internal.activity.LeakLauncherActivity", "LeakCanary")):
            with self.assertRaises(Refused) as caught:
                find_launcher(phone(), "com.etisalat", activity)
            self.assertIn(activity, str(caught.exception))
            self.assertIn(why, str(caught.exception))
        self.assertEqual(find_launcher(phone(), "com.etisalat", "com.etisalat/.Splash"), "com.etisalat/.Splash")

    def test_app_facts_are_read(self):
        app = read_app(phone(), "com.etisalat")
        self.assertEqual((app.package, app.version_name, app.version_code, app.debuggable), ("com.etisalat", "88.8.8", 888, True))

    def test_read_app_fills_last_update_time(self):
        # FR-SC8: the run's start build is known, so after_logout can compare the snapshot with it
        app = read_app(phone(), "com.etisalat")
        self.assertEqual(app.last_update_time, "2026-12-10 09:41:09")
        no_time = fixture("dumpsys-package-com.etisalat.txt").replace("lastUpdateTime=", "lastUpdate=")
        self.assertIsNone(read_app(phone(**{"dumpsys package com.etisalat": no_time}), "com.etisalat").last_update_time)
        after = FakeDevice(answers={"dumpsys package com.etisalat": fixture("dumpsys-package-com.etisalat.txt")})
        profile = {"snapshot": "clean"}
        self.assertEqual(after_logout(after, profile, app, True)[0], "continue")

    def test_app_that_is_not_debuggable_is_refused(self):
        release = fixture("dumpsys-package-com.etisalat.txt").replace("pkgFlags=[ DEBUGGABLE HAS_CODE", "pkgFlags=[ HAS_CODE").replace("flags=[ DEBUGGABLE", "flags=[")
        with self.assertRaises(Refused) as caught:
            read_app(phone(**{"dumpsys package com.etisalat": release}), "com.etisalat")
        self.assertIn("debuggable", str(caught.exception).lower())
        self.assertEqual(caught.exception.exit_code, 2)

    def test_unreadable_debuggable_flag_is_refused(self):
        no_flags = "\n".join(line for line in fixture("dumpsys-package-com.etisalat.txt").splitlines() if "pkgFlags" not in line)
        with self.assertRaises(Refused) as caught:
            read_app(phone(**{"dumpsys package com.etisalat": no_flags}), "com.etisalat")
        self.assertIn("could not be read", str(caught.exception))



class DeviceKeyTest(unittest.TestCase):
    def test_one_phone_is_one_device_over_a_cable_and_over_the_network(self):
        for serial in ("abc123", "192.168.1.5:5555", "adb-abc123-x._adb-tls-connect._tcp"):
            self.assertEqual(device_key(serial, "abc123"), "abc123")

    def test_a_device_with_no_number_of_its_own_keeps_the_adb_serial(self):
        for own in ("", None, "unknown", "0123456789ABCDEF", "00000000", "EMULATOR36X1"):
            self.assertEqual(device_key("192.168.1.5:5555", own), "192.168.1.5:5555", own)
        self.assertEqual(device_key("emulator-5554", "abc123"), "emulator-5554")


if __name__ == "__main__":
    unittest.main()
