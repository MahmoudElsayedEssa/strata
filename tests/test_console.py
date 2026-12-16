import json
import unittest

from strata.console import Console, Printer


def feed_all(console, records):
    lines = []
    for record in records:
        lines.extend(console.feed(record))
    lines.extend(console.flush())
    return lines


def burst(n, events=100, rss=150.5, test="t1"):
    return {"t": float(n), "type": "burst", "test": test, "burst": n, "events": events, "rssMb": rss, "seed": n,
            "eventsFile": f"bursts/b{n:03d}.mks", "injected": events}


class ConsoleTest(unittest.TestCase):
    def test_one_line_per_burst_with_events_memory_and_the_stressor_effect(self):
        """FR-R10: a burst waits for the next record so the stressor that follows it joins its line."""
        console = Console()
        records = [
            {"t": 0.0, "type": "run-started", "runId": "run-20261216-100000", "tests": 2},
            {"t": 0.1, "type": "test-started", "test": "t1", "screen": "home", "recipe": "gentle", "bursts": 2},
            burst(1),
            {"t": 2.0, "type": "stressor", "test": "t1", "burst": 1, "name": "rotation", "label": "rotate to landscape",
             "effect": "applied", "detail": "", "values": {"degrees": 90}},
            burst(2, events=98, rss=151.0),
            {"t": 3.1, "type": "stressor", "test": "t1", "burst": 1, "name": "offline", "label": "offline",
             "effect": "applied", "detail": "", "values": {}},  # another burst: it does not join burst 2
            {"t": 3.2, "type": "recovery", "test": "t1", "burst": 2, "detail": "reopened the screen"},
            {"t": 4.0, "type": "test-ended", "test": "t1", "state": "passed", "reason": None},
            {"t": 4.1, "type": "test-ended", "test": "t2", "state": "aborted", "reason": "logged out"},
            {"t": 5.0, "type": "strata-error", "test": "t2", "detail": "metrics: KeyError: 'x'"},
            {"t": 6.0, "type": "run-ended", "status": "completed", "exitCode": 0},
        ]
        self.assertEqual(feed_all(console, records), [
            "Run run-20261216-100000: 2 tests",
            "t1 home · gentle",
            "t1 b1  100 events  rss 150.5 MB  rotate to landscape: applied",
            "t1 b2  98 events  rss 151 MB",
            "  recovery: reopened the screen",
            "t1 passed",
            "t2 aborted: logged out",
            "Strata error (t2): metrics: KeyError: 'x'",
            "Run completed, exit code 0",
        ])

    def test_an_undo_note_gets_its_own_line_and_is_never_joined_to_a_burst(self):
        """FR-R10: the note of a failed undo is not the effect of the stressor that was applied."""
        note = {"t": 3.0, "type": "stressor", "test": "t1", "burst": 2, "name": "rotation", "label": "rotate",
                "effect": "applied", "detail": "undo: undo failed: RuntimeError: x", "values": {}}
        self.assertEqual(feed_all(Console(), [burst(2), note]),
                         ["t1 b2  100 events  rss 150.5 MB", "  t1 b2 undo rotate: undo failed: RuntimeError: x"])
        self.assertEqual(feed_all(Console(), [note]), ["  t1 b2 undo rotate: undo failed: RuntimeError: x"])

    def test_a_burst_is_held_until_the_next_record_or_a_flush(self):
        console = Console()
        self.assertEqual(console.feed(burst(1)), [])
        self.assertEqual(console.flush(), ["t1 b1  100 events  rss 150.5 MB"])
        self.assertEqual(console.flush(), [])  # nothing is printed twice

    def test_a_finding_is_printed_at_once(self):
        """FR-R10: the held burst goes first, then the finding, without waiting for the next record."""
        console = Console()
        self.assertEqual(console.feed(burst(3)), [])
        lines = console.feed({"t": 9.0, "type": "finding", "test": "t1", "burst": 3, "finding": "F-0001", "kind": "crash",
                              "signature": "java.lang.IllegalStateException", "frame": "com.x.A.b"})
        self.assertEqual(lines, ["t1 b3  100 events  rss 150.5 MB",
                                 "FINDING F-0001 crash java.lang.IllegalStateException (t1 b3)"])
        self.assertEqual(console.flush(), [])

    def test_json_mode_prints_each_event_as_one_json_line_and_nothing_else(self):
        """FR-C4: nothing held, nothing added, one object per line."""
        console = Console(json_mode=True)
        records = [{"t": 0.0, "type": "run-started", "runId": "r", "tests": 1}, burst(1),
                   {"t": 2.0, "type": "stressor", "test": "t1", "burst": 1, "name": "rotation", "label": "rotate",
                    "effect": "applied", "detail": "", "values": {}}]
        lines = []
        for record in records:
            out = console.feed(record)
            self.assertEqual(len(out), 1)
            lines.extend(out)
        self.assertEqual(console.flush(), [])
        self.assertEqual([json.loads(line) for line in lines], records)
        self.assertTrue(all("\n" not in line for line in lines))

    def test_missing_memory_is_not_available_not_zero(self):
        self.assertEqual(feed_all(Console(), [burst(1, rss=None)]), ["t1 b1  100 events  rss n/a"])
        self.assertEqual(feed_all(Console(), [burst(1, rss=0)]), ["t1 b1  100 events  rss 0 MB"])

    def test_arabic_text_is_kept(self):
        """NFR-4: no \\u escapes in either mode."""
        record = {"t": 1.0, "type": "recovery", "test": "t1", "burst": 1, "detail": "أُعيد فتح الشاشة"}
        self.assertEqual(feed_all(Console(), [record]), ["  recovery: أُعيد فتح الشاشة"])
        line = Console(json_mode=True).feed(record)[0]
        self.assertIn("أُعيد فتح الشاشة", line)
        self.assertEqual(json.loads(line), record)

    def test_a_strata_error_without_a_test_names_the_run(self):
        self.assertEqual(feed_all(Console(), [{"t": 1.0, "type": "strata-error", "test": None, "detail": "x: boom"}]),
                         ["Strata error (run): x: boom"])

    def test_the_leak_wait_has_its_own_line(self):
        """FR-DT5: a run that waits for a LeakCanary analysis says so; a held burst line comes first."""
        records = [burst(1), {"t": 3.0, "type": "leak-wait", "test": "t1", "limitS": 120}]
        self.assertEqual(feed_all(Console(), records),
                         ["t1 b1  100 events  rss 150.5 MB",
                          "Waiting up to 120 s for the LeakCanary analysis of t1 (a stop request ends the wait)"])
        line = Console(json_mode=True).feed(records[1])[0]
        self.assertEqual(json.loads(line), records[1])

    def test_run_ended_shows_its_reason(self):
        """FR-C4, R9: the closing line says why when the event has a reason; the old line when it has none."""
        ended = {"t": 6.0, "type": "run-ended", "status": "stopped", "exitCode": 3, "reason": "stopped at once"}
        self.assertEqual(feed_all(Console(), [ended]), ["Run stopped, exit code 3: stopped at once"])
        for reason in (None, ""):
            with self.subTest(reason=reason):
                self.assertEqual(feed_all(Console(), [dict(ended, reason=reason)]), ["Run stopped, exit code 3"])
        without = {key: value for key, value in ended.items() if key != "reason"}
        self.assertEqual(feed_all(Console(), [without]), ["Run stopped, exit code 3"])

    def test_the_printer_writes_every_line_and_flushes_the_held_burst(self):
        written = []
        printer = Printer(Console(), written.append)
        printer(burst(1))
        self.assertEqual(written, [])
        printer({"t": 2.0, "type": "run-ended", "status": "stopped", "exitCode": 0})
        self.assertEqual(written, ["t1 b1  100 events  rss 150.5 MB", "Run stopped, exit code 0"])
        printer(burst(2))
        printer.flush()
        self.assertEqual(written[-1], "t1 b2  100 events  rss 150.5 MB")


if __name__ == "__main__":
    unittest.main()
