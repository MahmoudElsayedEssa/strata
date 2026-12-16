import unittest
from pathlib import Path

from strata.detectors import Detection, LeakWait, LogScanner, elapsed, escaped, parse_line, process_death, seconds

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written" / "detectors"
PACKAGE = "com.etisalat"
PREFIXES = ["com.etisalat."]


def fixture(name):
    return [line for line in (WRITTEN / name).read_text(encoding="utf-8").splitlines() if line]


def log(time, pid, tag, message, level="E", tid=None):
    return "%s %5d %5d %s %s: %s" % (time, pid, tid or pid, level, tag, message)


def scan(lines, package=PACKAGE, prefixes=PREFIXES, **kwargs):
    scanner = LogScanner(package, prefixes, **kwargs)
    found = []
    for line in lines:
        found += scanner.feed(line)
    return found + scanner.flush(), scanner


def leak_result(leaks, section="APPLICATION LEAKS", head=True, end=True, time="12-16 10:50:09.800"):
    """LeakCanary 2.x result text: `leaks` are (bytes, class, signature); the order is bytes, Signature, trace."""
    def row(text):
        return log(time, 31687, "LeakCanary", text, level="D", tid=31740)

    rule = "=" * 36
    rows = [rule, "HEAP ANALYSIS RESULT", rule] if head else []
    rows += ["%d %s" % (len(leaks), section), ""]
    for size, name, signature in leaks:
        rows += ["%s bytes retained by leaking objects" % size, "Signature: " + signature, "┬───", "│ GC Root: System class", "│",
                 "├─ %s class" % name, "│    ↓ static Holder.field", "│                ~~~~~", "╰→ %s instance" % name,
                 "     Leaking: YES (ObjectWatcher was watching this)", ""]
    if end:
        rows.append(rule)
    return [row(text) for text in rows]


def crash_lines(process, pid, frames, time="12-16 11:00:00.000", exception="java.lang.NullPointerException: boom"):
    head = [log(time, pid, "AndroidRuntime", "FATAL EXCEPTION: main"),
            log(time, pid, "AndroidRuntime", "Process: %s, PID: %d" % (process, pid)),
            log(time, pid, "AndroidRuntime", exception)]
    return head + [log(time, pid, "AndroidRuntime", "\tat " + frame) for frame in frames]


class JavaCrashTest(unittest.TestCase):
    def test_java_crash_gives_type_and_first_app_frame(self):
        lines = crash_lines(PACKAGE, 4242, [
            "android.view.View.performClick(View.java:7506)",
            "com.etisalat.mvvm.presentation.Cards.bind(Cards.kt:19)",
            "com.etisalat.mvvm.presentation.Home.onResume(Home.kt:70)"])
        found, _ = scan(lines)
        self.assertEqual(len(found), 1)
        crash = found[0]
        self.assertIsInstance(crash, Detection)
        self.assertEqual(crash.kind, "crash")
        self.assertEqual(crash.signature, "java.lang.NullPointerException|com.etisalat.mvvm.presentation.Cards.bind(Cards.kt)")
        self.assertEqual(crash.frame, "com.etisalat.mvvm.presentation.Cards.bind(Cards.kt)")
        self.assertEqual((crash.pid, crash.time, crash.approximate), (4242, "12-16 11:00:00.000", False))
        self.assertEqual(crash.stack[0], "Process: com.etisalat, PID: 4242")
        self.assertIn("at com.etisalat.mvvm.presentation.Cards.bind(Cards.kt:19)", crash.stack)
        self.assertIn("NullPointerException", crash.detail)

    def test_crash_with_caused_by_uses_the_root_cause(self):
        found, _ = scan(fixture("crash.txt"))
        self.assertEqual([d.kind for d in found], ["crash"])
        crash = found[0]
        self.assertEqual(crash.signature, "java.lang.IllegalStateException|com.etisalat.mvvm.presentation.screens.home.HomeViewModel.loadCards(HomeViewModel.kt)")
        self.assertEqual(crash.pid, 31687)
        self.assertEqual(crash.time, "12-16 10:15:02.101")
        self.assertTrue(any(line.startswith("Caused by: java.lang.IllegalStateException") for line in crash.stack))

    def test_crash_of_another_package_is_ignored(self):
        found, _ = scan(crash_lines("com.other.app", 4300, ["com.etisalat.Fake.call(Fake.kt:1)"]))
        self.assertEqual(found, [])
        found, _ = scan(crash_lines("com.etisalatx", 4301, ["com.etisalat.Fake.call(Fake.kt:1)"]))
        self.assertEqual(found, [])
        found, _ = scan(crash_lines("com.etisalat:remote", 4302, ["com.etisalat.Fake.call(Fake.kt:1)"]))
        self.assertEqual([d.kind for d in found], ["crash"])

    def test_crash_without_an_app_frame_uses_the_first_frame(self):
        lines = crash_lines(PACKAGE, 4242, ["java.util.ArrayList.get(ArrayList.java:437)", "android.os.Handler.dispatchMessage(Handler.java:106)"],
                            exception="java.lang.IndexOutOfBoundsException: Index: 0")
        found, _ = scan(lines)
        self.assertEqual(found[0].signature, "java.lang.IndexOutOfBoundsException|java.util.ArrayList.get(ArrayList.java)")

    def test_a_block_ends_when_the_log_moves_on_not_only_at_the_end(self):
        lines = crash_lines(PACKAGE, 4242, ["com.etisalat.A.b(A.kt:1)"])
        scanner = LogScanner(PACKAGE, PREFIXES)
        self.assertEqual([found for line in lines for found in scanner.feed(line)], [])
        later = log("12-16 11:00:05.000", 900, "ActivityManager", "something else", level="I")
        self.assertEqual([d.kind for d in scanner.feed(later)], ["crash"])
        self.assertEqual(scanner.flush(), [])

    def test_lines_of_other_processes_between_crash_lines_do_not_split_it(self):
        lines = crash_lines(PACKAGE, 4242, ["com.etisalat.A.b(A.kt:1)", "com.etisalat.A.c(A.kt:2)"])
        noise = log("12-16 11:00:00.000", 777, "Other", "noise", level="I")
        found, _ = scan(lines[:3] + [noise] + lines[3:])
        self.assertEqual(len(found), 1)
        self.assertIn("at com.etisalat.A.c(A.kt:2)", found[0].stack)


class NativeCrashTest(unittest.TestCase):
    def test_native_crash_from_tombstone_lines(self):
        found, _ = scan(fixture("native-crash.txt"))
        self.assertEqual([d.kind for d in found], ["native-crash"])
        crash = found[0]
        self.assertEqual(crash.signature, "SIGSEGV|libetisalat-native.so (Java_com_etisalat_nativebridge_Bridge_crash)")
        self.assertEqual(crash.pid, 31687)
        self.assertEqual(crash.time, "12-16 10:20:11.500")
        self.assertTrue(any("signal 11 (SIGSEGV)" in line for line in crash.stack))

    def test_native_crash_without_an_app_library_uses_frame_zero(self):
        lines = [line for line in fixture("native-crash.txt") if "#01" not in line and "#02" not in line]
        found, _ = scan(lines)
        self.assertEqual(found[0].signature, "SIGSEGV|libart.so (art::Thread::Foo)")

    def test_native_crash_of_another_package_gives_nothing(self):
        lines = [line.replace(">>> com.etisalat <<<", ">>> com.other.app <<<") for line in fixture("native-crash.txt")]
        found, _ = scan(lines)
        self.assertEqual(found, [])


class AnrTest(unittest.TestCase):
    def test_anr_takes_the_component_and_the_reason_line(self):
        found, _ = scan(fixture("anr.txt"))
        self.assertEqual([d.kind for d in found], ["anr"])
        anr = found[0]
        self.assertEqual(anr.signature, "com.etisalat/.mvvm.presentation.screens.home.MainActivity|Input dispatching timed out")
        self.assertEqual(anr.frame, "com.etisalat/.mvvm.presentation.screens.home.MainActivity")
        self.assertEqual((anr.pid, anr.time), (31687, "12-16 10:30:05.200"))
        self.assertIn("5003ms", anr.detail)

    def test_anr_signature_has_no_digits_or_times(self):
        first = log("12-16 12:00:00.000", 900, "ActivityManager", "ANR in com.etisalat")
        service = lambda ms: log("12-16 12:00:00.000", 900, "ActivityManager", "Reason: executing service com.etisalat/.sync.SyncService2 (waited %dms, 2 of 3)" % ms)
        one, _ = scan([first, log("12-16 12:00:00.000", 900, "ActivityManager", "PID: 31687"), service(20003)])
        two, _ = scan([first, log("12-16 12:00:00.000", 900, "ActivityManager", "PID: 31688"), service(20117)])
        self.assertEqual(one[0].signature, two[0].signature)
        self.assertEqual(one[0].signature, "com.etisalat|executing service com.etisalat/.sync.SyncService")

    def test_anr_of_another_package_is_ignored(self):
        lines = [line.replace("com.etisalat", "com.other.app") for line in fixture("anr.txt")]
        found, _ = scan(lines)
        self.assertEqual(found, [])


class ProcessDeathTest(unittest.TestCase):
    def death(self, **changes):
        arguments = dict(old_pids={100}, new_pids={200}, app_in_front=True, killed_by_stressor=False, crash_seen=False,
                         time="12-16 13:00:00.000", activity="com.etisalat.view.Home")
        arguments.update(changes)
        return process_death(**arguments)

    def test_process_death_without_a_crash_line(self):
        found = self.death()
        self.assertEqual((found.kind, found.signature, found.frame), ("process-death", "process-death|com.etisalat.view.Home", "com.etisalat.view.Home"))
        self.assertEqual((found.time, found.pid), ("12-16 13:00:00.000", 100))
        self.assertEqual(self.death(new_pids=set()).kind, "process-death")

    def test_no_process_death_when_a_stressor_a_crash_or_another_screen_explains_it(self):
        self.assertIsNone(self.death(killed_by_stressor=True))
        self.assertIsNone(self.death(crash_seen=True))
        self.assertIsNone(self.death(app_in_front=False))

    def test_no_process_death_when_the_pid_is_the_same_or_there_was_none(self):
        self.assertIsNone(self.death(new_pids={100}))
        self.assertIsNone(self.death(new_pids={100, 300}))
        self.assertIsNone(self.death(old_pids=set()))


class LeakTest(unittest.TestCase):
    def test_leak_signature_comes_from_leakcanary_and_is_approximate(self):
        found, _ = scan(fixture("leakcanary.txt"))
        self.assertEqual([d.kind for d in found], ["leak"])
        leak = found[0]
        self.assertEqual(leak.signature, "3f9c2a7be41d0c58a1b6d5e07f3a92c4b8e61d20")
        self.assertTrue(leak.approximate)
        self.assertEqual(leak.frame, "static ImageCache.activity")
        self.assertEqual(leak.pid, 31687)
        self.assertEqual(leak.time, "12-16 10:50:09.800")
        self.assertEqual(leak.stack[0], "48433 bytes retained by leaking objects")
        self.assertEqual(leak.stack[1:3], ["┬───", "│ GC Root: System class"])
        self.assertTrue(leak.stack[-1].startswith("Leaking: YES"))

    def test_leak_frame_falls_back_to_the_leaking_object_when_nothing_is_underlined(self):
        lines = [line for line in fixture("leakcanary.txt") if "~~~~" not in line]
        found, _ = scan(lines)
        self.assertEqual(found[0].frame, "com.etisalat.mvvm.presentation.screens.home.MainActivity")

    def test_two_leaks_in_one_result_each_get_their_own_trace_and_signature(self):
        for pids, package in ((None, "com.etisalat"), ({31687}, "com.other")):
            with self.subTest(pids=pids):
                found, _ = scan(leak_result([("11", package + ".A", "a-one"), ("22", package + ".B", "b-two")]), pids=pids)
                self.assertEqual([d.signature for d in found], ["a-one", "b-two"])
                self.assertEqual(found[0].stack[0], "11 bytes retained by leaking objects")
                self.assertEqual(found[1].stack[0], "22 bytes retained by leaking objects")
                self.assertNotIn("A instance", " ".join(found[1].stack))
                self.assertNotIn("B instance", " ".join(found[0].stack))
                self.assertTrue(all(d.pid == 31687 for d in found))

    def test_each_leak_is_judged_by_its_own_trace(self):
        found, _ = scan(leak_result([("11", "com.other.A", "a-one"), ("22", "com.etisalat.B", "b-two")]))
        self.assertEqual([d.signature for d in found], ["b-two"])

    def test_a_leak_ends_at_the_next_section_line_or_the_gap(self):
        lines = leak_result([("11", "com.etisalat.A", "a-one")], end=False)
        scanner = LogScanner(PACKAGE, PREFIXES)
        found = []
        for line in lines:
            found += scanner.feed(line)
        self.assertEqual(found, [])
        found = scanner.feed(log("12-16 10:50:20.000", 900, "App", "later", level="I"))
        self.assertEqual([d.signature for d in found], ["a-one"])
        lines = leak_result([("11", "com.etisalat.A", "a-one")], end=True)
        found, _ = scan(lines)
        self.assertEqual([d.signature for d in found], ["a-one"])

    def test_library_leaks_are_not_reported(self):
        found, _ = scan(fixture("leakcanary.txt"))
        self.assertNotIn("77aa11bb22cc33dd44ee55ff66aa77bb88cc99dd", [d.signature for d in found])
        lines = leak_result([("11", "com.etisalat.A", "a-one")], section="LIBRARY LEAKS")
        found, _ = scan(lines)
        self.assertEqual(found, [])
        lines = leak_result([("11", "com.etisalat.A", "a-one")]) + leak_result([("33", "com.etisalat.L", "lib-three")], section="LIBRARY LEAKS", head=False)
        found, _ = scan(lines)
        self.assertEqual([d.signature for d in found], ["a-one"])

    def test_leak_of_another_process_is_ignored(self):
        lines = [line.replace("com.etisalat", "com.other.app") for line in fixture("leakcanary.txt")]
        found, _ = scan(lines, pids={555})
        self.assertEqual(found, [])
        found, _ = scan(lines, pids={31687})
        self.assertEqual([d.kind for d in found], ["leak"])

    def test_heap_dump_is_noise_not_a_finding(self):
        scanner = LogScanner(PACKAGE, PREFIXES, pids={31687})
        self.assertFalse(scanner.heap_dumped)
        self.assertEqual(scanner.feed(fixture("leakcanary.txt")[0]), [])
        self.assertTrue(scanner.heap_dumped)
        scanner.reset_heap_dumped()
        self.assertFalse(scanner.heap_dumped)

    def test_heap_dump_counts_without_pids(self):  # FR-M7
        scanner = LogScanner(PACKAGE, PREFIXES)
        self.assertEqual(scanner.feed(fixture("leakcanary.txt")[0]), [])
        self.assertTrue(scanner.heap_dumped)
        self.assertTrue(scanner.analysis_running)

    def test_only_the_apps_own_real_heap_dump_counts(self):
        dump = fixture("leakcanary.txt")[0]
        scanner = LogScanner(PACKAGE, PREFIXES, pids={31687})
        for message in ("Not dumping heap yet (app is visible & < 5 threshold)", "not dumping the heap because of a leak in progress",
                        "Last heap dump was 2 seconds ago, not dumping heap"):
            scanner.feed(log("12-16 10:50:00.100", 31687, "LeakCanary", message, level="D"))
            self.assertFalse(scanner.heap_dumped, message)
            self.assertFalse(scanner.analysis_running, message)
        other = LogScanner(PACKAGE, PREFIXES, pids={555})
        other.feed(dump)
        self.assertFalse(other.heap_dumped)
        self.assertFalse(other.analysis_running)
        scanner.feed(dump)
        self.assertTrue(scanner.heap_dumped)
        self.assertTrue(scanner.analysis_running)

    def test_end_of_run_waits_for_a_running_leak_analysis_up_to_the_limit(self):
        class Clock:
            now = 0.0

            def __call__(self):
                return self.now

        clock = Clock()
        scanner = LogScanner(PACKAGE, PREFIXES, pids={31687})
        scanner.feed(fixture("leakcanary.txt")[0])
        self.assertTrue(scanner.analysis_running)
        wait = LeakWait(clock, 60)
        clock.now = 59.9
        self.assertTrue(wait.waiting(scanner.analysis_running))
        clock.now = 60.0
        self.assertFalse(wait.waiting(scanner.analysis_running))
        self.assertTrue(wait.timed_out)

        clock.now = 0.0
        quick = LeakWait(clock, 60)
        clock.now = 12.0
        for line in fixture("leakcanary.txt")[1:]:
            scanner.feed(line)
        self.assertFalse(scanner.analysis_running)
        self.assertFalse(quick.waiting(scanner.analysis_running))
        self.assertFalse(quick.timed_out)

    def test_no_wait_when_no_heap_was_dumped(self):
        wait = LeakWait(lambda: 0.0, 60)
        self.assertFalse(wait.waiting(LogScanner(PACKAGE, PREFIXES).analysis_running))


class StrictModeTest(unittest.TestCase):
    def test_strictmode_violation(self):
        found, _ = scan(fixture("strictmode.txt"))
        self.assertEqual([d.kind for d in found], ["strictmode"])
        violation = found[0]
        self.assertEqual(violation.signature, "android.os.strictmode.DiskReadViolation|com.etisalat.data.local.PrefsStore.read(PrefsStore.kt)")
        self.assertEqual((violation.pid, violation.time), (31687, "12-16 10:40:00.300"))

    def test_strictmode_header_of_api_26_and_27_names_the_violation_in_the_middle_of_the_line(self):
        time = "12-16 10:40:00.300"
        header = ("StrictMode policy violation; ~duration=2 ms: "
                  "android.os.StrictMode$StrictModeDiskReadViolation: policy=65599 violation=2")
        lines = [log(time, 31687, "StrictMode", header, level="D"),
                 log(time, 31687, "StrictMode", "\tat com.etisalat.data.local.PrefsStore.read(PrefsStore.kt:33)", level="D")]
        found, _ = scan(lines)
        self.assertEqual([d.signature for d in found],
                         ["android.os.StrictMode$StrictModeDiskReadViolation|com.etisalat.data.local.PrefsStore.read(PrefsStore.kt)"])

    def test_strictmode_of_another_process_without_an_app_frame_is_ignored(self):
        lines = [line for line in fixture("strictmode.txt") if "com.etisalat" not in line]
        found, _ = scan(lines)
        self.assertEqual(found, [])


class YearEndTest(unittest.TestCase):
    def open_crash(self):
        scanner = LogScanner(PACKAGE, PREFIXES)
        found = []
        for line in crash_lines(PACKAGE, 31687, ["com.etisalat.Main.run(Main.kt:1)"], time="12-31 23:59:59.900"):
            found += scanner.feed(line)
        self.assertEqual(found, [])
        return scanner

    def test_a_block_open_across_new_year_expires_by_the_gap(self):
        scanner = self.open_crash()
        found = scanner.feed(log("01-01 00:00:05.000", 900, "App", "later", level="I"))
        self.assertEqual([d.kind for d in found], ["crash"])

    def test_a_block_open_across_new_year_stays_open_within_the_gap(self):
        scanner = self.open_crash()
        self.assertEqual(scanner.feed(log("01-01 00:00:00.500", 900, "App", "soon", level="I")), [])
        self.assertEqual([d.kind for d in scanner.flush()], ["crash"])

    def test_seconds_between_two_times_over_a_month_end_is_one_second(self):
        for before, after in (("01-31 23:59:59.500", "02-01 00:00:00.500"), ("12-31 23:59:59.500", "01-01 00:00:00.500")):
            self.assertAlmostEqual(elapsed(seconds(before), seconds(after)), 1.0, places=3)


class InputEscapedTest(unittest.TestCase):
    def test_input_escaped_detection(self):
        found = escaped("show_touches", "0", "1", "12-16 14:00:00.000")
        self.assertEqual((found.kind, found.signature), ("input-escaped", "input-escaped|show_touches"))
        self.assertIn("show_touches", found.detail)
        self.assertIn("0", found.detail)
        self.assertIn("1", found.detail)
        self.assertEqual(found.time, "12-16 14:00:00.000")
        self.assertIsNone(escaped("show_touches", "0", "0", "12-16 14:00:00.000"))


class ParseLineTest(unittest.TestCase):
    def test_threadtime_line_is_split_and_other_text_is_not(self):
        parsed = parse_line(log("12-16 10:15:02.101", 31687, "DEBUG  ", "x: y", level="F", tid=5))
        self.assertEqual((parsed.time, parsed.pid, parsed.tid, parsed.tag, parsed.msg), ("12-16 10:15:02.101", 31687, 5, "DEBUG", "x: y"))
        self.assertIsNone(parse_line("--------- beginning of main"))


if __name__ == "__main__":
    unittest.main()
