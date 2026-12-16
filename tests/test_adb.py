import subprocess
import unittest
from pathlib import Path

from strata.adb import Adb, AdbNotFound, DeviceTimeout, NoDevice, SeveralDevices, choose_device, find_adb, parse_devices

FIXTURES = Path(__file__).parent / "fixtures" / "adb"


def listing(name):
    return (FIXTURES / name).read_text()


class FindAdbTest(unittest.TestCase):
    def test_finds_adb_on_path_first(self):
        found = find_adb(env={"ANDROID_HOME": "/sdk"}, which=lambda _: "/usr/local/bin/adb", exists=lambda _: True)
        self.assertEqual(found, "/usr/local/bin/adb")

    def test_falls_back_to_android_home_then_sdk_root(self):
        home = find_adb(env={"ANDROID_HOME": "/sdk", "ANDROID_SDK_ROOT": "/root-sdk"}, which=lambda _: None, exists=lambda p: True)
        self.assertEqual(Path(home), Path("/sdk/platform-tools/adb"))
        root = find_adb(env={"ANDROID_SDK_ROOT": "/root-sdk"}, which=lambda _: None, exists=lambda p: True)
        self.assertEqual(Path(root), Path("/root-sdk/platform-tools/adb"))

    def test_missing_adb_says_how_to_fix(self):
        with self.assertRaises(AdbNotFound) as caught:
            find_adb(env={}, which=lambda _: None, exists=lambda _: False)
        self.assertIn("PATH", str(caught.exception))
        self.assertIn("ANDROID_HOME", str(caught.exception))


class ChooseDeviceTest(unittest.TestCase):
    def test_one_device_is_chosen(self):
        devices = parse_devices(listing("devices-one.txt"))
        self.assertEqual([(d.serial, d.model) for d in devices], [("rwjjs4emin5pqsuk", "25080RABDG")])
        self.assertEqual(choose_device(devices), "rwjjs4emin5pqsuk")

    def test_several_devices_need_a_serial(self):
        devices = parse_devices(listing("devices-two.txt"))
        with self.assertRaises(SeveralDevices) as caught:
            choose_device(devices)
        self.assertIn("rwjjs4emin5pqsuk", str(caught.exception))
        self.assertIn("emulator-5554", str(caught.exception))
        self.assertEqual(choose_device(devices, "emulator-5554"), "emulator-5554")

    def test_no_device_is_an_error(self):
        with self.assertRaises(NoDevice):
            choose_device(parse_devices(listing("devices-unusable.txt")))
        with self.assertRaises(NoDevice):
            choose_device(parse_devices("List of devices attached\n\n"))
        with self.assertRaises(NoDevice):
            choose_device(parse_devices(listing("devices-one.txt")), "emulator-5554")


class ShellTest(unittest.TestCase):
    def test_shell_timeout_becomes_device_timeout(self):
        def hung(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
        adb = Adb("/usr/local/bin/adb", "phone-1", run=hung)
        with self.assertRaises(DeviceTimeout) as caught:
            adb.shell("dumpsys meminfo com.example", timeout=5)
        self.assertIn("dumpsys meminfo com.example", str(caught.exception))

    def test_shell_returns_trimmed_output_for_the_chosen_serial(self):
        calls = []

        def ok(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout=b"1.0\r\n", stderr=b"")
        adb = Adb("/usr/local/bin/adb", "phone-1", run=ok)
        self.assertEqual(adb.shell("settings get system font_scale"), "1.0")
        self.assertEqual(calls[0], ["/usr/local/bin/adb", "-s", "phone-1", "shell", "settings get system font_scale"])


if __name__ == "__main__":
    unittest.main()
