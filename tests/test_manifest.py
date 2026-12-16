import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata.errors import Refused
from strata.manifest import Manifest, burst_files, read_manifest, stressor_order

APP = {"package": "com.etisalat", "versionName": "5.1", "versionCode": 510, "buildType": "debug",
       "installTime": "2026-12-01 09:00:00"}
BACKEND = {"class": "test", "evidence": [{"host": "stg.example.test", "kind": "test", "calls": 4}]}
DEVICE = {"model": "Pixel", "android": "14", "widthPx": 1080, "heightPx": 2400, "density": 420, "rotation": 0,
          "fontScale": 1.0, "darkMode": False, "language": "en", "navigation": "gesture"}
START = {"cold": True, "snapshot": None, "loggedIn": True, "screen": {"id": "home", "confirmed": "confirmed"}}
RECIPE = {"name": "gentle", "noTap": True, "events": 300, "burst": 100, "throttleMs": 250,
          "mix": {"scroll": 80, "back": 20}, "stressors": {"rotation": 0.5, "offline": 0.25},
          "stressorOrder": "random", "stay": "stay", "markerEvery": 10, "somethingNew": [1, 2]}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "strata-runs" / "2026-12-16_10-00" / "tests" / "t1"
        self.path = self.folder / "manifest.json"

    def make(self, **changes):
        values = dict(app=APP, backend=BACKEND, device=DEVICE, start=START, recipe=RECIPE, seed=4242)
        values.update(changes)
        return Manifest(self.folder, **values)

    def fill(self, manifest):
        manifest.add_burst(1, 111, "bursts/b001.mks", 98)
        manifest.add_stressor(1, 1, "rotation", {"degrees": 90}, "applied")
        manifest.add_burst(2, 222, "bursts/b002.mks", 100)
        manifest.add_stressor(2, 2, "offline", {"seconds": 5}, "no-effect")
        manifest.add_recovery(2, "reopened the screen")
        manifest.end("found", "crash F-0001")


class ManifestTest(Case):
    def test_manifest_holds_every_fr_f6_field(self):
        manifest = self.make()
        self.fill(manifest)
        data = read_manifest(self.path)
        self.assertEqual(list(data), ["schema", "strata", "app", "backend", "device", "start", "recipe", "seed",
                                      "bursts", "stressors", "recoveries", "ended"])
        self.assertEqual(data["schema"], "strata/1")
        self.assertRegex(data["strata"], r"^\d+\.\d+")
        self.assertEqual(data["app"], APP)
        self.assertEqual(data["backend"], BACKEND)
        self.assertEqual(data["device"], DEVICE)
        self.assertEqual(data["start"], START)
        self.assertEqual(data["seed"], 4242)
        self.assertEqual(data["bursts"][1], {"n": 2, "seed": 222, "eventsFile": "bursts/b002.mks", "injected": 100})
        self.assertEqual(data["stressors"][0], {"order": 1, "burst": 1, "name": "rotation", "values": {"degrees": 90},
                                                "effect": "applied"})
        self.assertEqual(data["recoveries"], [{"burst": 2, "detail": "reopened the screen"}])
        self.assertEqual(data["ended"], {"state": "found", "reason": "crash F-0001"})

    def test_a_field_not_known_is_null_never_missing(self):
        manifest = self.make(app={"package": "com.etisalat"}, device={}, start={}, backend={"class": "unknown"})
        data = manifest.to_dict()
        self.assertEqual(set(data["app"]), set(APP))
        self.assertIsNone(data["app"]["versionCode"])
        self.assertEqual(set(data["device"]), set(DEVICE))
        self.assertEqual(set(data["start"]), {"cold", "snapshot", "loggedIn", "screen"})
        self.assertEqual(data["start"]["screen"], {"id": None, "confirmed": None})
        self.assertEqual(data["backend"], {"class": "unknown", "evidence": []})
        self.assertIsNone(data["ended"])

    def test_set_start_changes_the_start_and_writes(self):
        manifest = self.make(start={"cold": True, "snapshot": None, "loggedIn": None,
                                    "screen": {"id": "home", "confirmed": None}})
        self.assertTrue(manifest.set_start(loggedIn=True, screen={"confirmed": "confirmed"}))
        data = read_manifest(self.path)  # on disk at once
        self.assertEqual(data["start"], {"cold": True, "snapshot": None, "loggedIn": True,
                                         "screen": {"id": "home", "confirmed": "confirmed"}})
        manifest.set_start(snapshot="logged-in")
        self.assertEqual(read_manifest(self.path)["start"]["snapshot"], "logged-in")
        self.assertEqual(manifest.to_dict()["start"]["screen"]["id"], "home")
        with self.assertRaises(ValueError):  # a key the manifest does not have is a mistake, not a silent loss
            manifest.set_start(colour="red")

    def test_manifest_keeps_the_full_recipe_not_its_name(self):
        recipe = json.loads(json.dumps(RECIPE))
        manifest = self.make(recipe=recipe)
        recipe["events"] = 5  # a later edit of the recipe cannot change the record
        recipe["mix"]["scroll"] = 1
        manifest.write()
        data = read_manifest(self.path)
        self.assertEqual(data["recipe"], RECIPE)
        self.assertEqual(data["recipe"]["somethingNew"], [1, 2])

    def test_manifest_is_written_after_every_burst_atomically(self):
        manifest = self.make()
        manifest.write()
        self.assertEqual(read_manifest(self.path)["bursts"], [])
        manifest.add_burst(1, 111, "bursts/b001.mks", 98)
        self.assertEqual([b["n"] for b in read_manifest(self.path)["bursts"]], [1])
        manifest.add_stressor(1, 1, "rotation", {"degrees": 90}, "applied")
        manifest.add_burst(2, 222, "bursts/b002.mks", 100)
        self.assertEqual([b["n"] for b in read_manifest(self.path)["bursts"]], [1, 2])
        before = self.path.read_bytes()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            manifest.add_burst(3, 333, "bursts/b003.mks", 100)
        self.assertEqual(self.path.read_bytes(), before)  # the old file is whole, never half written
        self.assertEqual(sorted(os.listdir(self.folder)), ["manifest.json"])  # no temp file left
        self.assertIn("disk full", manifest.error)
        manifest.add_burst(4, 444, "bursts/b004.mks", 100)  # the next write works and holds everything
        self.assertEqual([b["n"] for b in read_manifest(self.path)["bursts"]], [1, 2, 3, 4])
        self.assertIsNone(manifest.error)

    def test_a_value_json_cannot_hold_never_raises_and_the_next_write_works(self):
        manifest = self.make()
        manifest.add_burst(1, 111, "bursts/b001.mks", 98)
        self.assertTrue(manifest.add_stressor(1, 1, "rotation", {"degrees": 90, "seen": {1, 2}, "at": Path("x")}, "applied"))
        data = read_manifest(self.path)
        self.assertEqual(data["stressors"][0]["values"]["degrees"], 90)
        self.assertEqual(len(data["bursts"]), 1)
        loop = []
        loop.append(loop)  # a value that cannot be written as JSON at all is kept as text
        self.assertTrue(manifest.add_stressor(2, 1, "offline", loop, "applied"))
        self.assertIsInstance(read_manifest(self.path)["stressors"][1]["values"], str)
        self.assertTrue(manifest.add_burst(2, 222, "bursts/b002.mks", 100))  # the bad value did not poison later writes
        self.assertEqual([b["n"] for b in read_manifest(self.path)["bursts"]], [1, 2])

    def test_a_value_json_cannot_hold_in_the_recipe_the_backend_or_a_recovery_does_not_freeze_the_manifest(self):
        loop = []
        loop.append(loop)
        manifest = self.make(recipe=dict(RECIPE, seen={1, 2}, where=Path("x")),
                             backend={"class": "test", "evidence": [{"host": "h", "first": Path("y")}]})
        self.assertTrue(manifest.add_burst(1, 111, "bursts/b001.mks", 98))
        self.assertTrue(manifest.add_recovery(1, {"reopened": Path("z"), "tries": {1, 2}}))
        self.assertTrue(manifest.add_recovery(2, loop))
        self.assertTrue(manifest.add_burst(2, 222, "bursts/b002.mks", 100))  # still writing
        data = read_manifest(self.path)
        self.assertEqual(data["recipe"]["name"], "gentle")
        self.assertEqual(data["recipe"]["where"], "x")
        self.assertEqual(data["backend"]["evidence"][0]["first"], "y")
        self.assertEqual(data["recoveries"][0]["detail"]["reopened"], "z")
        self.assertEqual([b["n"] for b in data["bursts"]], [1, 2])
        self.assertIsNone(manifest.error)

    def test_a_write_that_fails_with_a_type_error_sets_error_and_keeps_the_old_file(self):
        manifest = self.make()
        manifest.add_burst(1, 111, "bursts/b001.mks", 98)
        before = self.path.read_bytes()
        with mock.patch("json.dump", side_effect=TypeError("not serializable")):
            self.assertFalse(manifest.add_burst(2, 222, "bursts/b002.mks", 100))
        self.assertIn("not serializable", manifest.error)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(os.listdir(self.folder)), ["manifest.json"])

    def test_manifest_round_trips_for_replay(self):
        manifest = self.make()
        self.fill(manifest)
        data = read_manifest(self.path)
        self.assertEqual(data, manifest.to_dict())
        self.assertEqual(burst_files(data), [(1, "bursts/b001.mks"), (2, "bursts/b002.mks")])
        self.assertEqual(stressor_order(data), [{"burst": 1, "name": "rotation", "values": {"degrees": 90}},
                                                {"burst": 2, "name": "offline", "values": {"seconds": 5}}])
        # read back in the order they were run, even when the file lists them differently
        data["stressors"].reverse()
        self.assertEqual([s["name"] for s in stressor_order(data)], ["rotation", "offline"])

    def test_unreadable_or_foreign_manifest_is_refused(self):
        self.folder.mkdir(parents=True)
        with self.assertRaises(Refused) as missing:
            read_manifest(self.path)
        self.assertIn("manifest.json", str(missing.exception))
        self.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(Refused):
            read_manifest(self.path)
        self.path.write_text(json.dumps({"schema": "strata/2"}), encoding="utf-8")
        with self.assertRaises(Refused) as foreign:
            read_manifest(self.path)
        self.assertIn("strata/2", str(foreign.exception))

    def test_a_very_deep_manifest_is_refused(self):
        self.folder.mkdir(parents=True)
        self.path.write_text("[" * 200000, encoding="utf-8")
        with self.assertRaises(Refused) as deep:
            read_manifest(self.path)
        self.assertIn("cannot be read", str(deep.exception))
        self.assertIn("manifest.json", str(deep.exception))

    @unittest.skipUnless(os.name == "posix", "owner-only folders need POSIX permissions")
    def test_manifest_is_in_a_private_run_folder(self):
        self.make().write()
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
