import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from strata import history
from strata.errors import Refused

RUN1 = "run-20261201-100000"
RUN2 = "run-20261202-100000"
RUN3 = "run-20261203-100000"
RUN4 = "run-20261204-100000"
DIGEST = "aaaaaaaaaaaaaaaa"
OTHER_DIGEST = "bbbbbbbbbbbbbbbb"
LOCK_T = 1_000_000.0


def test_entry(test_id="t1", screen="MyUsage", digest=DIGEST, sent=500, state="passed", bursts=None, metrics=None):
    return {
        "id": test_id, "n": 1, "screen": {"id": screen, "confirmed": "confirmed"},
        "recipe": {"name": "taps", "noTap": False, "digest": digest}, "seed": 1,
        "events": {"planned": 1000, "sent": sent}, "state": state, "reason": None, "findingIds": [],
        "metrics": metrics, "bursts": bursts if bursts is not None else [
            {"n": 1, "events": 100}, {"n": 2, "events": 100}, {"n": 3, "events": 100}],
        "stressors": [], "recoveries": [], "reopens": 0, "signal": None,
    }


class FakeClock:
    """A clock the test moves: `sleep` is the only thing that advances it."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []
        self.on_sleep = None

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()


def finding(finding_id="F-0001", kind="crash", signature="NPE at Foo.bar", test="t1", burst=2, event=30):
    return {"id": finding_id, "kind": kind, "signature": signature, "frame": "Foo.bar", "stack": [], "count": 1,
            "tests": [test], "first": {"test": test, "burst": burst, "event": event, "after": None,
                                       "approximate": False, "time": "10:00:00"}}


def results(run_id, tests=(), findings=(), status="completed", exit_code=0, model="Pixel 8", started=None,
            reason=None, version="37.6.0"):
    day = "%s-%s-%s" % (run_id[4:8], run_id[8:10], run_id[10:12])
    return {
        "schema": "strata/1", "runId": run_id, "folder": day + "_10-00-00", "status": status, "reason": reason,
        "exitCode": exit_code, "restored": True, "startedAt": started or day + "T10:00:00",
        "endedAt": day + "T10:30:00",
        "device": {"serial": "S1", "model": model, "android": "14"},
        "app": {"package": "com.example", "versionName": version, "versionCode": 7, "buildType": "debug",
                "flavor": None, "debuggable": True},
        "backend": {"class": "test"}, "tests": list(tests), "findings": list(findings),
    }


def metrics(janky=5.0, cpu=2.0, rss=300):
    return {"frames": {"jankyPct": janky}, "cpu": {"per1kEvents": cpu}, "memory": {"rssPeakMb": rss}}


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "strata-runs"
        self.root.mkdir()

    def update(self, data):
        return history.update(self.root, data)

    def states(self):
        return history.finding_states(history.load(self.root))

    def seed_finding(self, run_id=RUN1, **kwargs):
        """A first run that found F-0001 on MyUsage with `DIGEST`, 500 events in (burst 2, event 30 = 130)."""
        found = finding(**kwargs)
        return self.update(results(run_id, [test_entry(state="found")], [found]))

    def test_the_first_run_makes_the_index_and_marks_findings_new(self):
        """FR-R5"""
        given = self.seed_finding()
        self.assertEqual(given["F-0001"]["state"], "new")
        self.assertEqual(given["F-0001"]["seenCount"], 1)
        self.assertEqual(given["F-0001"]["firstRun"], RUN1)
        index = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["schema"], "strata/1")
        self.assertEqual([run["runId"] for run in index["runs"]], [RUN1])
        entry = index["findings"]["crash|NPE at Foo.bar"]
        self.assertEqual((entry["kind"], entry["screen"], entry["digest"], entry["runs"], entry["firstRun"],
                          entry["lastRun"], entry["eventsToHit"]),
                         ("crash", "MyUsage", DIGEST, [RUN1], RUN1, RUN1, 130))
        run = index["runs"][0]
        self.assertEqual((run["device"], run["backend"], run["tests"], run["findings"], run["restored"]),
                         ("Pixel 8", "test", {"found": 1}, 1, True))
        self.assertEqual(run["covered"], [{"screen": "MyUsage", "digest": DIGEST, "sent": 500}])

    def test_the_same_signature_in_a_later_run_is_seen_with_its_count_and_first_run(self):
        """FR-R5"""
        self.seed_finding()
        given = self.update(results(RUN2, [test_entry(state="found")], [finding("F-0007")]))
        self.assertEqual(given["F-0007"]["state"], "seen")
        self.assertEqual(given["F-0007"]["seenCount"], 2)
        self.assertEqual(given["F-0007"]["firstRun"], RUN1)
        (state,) = self.states()
        self.assertEqual((state["state"], state["seenCount"], state["firstRun"], state["lastRun"]),
                         ("seen", 2, RUN1, RUN2))

    def test_a_run_with_the_same_screen_and_recipe_content_covers_a_finding(self):
        """FR-R5"""
        self.seed_finding()
        self.update(results(RUN2, [test_entry(sent=130)]))
        (state,) = self.states()
        self.assertEqual((state["state"], state["quietRuns"]), ("quiet", 1))
        self.assertTrue(history.covers(test_entry(sent=130), "MyUsage", DIGEST, 130))

    def test_the_same_recipe_name_with_other_content_does_not_cover(self):
        """FR-R5, spec 12.1 row 6"""
        self.seed_finding()
        self.update(results(RUN2, [test_entry(digest=OTHER_DIGEST, sent=900)]))
        (state,) = self.states()
        self.assertEqual(state["state"], "uncovered")
        self.assertFalse(history.covers(test_entry(digest=OTHER_DIGEST), "MyUsage", DIGEST, 10))

    def test_fewer_events_than_it_took_to_hit_do_not_cover(self):
        """FR-R5"""
        self.seed_finding()
        self.update(results(RUN2, [test_entry(sent=129)]))
        (state,) = self.states()
        self.assertEqual(state["state"], "uncovered")
        self.assertFalse(history.covers(test_entry(sent=129), "MyUsage", DIGEST, 130))
        self.assertTrue(history.covers(test_entry(sent=130), "MyUsage", DIGEST, 130))

    def test_the_same_run_again_covers_a_finding_also_when_taps_could_not_be_aimed(self):
        """FR-R5: what it took to hit is a place in the event list; a tap that was left out is a place too."""
        self.seed_finding()
        again = test_entry(sent=90)
        again["events"]["taps"] = {"sent": 60, "leftOut": 40}
        self.update(results(RUN2, [again]))
        (state,) = self.states()
        self.assertEqual((state["state"], state["quietRuns"]), ("quiet", 1))
        again["events"]["taps"]["leftOut"] = 39
        self.assertFalse(history.covers(again, "MyUsage", DIGEST, 130))

    def test_an_aborted_or_not_run_test_does_not_cover(self):
        """FR-R5"""
        self.seed_finding()
        for state_name in ("aborted", "notrun", "error"):
            with self.subTest(state=state_name):
                self.assertFalse(history.covers(test_entry(state=state_name, sent=900), "MyUsage", DIGEST, 1))
        self.update(results(RUN2, [test_entry(state="aborted", sent=900)]))
        self.update(results(RUN3, [test_entry(state="notrun", sent=0)]))
        (state,) = self.states()
        self.assertEqual(state["state"], "uncovered")

    def test_quiet_lists_the_build_and_device_of_each_covering_run(self):
        """FR-R5"""
        self.seed_finding()
        self.update(results(RUN2, [test_entry()], model="Pixel 8", version="37.6.0"))
        self.update(results(RUN3, [test_entry()], model="Redmi Note 12", version="37.7.0"))
        self.update(results(RUN4, [test_entry(screen="Other")], model="Pixel 8"))  # a different screen: not covering
        (state,) = self.states()
        self.assertEqual((state["state"], state["quietRuns"]), ("quiet", 2))
        self.assertEqual([(q["runId"], q["device"]) for q in state["quiet"]],
                         [(RUN3, "Redmi Note 12"), (RUN2, "Pixel 8")])
        self.assertIn("37.7.0", state["quiet"][0]["build"])
        self.assertIn("37.6.0", state["quiet"][1]["build"])

    def test_not_covered_since_names_the_date_of_the_last_sighting(self):
        """FR-R5"""
        self.seed_finding()
        self.update(results(RUN2, [test_entry(screen="Other")]))
        (state,) = self.states()
        self.assertEqual((state["state"], state["since"], state["quietRuns"], state["quiet"]),
                         ("uncovered", "2026-12-01", 0, []))

    def test_no_state_ever_says_fixed(self):
        """FR-R5: random testing can miss a bug by chance."""
        returned = [self.seed_finding(),
                    self.update(results(RUN2, [test_entry()])),
                    self.update(results(RUN3, [test_entry(state="found")], [finding("F-0003")])),
                    self.update(results(RUN4, [test_entry(screen="Other")]))]
        outputs = returned + [self.states(), history.load(self.root)]
        self.assertNotIn("fixed", json.dumps(outputs).lower())
        self.assertEqual({s["state"] for s in self.states()}, {"uncovered"})

    def test_events_to_hit_counts_the_bursts_before_and_the_event_position(self):
        """FR-I2"""
        data = results(RUN1, [test_entry(state="found")], [finding(burst=3, event=40)])
        self.assertEqual(history.events_to_hit(data, data["findings"][0]), 240)
        no_event = finding(burst=3, event=None)
        self.assertEqual(history.events_to_hit(data, no_event), 300)
        self.assertEqual(history.events_to_hit(data, finding(burst=1, event=0)), 0)
        self.assertIsNone(history.events_to_hit(data, finding(test="t9")))
        self.assertIsNone(history.events_to_hit(data, finding(burst=9, event=None)))
        self.assertIsNone(history.events_to_hit(data, finding(burst=None, event=None)))

    def test_events_to_hit_is_unknown_when_an_earlier_burst_is_missing(self):
        """Never a too-low figure: a finding must not look fixed because a short run covered less than it took."""
        for name, bursts in (("only the finding's own burst", [{"n": 3, "events": 100}]), ("no bursts", []),
                             ("a gap", [{"n": 1, "events": 100}, {"n": 3, "events": 100}]),
                             ("an unknown figure", [{"n": 1, "events": 100}, {"n": 2, "events": None}])):
            with self.subTest(name):
                data = results(RUN1, [test_entry(state="found", bursts=bursts)], [finding(burst=3, event=40)])
                self.assertIsNone(history.events_to_hit(data, data["findings"][0]))
        both = [{"n": 1, "events": 100}, {"n": 2, "events": 100}]
        data = results(RUN1, [test_entry(state="found", bursts=both)], [finding(burst=3, event=40)])
        self.assertEqual(history.events_to_hit(data, data["findings"][0]), 240)
        self.assertIsNone(history.events_to_hit(data, finding(burst=3, event=None)))  # own burst missing, no position

    def test_a_finding_at_burst_zero_has_no_count_and_does_not_break_update(self):
        """Bursts count from 1: a burst 0 is an unknown figure, never a count."""
        for name, event in (("with an event", 5), ("without an event", None)):
            with self.subTest(name):
                for old in self.root.iterdir():
                    old.unlink()
                data = results(RUN1, [test_entry(state="found")], [finding(burst=0, event=event)])
                self.assertIsNone(history.events_to_hit(data, data["findings"][0]))
                given = self.update(data)
                self.assertEqual(given["F-0001"]["state"], "new")
                (entry,) = history.load(self.root)["findings"].values()
                self.assertIsNone(entry["eventsToHit"])

    def test_a_first_sighting_at_event_0_of_burst_1_took_0_events(self):
        """FR-I2: intended; 0 events before the first one is a count (not unknown), the same as a crash at launch."""
        data = results(RUN1, [test_entry(state="found")], [finding(burst=1, event=0)])
        self.assertEqual(history.events_to_hit(data, data["findings"][0]), 0)
        self.update(data)
        (entry,) = history.load(self.root)["findings"].values()
        self.assertEqual(entry["eventsToHit"], 0)

    def test_a_burst_listed_twice_with_different_counts_has_no_count(self):
        def entry(n, events):
            return {"n": n, "events": events}

        cases = (("different counts", [entry(1, 100), entry(2, 100), entry(2, 40), entry(3, 100)], None),
                 ("a count then none", [entry(1, 100), entry(2, 100), entry(2, None)], None),
                 ("the same count twice", [entry(1, 100), entry(2, 100), entry(2, 100)], 240),
                 ("out of order", [entry(2, 100), entry(1, 100)], 240))
        for name, bursts, want in cases:
            with self.subTest(name):
                data = results(RUN1, [test_entry(state="found", bursts=bursts)], [finding(burst=3, event=40)])
                self.assertEqual(history.events_to_hit(data, data["findings"][0]), want)

    def test_a_finding_whose_bursts_are_missing_is_never_quiet(self):
        """FR-R5"""
        self.update(results(RUN1, [test_entry(state="found", bursts=[{"n": 3, "events": 100}])], [finding(burst=3)]))
        self.update(results(RUN2, [test_entry(sent=40)]))
        (state,) = self.states()
        self.assertEqual(state["state"], "uncovered")

    def test_screen_digest_and_events_come_from_one_sighting(self):
        """FR-R5: a count measured on screen B must not be paired with screen A."""
        other = "cccccccccccccccc"
        self.update(results(RUN1, [test_entry(state="found", bursts=[])], [finding(burst=2, event=30)]))
        self.update(results(RUN2, [test_entry(screen="B", digest=other, state="found")], [finding(burst=1, event=1)]))
        self.update(results(RUN3, [test_entry(sent=2)]))  # MyUsage with DIGEST, 2 events
        entry = history.load(self.root)["findings"]["crash|NPE at Foo.bar"]
        self.assertEqual((entry["screen"], entry["digest"], entry["eventsToHit"]), ("B", other, 1))
        (state,) = self.states()
        self.assertEqual(state["state"], "uncovered")

    def test_a_known_count_is_not_replaced_by_a_later_sighting_elsewhere(self):
        """FR-R5"""
        self.seed_finding()
        self.update(results(RUN2, [test_entry(screen="B", digest=OTHER_DIGEST, state="found")],
                            [finding(burst=1, event=1)]))
        entry = history.load(self.root)["findings"]["crash|NPE at Foo.bar"]
        self.assertEqual((entry["screen"], entry["digest"], entry["eventsToHit"]), ("MyUsage", DIGEST, 130))

    def test_a_run_written_again_without_a_finding_moves_its_first_and_last_run_back(self):
        """FR-R5"""
        self.seed_finding()
        self.update(results(RUN2, [test_entry(state="found")], [finding()]))
        self.update(results(RUN2, [test_entry()]))
        entry = history.load(self.root)["findings"]["crash|NPE at Foo.bar"]
        self.assertEqual((entry["runs"], entry["firstRun"], entry["lastRun"]), ([RUN1], RUN1, RUN1))
        (state,) = self.states()
        self.assertEqual((state["state"], state["lastRun"], state["seenCount"]), ("quiet", RUN1, 1))

    def test_valid_json_that_is_not_a_strata_history_is_kept_aside(self):
        """FR-R5: a bad shape is an unreadable index, never an error on every later run."""
        bad = {
            "list": [],
            "null run": {"schema": "strata/1", "runs": [None], "findings": {}, "trends": {}},
            "runs of text": {"schema": "strata/1", "runs": ["x"], "findings": {}, "trends": {}},
            "finding not a dict": {"schema": "strata/1", "runs": [], "findings": {"k": 3}, "trends": {}},
            "finding runs null": {"schema": "strata/1", "runs": [], "findings": {"k": {"runs": None}}, "trends": {}},
            "finding run not text": {"schema": "strata/1", "runs": [], "findings": {"k": {"runs": [1]}}, "trends": {}},
            "trend not a list": {"schema": "strata/1", "runs": [], "findings": {}, "trends": {"s": "x"}},
            "trend null": {"schema": "strata/1", "runs": [], "findings": {}, "trends": {"s": [None]}},
            "points null": {"schema": "strata/1", "runs": [], "findings": {},
                            "trends": {"s": [{"points": None}]}},
            "covered null": {"schema": "strata/1", "runs": [{"runId": RUN1, "covered": [None]}], "findings": {},
                             "trends": {}},
            "points missing": {"schema": "strata/1", "runs": [], "findings": {}, "trends": {"s": [{"device": "x"}]}},
        }
        for name, content in bad.items():
            with self.subTest(name):
                for old in self.root.iterdir():
                    old.unlink()
                (self.root / "index.json").write_text(json.dumps(content), encoding="utf-8")
                with self.assertRaises(Refused):
                    history.load(self.root)
                given = self.update(results(RUN1, [test_entry(state="found")], [finding()]))
                self.assertIn("index.unreadable-%s.json" % RUN1, given["_note"])
                self.assertEqual(json.loads((self.root / ("index.unreadable-%s.json" % RUN1)).read_text("utf-8")),
                                 content)
                self.assertEqual(given["F-0001"]["state"], "new")
                self.assertEqual(self.states()[0]["state"], "new")

    def test_a_read_error_raises_and_the_index_is_not_moved_aside(self):
        """FR-R5: a good history is never discarded because it could not be read this time."""
        (self.root / "index.json").mkdir()  # reading it raises an OSError, not a bad-JSON error
        with self.assertRaises(OSError):
            self.update(results(RUN1, [test_entry()]))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["index.json"])

    def test_the_index_is_locked_while_it_is_updated_and_the_lock_is_removed_after(self):
        """FR-R5"""
        seen = []
        clock = FakeClock()
        original = history.runfolder.write_json
        self.addCleanup(setattr, history.runfolder, "write_json", original)

        def spy(path, data):
            seen.append(sorted(p.name for p in self.root.iterdir()))
            return original(path, data)

        history.runfolder.write_json = spy
        history.update(self.root, results(RUN1, [test_entry()]), clock=clock.clock, sleep=clock.sleep)
        self.assertIn("index.lock", seen[0])
        self.assertEqual([p.name for p in self.root.iterdir()], ["index.json"])
        self.assertEqual(clock.sleeps, [])

    def test_the_lock_is_removed_when_the_write_fails(self):
        original = history.runfolder.write_json
        self.addCleanup(setattr, history.runfolder, "write_json", original)

        def broken(path, data):
            raise OSError("disk full")

        history.runfolder.write_json = broken
        with self.assertRaises(OSError):
            self.update(results(RUN1, [test_entry()]))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_run_waits_for_a_live_holder_then_takes_the_lock(self):
        """FR-R5"""
        clock = FakeClock()
        lock = self.root / "index.lock"
        lock.write_text("4242", encoding="utf-8")
        clock.on_sleep = lambda: lock.unlink() if lock.exists() and len(clock.sleeps) == 3 else None
        given = history.update(self.root, results(RUN1, [test_entry()]), clock=clock.clock, sleep=clock.sleep,
                               alive=lambda pid: pid == 4242)
        self.assertEqual(len(clock.sleeps), 3)
        self.assertNotIn("_note", given)
        self.assertEqual([p.name for p in self.root.iterdir()], ["index.json"])

    def test_a_lock_that_stays_held_is_waited_on_for_a_bounded_time_then_a_note_is_returned(self):
        """FR-R5: the run goes on; its history is written, the other holder's lock is left alone."""
        clock = FakeClock()
        lock = self.root / "index.lock"
        lock.write_text("4242", encoding="utf-8")
        given = history.update(self.root, results(RUN1, [test_entry(state="found")], [finding()]),
                               clock=clock.clock, sleep=clock.sleep, alive=lambda pid: True)
        self.assertIn("lock", given["_note"].lower())
        self.assertGreater(clock.now, 0)
        self.assertLessEqual(clock.now, history.LOCK_WAIT + 1)
        self.assertTrue(lock.exists())
        self.assertEqual(lock.read_text(encoding="utf-8"), "4242")
        self.assertEqual(given["F-0001"]["state"], "new")
        self.assertEqual([r["runId"] for r in history.load(self.root)["runs"]], [RUN1])

    def test_a_lock_of_a_dead_process_is_taken_over_without_waiting(self):
        clock = FakeClock()
        (self.root / "index.lock").write_text("4242", encoding="utf-8")
        given = history.update(self.root, results(RUN1, [test_entry()]), clock=clock.clock, sleep=clock.sleep,
                               alive=lambda pid: False)
        self.assertNotIn("_note", given)
        self.assertEqual(clock.sleeps, [])
        self.assertEqual([p.name for p in self.root.iterdir()], ["index.json"])

    def test_a_device_without_a_model_is_unknown_and_its_serial_is_not_kept(self):
        """FR-K5: no serial in index.json."""
        data = results(RUN1, [test_entry(metrics=metrics())])
        data["device"] = {"serial": "SERIAL-ABC123", "android": "14"}
        self.update(data)
        text = (self.root / "index.json").read_text(encoding="utf-8")
        self.assertNotIn("SERIAL-ABC123", text)
        self.assertEqual(history.load(self.root)["runs"][0]["device"], "unknown model")

    def test_trends_are_kept_per_device_and_build_type(self):
        """FR-R5"""
        for run_id, model, janky in ((RUN1, "Pixel 8", 9.0), (RUN2, "Redmi Note 12", 20.0), (RUN3, "Pixel 8", 8.0)):
            self.update(results(run_id, [test_entry(metrics=metrics(janky=janky))], model=model))
        self.update(results(RUN4, [test_entry(state="aborted", metrics=metrics(janky=99.0))]))
        trends = history.load(self.root)["trends"]["MyUsage"]
        by_device = {series["device"]: series for series in trends}
        self.assertEqual(set(by_device), {"Pixel 8", "Redmi Note 12"})
        pixel = by_device["Pixel 8"]
        self.assertEqual((pixel["buildType"], pixel["digest"]), ("debug", DIGEST))
        self.assertEqual([(p["runId"], p["jankyPct"], p["cpuPer1k"], p["rssPeakMb"]) for p in pixel["points"]],
                         [(RUN1, 9.0, 2.0, 300), (RUN3, 8.0, 2.0, 300)])
        self.assertEqual([p["jankyPct"] for p in by_device["Redmi Note 12"]["points"]], [20.0])

    def test_the_same_run_written_twice_is_one_entry(self):
        """FR-R5"""
        data = results(RUN1, [test_entry(state="found", metrics=metrics())], [finding()])
        self.update(data)
        again = self.update(data)
        self.assertEqual(again["F-0001"]["state"], "new")
        self.assertEqual(again["F-0001"]["seenCount"], 1)
        index = history.load(self.root)
        self.assertEqual(len(index["runs"]), 1)
        self.assertEqual(index["findings"]["crash|NPE at Foo.bar"]["runs"], [RUN1])
        (series,) = index["trends"]["MyUsage"]
        self.assertEqual(len(series["points"]), 1)

    def aged_lock(self, text, age):
        """An `index.lock` with `text` whose file time is `age` seconds before the injected `now`."""
        lock = self.root / "index.lock"
        lock.write_text(text, encoding="utf-8")
        os.utime(str(lock), (LOCK_T, LOCK_T))
        return lock, (lambda: LOCK_T + age)

    def test_an_empty_or_unreadable_lock_older_than_two_seconds_is_taken_over(self):
        """R11: the owner died between creating the lock and writing its pid."""
        for text in ("", "abc"):
            with self.subTest(text):
                for old in self.root.iterdir():
                    old.unlink()
                clock = FakeClock()
                _, now = self.aged_lock(text, 3)
                given = history.update(self.root, results(RUN1, [test_entry()]), clock=clock.clock,
                                       sleep=clock.sleep, alive=lambda pid: True, now=now)
                self.assertNotIn("_note", given)
                self.assertEqual(clock.sleeps, [])
                self.assertEqual([p.name for p in self.root.iterdir()], ["index.json"])
                self.assertEqual([r["runId"] for r in history.load(self.root)["runs"]], [RUN1])

    def test_a_fresh_empty_lock_is_waited_on(self):
        clock = FakeClock()
        lock, now = self.aged_lock("", 1)
        given = history.update(self.root, results(RUN1, [test_entry()]), clock=clock.clock, sleep=clock.sleep,
                               alive=lambda pid: True, now=now)
        self.assertIn("lock", given["_note"].lower())
        self.assertGreater(clock.now, 0)
        self.assertLessEqual(clock.now, history.LOCK_WAIT + 1)
        self.assertTrue(lock.exists())
        self.assertEqual(lock.read_text(encoding="utf-8"), "")

    def test_a_lock_older_than_sixty_seconds_is_stale_whatever_its_pid(self):
        """R12: a pid that was reused by another process must not hold the index for good."""
        with self.subTest("61 seconds"):
            clock = FakeClock()
            lock, now = self.aged_lock("4242", 61)
            given = history.update(self.root, results(RUN1, [test_entry()]), clock=clock.clock, sleep=clock.sleep,
                                   alive=lambda pid: True, now=now)
            self.assertIn("index.lock of process 4242 was older than 60 s and was taken over", given["_note"])
            self.assertEqual(clock.sleeps, [])
            self.assertFalse(lock.exists())
        with self.subTest("59 seconds"):
            clock = FakeClock()
            lock, now = self.aged_lock("4242", 59)
            given = history.update(self.root, results(RUN2, [test_entry()]), clock=clock.clock, sleep=clock.sleep,
                                   alive=lambda pid: True, now=now)
            self.assertIn("lock", given["_note"].lower())
            self.assertEqual(lock.read_text(encoding="utf-8"), "4242")

    def take(self, data, now, alive=lambda pid: True):
        clock = FakeClock()
        given = history.update(self.root, data, clock=clock.clock, sleep=clock.sleep, alive=alive, now=now)
        return given, clock

    def test_a_lock_with_non_ascii_digits_is_not_a_pid(self):
        """\u00b2 passes str.isdigit but int() raises: not a pid, so the blank-lock rule applies."""
        lock, now = self.aged_lock("\u00b2", 3)
        given, clock = self.take(results(RUN1, [test_entry()]), now)
        self.assertNotIn("_note", given)
        self.assertEqual(clock.sleeps, [])
        self.assertFalse(lock.exists())
        self.assertEqual([r["runId"] for r in history.load(self.root)["runs"]], [RUN1])

    def test_a_huge_pid_is_not_a_pid(self):
        def alive(pid):
            raise OverflowError("Python int too large to convert to C int")

        lock, now = self.aged_lock("9" * 20, 3)
        given, clock = self.take(results(RUN1, [test_entry()]), now, alive)
        self.assertNotIn("_note", given)
        self.assertEqual(clock.sleeps, [])
        self.assertFalse(lock.exists())

    def test_an_old_lock_with_unreadable_bytes_is_stale(self):
        """The age rule comes first, from stat(), before the text is read."""
        lock = self.root / "index.lock"
        lock.write_bytes(b"\xff\xfe")
        os.utime(str(lock), (LOCK_T, LOCK_T))
        given, clock = self.take(results(RUN1, [test_entry()]), lambda: LOCK_T + 61)
        self.assertNotIn("_note", given)
        self.assertEqual(clock.sleeps, [])
        self.assertFalse(lock.exists())
        self.assertEqual([r["runId"] for r in history.load(self.root)["runs"]], [RUN1])

    def test_taking_over_an_old_lock_of_a_live_process_says_an_entry_may_be_missing(self):
        lock, now = self.aged_lock("4242", 61)
        given, _ = self.take(results(RUN1, [test_entry()]), now)
        self.assertEqual(given["_note"], "index.lock of process 4242 was older than 60 s and was taken over; if that "
                                         "run was still writing, its entry may be missing from the history.")
        self.assertFalse(lock.exists())

    def test_the_takeover_note_names_the_stale_age(self):
        with mock.patch.object(history, "STALE_AGE", 30.0):
            lock, now = self.aged_lock("4242", 31)
            given, _ = self.take(results(RUN1, [test_entry()]), now)
        self.assertIn("older than 30 s", given["_note"])
        self.assertFalse(lock.exists())

    def test_an_old_lock_of_a_dead_process_is_taken_over_without_a_note(self):
        lock, now = self.aged_lock("4242", 61)
        given, _ = self.take(results(RUN1, [test_entry()]), now, alive=lambda pid: False)
        self.assertNotIn("_note", given)
        self.assertFalse(lock.exists())

    def test_our_own_leftover_lock_is_taken_at_once(self):
        """A failed unlink on Windows leaves a lock with our pid: no wait, no note."""
        lock, now = self.aged_lock(str(os.getpid()), 0)
        given, clock = self.take(results(RUN1, [test_entry()]), now)
        self.assertNotIn("_note", given)
        self.assertEqual(clock.sleeps, [])
        self.assertFalse(lock.exists())
        self.assertEqual([r["runId"] for r in history.load(self.root)["runs"]], [RUN1])

    def test_a_lock_from_the_future_is_waited_on(self):
        lock, now = self.aged_lock("4242", -5)
        given, clock = self.take(results(RUN1, [test_entry()]), now)
        self.assertIn("lock", given["_note"].lower())
        self.assertGreater(clock.now, 0)
        self.assertEqual(lock.read_text(encoding="utf-8"), "4242")

    def test_a_lock_of_thousands_of_digits_is_not_a_pid_and_raises_nothing(self):
        """R1: int() has a digit limit on newer Pythons; `__enter__` never raises."""
        limit = getattr(sys, "get_int_max_str_digits", lambda: None)()
        if limit is not None:
            sys.set_int_max_str_digits(640)
            self.addCleanup(sys.set_int_max_str_digits, limit)
        lock, now = self.aged_lock("9" * 5000, 3)
        given, clock = self.take(results(RUN1, [test_entry()]), now)
        self.assertNotIn("_note", given)
        self.assertEqual(clock.sleeps, [])
        self.assertFalse(lock.exists())

    def test_a_pid_with_leading_zeros_is_not_our_own(self):
        lock, now = self.aged_lock("0" + str(os.getpid()), 3)
        calls = []
        given, clock = self.take(results(RUN1, [test_entry()]), now, lambda pid: calls.append(pid) or True)
        self.assertEqual(set(calls), {os.getpid()})  # parsed as a pid and asked about, not taken as our leftover
        self.assertIn("lock", given["_note"].lower())
        self.assertGreater(clock.now, 0)

    def test_a_pid_of_zero_or_less_or_above_32_bits_is_not_a_pid(self):
        """R4, R5: os.kill(0, 0) signals the group; ctypes wraps a pid above 2**32-1 on Windows."""
        for text in ("0", "00", str(2 ** 32), str(2 ** 32 + 4242), str(2 ** 64)):
            with self.subTest(text):
                for old in self.root.iterdir():
                    old.unlink()
                lock, now = self.aged_lock(text, 3)
                calls = []
                given, clock = self.take(results(RUN1, [test_entry()]), now, lambda pid: calls.append(pid) or True)
                self.assertEqual(calls, [])
                self.assertNotIn("_note", given)
                self.assertEqual(clock.sleeps, [])
                self.assertFalse(lock.exists())

    def test_the_biggest_32_bit_pid_is_still_a_pid(self):
        lock, now = self.aged_lock(str(2 ** 32 - 1), 3)
        calls = []
        given, _ = self.take(results(RUN1, [test_entry()]), now, lambda pid: calls.append(pid) or True)
        self.assertEqual(set(calls), {2 ** 32 - 1})
        self.assertIn("lock", given["_note"].lower())

    def test_two_threads_of_one_process_do_not_lose_each_others_entry(self):
        """R2: the file lock is per process; a thread lock keeps our own-pid rule for real leftovers only."""
        original = history.runfolder.write_json
        self.addCleanup(setattr, history.runfolder, "write_json", original)
        inside, second_done = threading.Event(), threading.Event()
        first_write = []

        def spy(path, data):
            if not first_write:  # the first writer holds still until the second has had its chance
                first_write.append(1)
                inside.set()
                second_done.wait(0.5)
            return original(path, data)

        history.runfolder.write_json = spy
        errors = []

        def run(run_id, finished=None):
            try:
                history.update(self.root, results(run_id, [test_entry()]))
            except Exception as error:  # pragma: no cover
                errors.append(error)
            if finished:
                finished.set()

        first = threading.Thread(target=run, args=(RUN1,))
        first.start()
        self.assertTrue(inside.wait(5))
        second = threading.Thread(target=run, args=(RUN2, second_done))
        second.start()
        first.join(10)
        second.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(r["runId"] for r in history.load(self.root)["runs"]), [RUN1, RUN2])

    def test_a_lock_that_changed_while_it_was_checked_is_not_removed(self):
        """The unchanged-lock re-check before the unlink: a new owner's lock stays."""
        lock, now = self.aged_lock("4242", 61)
        def alive(pid):  # the owner is replaced between the first read and the re-check
            lock.write_text("999", encoding="utf-8")
            os.utime(str(lock), (LOCK_T + 30, LOCK_T + 30))
            return True

        given, clock = self.take(results(RUN1, [test_entry()]), now, alive)
        self.assertEqual(lock.read_text(encoding="utf-8"), "999")
        self.assertIn("lock", given["_note"].lower())

    def test_a_run_does_not_remove_a_lock_that_is_no_longer_its_own(self):
        """R12: a run that was judged stale and replaced must not take away the new owner's lock."""
        original = history.runfolder.write_json
        self.addCleanup(setattr, history.runfolder, "write_json", original)

        def spy(path, data):
            (self.root / "index.lock").write_text("999", encoding="utf-8")
            return original(path, data)

        history.runfolder.write_json = spy
        self.update(results(RUN1, [test_entry()]))
        self.assertEqual((self.root / "index.lock").read_text(encoding="utf-8"), "999")

    def test_a_second_unreadable_index_does_not_overwrite_the_first_one_kept_aside(self):
        """R13"""
        (self.root / "index.json").write_text("{bad1", encoding="utf-8")
        self.update(results(RUN1, [test_entry()]))
        (self.root / "index.json").write_text("{bad2", encoding="utf-8")
        given = self.update(results(RUN1, [test_entry()]))
        self.assertEqual((self.root / ("index.unreadable-%s.json" % RUN1)).read_text(encoding="utf-8"), "{bad1")
        second = self.root / ("index.unreadable-%s-2.json" % RUN1)
        self.assertEqual(second.read_text(encoding="utf-8"), "{bad2")
        self.assertIn(second.name, given["_note"])
        with self.subTest("a run id that is not a run id"):
            for old in self.root.iterdir():
                old.unlink()
            data = results(RUN1, [])
            data["runId"] = None
            (self.root / "index.json").write_text("{bad1", encoding="utf-8")
            self.update(data)
            (self.root / "index.json").write_text("{bad2", encoding="utf-8")
            given = self.update(data)
            self.assertEqual((self.root / "index.unreadable-unknown.json").read_text(encoding="utf-8"), "{bad1")
            self.assertEqual((self.root / "index.unreadable-unknown-2.json").read_text(encoding="utf-8"), "{bad2")
            self.assertIn("index.unreadable-unknown-2.json", given["_note"])
            self.assertFalse(any("None" in p.name for p in self.root.iterdir()))

    def test_an_unreadable_index_is_kept_aside_and_a_new_one_started(self):
        """FR-R5"""
        (self.root / "index.json").write_text("{not json", encoding="utf-8")
        given = self.update(results(RUN1, [test_entry(state="found")], [finding()]))
        self.assertIn("index.unreadable-%s.json" % RUN1, given["_note"])
        self.assertEqual((self.root / ("index.unreadable-%s.json" % RUN1)).read_text(encoding="utf-8"), "{not json")
        self.assertEqual([run["runId"] for run in history.load(self.root)["runs"]], [RUN1])
        self.assertEqual(given["F-0001"]["state"], "new")

    def test_a_missing_index_loads_as_an_empty_one(self):
        index = history.load(self.root)
        self.assertEqual((index["runs"], index["findings"], index["trends"]), ([], {}, {}))
        self.assertEqual(history.finding_states(index), [])

    def test_a_refused_run_is_listed_and_covers_nothing(self):
        """FR-R9"""
        self.seed_finding()
        self.update(results(RUN2, [], status="refused", exit_code=2, reason="Pick a no-tap recipe."))
        index = history.load(self.root)
        refused = index["runs"][0]
        self.assertEqual((refused["runId"], refused["status"], refused["exitCode"], refused["covered"], refused["tests"]),
                         (RUN2, "refused", 2, [], {}))
        self.assertEqual(refused["reason"], "Pick a no-tap recipe.")
        (state,) = history.finding_states(index)
        self.assertEqual((state["state"], state["since"]), ("uncovered", "2026-12-01"))

    def test_the_index_is_written_whole_and_private(self):
        """FR-K5: through runfolder.write_json, so owner-only."""
        self.seed_finding()
        self.assertEqual([p.name for p in self.root.iterdir()], ["index.json"])
        if os.name != "nt":
            self.assertEqual((self.root / "index.json").stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
