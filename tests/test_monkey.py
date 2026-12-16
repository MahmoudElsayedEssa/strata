import tempfile
import unittest
from pathlib import Path

from strata import journal as journal_module
from strata import monkey
from strata.adb import DeviceTimeout
from strata.journal import Journal
from strata.monkey import put_script, run
from tests.fakes import FakeDevice

FIXTURES = Path(__file__).parent / "fixtures" / "device"
RECORDED = FIXTURES / "xiaomi-25080RABDG-api37"
WRITTEN = FIXTURES / "written" / "input"
PACKAGE = "com.etisalat"
FILE = "/data/local/tmp/strata-burst.mks"
COMMAND = f"monkey -p {PACKAGE} -f {FILE} --throttle 250 -v 1"


def text(folder, name):
    return (folder / name).read_text(encoding="utf-8")


class ScriptTests(unittest.TestCase):
    def test_script_is_written_through_the_journal_after_removing_a_leftover(self):
        with tempfile.TemporaryDirectory() as folder:
            device = FakeDevice()
            journal = Journal(device, "s1", Path(folder))
            put_script(device, journal, "type= raw events\nTap(1,2)\n")
            ls = f"ls {FILE} 2>/dev/null"
            heredoc = f"cat > {FILE} <<'STRATA_EOF'\ntype= raw events\nTap(1,2)\nSTRATA_EOF"
            self.assertEqual(device.log, [f"rm -f {FILE}", ls, heredoc, ls])
            self.assertEqual(monkey.SCRIPT_FILE, FILE)
            self.assertEqual(monkey.SCRIPT_KEY, f"file:{FILE}")
            (entry,) = journal.pending()
            self.assertEqual((entry.key, entry.restore, entry.read), (monkey.SCRIPT_KEY, f"rm -f {FILE}", ls))
            self.assertEqual(entry.original, "")

    def test_a_text_without_a_final_newline_still_closes_the_heredoc_on_its_own_line(self):
        with tempfile.TemporaryDirectory() as folder:
            device = FakeDevice()
            put_script(device, Journal(device, "s1", Path(folder)), "Tap(1,2)")
            self.assertIn(f"cat > {FILE} <<'STRATA_EOF'\nTap(1,2)\nSTRATA_EOF", device.log)


class RunTests(unittest.TestCase):
    def test_monkey_runs_the_script_with_the_package_guard_and_throttle(self):
        device = FakeDevice(answers={COMMAND: "Events injected: 5\n// Monkey finished\n"})
        run(device, PACKAGE, 250, 100)
        self.assertEqual(device.log, [COMMAND, f"rm -f {FILE}"])

    def test_the_timeout_grows_with_events_and_throttle_unless_given(self):
        seen = []

        class Recording(FakeDevice):
            def shell(self, command, timeout=30):
                seen.append((command, timeout))
                return "Events injected: 1\n// Monkey finished\n"

        run(Recording(), PACKAGE, 250, 100)
        run(Recording(), PACKAGE, 250, 100, timeout=9)
        self.assertEqual(seen[0], (COMMAND, 30 + 100 * 350 / 1000))
        self.assertEqual(seen[2], (COMMAND, 9))

    def test_a_package_that_is_not_a_package_name_never_reaches_the_shell(self):
        device = FakeDevice()
        with self.assertRaises(ValueError):
            run(device, "com.x; reboot", 250, 10)
        self.assertEqual(device.log, [])

    def test_recorded_run_gives_events_injected_and_finished(self):
        output = text(RECORDED, "monkey-script-run.txt")
        result = monkey.parse(output, PACKAGE)
        self.assertEqual((result.injected, result.finished), (36, True))
        self.assertIsNone(result.crash)
        self.assertIsNone(result.anr)
        self.assertIsNone(result.error)
        device = FakeDevice(answers={COMMAND: output})
        self.assertEqual(run(device, PACKAGE, 250, 40).injected, 36)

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

    def test_monkey_that_does_not_finish_is_stopped_and_reported(self):
        device = FakeDevice()

        def hang():
            raise DeviceTimeout("slow")

        device.on(COMMAND, hang)
        result = run(device, PACKAGE, 250, 100, timeout=12)
        self.assertEqual(result.error, "Monkey did not finish within 12 s")
        self.assertEqual(device.log, [COMMAND, journal_module.STOP_MONKEY, f"rm -f {FILE}"])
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
