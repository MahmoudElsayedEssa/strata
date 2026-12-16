import unittest

from tests.fakes import FakeDevice


class FakeDeviceTest(unittest.TestCase):
    def test_fake_device_answers_bytes_emulator_commands_and_streams(self):
        device = FakeDevice(
            settings={"system font_scale": "1.0"},
            binary={"screencap": b"\x89PNG\x00"},
            emu_answers={"avd snapshot load clean": "KO: no such snapshot"},
            streams=[["first", "second"], ["third"]],
        )
        self.assertEqual(device.exec_out("screencap"), b"\x89PNG\x00")
        self.assertEqual(device.exec_out("screenrecord"), b"")
        self.assertEqual(device.emu("avd snapshot load clean"), "KO: no such snapshot")
        self.assertEqual(device.emu("avd snapshot save x"), "OK")

        one = device.stream("logcat -b crash")
        self.assertTrue(one.alive())
        self.assertEqual(list(one.lines()), ["first", "second"])
        self.assertFalse(one.alive())
        two = device.stream("logcat")
        self.assertEqual(list(two.lines()), ["third"])
        empty = device.stream("logcat")
        self.assertEqual(list(empty.lines()), [])
        self.assertFalse(empty.alive())
        stopped = FakeDevice(streams=[["a"]]).stream("logcat")
        stopped.stop()
        self.assertFalse(stopped.alive())

        self.assertEqual(device.log, [
            "exec-out screencap", "exec-out screenrecord",
            "emu avd snapshot load clean", "emu avd snapshot save x",
            "stream logcat -b crash", "stream logcat", "stream logcat",
        ])
        self.assertEqual(device.shell("settings get system font_scale"), "1.0")
        device.shell("settings put system font_scale 2.0")
        self.assertEqual(device.settings["system font_scale"], "2.0")
        self.assertEqual(device.log[-2:], ["settings get system font_scale", "settings put system font_scale 2.0"])


if __name__ == "__main__":
    unittest.main()
