import unittest

from tests.fakes import FakeDevice, FakeStream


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

    def test_fake_stream_behaves_like_the_real_one(self):
        device = FakeDevice(streams=[["a", "b", "c"], ["x"], ["y"]], reasons=[None, "adb exited with code 1: error: closed", "adb exited with code 1"])
        early = device.stream("logcat")
        lines = early.lines()
        self.assertEqual(next(lines), "a")
        lines.close()
        self.assertTrue(early.alive())
        self.assertIsNone(early.reason())
        self.assertEqual(list(early.lines()), ["b", "c"])
        self.assertEqual(list(early.lines()), [])
        self.assertFalse(early.alive())
        failed = device.stream("logcat")
        self.assertIsNone(failed.reason())
        self.assertEqual(list(failed.lines()), ["x"])
        self.assertEqual(failed.reason(), "adb exited with code 1: error: closed")
        stopped = device.stream("logcat")
        stopped.stop()
        self.assertIsNone(stopped.reason())
        self.assertEqual(list(stopped.lines()), [])

    def test_fake_stream_keeps_its_reason_after_stop_only_if_it_had_ended_by_itself(self):
        device = FakeDevice(streams=[["a"], ["b", "c"], ["d", "e"]], reasons=["gone", "never", "unused"])
        ended = device.stream("logcat")
        self.assertEqual(list(ended.lines()), ["a"])
        ended.stop()
        self.assertEqual(ended.reason(), "gone")
        cut = device.stream("logcat")
        for _ in cut.lines():
            cut.stop()
        self.assertIsNone(cut.reason())
        self.assertFalse(cut.alive())

    def test_fake_stream_with_no_lines_answers_reason_before_lines_are_read(self):
        self.assertEqual(FakeStream([], reason="x").reason(), "x")


if __name__ == "__main__":
    unittest.main()
