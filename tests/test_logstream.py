import threading
import unittest
from pathlib import Path

from strata import redact
from strata.logstream import Keeper, LogStream
from tests.fakes import FakeDevice

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written" / "detectors"
PACKAGE = "com.etisalat"
START = "12-16 10:00:00.000"


def fixture(name):
    return [line for line in (WRITTEN / name).read_text(encoding="utf-8").splitlines() if line]


def log(time, pid, tag, message, level="I"):
    return "%s %5d %5d %s %s: %s" % (time, pid, pid, level, tag, message)


def inline(target):
    target()


def profile(**changes):
    base = {"http_patterns": dict(redact.DEFAULT_HTTP_PATTERNS), "http_tags": list(redact.HTTP_TAGS), "redact_patterns": []}
    base.update(changes)
    return base


class LogStreamTest(unittest.TestCase):
    def test_stream_starts_from_a_device_timestamp(self):
        device = FakeDevice(streams=[[]])
        LogStream(device, START, spawn=inline)
        self.assertEqual(device.log, ["stream logcat -v threadtime -T '12-16 10:00:00.000'"])

    def test_dead_stream_restarts_from_the_last_line_and_notes_the_gap(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:02.000", 100, "App", "two")
        c = log("12-16 10:00:02.000", 101, "App", "three")
        d = log("12-16 10:00:03.000", 100, "App", "four")
        device = FakeDevice(streams=[[a, b, c], [b, c, d]], reasons=["adb exited with code 1: device offline"])
        stream = LogStream(device, START, spawn=inline)
        self.assertEqual(list(stream.lines()), [a, b, c, d])
        self.assertEqual(device.log[1], "stream logcat -v threadtime -T '12-16 10:00:02.000'")
        self.assertEqual(stream.gaps, [{"after": "12-16 10:00:02.000", "reason": "adb exited with code 1: device offline"}])
        self.assertEqual(list(stream.lines()), [])

    def test_a_stream_that_ends_cleanly_is_restarted_and_the_gap_says_so(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:02.000", 100, "App", "two")
        device = FakeDevice(streams=[[a], [a, b]])
        stream = LogStream(device, START, spawn=inline)
        self.assertEqual(list(stream.lines()), [a, b])
        self.assertEqual(len(stream.gaps), 1)
        self.assertEqual(stream.gaps[0]["after"], "12-16 10:00:01.000")
        self.assertTrue(stream.gaps[0]["reason"])

    def test_a_restart_that_finds_nothing_is_tried_again_at_the_next_read_only(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = FakeDevice(streams=[[a]])
        stream = LogStream(device, START, spawn=inline)
        self.assertEqual(list(stream.lines()), [a])
        self.assertEqual(sum(1 for entry in device.log if entry.startswith("stream ")), 2)
        self.assertEqual(list(stream.lines()), [])
        self.assertEqual(sum(1 for entry in device.log if entry.startswith("stream ")), 3)

    def test_a_stuck_stream_never_blocks_the_reader(self):
        reached, release = threading.Event(), threading.Event()
        first = log("12-16 10:00:01.000", 100, "App", "one")

        class StuckStream:
            def __init__(self):
                self.stopped = False

            def lines(self):
                yield first
                reached.set()
                release.wait(10)

            def alive(self):
                return not self.stopped

            def reason(self):
                return None

            def stop(self):
                self.stopped = True

        class StuckDevice(FakeDevice):
            def stream(self, command):
                self.log.append("stream " + command)
                return StuckStream()

        stream = LogStream(StuckDevice(), START)
        self.addCleanup(release.set)
        self.assertTrue(reached.wait(10))
        self.assertEqual(list(stream.lines()), [first])
        self.assertEqual(list(stream.lines()), [])
        self.assertEqual(stream.gaps, [])
        stream.stop()
        self.assertEqual(list(stream.lines()), [])

    def test_after_stop_nothing_more_is_read_or_restarted(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = FakeDevice(streams=[[a], [a]])
        stream = LogStream(device, START, spawn=inline)
        stream.stop()
        self.assertEqual(list(stream.lines()), [])
        self.assertEqual(sum(1 for entry in device.log if entry.startswith("stream ")), 1)


class KeeperTest(unittest.TestCase):
    def keeper(self, **changes):
        return Keeper(PACKAGE, profile(**changes))

    def test_app_pids_follow_start_proc_lines_and_boundary_reads(self):
        keeper = self.keeper()
        own = log("12-16 10:00:00.000", 31687, "App", "hello")
        self.assertIsNone(keeper.store(own))
        start = log("12-16 10:00:00.100", 900, "ActivityManager", "Start proc 31687:com.etisalat/u0a234 for next-top-activity {com.etisalat/.Main}")
        self.assertIsNotNone(keeper.store(start))
        self.assertEqual(keeper.pids, {31687})
        self.assertEqual(keeper.store(own), own)
        keeper.store(log("12-16 10:00:00.200", 900, "ActivityManager", "Start proc 4000:com.other.app/u0a999 for service {com.other.app/.S}"))
        self.assertEqual(keeper.pids, {31687})
        keeper.store(log("12-16 10:00:00.300", 900, "ActivityManager", "Start proc 31688:com.etisalat:remote/u0a234 for service {com.etisalat/.S}"))
        self.assertEqual(keeper.pids, {31687, 31688})

        keeper.see_pids({31700})
        self.assertEqual(keeper.pids, {31687, 31688, 31700})
        keeper.see_pids({31700})
        self.assertEqual(keeper.pids, {31700})
        self.assertIsNone(keeper.store(own))
        self.assertEqual(keeper.store(log("12-16 10:00:01.000", 31700, "App", "later")), log("12-16 10:00:01.000", 31700, "App", "later"))

    def test_anr_reason_and_following_lines_are_kept(self):
        keeper = self.keeper()
        stored = {line: keeper.store(line) for line in fixture("anr.txt")}
        lines = list(stored)
        header, pid_line, reason, parent, load, usage, ours, other, total = lines
        for line in (header, pid_line, reason, parent, load, ours):
            self.assertEqual(stored[line], line, line)
        for line in (usage, other, total):
            self.assertIsNone(stored[line], line)

    def test_anr_lines_without_the_package_are_kept_after_the_header(self):
        keeper = self.keeper()
        time = "12-16 10:31:00.000"
        header = log(time, 900, "ActivityManager", "ANR in com.etisalat", "E")
        pid_line = log(time, 900, "ActivityManager", "PID: 31687", "E")
        reason = log(time, 900, "ActivityManager", "Reason: executing service", "E")
        stray = log(time, 4444, "ActivityManager", "PID: 99", "E")
        self.assertEqual([keeper.store(line) for line in (header, pid_line, reason)], [header, pid_line, reason])
        self.assertIsNone(keeper.store(stray))

    def test_anr_of_another_package_is_not_kept(self):
        keeper = self.keeper()
        for line in fixture("anr.txt"):
            self.assertIsNone(keeper.store(line.replace("com.etisalat", "com.other.app")), line)
        time = "12-16 10:32:00.000"
        keeper.store(log(time, 900, "ActivityManager", "ANR in com.other.app", "E"))
        self.assertIsNone(keeper.store(log(time, 900, "ActivityManager", "PID: 4000", "E")))
        self.assertIsNone(keeper.store(log(time, 900, "ActivityManager", "Reason: executing service", "E")))

    def test_anr_window_ends_with_the_next_anr_of_another_package(self):
        keeper = self.keeper()
        time = "12-16 10:33:00.000"
        keeper.store(log(time, 900, "ActivityManager", "ANR in com.etisalat", "E"))
        keeper.store(log(time, 900, "ActivityManager", "ANR in com.other.app", "E"))
        self.assertIsNone(keeper.store(log(time, 900, "ActivityManager", "PID: 4000", "E")))

    def test_tombstone_lines_are_kept_once_the_header_names_the_package(self):
        keeper = self.keeper()
        lines = fixture("native-crash.txt")
        stored = [keeper.store(line) for line in lines]
        header_at = next(i for i, line in enumerate(lines) if ">>> com.etisalat <<<" in line)
        self.assertEqual(stored[:header_at], [None] * header_at)
        released = stored[header_at].split("\n")
        self.assertEqual(released, [line for line in lines[:header_at + 1]])
        signal_line = next(line for line in lines if "signal 11" in line)
        self.assertEqual(stored[lines.index(signal_line)], signal_line)
        for i in range(header_at + 1, len(lines)):
            self.assertIsNotNone(stored[i], lines[i])
            self.assertEqual(stored[i][:40], lines[i][:40])
        self.assertEqual(keeper.pids, set())

    def test_tombstone_lines_of_another_package_are_dropped(self):
        keeper = self.keeper()
        lines = [line.replace(">>> com.etisalat <<<", ">>> com.other.app <<<").replace("com.etisalat-", "com.other.app-")
                 for line in fixture("native-crash.txt")[:-1]]
        self.assertEqual([keeper.store(line) for line in lines], [None] * len(lines))

    def test_tombstone_lines_that_are_not_part_of_one_are_dropped(self):
        keeper = self.keeper()
        stray = log("12-16 10:20:11.500", 31905, "DEBUG", "Revision: '0'", "F")
        self.assertIsNone(keeper.store(stray))
        self.assertIsNone(keeper.store(log("12-16 10:20:11.600", 31905, "DEBUG", "signal 11 (SIGSEGV)", "F")))

    def test_a_tombstone_cut_by_a_restart_is_kept_from_the_header_that_names_the_package(self):
        keeper = self.keeper()
        header = log("12-16 10:20:11.600", 31905, "DEBUG", "pid: 31687, tid: 31687, name: etisalat  >>> com.etisalat <<<", "F")
        self.assertEqual(keeper.store(header), header)
        after = log("12-16 10:20:11.601", 31905, "DEBUG", "signal 11 (SIGSEGV), code 1", "F")
        self.assertEqual(keeper.store(after), after)
        other = log("12-16 10:20:11.700", 31906, "DEBUG", "pid: 4000, tid: 4000, name: x  >>> com.other.app <<<", "F")
        self.assertIsNone(keeper.store(other))
        self.assertIsNone(keeper.store(log("12-16 10:20:11.701", 31906, "DEBUG", "signal 6 (SIGABRT)", "F")))

    def test_stored_lines_are_redacted_and_http_reduced_with_the_profiles_tags(self):
        keeper = self.keeper(http_tags=["MyHttp"], redact_patterns=[r"emp-\d+"])
        keeper.see_pids({31687})
        time = "12-16 10:00:00.000"
        request = log(time, 31687, "MyHttp", "--> POST https://api.example.test/v1/login?user=abc&mode=x", "D")
        body = log(time, 31687, "MyHttp", '{"note":"free text with a body"}', "D")
        self.assertEqual(keeper.store(request), "POST api.example.test/v1/login?user&mode")
        self.assertIsNone(keeper.store(body))
        secret = "Bearer " + "abcdef" + "123456"
        auth = log(time, 31687, "Auth", "Authorization: " + secret + " for emp-77", "D")
        stored = keeper.store(auth)
        self.assertNotIn("abcdef123456", stored)
        self.assertNotIn("emp-77", stored)
        self.assertIn(redact.REDACTED, stored)
        old_tag = log(time, 31687, "okhttp", "plain text line", "D")
        self.assertEqual(keeper.store(old_tag), old_tag)

    def test_other_apps_lines_are_never_stored(self):
        keeper = self.keeper()
        keeper.see_pids({31687})
        self.assertIsNone(keeper.store(log("12-16 10:00:00.000", 4000, "App", "hello")))
        self.assertIsNone(keeper.store("not a log line"))


if __name__ == "__main__":
    unittest.main()
