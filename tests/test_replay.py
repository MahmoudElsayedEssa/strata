"""Replay: find the test, check its files, build the test to run, class and count the result (FR-F3, F6, C7)."""
import copy
import json
import os
import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from strata import backend, device, events, recipes, replay, runfolder
from strata.errors import Refused
from strata.profile import load_catalogue, load_profile

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "profiles" / "sample"
FIXTURE = ROOT / "tests" / "fixtures" / "replay"
RUN_ID = "run-20261210-090000"
ENVIRONMENT = {"rotation": 0, "fontScale": 1.0, "darkMode": False, "language": "en", "navigation": "gesture"}
HEADER = events.HEADER
NO_TAP_MIX = {"scroll": 80, "back": 20}  # what a recipe with noTap true may weigh
ALL_MIX = {kind: 1 for kind in events.KINDS}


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

    def current(self, found, facts=None, environment=None, the_backend=None):
        app = device.AppFacts(package="com.example.shop", version_name="5.1", version_code=510, debuggable=True,
                              launcher="com.example.shop/.Main", last_update_time="2026-12-01 09:00:00")
        shown = dict(serial="emulator-5554", model="Pixel 8", android="14", size="1080x2400", density=420)
        shown.update(facts or {})
        the_backend = the_backend or backend.Backend(cls="test", hosts_by_kind={},
                                                     evidence=[("stg.shop.example.test", "test")])
        return replay.current_manifest(app, device.DeviceFacts(**shown), {**ENVIRONMENT, **(environment or {})},
                                       the_backend, found.manifest["start"])

    def write_results(self, data):
        (self.run_folder / "results.json").write_text(json.dumps(data), encoding="utf-8")

    def restore(self):
        """Put every recorded file back as the fixture has it (between the subTests of one test)."""
        for folder, _, names in os.walk(FIXTURE):
            for name in names:
                source = Path(folder) / name
                target = self.root / source.relative_to(FIXTURE)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)

    def write_burst(self, test_id, n, text):
        path = self.run_folder / "tests" / test_id / "bursts" / ("b%03d.mks" % n)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)

    def marker_file(self, *lines, n=1, test_id="t1"):
        self.write_burst(test_id, n, HEADER + "RunCmd(log -t STRATA %sb%de1)\n" % (test_id, n)
                         + "".join(line + "\n" for line in lines))

    def set_recipe(self, test_id, **changes):
        self.edit_manifest(test_id, lambda data: data["recipe"].update(changes))

    def stressor(self, **changes):
        self.edit_manifest("t1", lambda data: data["stressors"][0].update(changes))

    def write_results(self, data):
        (self.run_folder / "results.json").write_text(json.dumps(data), encoding="utf-8")

    def burst_file(self, test_id, n):
        return self.run_folder / "tests" / test_id / "bursts" / ("b%03d.mks" % n)

    def write_burst(self, test_id, n, text):
        with open(self.burst_file(test_id, n), "w", encoding="utf-8", newline="") as handle:
            handle.write(text)

    def set_recipe(self, test_id, **changes):
        self.edit_manifest(test_id, lambda data: data["recipe"].update(changes))

    def stressor(self, **changes):
        def change(data):
            for key, value in changes.items():
                if value is _GONE:
                    data["stressors"][0].pop(key)
                else:
                    data["stressors"][0][key] = value
        self.edit_manifest("t1", change)


_GONE = object()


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
        cases = [("../t1/bursts/b001.mks", "dot-dot"), (str(outside), "absolute"), ("bursts/missing.mks", "missing"),
                 ("C:\\x\\b.mks", "drive path"), ("C:b.mks", "drive-relative"),
                 ("\\\\server\\share\\b.mks", "unc")]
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

    def test_check_files_returns_the_resolved_path(self):
        folder = self.run_folder / "tests" / "t1"
        try:
            os.symlink(folder / "bursts" / "b001.mks", folder / "bursts" / "link.mks")
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("no symlinks here")
        self.edit_manifest("t1", lambda data: data["bursts"][0].update(eventsFile="bursts/link.mks"))
        found = self.load("t1")
        files = replay.check_files(found.manifest, found.test_folder)
        self.assertEqual([n for n, _ in files], [1, 2])
        self.assertEqual(files[0][1], Path(os.path.realpath(folder / "bursts" / "b001.mks")))
        self.assertEqual(files[1][1], Path(os.path.realpath(folder / "bursts" / "b002.mks")))

    def test_bad_or_repeated_burst_numbers_are_refused(self):
        for number in (0, -1, "1", True, 2):
            with self.subTest(number=number):
                self.restore()
                self.edit_manifest("t1", lambda data: data["bursts"][0].update(n=number))
                found = self.load("t1")
                with self.assertRaises(Refused) as caught:
                    replay.check_files(found.manifest, found.test_folder)
                self.assertIn(repr(number), str(caught.exception))
                with self.assertRaises(Refused):
                    replay.build_test(found, self.catalogue, False)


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
            {"n": 1, "eventsFile": os.path.realpath(folder / "bursts" / "b001.mks"), "seed": 111},
            {"n": 2, "eventsFile": os.path.realpath(folder / "bursts" / "b002.mks"), "seed": 222}])
        self.assertTrue(all(os.path.isabs(b["eventsFile"]) for b in test["replay"]["bursts"]))
        self.assertEqual(test["replay"]["stressors"], [{"burst": 2, "name": "rotation", "values": {"rotation": 90}}])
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

    def test_a_tap_under_no_tap_is_refused_naming_the_file_and_line(self):
        self.set_recipe("t1", noTap=True, mix=NO_TAP_MIX)
        self.write_burst("t1", 2, HEADER + "RunCmd(log -t STRATA t1b2e1)\nDrag(540,1600,540,800,20)\n")
        for line in ("Tap(540,1200)", "PressAndHold(500,1000,800)", "PinchZoom(400,900,300,900,600,900,700,900,10)",
                     "DispatchString(abc123)", "Drag(540,800,540,800,20)", "Drag(100,800,900,800,20)",
                     "Drag(540,800,540,850,20)"):
            with self.subTest(line):
                self.marker_file(line)
                with self.assertRaises(Refused) as caught:
                    replay.build_test(self.load("t1"), self.catalogue, False)
                for part in ("b001.mks", "line 6", "noTap"):
                    self.assertIn(part, str(caught.exception))

    def test_lines_strata_does_not_write_are_refused(self):
        for line in ("RunCmd(settings put global always_finish_activities 1)", "RunCmd(pm clear com.example.shop)",
                     "RunCmd(log -t STRATA t1b1e1; pm clear com.example.shop)",
                     "RunCmd(log -t STRATA t1b1e1 && reboot)", "RunCmd(log -t OTHER t1b1e1)", "UserWait(1000)",
                     "DispatchPress(KEYCODE_HOME)", "DispatchString(Hello World)", "DispatchString(abc;rm)",
                     "DispatchString(abcdefghijklm)", "Tap(1,2,3)", "Tap(-1,5)",
                     "LaunchActivity(com.example.shop,com.example.shop.Main)", "Tap(1,2)\r", "", " Tap(1,2)"):
            with self.subTest(line):
                self.marker_file(line)
                with self.assertRaises(Refused) as caught:
                    replay.build_test(self.load("t1"), self.catalogue, False)
                self.assertIn("b001.mks", str(caught.exception))
                self.assertIn("line 6", str(caught.exception))
        with self.subTest("header"):
            self.write_burst("t1", 1, events.HEADER.replace("speed= 1.0", "speed= 100.0") + "Tap(1,2)\n")
            with self.assertRaises(Refused) as caught:
                replay.build_test(self.load("t1"), self.catalogue, False)
            self.assertIn("header", str(caught.exception))
        with self.subTest("no last newline"):
            self.write_burst("t1", 1, HEADER + "RunCmd(log -t STRATA t1b1e1)\nTap(1,2)")
            with self.assertRaises(Refused) as caught:
                replay.build_test(self.load("t1"), self.catalogue, False)
            self.assertIn("line 6", str(caught.exception))

    def test_what_events_writes_is_accepted(self):
        area = events.Area(0, 100, 1079, 2299)
        for no_tap, recipe in ((False, {"mix": {k: 1 for k in events.KINDS}, "markerEvery": 3}),
                               (True, {"noTap": True, "mix": {"scroll": 90, "back": 10}, "markerEvery": 3})):
            self.set_recipe("t1", noTap=no_tap, mix=recipe["mix"], burst=50)
            for seed in range(20):
                with self.subTest(no_tap=no_tap, seed=seed):
                    texts = [events.make_burst(seed + n, recipe, area, 50, "t1b%d" % n) for n in (1, 2)]
                    for n, text in enumerate(texts, 1):
                        self.write_burst("t1", n, text)
                    test = replay.build_test(self.load("t1"), self.catalogue, False)
                    self.assertEqual(test["events"], sum(events.count_events(text) for text in texts))

    def test_what_events_writes_is_accepted_for_each_single_kind(self):
        area = events.Area(0, 100, 1079, 2299)
        for kind in events.KINDS:
            recipe = {"mix": {kind: 1}, "markerEvery": 3}
            self.set_recipe("t1", noTap=False, mix=recipe["mix"], burst=50)
            for seed in range(5):
                with self.subTest(kind=kind, seed=seed):
                    texts = [events.make_burst(seed + n, recipe, area, 50, "t1b%d" % n) for n in (1, 2)]
                    for n, text in enumerate(texts, 1):
                        self.write_burst("t1", n, text)
                    test = replay.build_test(self.load("t1"), self.catalogue, False)
                    self.assertEqual(test["events"], sum(events.count_events(text) for text in texts))

    def test_a_capped_taps_recording_with_step_marks_is_accepted(self):
        area = events.Area(0, 100, 1079, 2299)
        recipe = {"mix": {"tap": 60, "scroll": 30, "back": 5}, "markerEvery": 3, "tapsPerStep": 1}
        self.set_recipe("t1", noTap=False, mix=recipe["mix"], burst=50)
        aimed = events.AimedBurst(4, recipe, area, 50, "t1b1")
        targets = [types.SimpleNamespace(centre=(300, 600)), types.SimpleNamespace(centre=(500, 900))]
        while True:
            plan = aimed.plan()
            if not plan:
                break
            aimed.build(plan, targets)
        self.assertIn(events.STEP_MARK, aimed.text)
        for n in (1, 2):
            self.write_burst("t1", n, aimed.text)
        test = replay.build_test(self.load("t1"), self.catalogue, False)
        self.assertEqual(test["events"], 2 * events.count_events(aimed.text))

    def test_a_file_with_only_markers_is_refused(self):
        self.write_burst("t1", 2, HEADER + "RunCmd(log -t STRATA t1b2e1)\n")
        with self.assertRaises(Refused) as caught:
            replay.build_test(self.load("t1"), self.catalogue, False)
        self.assertIn("b002.mks", str(caught.exception))
        self.assertIn("no input events", str(caught.exception))

    def test_a_marker_with_leading_zeros_is_refused(self):
        for marker in ("t01b1e1", "t1b01e1", "t1b1e01", "t1b1e0"):
            with self.subTest(marker):
                self.write_burst("t1", 1, HEADER + "RunCmd(log -t STRATA %s)\nTap(1,2)\n" % marker)
                with self.assertRaises(Refused) as caught:
                    replay.build_test(self.load("t1"), self.catalogue, False)
                self.assertIn("line 5", str(caught.exception))

    def test_a_stressor_the_recipe_does_not_ask_for_is_refused(self):
        cases = (("name", lambda: self.stressor(name="dont_keep_activities"), "dont_keep_activities"),
                 ("chance 0", lambda: self.set_recipe("t1", stressors={"rotation": 0}), "rotation"),
                 ("chance True", lambda: self.set_recipe("t1", stressors={"rotation": True}), "rotation"),
                 ("no stressors", lambda: self.set_recipe("t1", stressors={}), "rotation"))
        for label, change, name in cases:
            with self.subTest(label):
                self.restore()
                change()
                found = self.load("t1")
                for call in (lambda: replay.build_test(found, self.catalogue, False),
                             lambda: replay.classify(found.manifest, self.current(found))):
                    with self.assertRaises(Refused) as caught:
                        call()
                    self.assertIn(name, str(caught.exception))
                    self.assertIn("chance above 0", str(caught.exception))

    def test_hand_edited_stressor_entries_are_refused_not_raised(self):
        second = {"order": 2, "burst": 2, "name": "rotation", "values": {"rotation": 90}, "effect": "applied"}
        edits = (("stressors removed", lambda d: d.pop("stressors")),
                 ("a dict", lambda d: d.update(stressors={})),
                 ("a str entry", lambda d: d.update(stressors=["rotation"])),
                 ("order removed", lambda d: d["stressors"][0].pop("order")),
                 ("order 0", lambda d: d["stressors"][0].update(order=0)),
                 ("same order twice", lambda d: d["stressors"].append({**second, "order": 1})),
                 ("two on burst 2", lambda d: d["stressors"].append(dict(second))),
                 ("burst 7", lambda d: d["stressors"][0].update(burst=7)),
                 ("burst removed", lambda d: d["stressors"][0].pop("burst")),
                 ("name 5", lambda d: d["stressors"][0].update(name=5)),
                 ("values a list", lambda d: d["stressors"][0].update(values=[90])),
                 ("effect maybe", lambda d: d["stressors"][0].update(effect="maybe")),
                 ("effect removed", lambda d: d["stressors"][0].pop("effect")))
        for label, edit in edits:
            with self.subTest(label):
                self.restore()
                self.edit_manifest("t1", edit)
                found = self.load("t1")
                with self.assertRaises(Refused):
                    replay.build_test(found, self.catalogue, False)
                with self.assertRaises(Refused):
                    replay.classify(found.manifest, self.current(found))

    def test_a_stressor_with_no_effect_when_recorded_is_not_sent_again(self):
        self.stressor(effect="no-effect")
        found = self.load("t1")
        self.assertEqual(replay.build_test(found, self.catalogue, False)["replay"]["stressors"], [])
        self.assertEqual(replay.classify(found.manifest, self.current(found)), ("same-input-env", []))

    def test_a_failed_stressor_is_sent_again_and_the_replay_is_best_effort(self):
        self.stressor(effect="failed")
        found = self.load("t1")
        self.assertEqual(replay.build_test(found, self.catalogue, False)["replay"]["stressors"],
                         [{"burst": 2, "name": "rotation", "values": {"rotation": 90}}])
        self.assertEqual(replay.classify(found.manifest, self.current(found)),
                         ("best-effort", ["stressor rotation after burst 2 failed when recorded; sent again"]))


ENVIRONMENT = {"rotation": 0, "fontScale": 1.0, "darkMode": False, "language": "en", "navigation": "gesture"}


class HandEditedTest(ReplayCase):
    """A manifest, results file or events file edited by hand never makes Strata do more than a normal run would."""

    def refused(self, found=None, part=None):
        found = found or self.load("t1")
        with self.assertRaises(Refused) as caught:
            replay.build_test(found, self.catalogue, False)
        if part:
            self.assertIn(part, str(caught.exception))
        return str(caught.exception)

    def test_a_start_or_screen_of_the_wrong_shape_is_refused_naming_the_manifest(self):
        edits = (("start a str", lambda d: d.update(start="x")),
                 ("start a list", lambda d: d.update(start=["a"])),
                 ("start a number", lambda d: d.update(start=5)),
                 ("start null", lambda d: d.update(start=None)),
                 ("start removed", lambda d: d.pop("start")),
                 ("screen a str", lambda d: d["start"].update(screen="home")),
                 ("screen a list", lambda d: d["start"].update(screen=["Home"])),
                 ("screen null", lambda d: d["start"].update(screen=None)),
                 ("screen empty", lambda d: d["start"].update(screen={})),
                 ("screen id a number", lambda d: d["start"]["screen"].update(id=5)),
                 ("screen id empty", lambda d: d["start"]["screen"].update(id="")),
                 ("screen id a list", lambda d: d["start"]["screen"].update(id=["Home"])))
        for label, edit in edits:
            with self.subTest(label):
                self.restore()
                now = self.current(self.load("t1"))
                self.edit_manifest("t1", edit)
                self.refused(part="manifest")
                if label.startswith(("start a", "screen a")):  # classify reads the same two blocks
                    found = self.load("t1")
                    with self.assertRaises(Refused):
                        replay.classify(found.manifest, now)

    def test_steps_and_holds_are_the_ones_make_burst_writes(self):
        long_drag = "Drag(540,800,540,1200,%d)"
        pinch = "PinchZoom(400,900,300,900,600,900,700,900,%d)"
        for no_tap, line in ((False, long_drag % 0), (False, long_drag % 999), (False, long_drag % 6),
                             (False, "PressAndHold(1,1,99999)"), (False, "PressAndHold(1,1,%d)" % (events.HOLD_MS - 1)),
                             (False, "PressAndHold(1,1,0)"), (False, pinch % 0), (False, pinch % 9), (False, pinch % 999),
                             (True, long_drag % 0), (True, long_drag % 5), (True, long_drag % 999)):
            with self.subTest(no_tap=no_tap, line=line):
                self.restore()
                self.set_recipe("t1", noTap=no_tap, mix=NO_TAP_MIX if no_tap else {"tap": 50, "scroll": 50})
                self.marker_file(line)
                self.refused(part="b001.mks")
        for no_tap, line in ((False, long_drag % 5), (False, long_drag % 20), (False, "PressAndHold(1,1,%d)" % events.HOLD_MS),
                             (False, pinch % 10), (True, long_drag % 20)):
            with self.subTest(accepted=line, no_tap=no_tap):
                self.restore()
                self.set_recipe("t1", noTap=no_tap, mix=NO_TAP_MIX if no_tap else ALL_MIX)
                if no_tap:
                    self.write_burst("t1", 2, HEADER + "RunCmd(log -t STRATA t1b2e1)\nDrag(540,1600,540,800,20)\n")
                self.marker_file(line)
                self.assertGreater(replay.build_test(self.load("t1"), self.catalogue, False)["events"], 0)

    def test_leading_zeros_are_refused(self):
        for line in ("Tap(01,2)", "Tap(1,02)", "Tap(00,2)", "Tap(0001,2)", "Drag(540,0800,540,1200,20)",
                     "Drag(540,800,540,1200,020)", "PressAndHold(1,1,0800)", "DispatchPress(KEYCODE_BACK)\nTap(1,007)"):
            with self.subTest(line):
                self.restore()
                self.set_recipe("t1", mix=ALL_MIX)
                self.marker_file(*line.split("\n"))
                self.refused(part="b001.mks")
        self.restore()
        self.set_recipe("t1", mix=ALL_MIX)
        self.marker_file("Tap(0,0)")  # a lone zero is a number
        self.assertGreater(replay.build_test(self.load("t1"), self.catalogue, False)["events"], 0)

    def test_a_kind_the_mix_does_not_send_is_refused(self):
        tap, text, pinch = "Tap(540,1200)", "DispatchString(abc123)", "PinchZoom(400,900,300,900,600,900,700,900,10)"
        five, twenty = "Drag(540,1600,540,800,5)", "Drag(540,1600,540,800,20)"
        for mix, line in (({"scroll": 1}, tap), ({"scroll": 1}, text), ({"scroll": 1}, pinch), ({"scroll": 1}, five),
                          ({"scroll": 1}, "PressAndHold(500,1000,800)"), ({"scroll": 1}, "DispatchPress(KEYCODE_BACK)"),
                          ({"tap": 1}, twenty), ({"fling": 1}, twenty)):
            with self.subTest(mix=mix, line=line):
                self.restore()
                self.set_recipe("t1", mix=mix)
                self.marker_file(line)
                message = self.refused(part="b001.mks")
                self.assertIn("line 6", message)
                self.assertIn("does not send it", message)
                self.assertIn(line, message)
        for mix, line in (({"scroll": 1}, twenty), ({"tap": 1}, tap), ({"doubleTap": 1}, tap), ({"fling": 1}, five)):
            with self.subTest(accepted=line, mix=mix):
                self.restore()
                self.set_recipe("t1", mix=mix)
                self.marker_file(line)
                self.marker_file(line, n=2)
                self.assertGreater(replay.build_test(self.load("t1"), self.catalogue, False)["events"], 0)
        with self.subTest("an empty mix sends scroll and back"):
            self.restore()
            self.set_recipe("t1", mix={})
            self.marker_file("DispatchPress(KEYCODE_BACK)", "Drag(540,1600,540,800,20)")
            self.marker_file("DispatchPress(KEYCODE_BACK)", n=2)
            self.assertGreater(replay.build_test(self.load("t1"), self.catalogue, False)["events"], 0)
            self.marker_file(tap)
            self.refused(part="line 6")
        with self.subTest("noTap with scroll only refuses back"):
            self.restore()
            self.set_recipe("t1", noTap=True, mix={"scroll": 1})
            self.marker_file("DispatchPress(KEYCODE_BACK)")  # back has weight 0 here: events._weights gives scroll only
            self.refused(part="line 6")

    def test_a_drag_with_other_steps_is_refused(self):
        for steps in (1, 4, 6, 10, 19, 21, 100):
            with self.subTest(steps=steps):
                self.restore()
                self.set_recipe("t1", mix=ALL_MIX)
                self.marker_file("Drag(540,1600,540,800,%d)" % steps)
                self.refused(part="line 6")

    def test_a_file_longer_than_the_recipe_burst_is_refused(self):
        self.set_recipe("t1", burst=3)
        self.marker_file("Tap(1,2)", "Tap(3,4)", "Tap(5,6)", "Tap(7,8)")
        message = self.refused(part="b001.mks")
        self.assertIn("has 4 input events; the recipe sends at most 3 in one burst.", message)
        self.marker_file("Tap(1,2)", "Tap(3,4)", "Tap(5,6)")  # exactly the burst: kept; markers do not count
        self.assertEqual(replay.build_test(self.load("t1"), self.catalogue, False)["events"], 3 + 2)

    def test_coordinates_off_the_screen_are_refused(self):
        for line in ("Tap(2400,10)", "Tap(10,2400)", "Tap(99999,10)", "PressAndHold(2400,5,800)",
                     "Drag(540,0,540,2400,20)", "Drag(2400,0,540,1500,20)", "PinchZoom(400,900,300,900,600,900,2400,900,10)",
                     "PinchZoom(400,2400,300,900,600,900,700,900,10)"):
            with self.subTest(line):
                self.restore()
                self.set_recipe("t1", mix=ALL_MIX)
                self.marker_file(line)
                message = self.refused(part="b001.mks")
                self.assertIn("line 6", message)
        for line in ("Tap(2399,10)", "Tap(1079,2399)", "Drag(540,0,540,2399,20)"):  # 2399 is below the longer side
            with self.subTest(kept=line):
                self.restore()
                self.set_recipe("t1", mix=ALL_MIX)
                self.marker_file(line)
                self.assertGreater(replay.build_test(self.load("t1"), self.catalogue, False)["events"], 0)

    def test_a_turned_screen_may_use_the_longer_side_for_either_axis(self):
        self.edit_manifest("t1", lambda d: d["device"].update(widthPx=2400, heightPx=1080))
        self.marker_file("Tap(2399,10)", "Tap(10,2399)")
        self.assertGreater(replay.build_test(self.load("t1"), self.catalogue, False)["events"], 0)
        self.marker_file("Tap(2400,10)")
        self.refused(part="line 6")

    def test_a_manifest_without_the_screen_size_is_refused(self):
        edits = (("device removed", lambda d: d.pop("device")), ("device null", lambda d: d.update(device=None)),
                 ("device a list", lambda d: d.update(device=[1080, 2400])), ("device a text", lambda d: d.update(device="x")),
                 ("width removed", lambda d: d["device"].pop("widthPx")), ("height removed", lambda d: d["device"].pop("heightPx")),
                 ("width 0", lambda d: d["device"].update(widthPx=0)), ("height negative", lambda d: d["device"].update(heightPx=-5)),
                 ("width text", lambda d: d["device"].update(widthPx="1080")), ("height float", lambda d: d["device"].update(heightPx=2400.5)),
                 ("width true", lambda d: d["device"].update(widthPx=True)), ("height null", lambda d: d["device"].update(heightPx=None)),
                 ("width list", lambda d: d["device"].update(widthPx=[1080])))
        for label, edit in edits:
            with self.subTest(label):
                self.restore()
                self.edit_manifest("t1", edit)
                self.refused(part="screen size")

    def test_the_recipe_is_checked_as_a_run_checks_it(self):
        cases = (("throttle", dict(throttleMs=10 ** 9), "throttleMs"),
                 ("minutes", dict(maxMinutes=-1), "maxMinutes"),
                 ("chance 5", dict(stressors={"rotation": 5}), "rotation"),
                 ("unknown stressor", dict(stressors={"rotation": 1, "nonsense": 1}), "nonsense"),
                 ("noTap with taps", dict(noTap=True, mix={"tap": 50}), "mix"),
                 ("events 0", dict(events=0), "events"),
                 ("burst huge", dict(burst=10 ** 6), "burst"),
                 ("unknown key", dict(launch="rm"), "launch"))
        for label, changes, part in cases:
            with self.subTest(label):
                self.restore()
                self.set_recipe("t1", **changes)
                self.write_burst("t1", 1, HEADER + "RunCmd(log -t STRATA t1b1e1)\nDrag(540,1600,540,800,20)\n")
                self.write_burst("t1", 2, HEADER + "RunCmd(log -t STRATA t1b2e1)\nDrag(540,1600,540,800,20)\n")
                message = self.refused(part=part)
                self.assertIn("manifest.json", message)
        self.restore()
        self.edit_manifest("t1", lambda d: d["recipe"].pop("throttleMs"))
        test = replay.build_test(self.load("t1"), self.catalogue, False)
        self.assertEqual(test["recipe"]["throttleMs"], 250)  # the default a run would fill

    def test_a_background_wait_must_be_a_finite_number_from_0_to_60(self):
        def background(wait):
            def edit(data):
                data["recipe"]["stressors"]["background"] = 1
                data["stressors"][0].update(name="background", values={} if wait is None else {"waitS": wait})
            return edit
        for wait in (10 ** 9, -1, 61, 60.5, "5", True, float("nan"), float("inf"), 10 ** 400, [5], {"s": 5}):
            with self.subTest(wait=wait):
                self.restore()
                self.edit_manifest("t1", background(wait))
                found = self.load("t1")
                self.refused(found, part="background")
                with self.assertRaises(Refused):
                    replay.classify(found.manifest, self.current(found))
        for wait in (None, 0, 5, 2.5, 60):
            with self.subTest(accepted=wait):
                self.restore()
                self.edit_manifest("t1", background(wait))
                test = replay.build_test(self.load("t1"), self.catalogue, False)
                self.assertEqual([s["name"] for s in test["replay"]["stressors"]], ["background"])

    def test_replay_of_names_the_run_by_its_folder_not_by_what_results_say(self):
        data = self.results()
        data["runId"] = "run-19990101-000000"
        self.write_results(data)
        test = replay.build_test(self.load("t1"), self.catalogue, False)
        self.assertEqual(test["replayOf"]["run"], RUN_ID)

    def test_an_events_file_over_a_megabyte_is_refused_before_it_is_parsed(self):
        self.write_burst("t1", 1, HEADER + "RunCmd(log -t STRATA t1b1e1)\n" + "Tap(1,2)\n" * 150000)
        message = self.refused(part="b001.mks")
        self.assertIn("large", message)
        self.write_burst("t1", 1, HEADER + "RunCmd(log -t STRATA t1b1e1)\n" + "Tap(1,2)\n" * 500)
        self.set_recipe("t1", burst=recipes.MAX_BURST)
        self.assertEqual(replay.build_test(self.load("t1"), self.catalogue, False)["events"], 500 + 2)  # b002 holds two Taps

    def test_results_of_the_wrong_shape_are_refused_not_raised(self):
        for key, target in (("findings", "F-0001"), ("tests", "t1")):
            for value in (5, "x", None, {"a": 1}, True):
                with self.subTest(key=key, value=value):
                    data = self.results()
                    data[key] = value
                    self.write_results(data)
                    with self.assertRaises(Refused):
                        self.load(target)
        self.restore()
        found = self.load("F-0001")
        for shown in ([], "x", 5, None, {"findings": 5}, {"findings": "abc"}, {"findings": {"a": 1}}, {"findings": [5]}):
            with self.subTest(shown=shown):
                self.assertIs(replay.came_back(found, shown), False)


class ClassTest(ReplayCase):
    def test_the_same_environment_is_same_input_env(self):
        found = self.load("t1")
        self.assertEqual(replay.classify(found.manifest, self.current(found)), ("same-input-env", []))

    def test_another_device_is_same_input_with_what_differs(self):
        found = self.load("t1")
        cls, differs = replay.classify(found.manifest, self.current(found, facts={"model": "Pixel 9"}))
        self.assertEqual(cls, "same-input")
        self.assertEqual(differs, ["device.model: Pixel 8 -> Pixel 9"])

    def test_unknown_values_are_listed_as_not_compared(self):
        found = self.load("t1")
        cls, differs = replay.classify(found.manifest, self.current(found, environment={"fontScale": None}))
        self.assertEqual(cls, "same-input")
        self.assertEqual(differs, ["device.fontScale not compared"])

    def test_the_current_manifest_has_the_sections_the_class_compares(self):
        found = self.load("t1")
        current = self.current(found)
        for section in ("app", "backend", "device", "start"):
            self.assertEqual(current[section], found.manifest[section])

    def test_the_current_manifest_is_built_from_what_prepare_reads(self):
        found = self.load("t1")
        current = self.current(found)
        for section in ("app", "backend", "device", "start"):
            self.assertEqual(current[section], found.manifest[section])
        shown = self.current(found, facts={"size": "1080x2400", "size_override": "1440x3200", "density_override": 560})
        self.assertEqual((shown["device"]["widthPx"], shown["device"]["heightPx"], shown["device"]["density"]),
                         (1440, 3200, 560))
        as_dict = self.current(found, the_backend={"class": "test", "evidence": [
            {"host": "stg.shop.example.test", "kind": "test"}]})
        self.assertEqual(as_dict["backend"], found.manifest["backend"])

    def test_the_current_manifest_refuses_blocks_of_the_wrong_shape(self):
        found = self.load("t1")
        facts = device.DeviceFacts(serial="emulator-5554", model="Pixel 8")
        app = device.AppFacts(package="com.example.shop", version_name="5.1", version_code=510, debuggable=True,
                              launcher="com.example.shop/.Main")
        with self.assertRaises(TypeError):
            replay.current_manifest(found.manifest["app"], facts, ENVIRONMENT, None, found.manifest["start"])
        with self.assertRaises(TypeError):
            replay.current_manifest(app, {"screen": {"widthPx": 1080}}, ENVIRONMENT, None, found.manifest["start"])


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

    def test_recording_twice_on_one_load_counts_two_tries(self):
        found = self.load("F-0001")
        replay.record(found, True, "same-input-env", [])
        replay.record(found, False, "same-input-env", [])
        self.assertEqual(self.results()["findings"][0]["replay"]["reproduced"], {"times": 1, "of": 2})

    def test_a_hand_edited_finding_or_results_is_refused_not_raised(self):
        found = self.load("F-0001")
        data = self.results()
        data["findings"][0]["first"] = "t2"
        self.write_results(data)
        with self.assertRaises(Refused):
            self.load("F-0001")
        self.write_results({**data, "findings": [{**data["findings"][0], "first": {"test": "t2"}}]})
        bad = [[], {"findings": "x"}]
        for value in ("x", {"times": "1", "of": 0}, {"times": -1, "of": 0}):
            data = self.results()
            data["findings"][0]["replay"] = {"reproduced": value}
            bad.append(data)
        for data in bad:
            with self.subTest(data=str(data)[:60]):
                self.write_results(data)
                with self.assertRaises(Refused):
                    replay.record(found, True, "same-input-env", [])


class ReplayStepsTest(unittest.TestCase):
    """T-005 step 1b: a replay goes through the same step loop; the recorded file is sent in its steps and is not changed."""

    def test_a_recorded_burst_is_sent_in_the_same_steps(self):
        from tests import test_bursts as tb
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        (folder / "bursts").mkdir()
        text = HEADER + "Tap(100,200)\nDispatchPress(KEYCODE_BACK)\nTap(300,400)\nTap(310,410)\n"
        saved = folder / "bursts" / "b001.mks"
        saved.write_bytes(text.encode("utf-8"))
        replay_test = {"folder": str(folder), "bursts": [{"n": 1, "seed": None, "eventsFile": "bursts/b001.mks"}], "stressors": []}
        r = tb.rig(self, events_planned=3, test_extra={"replay": replay_test})
        result = r.run()
        # a `stay` test: the first read (depth 2) is the record, so the Back that ends step 1 is cut from what is sent; the recorded file keeps it (T-005 1c)
        self.assertEqual(r.device.scripts, [HEADER + "Tap(100,200)\n", HEADER + "Tap(300,400)\nTap(310,410)\n"])
        self.assertEqual(result["bursts"][0]["backSkipped"], 1)
        self.assertEqual(r.device.log.count(tb.FRONT_TASK), 2)  # the front is read before each step
        for run in r.indexes(tb.MONKEY):
            self.assertIn(tb.FRONT_TASK, r.device.log[:run])
        self.assertEqual(saved.read_bytes(), text.encode("utf-8"))  # the recorded file is not changed
        self.assertEqual((r.folder / "bursts" / "b001.mks").read_bytes(), text.encode("utf-8"))
        self.assertEqual(result["state"], "passed")


REPLAY_AIMED = {"aim": "elements", "burst": 40, "mix": {"tap": 50, "doubleTap": 10, "longPress": 10, "scroll": 30}, "stay": "roam"}


class ReplayRig:
    """Helpers for the replay tests that run a recorded burst through the burst loop."""

    def replay(self, body, xml="ui-dump-pay.xml", recipe=None, **extra):
        from tests import test_bursts as tb
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        (folder / "bursts").mkdir()
        self.text = HEADER + body
        self.saved = folder / "bursts" / "b001.mks"
        self.saved.write_bytes(self.text.encode("utf-8"))
        replay_test = {"folder": str(folder), "bursts": [{"n": 1, "seed": None, "eventsFile": "bursts/b001.mks"}], "stressors": []}
        r = tb.rig(self, events_planned=40, recipe=recipe if recipe is not None else REPLAY_AIMED,
                   test_extra={"replay": replay_test, **extra})
        if xml is not None:
            r.device.answers[tb.CAT_DUMP] = tb.read(xml)
        return r

    def sent(self, r):
        return [line for text in r.device.scripts for line in events._script_lines(text)]

    def differences(self, result, recorded=None):
        recorded = recorded if recorded is not None else {"n": 1}
        found = replay.Replay(Path("."), {"tests": [{"id": "t1", "bursts": [recorded]}]}, "t1", None, {}, Path("."))
        return replay.run_differences(found, {"tests": [result]})


class AimedReplayTest(ReplayRig, unittest.TestCase):
    """T-005 step 2c (G6, D5, D6): a replay of an aimed test reads a fresh UI tree before a step that holds a tap and
    leaves out a recorded tap that lands on the skip list; the recorded file is never changed."""

    def test_a_recorded_tap_on_a_skip_element_is_left_out(self):
        from tests import test_bursts as tb
        r = self.replay("Tap(500,250)\nTap(500,800)\nPressAndHold(500,1380,1000)\nTap(500,1380)\nTap(500,1380)\n")
        result = r.run()
        self.assertEqual(self.sent(r), ["Tap(500,800)"])  # Pay now, the row with a Pay label (hold and double tap) are left out
        self.assertEqual(result["bursts"][0]["aim"]["leftOut"], 4)
        self.assertEqual(result["bursts"][0]["aim"]["dumps"], 1)
        self.assertEqual(self.saved.read_bytes(), self.text.encode("utf-8"))  # the recorded file is unchanged
        self.assertEqual((r.folder / "bursts" / "b001.mks").read_bytes(), self.text.encode("utf-8"))
        self.assertEqual(result["state"], "passed")
        differs = self.differences(result)
        self.assertEqual(len(differs), 1, differs)
        self.assertIn("4 recorded taps were left out", differs[0])
        self.assertIn("skip list", differs[0])
        # the order of one step: front, dump, front again, then the step is sent
        log = r.device.log
        run = log.index(tb.MONKEY)
        dump = log.index(tb.DUMP)
        self.assertLess(log.index(tb.FRONT_TASK), dump)
        self.assertIn(tb.FRONT_TASK, log[dump:run])

    def test_the_class_is_best_effort_and_differs_names_it(self):
        r = self.replay("Tap(500,250)\nTap(500,800)\n")
        differs = self.differences(r.run())
        recorded = {"start": {"screen": {"id": "Main"}}, "stressors": [], "bursts": []}
        cls, listed = replay.classify(recorded, recorded, differs)
        self.assertEqual(cls, "best-effort")
        self.assertEqual(listed[:len(differs)], differs)
        self.assertEqual(replay.classify(recorded, recorded, []), replay.classify(recorded, recorded))

    def test_a_replay_with_no_skip_hit_stays_same_input(self):
        r = self.replay("Tap(500,800)\nTap(500,1700)\nDispatchPress(KEYCODE_BACK)\n")
        result = r.run()
        self.assertEqual(self.sent(r), ["Tap(500,800)", "Tap(500,1700)", "DispatchPress(KEYCODE_BACK)"])
        self.assertEqual(result["bursts"][0]["aim"]["leftOut"], 0)
        self.assertEqual(self.differences(result, {"n": 1, "steps": [3]}), [])

    def test_a_random_recipe_replay_reads_no_dump(self):
        from tests import test_bursts as tb
        r = self.replay("Tap(500,250)\nTap(500,800)\n", recipe={"name": "mix", "burst": 40, "mix": {"tap": 50, "scroll": 50}})
        result = r.run()
        self.assertEqual(self.sent(r), ["Tap(500,250)", "Tap(500,800)"])
        self.assertNotIn(tb.DUMP, r.device.log)
        self.assertNotIn("aim", result["bursts"][0])

    def test_a_screen_not_captured_leaves_the_taps_out_with_no_dump(self):
        from tests import test_bursts as tb
        r = self.replay("Tap(500,800)\n", screen=tb.main_entry(noCapture=True))
        result = r.run()
        self.assertEqual(self.sent(r), [])
        self.assertNotIn(tb.DUMP, r.device.log)
        self.assertEqual(result["bursts"][0]["aim"]["leftOut"], 1)

    def test_a_tree_that_cannot_be_read_leaves_the_taps_out(self):
        r = self.replay("Tap(500,800)\nDrag(500,1500,500,900,20)\n", xml=None)
        result = r.run()
        self.assertEqual(self.sent(r), ["Drag(500,1500,500,900,20)"])  # only what is not a tap
        self.assertEqual(result["bursts"][0]["aim"]["failed"], 1)
        self.assertEqual(result["bursts"][0]["aim"]["leftOut"], 1)
        self.assertEqual(result["state"], "passed")

    def test_the_front_is_read_again_after_the_dump_and_another_app_cuts_the_burst(self):
        from tests import test_bursts as tb
        r = self.replay("Tap(500,800)\n")
        home = r.device.answers[tb.FRONT]
        other = tb.activity("com.other.app", "com.other.app.Main")
        r.device.on(tb.CAT_DUMP, lambda: r.device.answers.update({tb.FRONT: other if r.device.answers[tb.FRONT] == home else home}))
        result = r.run()
        self.assertEqual(result["bursts"][0]["cut"], "input left the app: com.other.app/com.other.app.Main came to the front")
        self.assertEqual(r.device.scripts, [])
        self.assertEqual(len(self.differences(result)), 1)  # a cut where the recording had none

    def test_a_step_with_no_tap_reads_no_dump(self):
        from tests import test_bursts as tb
        r = self.replay("Drag(500,1500,500,900,20)\nDispatchPress(KEYCODE_BACK)\n")
        r.run()
        self.assertNotIn(tb.DUMP, r.device.log)

    def test_the_steps_sent_are_recorded_in_the_result(self):
        r = self.replay("Tap(500,800)\nDispatchPress(KEYCODE_BACK)\nTap(500,800)\nTap(500,1700)\n")
        result = r.run()
        self.assertEqual(result["bursts"][0]["steps"], [2, 2])

    def test_a_back_left_out_or_a_cut_that_the_recording_did_not_have_is_best_effort(self):
        base = {"n": 1, "steps": [2]}
        sent = {"n": 1, "steps": [2]}
        self.assertEqual(self.differences({"id": "t1", "bursts": [sent]}, base), [])
        for label, now, then, word in (
                ("back", {**sent, "backSkipped": 1}, base, "Back"),
                ("fewer back", sent, {**base, "backSkipped": 2}, "Back"),
                ("cut", {**sent, "cut": "input left the app: x/y came to the front"}, base, "cut"),
                ("steps", {"n": 1, "steps": [1, 1]}, base, "steps")):
            with self.subTest(label):
                found = self.differences({"id": "t1", "bursts": [now]}, then)
                self.assertEqual(len(found), 1, found)
                self.assertIn(word, found[0])
                self.assertIn("burst 1", found[0])
        same = {**base, "backSkipped": 1, "cut": "x"}
        self.assertEqual(self.differences({"id": "t1", "bursts": [dict(same)]}, same), [])

    def test_a_burst_that_ended_early_is_compared_over_the_steps_both_reached(self):
        crash = {"kind": "crash"}
        recorded = {"n": 1, "steps": [20, 20], "stoppedBy": crash}
        for label, now, then in (
                ("replay longer", {"n": 1, "steps": [20, 20, 20, 12], "backSkipped": 2}, recorded),
                ("replay shorter", {"n": 1, "steps": [20], "stoppedBy": crash}, {"n": 1, "steps": [20, 20, 5], "backSkipped": 1})):
            with self.subTest(label):
                self.assertEqual(self.differences({"id": "t1", "bursts": [now]}, then), [])
        found = self.differences({"id": "t1", "bursts": [{"n": 1, "steps": [20, 19, 3]}]}, recorded)
        self.assertEqual(len(found), 1)  # a step both reached that differs is still reported
        found = self.differences({"id": "t1", "bursts": [{"n": 1, "steps": [20, 20], "backSkipped": 1}]}, recorded)
        self.assertEqual(len(found), 1)  # same reach: the Back count is compared

    def test_a_back_left_out_that_crashed_the_recording_is_best_effort(self):
        crash = {"kind": "crash"}
        for recorded, now in (([20, 1], [20, 0]), ([20, 1, 1], [20, 0, 1])):
            with self.subTest(recorded):
                found = self.differences({"id": "t1", "bursts": [{"n": 1, "steps": now, "backSkipped": 1}]},
                                         {"n": 1, "steps": recorded, "stoppedBy": crash})
                self.assertEqual(len(found), 1, found)
        found = self.differences({"id": "t1", "bursts": [{"n": 1, "steps": [20, 0], "backSkipped": 1}]},
                                 {"n": 1, "steps": [20, 0], "backSkipped": 1})
        self.assertEqual(found, [])

    def test_a_step_with_only_a_back_left_out_is_listed_as_0(self):
        r = self.replay("Tap(500,800)\nDispatchPress(KEYCODE_BACK)\n", recipe={**REPLAY_AIMED, "stay": "stay"})
        result = r.run()
        self.assertEqual(result["bursts"][0]["steps"], [1])  # the Back ends the step after the tap; it is cut from it
        r = self.replay("DispatchPress(KEYCODE_BACK)\nTap(500,800)\n", recipe={**REPLAY_AIMED, "stay": "stay"})
        result = r.run()
        self.assertEqual(result["bursts"][0]["steps"], [0, 1])

    def test_a_malformed_tap_line_is_left_out_not_raised(self):
        for line in ("Tap(500,800", "Tap(5.5,800)", "PressAndHold(a,b,1000)", "Tap()"):
            with self.subTest(line):
                r = self.replay(line + "\nDrag(500,1500,500,900,20)\n")
                result = r.run()
                self.assertEqual(self.sent(r), ["Drag(500,1500,500,900,20)"])
                self.assertEqual(result["state"], "passed")

    def test_a_recording_without_steps_is_not_compared_on_steps(self):
        self.assertEqual(self.differences({"id": "t1", "bursts": [{"n": 1, "steps": [3]}]}, {"n": 1}), [])

    def test_hand_edited_results_do_not_raise(self):
        for recorded in ({"tests": None}, {"tests": [{"id": "t1", "bursts": "x"}]}, {}, {"tests": [None]}):
            found = replay.Replay(Path("."), recorded, "t1", None, {}, Path("."))
            self.assertEqual(replay.run_differences(found, {"tests": [{"id": "t1", "bursts": [{"n": 1, "cut": "x"}]}]}), [])
            self.assertEqual(replay.run_differences(found, None), [])


class FollowReplayTest(ReplayRig, unittest.TestCase):
    """T-006 step 5 (D01, D09, D19): a replay never follows; it compares which screen each step went to and the follow Backs."""

    def test_a_recorded_followed_burst_is_cut_at_the_first_followed_screen(self):
        from tests import test_bursts as tb
        recipe = {**REPLAY_AIMED, "stay": "stay", "tapsPerStep": 1, "follow": {"depth": 2, "stepsPerScreen": 1}}
        m = events.STEP_MARK
        r = self.replay("Tap(500,800)\n%s\nTap(500,1700)\n%s\nTap(500,1700)\n%s\n" % (m, m, m), recipe=recipe)
        r.device.task_answers = [tb.MAIN_TASK, tb.MAIN_TASK, tb.MI_TASK]
        result = r.run()
        burst = result["bursts"][0]
        self.assertEqual(r.device.runs, 1)  # nothing is sent beyond the first step: the second one is cut
        self.assertTrue(burst["cut"].startswith("input left the tested screen"), burst)
        self.assertEqual(burst["stepsOn"], ["MainActivity"])
        self.assertNotIn("follow", burst)
        self.assertEqual(self.saved.read_bytes(), self.text.encode("utf-8"))
        recorded = {"n": 1, "steps": [1, 1, 1], "stepsOn": ["MainActivity", "MobileInternetActivity", "MobileInternetActivity"],
                    "follow": {"steps": 2, "backs": 1, "left": {}}}
        found = self.differences(result, recorded)
        self.assertTrue(any("cut" in f for f in found), found)
        base = {"start": {"screen": {"id": "Main"}}, "stressors": [], "bursts": []}
        self.assertEqual(replay.classify(base, base, found)[0], "best-effort")

    def test_a_step_sent_on_another_screen_is_best_effort(self):
        rec = {"n": 1, "steps": [1, 1, 1], "stepsOn": ["ConsumptionActivity", "MobileInternetActivity", "MainActivity"]}
        now = {"n": 1, "steps": [1, 1, 1], "stepsOn": ["ConsumptionActivity", "ConsumptionActivity", "MainActivity"]}
        found = self.differences({"id": "t1", "bursts": [now]}, rec)
        self.assertEqual(found, ["burst 1: step 2 was sent on ConsumptionActivity, recorded on MobileInternetActivity"])
        recorded = {"start": {"screen": {"id": "Main"}}, "stressors": [], "bursts": []}
        self.assertEqual(replay.classify(recorded, recorded, found)[0], "best-effort")

    def test_a_differing_follow_back_count_is_named(self):
        rec = {"n": 1, "steps": [1], "stepsOn": ["A"], "follow": {"steps": 1, "backs": 2, "left": {}}}
        now = {"n": 1, "steps": [1], "stepsOn": ["A"]}  # a replay never follows: no `follow`
        found = self.differences({"id": "t1", "bursts": [now]}, rec)
        self.assertEqual(len(found), 1, found)
        self.assertIn("burst 1", found[0])
        self.assertIn("0 Backs", found[0])
        self.assertIn("2 when recorded", found[0])

    def test_a_recording_without_steps_on_is_not_compared(self):
        now = {"n": 1, "steps": [1, 1], "stepsOn": ["A", "B"]}
        self.assertEqual(self.differences({"id": "t1", "bursts": [now]}, {"n": 1, "steps": [1, 1]}), [])
        rec = {"n": 1, "steps": [1, 1, 1], "stepsOn": ["A", "B", "C"], "cut": "x"}
        short = {"n": 1, "steps": [1, 1], "stepsOn": ["A", "B"], "cut": "x"}
        self.assertEqual(self.differences({"id": "t1", "bursts": [short]}, rec), [])

    def test_steps_that_moved_are_said_once(self):
        rec = {"n": 1, "steps": [1, 1], "stepsOn": ["A", "B"]}
        now = {"n": 1, "steps": [2], "stepsOn": ["B"]}
        found = self.differences({"id": "t1", "bursts": [now]}, rec)
        self.assertEqual(len(found), 1, found)
        self.assertIn("sent in steps of", found[0])

    def test_a_recorded_step_mark_splits_the_replay_the_same_way(self):
        r = self.replay("Tap(500,800)\n%s\nTap(500,1700)\nTap(500,1700)\n%s\n" % (events.STEP_MARK, events.STEP_MARK))
        result = r.run()
        self.assertEqual(result["bursts"][0]["steps"], [1, 2])
        self.assertEqual(self.saved.read_bytes(), self.text.encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
