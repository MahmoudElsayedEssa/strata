import json
import tempfile
import unittest
from pathlib import Path

from strata.recorder import Hooks, Recorder
from strata.runlog import RunLog


class Clock:
    def __call__(self):
        return 100.0


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "strata-runs" / "run-1"
        self.log = RunLog(self.folder, Clock())
        self.addCleanup(self.log.close)

    def lines(self):
        text = (self.folder / "events.ndjson").read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines()]


class RecorderTest(Case):
    def test_every_event_reaches_the_file_then_each_listener_in_order(self):
        """FR-K5, spec 6: the file first, so a listener that fails or hangs cannot cost an event."""
        seen = []

        def first(record):
            seen.append(("first", record, len(self.lines())))

        def second(record):
            seen.append(("second", record, len(self.lines())))

        recorder = Recorder(self.log, [first])
        recorder.add(second)
        returned = recorder.emit("recovery", test="t1", burst=2, detail="ظهر خطأ")
        self.assertEqual(returned, {"t": 0.0, "type": "recovery", "test": "t1", "burst": 2, "detail": "ظهر خطأ"})
        self.assertEqual([(name, record, count) for name, record, count in seen],
                         [("first", returned, 1), ("second", returned, 1)])
        self.assertEqual(self.lines(), [returned])
        self.assertEqual(recorder.folder, self.folder)
        self.assertEqual(recorder.test_folder("t1"), self.folder / "tests" / "t1")
        recorder.close()
        recorder.close()

    def test_a_failing_listener_costs_one_strata_error_and_the_others_still_run(self):
        """FR-K3: a listener's failure is a Strata error in the log, never a stop; the same error is written once."""
        got = []

        def broken(record):
            raise ValueError("no room")

        class Mirror:
            def __call__(self, record):
                got.append(record["type"])

        recorder = Recorder(self.log, [broken, Mirror()])
        recorder.emit("burst", test="t1", burst=1)
        recorder.emit("burst", test="t1", burst=2)
        errors = [line for line in self.lines() if line["type"] == "strata-error"]
        self.assertEqual(len(errors), 1)  # the same error again is only counted
        self.assertIsNone(errors[0]["test"])
        self.assertEqual(errors[0]["detail"], "broken: ValueError: no room")
        self.assertEqual(got, ["burst", "strata-error", "burst"])  # the healthy listener saw the error line too
        self.assertEqual([line["type"] for line in self.lines()], ["burst", "strata-error", "burst"])

    def test_the_error_line_reaches_the_other_listeners_after_the_event_and_never_the_failed_one(self):
        """FR-K3, spec 6: a console listener must show that another listener failed."""
        seen = {"a": [], "broken": [], "c": []}

        def listener(name, fail=False):
            def call(record):
                seen[name].append(record["type"])
                if fail:
                    raise ValueError("no room")
            return call

        recorder = Recorder(self.log, [listener("a"), listener("broken", True), listener("c")])
        recorder.emit("burst", test="t1", burst=1)
        self.assertEqual(seen, {"a": ["burst", "strata-error"], "broken": ["burst"], "c": ["burst", "strata-error"]})

    def test_a_listener_failing_on_the_error_line_is_logged_only(self):
        """FR-K3: no nesting and no loop: the second failure goes to the run log and to no listener."""
        seen = []

        def first(record):
            seen.append(("first", record["type"]))
            raise ValueError("first broke")

        def second(record):
            seen.append(("second", record["type"]))
            if record["type"] == "strata-error":
                raise KeyError("second broke")

        recorder = Recorder(self.log, [first, second])
        returned = recorder.emit("burst", test="t1", burst=1)
        self.assertEqual(returned["type"], "burst")
        lines = self.lines()
        self.assertEqual([line["type"] for line in lines], ["burst", "strata-error", "strata-error"])
        self.assertEqual(lines[1]["detail"], "first: ValueError: first broke")
        self.assertTrue(lines[2]["detail"].startswith("second: KeyError: "))
        self.assertEqual(seen, [("first", "burst"), ("second", "burst"), ("second", "strata-error")])

    def test_the_same_error_is_written_once_and_counted_before_run_ended_and_at_close(self):
        """FR-K3, R2: one line per (listener, error type, message); the repeats are counted and said at the end."""
        got = []

        def mirror(record):
            got.append(record["type"])

        def run(message):
            def pipe(record):
                raise BrokenPipeError(message)
            recorder = Recorder(self.log, [pipe, mirror])
            for n in range(5):
                recorder.emit("burst", test="t1", burst=n + 1)
            recorder.emit("run-ended", status="completed", exitCode=0)
            recorder.emit("burst", test="t1", burst=6)
            return recorder

        recorder = run("pipe")
        recorder.close()
        recorder.close()  # harmless twice
        lines = self.lines()
        self.assertEqual([line["type"] for line in lines],
                         ["burst", "strata-error"] + ["burst"] * 4 + ["strata-error", "run-ended", "burst", "strata-error"])
        self.assertEqual(lines[1]["detail"], "pipe: BrokenPipeError: pipe")
        self.assertIsNone(lines[1]["test"])
        self.assertEqual(lines[6]["detail"], "pipe: BrokenPipeError: pipe (4 more times)")
        self.assertEqual(lines[9]["detail"], "pipe: BrokenPipeError: pipe (2 more times)")
        self.assertEqual(got.count("strata-error"), 3)  # the healthy listener heard all three lines

    def test_a_second_message_gets_its_own_first_line(self):
        """FR-K3, R2: the key holds the message."""
        messages = iter(["pipe", "pipe", "other"])

        def broken(record):
            raise BrokenPipeError(next(messages))

        recorder = Recorder(self.log, [broken])
        for n in range(3):
            recorder.emit("burst", test="t1", burst=n)
        details = [line["detail"] for line in self.lines() if line["type"] == "strata-error"]
        self.assertEqual(details, ["broken: BrokenPipeError: pipe", "broken: BrokenPipeError: other"])

    def test_two_listeners_failing_on_everything_count_only_the_runs_events(self):
        """(ac): failures on Strata's own error and count lines are never counted."""
        def named(name):
            def listener(record):
                raise ValueError("boom")
            listener.__name__ = name
            return listener

        recorder = Recorder(self.log, [named("A"), named("B")])
        for n in range(3):
            recorder.emit("burst", test="t1", burst=n + 1)
        recorder.emit("run-ended", status="completed", exitCode=0)
        recorder.emit("burst", test="t1", burst=4)
        recorder.close()
        got = [(line["type"], line.get("detail")) for line in self.lines()]
        self.assertEqual(got, [
            ("burst", None), ("strata-error", "A: ValueError: boom"), ("strata-error", "B: ValueError: boom"),
            ("burst", None), ("burst", None),
            ("strata-error", "A: ValueError: boom (2 more times)"),
            ("strata-error", "B: ValueError: boom (2 more times)"),
            ("run-ended", None), ("burst", None),
            ("strata-error", "A: ValueError: boom (2 more times)"),
            ("strata-error", "B: ValueError: boom (2 more times)"),
        ])

    def test_a_key_first_seen_on_an_error_line_stays_in_the_log(self):
        """(ac): a listener failing only on strata-error lines gets one line, run log only, and no count line."""
        seen = []

        def broken(record):
            raise ValueError("broke")

        def picky(record):
            if record["type"] == "strata-error":
                raise KeyError("picky broke")

        recorder = Recorder(self.log, [broken, picky, lambda record: seen.append(record.get("detail"))])
        for n in range(3):
            recorder.emit("burst", test="t1", burst=n)
        recorder.close()
        details = [line["detail"] for line in self.lines() if line["type"] == "strata-error"]
        self.assertEqual(sum(1 for d in details if d.startswith("picky: ")), 1)
        self.assertEqual(details[-1], "broken: ValueError: broke (2 more times)")
        self.assertFalse(any(d and d.startswith("picky: ") for d in seen))

    def test_a_ctrl_c_in_a_later_listener_keeps_the_earlier_error(self):
        """(ac): the held failure is reported even when a later listener raises KeyboardInterrupt."""
        def broken(record):
            raise ValueError("broke")

        def interrupter(record):
            raise KeyboardInterrupt

        recorder = Recorder(self.log, [broken, interrupter])
        with self.assertRaises(KeyboardInterrupt):
            recorder.emit("burst", test="t1", burst=1)
        got = [(line["type"], line.get("detail")) for line in self.lines()]
        self.assertEqual(got, [("burst", None), ("strata-error", "broken: ValueError: broke")])

    def test_a_listener_with_ever_new_messages_is_capped(self):
        """(ac): 20 distinct keys per listener; the rest is one count line."""
        counter = iter(range(100))

        def broken(record):
            raise ValueError(str(next(counter)))

        recorder = Recorder(self.log, [broken])
        for n in range(30):
            recorder.emit("burst", test="t1", burst=n)
        details = [line["detail"] for line in self.lines() if line["type"] == "strata-error"]
        self.assertEqual(len(details), 20)
        recorder.close()
        recorder.close()
        details = [line["detail"] for line in self.lines() if line["type"] == "strata-error"]
        self.assertEqual(len(details), 21)
        self.assertEqual(details[-1], "broken: 10 more errors of other kinds")

    def test_a_key_first_seen_on_an_error_line_is_delivered_once_a_run_event_hits_it(self):
        """(al) R1: a kind first seen on a Strata line is upgraded the first time it fails on a run event."""
        got = []

        def named(name, function):
            function.__name__ = name
            return function

        def a(record):
            if record["type"] == "strata-error":
                got.append(record["detail"])
            else:
                raise ValueError("a")

        calls = []

        def c(record):
            if record["type"] == "strata-error":
                raise ValueError("c")
            calls.append(record)
            if len(calls) >= 2:
                raise ValueError("c")

        recorder = Recorder(self.log, [named("A", a), named("C", c)])
        for n in range(3):
            recorder.emit("burst", test="t1", burst=n + 1)
        recorder.close()
        mine = [d for d in got if d.startswith("C")]
        self.assertEqual(mine, ["C: ValueError: c", "C: ValueError: c (1 more times)"])

    def test_an_error_that_cannot_be_printed_is_reported_and_the_plan_goes_on(self):
        """(al) R2: an exception whose text cannot be made is still one line in the run log."""
        class Unprintable(Exception):
            def __str__(self):
                raise RuntimeError("no text")

        def bad(record):
            raise Unprintable()

        def interrupter(record):
            raise KeyboardInterrupt

        recorder = Recorder(self.log, [bad])
        recorder.emit("burst", test="t1", burst=1)
        details = [line["detail"] for line in self.lines() if line["type"] == "strata-error"]
        self.assertEqual(details, ["bad: Unprintable: <unprintable>"])
        with self.subTest("a later listener raising KeyboardInterrupt"):
            recorder = Recorder(self.log, [bad, interrupter])
            with self.assertRaises(KeyboardInterrupt):
                recorder.emit("burst", test="t1", burst=2)
            details = [line["detail"] for line in self.lines() if line["type"] == "strata-error"]
            self.assertIn("bad: Unprintable: <unprintable>", details)

    def test_a_first_line_that_could_not_be_written_is_tried_again(self):
        """(al) R6: a key is kept only when its first line was written."""
        class FlakyLog:
            def __init__(self, inner):
                self.inner = inner
                self.failed = False

            def emit(self, type, **fields):
                if type == "strata-error" and not self.failed:
                    self.failed = True
                    raise OSError("disk")
                return self.inner.emit(type, **fields)

            def __getattr__(self, name):
                return getattr(self.inner, name)

        def broken(record):
            raise ValueError("broke")

        recorder = Recorder(FlakyLog(self.log), [broken])
        recorder.emit("burst", test="t1", burst=1)
        recorder.emit("burst", test="t1", burst=2)
        recorder.close()
        details = [line["detail"] for line in self.lines() if line["type"] == "strata-error"]
        self.assertEqual(details, ["broken: ValueError: broke"])

    def test_the_overflow_line_comes_before_run_ended_and_reaches_the_others(self):
        """(al) R7: the "other kinds" line is said before run-ended and sent to the healthy listeners."""
        got, b_got = [], []
        raised = []

        def counting_b(record):
            b_got.append(record.get("detail"))
            if record["type"] == "burst":
                raised.append(1)
                raise ValueError(str(len(raised)))

        def a(record):
            got.append(record.get("detail"))

        counting_b.__name__ = "B"
        recorder = Recorder(self.log, [a, counting_b])
        for n in range(25):
            recorder.emit("burst", test="t1", burst=n)
        recorder.emit("run-ended", status="completed", exitCode=0)
        lines = self.lines()
        index = [line["type"] for line in lines].index("run-ended")
        self.assertEqual(lines[index - 1]["detail"], "B: 5 more errors of other kinds")
        self.assertIn("B: 5 more errors of other kinds", got)
        self.assertNotIn("B: 5 more errors of other kinds", b_got)

    def test_each_listener_gets_its_own_copy_of_the_record(self):
        """R1: a listener that changes its record changes nothing for the others, the caller or the file."""
        seen = []

        def meddler(record):
            record["detail"] = "changed"
            record["extra"] = 1

        recorder = Recorder(self.log, [meddler, seen.append])
        returned = recorder.emit("recovery", test="t1", burst=1, detail="original")
        self.assertEqual(seen[0]["detail"], "original")
        self.assertNotIn("extra", seen[0])
        self.assertEqual(returned, {"t": 0.0, "type": "recovery", "test": "t1", "burst": 1, "detail": "original"})
        self.assertEqual(self.lines(), [returned])

    def test_an_interrupt_in_a_listener_passes_and_a_log_failure_reaches_the_caller(self):
        def stop(record):
            raise KeyboardInterrupt

        recorder = Recorder(self.log, [stop])
        with self.assertRaises(KeyboardInterrupt):
            recorder.emit("burst", test="t1", burst=1)
        self.log.close()
        with self.assertRaises(ValueError):  # the file is closed: the run log's own exception, as before
            Recorder(self.log).emit("burst", test="t1", burst=2)


class Part:
    def __init__(self, name, calls, boundary=None, fail=None):
        self.name, self.calls, self._boundary, self.fail = name, calls, boundary, fail

    def test_started(self, test, folder):
        self.calls.append((self.name, "test_started", test, folder))
        if self.fail:
            raise self.fail

    def boundary(self, test_id, n):
        self.calls.append((self.name, "boundary", test_id, n))
        if self.fail:
            raise self.fail
        return self._boundary


class OnlyBoundary:
    def boundary(self, test_id, n):
        return [{"kind": "crash"}]


class HooksTest(unittest.TestCase):
    def test_hooks_fan_out_and_boundary_lists_are_joined(self):
        calls = []
        hooks = Hooks(Part("a", calls, boundary=[1, 2]), OnlyBoundary(), Part("c", calls, boundary=None),
                      Part("d", calls, boundary=[3]))
        hooks.test_started({"id": "t1"}, "folder")
        self.assertEqual(hooks.boundary("t1", 4), [1, 2, {"kind": "crash"}, 3])
        self.assertEqual([c[:2] for c in calls], [("a", "test_started"), ("c", "test_started"), ("d", "test_started"),
                                                  ("a", "boundary"), ("c", "boundary"), ("d", "boundary")])
        # a hook no part has is missing, so `getattr(..., None)` finds none and the engine treats it as a no-op
        self.assertIsNone(getattr(hooks, "burst_cut", None))
        self.assertIsNone(getattr(Hooks(), "boundary", None))

    def test_a_failing_hook_part_does_not_skip_the_others_and_is_raised_after(self):
        calls = []
        first, second = RuntimeError("one"), ValueError("two")
        hooks = Hooks(Part("a", calls), Part("b", calls, fail=first), Part("c", calls, fail=second), Part("d", calls))
        with self.assertRaises(RuntimeError) as caught:
            hooks.test_started({"id": "t1"}, "folder")
        self.assertIs(caught.exception, first)  # the first one, after every part ran
        self.assertEqual([c[0] for c in calls], ["a", "b", "c", "d"])
        calls.clear()
        with self.assertRaises(RuntimeError):
            hooks.boundary("t1", 1)
        self.assertEqual([c[0] for c in calls], ["a", "b", "c", "d"])


class HooksReportTest(unittest.TestCase):
    def test_boundary_keeps_the_answers_of_healthy_parts_and_reports_each_failure(self):
        """FR-K1, R4: a failing part never costs the boundary the findings the other parts found."""
        calls, reports = [], []
        hooks = Hooks(Part("a", calls, boundary=[1]), Part("b", calls, fail=RuntimeError("one")), OnlyBoundary(),
                      Part("d", calls, fail=ValueError("two")), report=lambda test, detail: reports.append((test, detail)))
        self.assertEqual(hooks.boundary("t1", 3), [1, {"kind": "crash"}])
        self.assertEqual(reports, [("t1", "hook boundary: Part: RuntimeError: one"),
                                   ("t1", "hook boundary: Part: ValueError: two")])
        self.assertEqual([c[0] for c in calls], ["a", "b", "d"])

    def test_other_hooks_raise_the_first_error_and_report_the_rest(self):
        """FR-K3, R4: the burst loop records the raised one; the rest still reach the run log."""
        calls, reports = [], []
        first, second = RuntimeError("one"), ValueError("two")
        hooks = Hooks(Part("a", calls), Part("b", calls, fail=first), Part("c", calls, fail=second), Part("d", calls),
                      report=lambda test, detail: reports.append((test, detail)))
        with self.assertRaises(RuntimeError) as caught:
            hooks.test_started({"id": "t1"}, "folder")
        self.assertIs(caught.exception, first)
        self.assertEqual(reports, [("t1", "hook test_started: Part: ValueError: two")])
        self.assertEqual([c[0] for c in calls], ["a", "b", "c", "d"])

    def test_a_report_that_raises_is_swallowed_and_a_test_id_is_found_in_a_dict(self):
        calls, reports = [], []

        def report(test, detail):
            reports.append(test)
            raise OSError("log gone")

        hooks = Hooks(Part("a", calls, fail=RuntimeError("one")), Part("b", calls, fail=ValueError("two")),
                      report=report)
        self.assertEqual(hooks.boundary(None, 1), [])
        with self.assertRaises(RuntimeError):
            hooks.test_started({"id": "t7"}, "folder")
        self.assertEqual(reports, [None, None, "t7"])


if __name__ == "__main__":
    unittest.main()
