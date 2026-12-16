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
        """FR-K3: a listener's failure is a Strata error in the log, never a stop and never sent to listeners."""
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
        self.assertEqual(len(errors), 2)  # one per listener per event
        self.assertIsNone(errors[0]["test"])
        self.assertEqual(errors[0]["detail"], "broken: ValueError: no room")
        self.assertEqual(got, ["burst", "burst"])  # the error line did not go to the listeners
        self.assertEqual([line["type"] for line in self.lines()], ["burst", "strata-error", "burst", "strata-error"])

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


if __name__ == "__main__":
    unittest.main()
