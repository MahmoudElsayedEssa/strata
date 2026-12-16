import io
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


class ExecOutTest(unittest.TestCase):
    def test_exec_out_returns_raw_bytes(self):
        calls = []
        raw = b"\x89PNG\r\n\x1a\n\x00\xff\r\n"

        def ok(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout=raw, stderr=b"")
        adb = Adb("/usr/local/bin/adb", "phone-1", run=ok)
        self.assertEqual(adb.exec_out("screencap"), raw)
        self.assertEqual(calls[0], ["/usr/local/bin/adb", "-s", "phone-1", "exec-out", "screencap"])

    def test_exec_out_timeout_becomes_device_timeout(self):
        def hung(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
        adb = Adb("/usr/local/bin/adb", "phone-1", run=hung)
        with self.assertRaises(DeviceTimeout) as caught:
            adb.exec_out("screencap", timeout=5)
        self.assertIn("screencap", str(caught.exception))


class EmuTest(unittest.TestCase):
    def test_emu_sends_a_console_command(self):
        calls = []

        def ok(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout=b"OK\r\n", stderr=b"")
        adb = Adb("/usr/local/bin/adb", "emulator-5554", run=ok)
        self.assertEqual(adb.emu("avd snapshot load clean"), "OK")
        self.assertEqual(calls[0], ["/usr/local/bin/adb", "-s", "emulator-5554", "emu", "avd", "snapshot", "load", "clean"])

    def test_emu_timeout_becomes_device_timeout(self):
        def hung(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
        adb = Adb("/usr/local/bin/adb", "emulator-5554", run=hung)
        with self.assertRaises(DeviceTimeout):
            adb.emu("avd snapshot load clean", timeout=5)


class FakeProcess:
    def __init__(self, data):
        self.stdout = io.BytesIO(data)
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if not self.terminated and self.stdout.tell() < len(self.stdout.getvalue()) else 0

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


class StreamTest(unittest.TestCase):
    def test_stream_yields_utf8_lines_and_says_when_it_ended(self):
        calls = []
        process = FakeProcess("12-16 10:00:00.000 E/App: \u0645\u0631\u062d\u0628\u0627\r\nsecond line\n".encode("utf-8") + b"bad \xff byte\n")

        def popen(args, **kwargs):
            calls.append(args)
            return process
        adb = Adb("/usr/local/bin/adb", "phone-1", popen=popen)
        stream = adb.stream("logcat -v threadtime")
        self.assertEqual(calls[0][:4], ["/usr/local/bin/adb", "-s", "phone-1", "shell"])
        self.assertIn("logcat -v threadtime", calls[0][4])
        self.assertTrue(stream.alive())
        lines = list(stream.lines())
        self.assertEqual(lines[0], "12-16 10:00:00.000 E/App: \u0645\u0631\u062d\u0628\u0627")
        self.assertEqual(lines[1], "second line")
        self.assertTrue(all(isinstance(line, str) for line in lines))
        self.assertIn("\ufffd", lines[2])
        self.assertFalse(stream.alive())

    def test_stop_terminates_the_process_and_ends_the_stream(self):
        process = FakeProcess(b"line\n")
        stream = Adb("/usr/local/bin/adb", "phone-1", popen=lambda args, **kwargs: process).stream("logcat")
        self.assertTrue(stream.alive())
        stream.stop()
        self.assertTrue(process.terminated)
        self.assertFalse(stream.alive())
        stream.stop()


if __name__ == "__main__":
    unittest.main()
