import threading
import unittest
from pathlib import Path

from collections import Counter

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


def make(device, time=None, **changes):
    time = time or Time()
    return LogStream(device, START, spawn=inline, clock=time.clock, sleep=time.sleep, **changes)


def profile(**changes):
    base = {"http_patterns": dict(redact.DEFAULT_HTTP_PATTERNS), "http_tags": list(redact.HTTP_TAGS), "redact_patterns": []}
    base.update(changes)
    return base


class LogStreamTest(unittest.TestCase):
    def test_stream_starts_from_a_device_timestamp(self):
        device = FakeDevice(streams=[[]])
        make(device)
        self.assertEqual(device.log, ["stream logcat -v threadtime -T '12-16 10:00:00.000'"])

    def test_dead_stream_restarts_from_the_last_line_and_notes_the_gap(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:02.000", 100, "App", "two")
        c = log("12-16 10:00:02.000", 101, "App", "three")
        d = log("12-16 10:00:03.000", 100, "App", "four")
        device = FakeDevice(streams=[[a, b, c], [b, c, d]], reasons=["adb exited with code 1: device offline"])
        stream = make(device)
        self.assertEqual(list(stream.lines()), [a, b, c, d])
        self.assertEqual(device.log[1], "stream logcat -v threadtime -T '12-16 10:00:02.000'")
        self.assertEqual(stream.gaps, [{"after": "12-16 10:00:02.000", "reason": "adb exited with code 1: device offline"}])
        self.assertEqual(list(stream.lines()), [])

    def test_a_stream_that_ends_cleanly_is_restarted_and_the_gap_says_so(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:02.000", 100, "App", "two")
        device = FakeDevice(streams=[[a], [a, b]])
        stream = make(device)
        self.assertEqual(list(stream.lines()), [a, b])
        self.assertEqual(len(stream.gaps), 1)
        self.assertEqual(stream.gaps[0]["after"], "12-16 10:00:01.000")
        self.assertTrue(stream.gaps[0]["reason"])

    def test_a_restart_that_finds_nothing_is_tried_again_at_the_next_read_only(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = FakeDevice(streams=[[a]])
        stream = make(device)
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

        stream = LogStream(StuckDevice(), START, sleep=lambda seconds: None)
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
        stream = make(device)
        stream.stop()
        self.assertEqual(list(stream.lines()), [])
        self.assertEqual(sum(1 for entry in device.log if entry.startswith("stream ")), 1)


class _FailingRestartDevice(FakeDevice):
    """The first stream works; the restarts named in `fail` raise, as `adb` does when the device is gone."""

    def __init__(self, streams, fail=(1,)):
        super().__init__(streams=streams)
        self.fail = set(fail)
        self.opened = 0

    def stream(self, command):
        index = self.opened
        self.opened += 1
        if index in self.fail:
            self.log.append("stream " + command)
            raise OSError("adb gone")
        return super().stream(command)


class LogStreamCarryTest(unittest.TestCase):
    def test_a_restart_that_fails_keeps_the_batch_for_the_next_read(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:02.000", 100, "App", "two")
        device = _FailingRestartDevice([[a, b], [b]])
        stream = make(device)
        with self.assertRaises(OSError):
            stream.lines()
        self.assertEqual(list(stream.lines()), [a, b])  # the lines read before the failure are not lost
        self.assertEqual(list(stream.lines()), [])  # and not given twice

    def test_stop_drops_the_carried_lines(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        for stop in (False, True):
            device = _FailingRestartDevice([[a]], fail=(1,))
            stream = make(device)
            with self.assertRaises(OSError):
                stream.lines()
            if stop:
                stream.stop()
            self.assertEqual(list(stream.lines()), [] if stop else [a])  # only the stop drops them


class LogStreamStopOldTest(unittest.TestCase):
    def test_a_failure_to_stop_the_old_reader_is_not_a_dead_stream(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:02.000", 100, "App", "two")
        calls = []

        def spawn(target):
            calls.append(target)
            if len(calls) == 3:  # the stop of the replaced stream
                raise RuntimeError("no more threads")
            target()

        device = FakeDevice(streams=[[a], [a, b]])
        time = Time()
        stream = LogStream(device, START, spawn=spawn, clock=time.clock, sleep=time.sleep)
        self.assertEqual(list(stream.lines()), [a, b])
        self.assertEqual(len(stream.gaps), 1)


class SlowReasonStream:
    """Like the real stream: reason() is None until the process has been reaped, a moment after the output ends."""

    def __init__(self, lines, answers):
        self._lines = list(lines)
        self.answers = list(answers)
        self.asked = 0
        self.stopped = False

    def lines(self):
        yield from self._lines

    def alive(self):
        return False

    def reason(self):
        self.asked += 1
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def stop(self):
        self.stopped = True


class ScriptedDevice(FakeDevice):
    def __init__(self, streams):
        super().__init__()
        self.scripted = list(streams)
        self.made = []

    def stream(self, command):
        self.log.append("stream " + command)
        stream = self.scripted.pop(0) if self.scripted else SlowReasonStream([], [None])
        self.made.append(stream)
        return stream


class LogStreamRestartTest(unittest.TestCase):
    def test_the_reader_waits_for_the_reason_the_real_stream_gives_late(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        first = SlowReasonStream([a], [None, None, "adb exited with code 1: device offline"])
        time = Time()
        device = ScriptedDevice([first, SlowReasonStream([a], ["x"])])
        stream = make(device, time)
        self.assertEqual(list(stream.lines()), [a])
        self.assertEqual(stream.gaps, [{"after": "12-16 10:00:01.000", "reason": "adb exited with code 1: device offline"}])
        self.assertGreater(time.slept, 0)
        self.assertLess(time.slept, 1.0)

    def test_the_wait_for_a_reason_is_bounded_and_the_gap_is_still_recorded(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        time = Time()
        device = ScriptedDevice([SlowReasonStream([a], [None]), SlowReasonStream([a], ["x"])])
        stream = make(device, time)
        self.assertEqual(list(stream.lines()), [a])
        self.assertEqual(len(stream.gaps), 1)
        self.assertTrue(stream.gaps[0]["reason"])
        self.assertGreaterEqual(time.slept, 2.0)
        self.assertLess(time.slept, 2.5)

    def test_a_reader_that_dies_for_any_reason_still_reports_the_end(self):
        class Boom(BaseException):
            pass

        class Dying:
            def lines(self):
                raise Boom()
                yield

            def stop(self):
                pass

        def guarded(target):
            try:
                target()
            except Boom:
                pass

        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = ScriptedDevice([Dying(), SlowReasonStream([a], [None])])
        time = Time()
        stream = LogStream(device, START, spawn=guarded, sleep=time.sleep, clock=time.clock)
        self.assertEqual(list(stream.lines()), [a])
        self.assertEqual(len(stream.gaps), 1)

    def test_a_restart_over_new_year_does_not_drop_the_lines_after_midnight(self):
        a = log("12-31 23:59:59.000", 100, "App", "one")
        b = log("12-31 23:59:59.000", 101, "App", "two")
        c = log("01-01 00:00:00.000", 100, "App", "three")
        d = log("01-01 00:00:01.000", 100, "App", "four")
        device = FakeDevice(streams=[[a, b], [a, b, c], [c, d]])
        stream = make(device)
        self.assertEqual(list(stream.lines()), [a, b, c])
        self.assertEqual(device.log[1], "stream logcat -v threadtime -T '12-31 23:59:59.000'")
        self.assertEqual(list(stream.lines()), [d])
        self.assertEqual(device.log[2], "stream logcat -v threadtime -T '01-01 00:00:00.000'")

    def test_the_skip_ends_at_the_first_line_with_another_time(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:02.000", 100, "App", "two")
        device = FakeDevice(streams=[[a], [b, a]])
        stream = make(device)
        self.assertEqual(list(stream.lines()), [a, b, a])

    def test_the_old_stream_is_stopped_when_it_is_replaced(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = ScriptedDevice([SlowReasonStream([a], ["gone"]), SlowReasonStream([], [None])])
        stream = make(device)
        stream.lines()
        self.assertTrue(device.made[0].stopped)
        self.assertFalse(device.made[1].stopped)

    def test_the_old_stream_is_stopped_off_the_callers_thread(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = ScriptedDevice([SlowReasonStream([a], ["gone"]), SlowReasonStream([], [None])])
        spawned = []
        time = Time()

        def recording(target):
            spawned.append(target)
            target()

        stream = LogStream(device, START, spawn=recording, clock=time.clock, sleep=time.sleep)
        stream.lines()
        old = device.made[0]
        # every call the stream handed to `spawn` ran; the old stream's stop was one of them, not a direct call
        self.assertTrue(any(getattr(target, "__self__", None) is old for target in spawned))
        self.assertTrue(old.stopped)

    def test_a_restart_whose_reader_cannot_start_leaves_no_stream_running(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = ScriptedDevice([SlowReasonStream([a], ["gone"]), SlowReasonStream([], [None])])
        calls = []

        def spawn(target):
            calls.append(target)
            if len(calls) == 2:  # the reader of the restarted stream
                raise RuntimeError("no more threads")
            target()

        time = Time()
        stream = LogStream(device, START, spawn=spawn, clock=time.clock, sleep=time.sleep)
        with self.assertRaises(RuntimeError):
            stream.lines()
        self.assertEqual(len(device.made), 2)
        stream.stop()
        self.assertTrue(device.made[0].stopped)  # the old logcat was not stopped by the restart: `stop()` does it
        self.assertTrue(device.made[1].stopped)

    def test_a_stop_during_a_restart_leaves_no_stream_running(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")

        class StoppedMidRestart(ScriptedDevice):
            owner = None

            def stream(self, command):
                if len(self.made) == 1:  # the restart is on its way: the observer stops the log meanwhile
                    self.owner.stop()
                return super().stream(command)

        device = StoppedMidRestart([SlowReasonStream([a], ["gone"]), SlowReasonStream([], [None])])
        stream = make(device)
        device.owner = stream
        stream.lines()
        self.assertEqual(len(device.made), 2)
        self.assertTrue(device.made[0].stopped)
        self.assertTrue(device.made[1].stopped)  # begun after `stop()` ran: stopped at once

    def test_a_stop_during_a_restart_that_fails_does_not_raise_or_carry(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")

        class StoppedThenGone(ScriptedDevice):
            owner = None

            def stream(self, command):
                if len(self.made) == 1:
                    self.owner.stop()
                    raise OSError("adb gone")
                return super().stream(command)

        device = StoppedThenGone([SlowReasonStream([a], ["gone"])])
        stream = make(device)
        device.owner = stream
        self.assertEqual(list(stream.lines()), [])  # stopped: nothing to raise, nothing kept
        self.assertEqual(stream._carry, [])
        self.assertTrue(device.made[0].stopped)

    def test_a_stream_that_cannot_be_stopped_at_once_is_no_failure(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")

        class Stubborn(SlowReasonStream):
            def stop(self):
                raise RuntimeError("pipe closed")

        class StoppedMidRestart(ScriptedDevice):
            owner = None

            def stream(self, command):
                if len(self.made) == 1:
                    self.owner.stop()
                return super().stream(command)

        device = StoppedMidRestart([SlowReasonStream([a], ["gone"]), Stubborn([], [None])])
        stream = make(device)
        device.owner = stream
        self.assertEqual(list(stream.lines()), [a])  # the stubborn stream's stop failed: not raised, the line is given
        self.assertEqual(stream._old_streams, [])

    def test_a_restart_that_worked_leaves_nothing_for_stop_to_stop_twice(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = ScriptedDevice([SlowReasonStream([a], ["gone"]), SlowReasonStream([], [None])])
        stream = make(device)
        stream.lines()
        self.assertEqual(stream._old_streams, [])
        self.assertTrue(device.made[0].stopped)

    def test_gaps_after_the_same_line_are_one_gap(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        device = FakeDevice(streams=[[a]], reasons=["adb exited with code 1: device offline"])
        stream = make(device)
        for _ in range(4):
            stream.lines()
        self.assertEqual(stream.gaps, [{"after": "12-16 10:00:01.000", "reason": "adb exited with code 1: device offline"}])
        b = log("12-16 10:00:09.000", 100, "App", "two")
        device.streams.append([b])
        stream.lines()
        stream.lines()
        self.assertEqual([gap["after"] for gap in stream.gaps], ["12-16 10:00:01.000", "12-16 10:00:09.000"])

    def test_a_stream_can_start_where_another_stopped_without_repeats(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:01.000", 100, "App", "two")
        c = log("12-16 10:00:01.000", 100, "App", "three")
        d = log("12-16 10:00:02.000", 100, "App", "four")
        first = make(FakeDevice(streams=[[a, b]]))
        self.assertEqual(list(first.lines()), [a, b])
        position = first.position()
        self.assertEqual(position, ("12-16 10:00:01.000", Counter([a, b])))
        device = FakeDevice(streams=[[a, b, c, d]])
        time = Time()
        second = LogStream(device, position[0], spawn=inline, clock=time.clock, sleep=time.sleep, skip=position)
        self.assertEqual(device.log[0], "stream logcat -v threadtime -T '12-16 10:00:01.000'")  # started where the first stopped
        self.assertEqual(list(second.lines()), [c, d])  # a and b were given before; c is a third line of that time
        self.assertEqual(position[1], Counter([a, b]))  # the skip is copied: the first stream's counts are not used up

    def test_position_is_none_before_any_line(self):
        stream = make(FakeDevice(streams=[[]]))
        self.assertIsNone(stream.position())

    def test_position_is_the_last_time_and_a_copy_of_what_was_given_then(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        b = log("12-16 10:00:02.000", 100, "App", "two")
        stream = make(FakeDevice(streams=[[a, b]]))
        stream.lines()
        time, counts = stream.position()
        self.assertEqual((time, counts), ("12-16 10:00:02.000", Counter([b])))
        counts[b] += 5
        self.assertEqual(stream.position()[1], Counter([b]))

    def test_a_stream_that_resumed_and_read_nothing_keeps_the_position_it_resumed_from(self):
        a = log("12-16 10:00:01.000", 100, "App", "one")
        position = ("12-16 10:00:01.000", Counter([a]))
        time = Time()
        stream = LogStream(FakeDevice(streams=[[a]]), position[0], spawn=inline, clock=time.clock, sleep=time.sleep,
                           skip=position)
        self.assertEqual(list(stream.lines()), [])
        self.assertEqual(stream.position(), position)  # a third test that sees no line still starts where the first stopped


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

    def test_the_anr_window_works_across_new_year(self):
        keeper = self.keeper()
        header = log("12-31 23:59:59.900", 900, "ActivityManager", "ANR in com.etisalat", "E")
        pid_line = log("01-01 00:00:00.500", 900, "ActivityManager", "PID: 31687", "E")
        late = log("01-01 00:00:05.000", 900, "ActivityManager", "Parent: system", "E")
        self.assertEqual(keeper.store(header), header)
        self.assertEqual(keeper.store(pid_line), pid_line)
        self.assertIsNone(keeper.store(late))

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
