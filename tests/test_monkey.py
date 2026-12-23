import types
import unittest
from pathlib import Path

from strata import monkey
from strata.adb import DeviceLost, DeviceTimeout
from strata.journal import STOP_MONKEY
from strata.monkey import run
from tests.fakes import REMOVE_FILES, FakeDevice

FIXTURES = Path(__file__).parent / "fixtures" / "device"
RECORDED = FIXTURES / "xiaomi-25080RABDG-api37"
WRITTEN = FIXTURES / "written" / "input"
PACKAGE = "com.etisalat"
FILE = "/data/local/tmp/strata-burst.mks"
COMMAND = f"monkey -p {PACKAGE} -f {FILE} --throttle 250 -v 1 2>&1"
SCRIPT = "type= raw events\nTap(1,2)\n"
WRITE = f"cat > {FILE} <<'STRATA_EOF'\n{SCRIPT}STRATA_EOF"


def text(folder, name):
    return (folder / name).read_text(encoding="utf-8")


class ScriptTests(unittest.TestCase):
    def test_the_list_is_written_run_and_removed_by_one_command(self):
        sent = []
        device = types.SimpleNamespace(shell=lambda command, timeout: sent.append(command) or "Events injected: 2\n// Monkey finished")
        self.assertIsNone(run(device, PACKAGE, 250, "type= raw events\nTap(1,2)\n", 2).error)
        self.assertEqual(sent, [f"cat > {FILE} <<'STRATA_EOF' && {COMMAND}; rm -f {FILE}\ntype= raw events\nTap(1,2)\nSTRATA_EOF"])
        run(device, PACKAGE, 250, "Tap(1,2)", 2)  # a text without a last newline: the end of the list stays on its own line
        self.assertTrue(sent[1].endswith("\nTap(1,2)\nSTRATA_EOF"))

    def test_a_list_that_could_not_be_written_is_an_error(self):
        result = run(FakeDevice(), PACKAGE, 250, SCRIPT, 10)  # `&&` never started Monkey: nothing is printed
        self.assertEqual((result.injected, result.finished), (0, False))
        self.assertIn("nothing; is the storage of the device full?", result.error)


class AnswerTests(unittest.TestCase):
    def test_zero_injected_with_events_asked_and_no_crash_is_an_error(self):
        device = FakeDevice(answers={COMMAND: "Events injected: 0\n// Monkey finished\n"})
        result = run(device, PACKAGE, 250, SCRIPT, 10)
        self.assertEqual(result.error, "Monkey injected no events although 10 were listed")
        self.assertEqual(run(device, PACKAGE, 250, SCRIPT, 0).error, None)

    def test_zero_injected_after_a_crash_or_anr_is_not_that_error(self):
        output = "// CRASH: com.etisalat (pid 9)\n// Short Msg: boom\nEvents injected: 0\n"
        result = run(FakeDevice(answers={COMMAND: output}), PACKAGE, 250, SCRIPT, 10)
        self.assertIsNone(result.error)
        self.assertEqual(result.crash["pid"], 9)


class NeverRaisesTests(unittest.TestCase):
    @staticmethod
    def hang():
        raise DeviceTimeout("slow")

    def test_a_timed_out_stop_after_a_timed_out_monkey_is_reported_not_raised(self):
        device = FakeDevice()
        device.on(COMMAND, self.hang)
        device.on(STOP_MONKEY, self.hang)
        result = run(device, PACKAGE, 250, SCRIPT, 100, timeout=12)
        self.assertTrue(result.error.startswith("Monkey did not finish: "), result.error)
        self.assertIn("stopping it failed too", result.error)
        self.assertEqual(device.log, [WRITE, COMMAND, STOP_MONKEY])


class RunTests(unittest.TestCase):
    def test_monkey_runs_the_script_with_the_package_guard_and_throttle(self):
        device = FakeDevice(answers={COMMAND: "Events injected: 5\n// Monkey finished\n"})
        run(device, PACKAGE, 250, SCRIPT, 100)
        self.assertEqual(device.log, [WRITE, COMMAND])

    def test_the_timeout_grows_with_events_and_throttle_unless_given(self):
        seen = []

        class Recording(FakeDevice):
            def shell(self, command, timeout=30):
                seen.append((command, timeout))
                return "Events injected: 1\n// Monkey finished\n"

        run(Recording(), PACKAGE, 250, SCRIPT, 100)
        run(Recording(), PACKAGE, 250, SCRIPT, 100, timeout=9)
        self.assertEqual([timeout for _, timeout in seen], [30 + 100 * 350 / 1000, 9])

    def test_a_package_that_is_not_a_package_name_never_reaches_the_shell(self):
        device = FakeDevice()
        with self.assertRaises(ValueError):
            run(device, "com.x; reboot", 250, SCRIPT, 10)
        self.assertEqual(device.log, [])

    def test_recorded_run_gives_events_injected_and_finished(self):
        output = text(RECORDED, "monkey-script-run.txt")
        result = monkey.parse(output, PACKAGE)
        self.assertEqual((result.injected, result.finished), (36, True))
        self.assertIsNone(result.crash)
        self.assertIsNone(result.anr)
        self.assertIsNone(result.error)
        device = FakeDevice(answers={COMMAND: output})
        self.assertEqual(run(device, PACKAGE, 250, SCRIPT, 40).injected, 36)

    def test_crash_and_anr_are_read_from_monkey_output(self):
        crash = monkey.parse(text(WRITTEN, "monkey-crash.txt"), PACKAGE)
        self.assertEqual(crash.crash, {"process": PACKAGE, "pid": 12345, "shortMsg": "java.lang.NullPointerException"})
        self.assertEqual((crash.injected, crash.finished, crash.anr, crash.error), (21, False, None, None))
        anr = monkey.parse(text(WRITTEN, "monkey-anr.txt"), PACKAGE)
        self.assertEqual((anr.anr["process"], anr.anr["pid"]), (PACKAGE, 23456))
        self.assertTrue(anr.anr["reason"].startswith("Input dispatching timed out"))
        self.assertEqual((anr.injected, anr.crash, anr.error), (33, None, None))

    def test_an_anr_without_a_reason_line_uses_the_anr_in_line(self):
        output = "// NOT RESPONDING: com.etisalat (pid 5)\nANR in com.etisalat (com.etisalat/.Main)\nPID: 5\nEvents injected: 3\n"
        self.assertEqual(monkey.parse(output, PACKAGE).anr["reason"], "ANR in com.etisalat (com.etisalat/.Main)")

    def test_a_crash_of_a_process_of_the_package_counts(self):
        output = "// CRASH: com.etisalat:remote (pid 9)\n// Short Msg: boom\nEvents injected: 3\n"
        self.assertEqual(monkey.parse(output, PACKAGE).crash["process"], "com.etisalat:remote")

    def test_another_apps_crash_is_ignored(self):
        result = monkey.parse(text(WRITTEN, "monkey-other-app-crash.txt"), PACKAGE)
        self.assertEqual((result.injected, result.finished), (40, True))
        self.assertIsNone(result.crash)
        self.assertIsNone(result.error)
        similar = "// CRASH: com.etisalat.other (pid 9)\n// Short Msg: boom\nEvents injected: 3\n"
        self.assertIsNone(monkey.parse(similar, PACKAGE).crash)

    def test_the_words_of_monkey_are_kept_and_the_report_of_a_crash_is_not(self):  # FR-S7: it may be another app's
        for head, copied in (("// CRASH: com.bank (pid 9)", "// Short Msg: x\n// Long Msg: token abc\nof Ahmed\n// \tat com.bank.Pay\n//"),
                             ("// NOT RESPONDING: com.bank (pid 9)", "ANR in com.bank (com.bank/.Pay)\nReason: Ahmed\n 3% 12/com.chat: 2% user\n")):
            with self.subTest(head=head):
                result = monkey.parse("error: a word of the shell\n%s\n%s\n** Monkey aborted due to error.\nEvents injected: 4\n" % (head, copied), PACKAGE)
                self.assertEqual(result.tail.splitlines(), ["error: a word of the shell", head, "** Monkey aborted due to error.", "Events injected: 4"])
                cut_short = monkey.parse("%s\n%s" % (head, copied), PACKAGE)
                self.assertEqual(cut_short.error, "%s: %s" % (monkey.UNEXPECTED, head))

    def test_monkey_that_does_not_finish_is_stopped_its_list_removed_and_the_reason_said(self):
        for error in (DeviceTimeout("no answer within 12 s"), DeviceLost("device offline")):
            device = FakeDevice()

            def fail(error=error):
                raise error

            device.on(COMMAND, fail)
            result = run(device, PACKAGE, 250, SCRIPT, 100, timeout=12)
            self.assertEqual(result.error, f"Monkey did not finish: {error}")
            self.assertEqual(device.log, [WRITE, COMMAND, STOP_MONKEY, REMOVE_FILES])
            self.assertFalse(result.finished)

    def test_unexpected_output_is_an_error_never_a_pass(self):
        for output in ("", "/system/bin/sh: monkey: not found", "Error: something odd\nsecond line\n"):
            result = monkey.parse(output, PACKAGE)
            self.assertIsNotNone(result.error, output)
            self.assertTrue(result.error.startswith("Monkey printed something unexpected: "))
        self.assertTrue(monkey.parse("Error: x\nsecond line\n", PACKAGE).error.endswith("second line"))
        only_other = "// CRASH: com.other (pid 1)\n// Short Msg: x\n"
        self.assertIsNotNone(monkey.parse(only_other, PACKAGE).error)


if __name__ == "__main__":
    unittest.main()
