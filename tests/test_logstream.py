import unittest
from pathlib import Path

from strata import redact
from strata.logline import parse
from strata.logstream import ENDED, Keeper, LogStream
from tests.fakes import FakeDevice, FakeStream, inline

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written" / "detectors"
PACKAGE = "com.etisalat"
START = "12-16 10:00:00.000"


def fixture(name):
    return [line for line in (WRITTEN / name).read_text(encoding="utf-8").splitlines() if line]


def log(time, pid, tag, message, level="I"):
    return "%s %5d %5d %s %s: %s" % (time, pid, pid, level, tag, message)


class Time:
    """A clock that only moves when something sleeps: no real waiting in tests."""

    def __init__(self):
        self.now = 0.0
        self.slept = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.slept += seconds


def profile(**changes):
    base = {"http_patterns": dict(redact.DEFAULT_HTTP_PATTERNS), "http_tags": list(redact.HTTP_TAGS), "redact_patterns": []}
    base.update(changes)
    return base


class ScriptedDevice(FakeDevice):
    """One entry per `logcat`: its lines and why it died (None: it goes on), or an error to raise instead."""

    def __init__(self, *scripted):
        super().__init__()
        self.scripted, self.made = list(scripted), []

    def stream(self, command):
        self.log.append("stream " + command)
        entry = self.scripted.pop(0) if self.scripted else ([], "gone")
        if isinstance(entry, Exception):
            raise entry
        self.made.append(FakeStream(*entry))
        return self.made[-1]


A, B, C, D = (log("12-16 10:00:0%s" % at, 100, "App", text) for at, text in (("1.000", "one"), ("2.000", "two"), ("2.000", "three"), ("3.000", "four")))


class LogStreamTest(unittest.TestCase):
    def follow(self, *scripted, start=START):
        self.device, self.given, time = ScriptedDevice(*scripted), [], Time()
        stream = LogStream(self.device, start, lambda line: self.given.append(line.text), spawn=inline, sleep=time.sleep, clock=time.clock)
        self.addCleanup(stream.stop)
        return stream

    def commands(self):
        return [entry for entry in self.device.log if entry.startswith("stream ")]

    def test_the_log_is_followed_from_a_device_time_and_other_text_is_left_out(self):
        stream = self.follow(([A, "--------- beginning of main", B], None))
        self.assertEqual(self.commands(), ["stream logcat -v threadtime -T '%s'" % START])
        self.assertEqual((self.given, stream.gaps, stream.failed, stream.last_time), ([A, B], [], None, "12-16 10:00:02.000"))

    def test_a_log_that_dies_is_read_on_from_its_last_line_without_a_repeat_or_a_loss(self):
        stream = self.follow(([A, B], "adb exited with code 255"), ([B, C, D], None))  # `-T` starts with the lines of that time again
        self.assertEqual(self.given, [A, B, C, D])
        self.assertTrue(self.commands()[1].endswith("-T '12-16 10:00:02.000'"))
        self.assertEqual((stream.gaps, stream.failed), ([{"after": "12-16 10:00:02.000", "reason": "adb exited with code 255"}], None))

    def test_two_equal_lines_at_one_time_are_two_lines_also_after_a_restart(self):
        self.follow(([B, B], "gone"), ([B, B, B, D], None))
        self.assertEqual(self.given, [B, B, B, D])

    def test_a_restart_over_new_year_does_not_drop_the_lines_after_midnight(self):
        old, new = log("12-31 23:59:59.900", 100, "App", "old"), log("01-01 00:00:00.100", 100, "App", "new")
        self.follow(([old], "gone"), ([old, new], None))
        self.assertEqual(self.given, [old, new])

    def test_a_log_that_cannot_be_read_again_fails_and_says_why(self):
        stream = self.follow(([A], "gone"), OSError("adb gone"), ([], "device offline"), ([], "device offline"), ([B], None))
        self.assertEqual((self.given, stream.failed), ([A], "device offline"))
        self.assertEqual(len(self.commands()), 4)
        self.assertEqual(len(stream.gaps), 1)  # after one line: one gap

    def test_a_log_that_ends_without_an_error_says_so(self):
        self.assertEqual(self.follow(([A], ""), ([], None)).gaps[0]["reason"], ENDED)

    def test_the_reason_the_real_stream_gives_late_is_waited_for_and_not_for_ever(self):
        class Late(FakeStream):
            answers = [None, None, "adb exited with code 1"]

            def reason(self):
                return self.answers.pop(0) if self.answers else None
        device, time = ScriptedDevice(), Time()
        device.stream = lambda command: Late([], "x")
        stream = LogStream(device, START, lambda line: None, spawn=inline, sleep=time.sleep, clock=time.clock)
        self.assertEqual((stream.gaps[0]["reason"], stream.failed), ("adb exited with code 1", ENDED))

    def test_it_says_when_nobody_follows_the_log(self):
        seen = []

        class Watched(FakeStream):
            def reason(self):
                seen.append(("ended", stream[0].restarting))
                return "gone"
        device, time, stream, starts = ScriptedDevice(), Time(), [], []

        def start(command):
            starts.append(command)
            if len(starts) == 3:
                raise OSError("adb gone")
            return Watched([A] if len(starts) == 1 else [], "x")
        device.stream = start
        jobs = []
        stream.append(LogStream(device, START, lambda line: seen.append(("a line", stream[0].restarting)), spawn=jobs.append,
                                sleep=lambda s: seen.append(("wait", stream[0].restarting)), clock=time.clock))
        self.assertFalse(stream[0].restarting)
        jobs[0]()
        self.assertEqual(seen[:4], [("a line", False), ("ended", True), ("wait", True), ("ended", True)])
        self.assertEqual({flag for what, flag in seen if what != "a line"}, {True})
        self.assertEqual((stream[0].failed is not None, stream[0].restarting), (True, False))  # given up: `failed` says so

    def test_a_read_that_hangs_blocks_nobody_and_stop_ends_it(self):
        stream = self.follow(([A], None))
        self.assertEqual(self.given, [A])
        stream.stop()
        self.assertFalse(self.device.made[0].alive())
        self.assertEqual(len(self.commands()), 1)  # a stopped log is not started again

    def test_a_stop_while_the_log_is_being_started_leaves_nothing_running(self):
        jobs = []
        device = ScriptedDevice(([A], None))
        stream = LogStream(device, START, lambda line: self.fail("a line after stop"), spawn=jobs.append)
        make = device.stream
        device.stream = lambda command: (stream.stop(), make(command))[1]
        jobs[0]()
        self.assertFalse(device.made[0].alive())


def store(keeper, text):
    """What the keeper would have written for one raw line, joined, or None."""
    line = parse(text)
    if line is None:
        return None
    keeper.learn(line)
    return "\n".join(keeper.text(kept) for kept in keeper.kept(line, keeper.owns(line))) or None


class KeeperTest(unittest.TestCase):
    def keeper(self, **changes):
        return Keeper(PACKAGE, profile(**changes))

    def test_app_pids_follow_start_proc_lines_and_boundary_reads(self):
        keeper = self.keeper()
        own = log("12-16 10:00:00.000", 31687, "App", "hello")
        self.assertIsNone(store(keeper, own))
        start = log("12-16 10:00:00.100", 900, "ActivityManager", "Start proc 31687:com.etisalat/u0a234 for next-top-activity {com.etisalat/.Main}")
        self.assertIsNotNone(store(keeper, start))
        self.assertEqual(keeper.pids, {31687})
        self.assertEqual(store(keeper, own), own)
        store(keeper, log("12-16 10:00:00.200", 900, "ActivityManager", "Start proc 4000:com.other.app/u0a999 for service {com.other.app/.S}"))
        self.assertEqual(keeper.pids, {31687})
        store(keeper, log("12-16 10:00:00.300", 900, "ActivityManager", "Start proc 31688:com.etisalat:remote/u0a234 for service {com.etisalat/.S}"))
        self.assertEqual(keeper.pids, {31687, 31688})

        keeper.see_pids({31700})
        self.assertEqual(keeper.pids, {31687, 31688, 31700})
        keeper.see_pids({31700})
        self.assertEqual(keeper.pids, {31700})
        self.assertIsNone(store(keeper, own))
        self.assertEqual(store(keeper, log("12-16 10:00:01.000", 31700, "App", "later")), log("12-16 10:00:01.000", 31700, "App", "later"))

    def test_anr_reason_and_following_lines_are_kept(self):
        keeper = self.keeper()
        stored = {line: store(keeper, line) for line in fixture("anr.txt")}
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
        self.assertEqual([store(keeper, line) for line in (header, pid_line, reason)], [header, pid_line, reason])
        self.assertIsNone(store(keeper, stray))

    def test_the_anr_window_works_across_new_year(self):
        keeper = self.keeper()
        header = log("12-31 23:59:59.900", 900, "ActivityManager", "ANR in com.etisalat", "E")
        pid_line = log("01-01 00:00:00.500", 900, "ActivityManager", "PID: 31687", "E")
        late = log("01-01 00:00:05.000", 900, "ActivityManager", "Parent: system", "E")
        self.assertEqual(store(keeper, header), header)
        self.assertEqual(store(keeper, pid_line), pid_line)
        self.assertIsNone(store(keeper, late))

    def test_anr_of_another_package_is_not_kept(self):
        keeper = self.keeper()
        for line in fixture("anr.txt"):
            self.assertIsNone(store(keeper, line.replace("com.etisalat", "com.other.app")), line)
        time = "12-16 10:32:00.000"
        store(keeper, log(time, 900, "ActivityManager", "ANR in com.other.app", "E"))
        self.assertIsNone(store(keeper, log(time, 900, "ActivityManager", "PID: 4000", "E")))
        self.assertIsNone(store(keeper, log(time, 900, "ActivityManager", "Reason: executing service", "E")))

    def test_anr_window_ends_with_the_next_anr_of_another_package(self):
        keeper = self.keeper()
        time = "12-16 10:33:00.000"
        store(keeper, log(time, 900, "ActivityManager", "ANR in com.etisalat", "E"))
        store(keeper, log(time, 900, "ActivityManager", "ANR in com.other.app", "E"))
        self.assertIsNone(store(keeper, log(time, 900, "ActivityManager", "PID: 4000", "E")))

    def test_tombstone_lines_are_kept_once_the_header_names_the_package(self):
        keeper = self.keeper()
        lines = fixture("native-crash.txt")
        stored = [store(keeper, line) for line in lines]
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
        self.assertEqual([store(keeper, line) for line in lines], [None] * len(lines))

    def test_tombstone_lines_that_are_not_part_of_one_are_dropped(self):
        keeper = self.keeper()
        stray = log("12-16 10:20:11.500", 31905, "DEBUG", "Revision: '0'", "F")
        self.assertIsNone(store(keeper, stray))
        self.assertIsNone(store(keeper, log("12-16 10:20:11.600", 31905, "DEBUG", "signal 11 (SIGSEGV)", "F")))

    def test_a_tombstone_cut_by_a_restart_is_kept_from_the_header_that_names_the_package(self):
        keeper = self.keeper()
        header = log("12-16 10:20:11.600", 31905, "DEBUG", "pid: 31687, tid: 31687, name: etisalat  >>> com.etisalat <<<", "F")
        self.assertEqual(store(keeper, header), header)
        after = log("12-16 10:20:11.601", 31905, "DEBUG", "signal 11 (SIGSEGV), code 1", "F")
        self.assertEqual(store(keeper, after), after)
        other = log("12-16 10:20:11.700", 31906, "DEBUG", "pid: 4000, tid: 4000, name: x  >>> com.other.app <<<", "F")
        self.assertIsNone(store(keeper, other))
        self.assertIsNone(store(keeper, log("12-16 10:20:11.701", 31906, "DEBUG", "signal 6 (SIGABRT)", "F")))

    def test_stored_lines_are_redacted_and_http_reduced_with_the_profiles_tags(self):
        keeper = self.keeper(http_tags=["MyHttp"], redact_patterns=[r"emp-\d+"])
        keeper.see_pids({31687})
        time = "12-16 10:00:00.000"
        request = log(time, 31687, "MyHttp", "--> POST https://api.example.test/v1/login?user=abc&mode=x", "D")
        body = log(time, 31687, "MyHttp", '{"note":"free text with a body"}', "D")
        self.assertEqual(store(keeper, request), "POST api.example.test/v1/login?user&mode")
        self.assertIsNone(store(keeper, body))
        secret = "Bearer " + "abcdef" + "123456"
        auth = log(time, 31687, "Auth", "Authorization: " + secret + " for emp-77", "D")
        stored = store(keeper, auth)
        self.assertNotIn("abcdef123456", stored)
        self.assertNotIn("emp-77", stored)
        self.assertIn(redact.REDACTED, stored)
        old_tag = log(time, 31687, "okhttp", "plain text line", "D")
        self.assertEqual(store(keeper, old_tag), old_tag)

    def test_the_body_of_a_call_is_never_stored_whatever_the_client_is_called(self):
        keeper = self.keeper(http_patterns={"request": r"(?P<method>GET|POST) (?P<url>\S+)"})
        keeper.see_pids({31687})
        time, body = "12-16 10:00:00.000", '{"user":"Ahmed Salem"}'
        for tag in ("Http Client", "Ktor Client", "ApiLogger"):  # the last one is known by the calls it logs
            with self.subTest(tag):
                self.assertEqual(store(keeper, log(time, 31687, tag, "--> POST https://api.example.test/v1/login", "D")), "POST api.example.test/v1/login")
                self.assertIsNone(store(keeper, log(time, 31687, tag, body, "D")))
        self.assertIsNotNone(store(keeper, log(time, 31687, "MainActivity", "draft saved")))
        # a crash that names a call never silences the lines of the crash
        self.assertIsNotNone(store(keeper, log(time, 31687, "AndroidRuntime", "java.io.IOException: POST https://api.example.test/v1", "E")))
        self.assertIsNotNone(store(keeper, log(time, 31687, "AndroidRuntime", "at com.example.app.Login.send(Login.kt:9)", "E")))

    def test_other_apps_lines_are_never_stored(self):
        keeper = self.keeper()
        keeper.see_pids({31687})
        self.assertIsNone(store(keeper, log("12-16 10:00:00.000", 4000, "App", "hello")))
        self.assertIsNone(store(keeper, "not a log line"))


if __name__ == "__main__":
    unittest.main()
