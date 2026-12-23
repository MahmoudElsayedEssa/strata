import unittest

from tests.fakes import FakeDevice, inline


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
        taken = []
        inline(lambda: taken.extend(one.lines()))
        self.assertEqual(taken, ["first", "second"])
        self.assertIn("stream logcat -b crash", device.log)

    def test_a_log_is_quiet_after_its_lines_until_it_is_stopped(self):
        stream, taken = FakeDevice(streams=[["a", "b"]]).stream("logcat"), []
        inline(lambda: taken.extend(stream.lines()) or taken.append("ended"))
        self.assertEqual((taken, stream.alive(), stream.reason()), (["a", "b"], True, None))  # and waits for more
        stream.stop()
        self.assertFalse(stream.alive())

    def test_a_log_that_died_ends_and_says_why(self):
        stream = FakeDevice(streams=[["a"]], reasons=["adb exited with code 1"]).stream("logcat")
        self.assertIsNone(stream.reason())
        self.assertEqual(list(stream.lines()), ["a"])
        self.assertEqual((stream.alive(), stream.reason()), (False, "adb exited with code 1"))


if __name__ == "__main__":
    unittest.main()
