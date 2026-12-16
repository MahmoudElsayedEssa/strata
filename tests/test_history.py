import json
import os
import tempfile
import unittest
from pathlib import Path

from strata import history

RUN1 = "run-20261201-100000"
RUN2 = "run-20261202-100000"
RUN3 = "run-20261203-100000"
RUN4 = "run-20261204-100000"
DIGEST = "aaaaaaaaaaaaaaaa"
OTHER_DIGEST = "bbbbbbbbbbbbbbbb"


def test_entry(test_id="t1", screen="MyUsage", digest=DIGEST, sent=500, state="passed", bursts=None, metrics=None):
    return {
        "id": test_id, "n": 1, "screen": {"id": screen, "confirmed": "confirmed"},
        "recipe": {"name": "taps", "noTap": False, "digest": digest}, "seed": 1,
        "events": {"planned": 1000, "sent": sent}, "state": state, "reason": None, "findingIds": [],
        "metrics": metrics, "bursts": bursts if bursts is not None else [
            {"n": 1, "events": 100}, {"n": 2, "events": 100}, {"n": 3, "events": 100}],
        "stressors": [], "recoveries": [], "reopens": 0, "signal": None,
    }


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
