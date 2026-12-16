"""Replay: find the test, check its files, build the test to run, class and count the result (FR-F3, F6, C7)."""
import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata import events, replay, runfolder
from strata.errors import Refused
from strata.profile import load_catalogue, load_profile

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "profiles" / "sample"
FIXTURE = ROOT / "tests" / "fixtures" / "replay"
RUN_ID = "run-20261210-090000"


class ReplayCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalogue = load_catalogue(load_profile(str(SAMPLE)))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "strata-runs"
        shutil.copytree(FIXTURE, self.root)
        self.run_folder = self.root / "2026-12-10_09-00-00"

    def load(self, target):
        return replay.load(self.root, target, RUN_ID)

    def edit_manifest(self, test_id, change):
        path = self.run_folder / "tests" / test_id / "manifest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    def results(self):
        return json.loads((self.run_folder / "results.json").read_text(encoding="utf-8"))


class LoadTest(ReplayCase):
    def test_a_finding_target_replays_the_test_that_first_showed_it(self):
        found = self.load("F-0001")
        self.assertEqual(found.test_id, "t2")
        self.assertEqual(found.finding["id"], "F-0001")
        self.assertEqual(found.run_folder, self.run_folder)
        self.assertEqual(found.test_folder, self.run_folder / "tests" / "t2")
        self.assertEqual(found.manifest["seed"], 7)
        self.assertEqual(found.results["runId"], RUN_ID)

    def test_a_test_target_replays_that_test(self):
        found = self.load("t1")
        self.assertEqual(found.test_id, "t1")
        self.assertIsNone(found.finding)
        self.assertEqual(found.manifest["seed"], 4242)
        self.assertEqual(found.test_folder, self.run_folder / "tests" / "t1")

    def test_bad_targets_are_refused(self):
        for target, run in (("F-12", RUN_ID), ("t0x", RUN_ID), ("../t1", RUN_ID), ("F-0099", RUN_ID),
                            ("t9", RUN_ID), ("t1", "run-20200101-000000")):
            with self.subTest(target=target, run=run):
                with self.assertRaises(Refused):
                    replay.load(self.root, target, run)

    def test_a_manifest_of_another_schema_is_refused(self):
        self.edit_manifest("t2", lambda data: data.update(schema="strata/9"))
        with self.assertRaises(Refused) as caught:
            self.load("F-0001")
        self.assertIn("strata/9", str(caught.exception))


class FilesTest(ReplayCase):
    def outside(self):
        path = self.tmp / "outside.mks"
        path.write_text("type= raw events\ncount= 1\nspeed= 1.0\nstart data >>\nTap(1,1)\n", encoding="utf-8")
        return path

    def test_events_files_outside_the_test_folder_are_refused_before_they_are_read(self):
        outside = self.outside()
        link = self.run_folder / "tests" / "t2" / "bursts" / "link.mks"
        cases = [("../t1/bursts/b001.mks", "dot-dot"), (str(outside), "absolute"), ("bursts/missing.mks", "missing")]
        if hasattr(os, "symlink"):
            try:
                os.symlink(outside, link)
                cases.append(("bursts/link.mks", "symlink"))
            except (OSError, NotImplementedError):
                pass
        for name, label in cases:
            with self.subTest(label):
                self.edit_manifest("t2", lambda data: data["bursts"][0].update(eventsFile=name))
                found = self.load("F-0001")
                with mock.patch.object(events, "count_events", side_effect=AssertionError("file was read")), \
                        mock.patch("builtins.open", side_effect=AssertionError("file was opened")):
                    with self.assertRaises(Refused) as caught:
                        replay.check_files(found.manifest, found.test_folder)
                    self.assertIn(name, str(caught.exception))
                with mock.patch.object(events, "count_events", side_effect=AssertionError("file was read")):
                    with self.assertRaises(Refused):
                        replay.build_test(found, self.catalogue, False)

    def test_a_burst_without_an_events_file_is_refused_not_a_key_error(self):
        self.edit_manifest("t2", lambda data: data["bursts"][0].pop("eventsFile"))
        found = self.load("F-0001")
        with self.assertRaises(Refused):
            replay.check_files(found.manifest, found.test_folder)

    def test_a_manifest_without_a_seed_is_refused(self):
        self.edit_manifest("t2", lambda data: data.update(seed=None))
        with self.assertRaises(Refused) as caught:
            replay.build_test(self.load("F-0001"), self.catalogue, False)
        self.assertIn("seed", str(caught.exception))


class BuildTest(ReplayCase):
    def test_the_replay_test_holds_the_recorded_files_and_stressors_unchanged(self):
        found = self.load("t1")
        test = replay.build_test(found, self.catalogue, False)
        folder = self.run_folder / "tests" / "t1"
        self.assertEqual((test["id"], test["n"], test["seed"]), ("t1", 1, 4242))
        self.assertEqual(test["screen"], next(s for s in self.catalogue if s["id"] == "Home"))
        self.assertEqual(test["recipe"], found.manifest["recipe"])
        counted = sum(events.count_events((folder / "bursts" / name).read_text(encoding="utf-8"))
                      for name in ("b001.mks", "b002.mks"))
        self.assertEqual(test["events"], counted)
        self.assertEqual(counted, 5)  # Tap, Drag, Back and two Taps
        self.assertEqual(test["replay"]["bursts"], [
            {"n": 1, "eventsFile": str(folder / "bursts" / "b001.mks"), "seed": 111},
            {"n": 2, "eventsFile": str(folder / "bursts" / "b002.mks"), "seed": 222}])
        self.assertTrue(all(os.path.isabs(b["eventsFile"]) for b in test["replay"]["bursts"]))
        self.assertEqual(test["replay"]["stressors"], [{"burst": 2, "name": "rotation", "values": {"degrees": 90}}])
        self.assertEqual(test["replay"]["folder"], str(folder))
        self.assertEqual(test["replayOf"], {"run": RUN_ID, "target": "t1"})

    def test_a_finding_target_names_the_finding_in_replay_of(self):
        test = replay.build_test(self.load("F-0001"), self.catalogue, False)
        self.assertEqual(test["replayOf"], {"run": RUN_ID, "target": "F-0001"})
        self.assertEqual(test["screen"]["id"], "PayBill")

    def test_until_first_is_carried(self):
        for flag in (True, False):
            with self.subTest(flag):
                test = replay.build_test(self.load("t1"), self.catalogue, flag)
                self.assertIs(test["replay"]["untilFirst"], flag)

    def test_a_screen_missing_from_todays_catalogue_is_refused(self):
        today = [s for s in self.catalogue if s["id"] != "PayBill"]
        with self.assertRaises(Refused) as caught:
            replay.build_test(self.load("F-0001"), today, False)
        self.assertIn("PayBill", str(caught.exception))

    def test_the_manifest_is_not_changed_by_building(self):
        found = self.load("t1")
        before = copy.deepcopy(found.manifest)
        replay.build_test(found, self.catalogue, True)
        self.assertEqual(found.manifest, before)


class ClassTest(ReplayCase):
    def current(self, found, **device):
        manifest = found.manifest
        return replay.current_manifest(manifest["app"], manifest["backend"], {**manifest["device"], **device},
                                       manifest["start"])

    def test_the_same_environment_is_same_input_env(self):
        found = self.load("t1")
        self.assertEqual(replay.classify(found.manifest, self.current(found)), ("same-input-env", []))

    def test_another_device_is_same_input_with_what_differs(self):
        found = self.load("t1")
        cls, differs = replay.classify(found.manifest, self.current(found, model="Pixel 9"))
        self.assertEqual(cls, "same-input")
        self.assertEqual(differs, ["device.model: Pixel 8 -> Pixel 9"])

    def test_unknown_values_are_listed_as_not_compared(self):
        found = self.load("t1")
        cls, differs = replay.classify(found.manifest, self.current(found, fontScale=None))
        self.assertEqual(cls, "same-input")
        self.assertEqual(differs, ["device.fontScale not compared"])

    def test_the_current_manifest_has_the_sections_the_class_compares(self):
        found = self.load("t1")
        current = self.current(found)
        for section in ("app", "backend", "device", "start"):
            self.assertEqual(current[section], found.manifest[section])


class CountTest(ReplayCase):
    def new_results(self, *findings):
        return {"findings": [{"id": "F-0001", "kind": kind, "signature": signature} for kind, signature in findings]}

    def test_a_finding_that_came_back_counts_in_the_original_run(self):
        found = self.load("F-0001")
        again = self.new_results(("crash", "java.lang.IllegalStateException: bill"))
        self.assertTrue(replay.came_back(found, again))
        replay.record(found, True, "same-input", ["device.model: Pixel 8 -> Pixel 9"])
        shown = self.results()["findings"][0]["replay"]
        self.assertEqual(shown["reproduced"], {"times": 1, "of": 1})
        self.assertEqual((shown["class"], shown["differs"]), ("same-input", ["device.model: Pixel 8 -> Pixel 9"]))
        self.assertIn("strata replay F-0001", shown["command"])

    def test_a_replay_that_did_not_find_it_counts_one_more_try(self):
        found = self.load("F-0001")
        self.assertFalse(replay.came_back(found, self.new_results(("anr", "java.lang.IllegalStateException: bill"))))
        self.assertFalse(replay.came_back(found, self.new_results(("crash", "another signature"))))
        self.assertFalse(replay.came_back(found, {"findings": []}))
        replay.record(found, True, "same-input-env", [])
        replay.record(self.load("F-0001"), False, "same-input-env", [])
        self.assertEqual(self.results()["findings"][0]["replay"]["reproduced"], {"times": 1, "of": 2})

    def test_a_test_target_counts_any_finding_and_writes_nothing(self):
        found = self.load("t1")
        self.assertTrue(replay.came_back(found, self.new_results(("anr", "x"))))
        self.assertFalse(replay.came_back(found, self.new_results()))
        path = self.run_folder / "results.json"
        before = path.read_bytes()
        replay.record(found, True, "same-input-env", [])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(runfolder.read_json(path)["findings"][0]["replay"]["reproduced"], {"times": 0, "of": 0})


if __name__ == "__main__":
    unittest.main()
