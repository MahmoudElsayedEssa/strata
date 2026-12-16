import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata.backend import Backend
from strata.device import AppFacts, DeviceFacts
from strata.manifest import read_manifest
from strata.manifests import ManifestWriter, manifest_app, manifest_device
from strata.screens import Opened

PACKAGE = "com.etisalat"
LOGIN = "com.etisalat.view.login.LoginActivity"
APP = AppFacts(PACKAGE, "5.1", 510, True, f"{PACKAGE}/.MainActivity", "2026-12-01 09:00:00")
FACTS = DeviceFacts(serial="emulator-5554", model="Pixel 7", android="14", api=34, size="1080x2400", density=420,
                    emulator=True)
ENVIRONMENT = {"rotation": 0, "fontScale": 1.0, "darkMode": "no", "language": "en-US", "navigation": "gestures",
               "deviceTime": "2026-12-16T10:00:00"}
BACKEND = {"class": "test", "evidence": [{"host": "stg.example.test", "kind": "test", "calls": 4}]}
PROFILE = {"login_activities": [LOGIN], "snapshot": "logged-in"}


def test_dict(test_id="t1", screen="home", seed=11):
    return {"id": test_id, "n": 1, "screen": {"id": screen, "name": "Home"}, "recipe": {"name": "gentle", "events": 200},
            "seed": seed, "events": 200}


def result(state="passed", signal=None, reason=None):
    return {"state": state, "reason": reason, "signal": signal}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def writer(self, facts=FACTS, profile=PROFILE, backend=BACKEND, environment=ENVIRONMENT):
        return ManifestWriter(APP, backend, facts, environment, profile)

    def folder(self, test_id):
        return self.root / "tests" / test_id

    def start(self, writer, test_id="t1", **kwargs):
        writer.test_started(test_dict(test_id, **kwargs), self.folder(test_id))
        return self.folder(test_id) / "manifest.json"

    def read(self, test_id="t1"):
        return read_manifest(self.folder(test_id) / "manifest.json")


class ManifestsTest(Case):
    def test_the_manifest_is_written_when_the_test_starts_and_after_every_burst(self):
        """FR-K5: whole at every point, so a crash of the run leaves a replayable file."""
        writer = self.writer()
        path = self.start(writer)
        data = read_manifest(path)
        self.assertEqual(data["app"], {"package": PACKAGE, "versionName": "5.1", "versionCode": 510, "buildType": "debug",
                                       "installTime": "2026-12-01 09:00:00"})
        self.assertEqual(data["backend"], BACKEND)
        self.assertEqual(data["device"], {"model": "Pixel 7", "android": "14", "widthPx": 1080, "heightPx": 2400,
                                          "density": 420, "rotation": 0, "fontScale": 1.0, "darkMode": "no",
                                          "language": "en-US", "navigation": "gestures"})
        self.assertEqual(data["recipe"], {"name": "gentle", "events": 200})
        self.assertEqual(data["seed"], 11)
        self.assertEqual(data["start"], {"cold": True, "snapshot": None, "loggedIn": None,
                                         "screen": {"id": "home", "confirmed": None}})
        self.assertEqual(data["bursts"], [])
        for n in (1, 2):
            writer({"t": float(n), "type": "burst", "test": "t1", "burst": n, "events": 100, "rssMb": 150.0,
                    "seed": 100 + n, "eventsFile": f"bursts/b00{n}.mks", "injected": 99})
            self.assertEqual([b["n"] for b in read_manifest(path)["bursts"]], list(range(1, n + 1)))
        self.assertEqual(read_manifest(path)["bursts"][1], {"n": 2, "seed": 102, "eventsFile": "bursts/b002.mks",
                                                            "injected": 99})
        writer({"t": 5.0, "type": "recovery", "test": "t1", "burst": 2, "detail": "reopened the screen"})
        self.assertEqual(read_manifest(path)["recoveries"], [{"burst": 2, "detail": "reopened the screen"}])

    def test_a_second_test_is_not_a_cold_start_and_each_test_has_its_own_file(self):
        writer = self.writer()
        self.start(writer, "t1")
        self.start(writer, "t2", screen="plans", seed=12)
        self.assertTrue(self.read("t1")["start"]["cold"])
        self.assertFalse(self.read("t2")["start"]["cold"])
        writer({"t": 1.0, "type": "burst", "test": "t2", "burst": 1, "events": 1, "rssMb": None, "seed": 1,
                "eventsFile": "bursts/b001.mks", "injected": 1})
        self.assertEqual(self.read("t1")["bursts"], [])
        self.assertEqual(len(self.read("t2")["bursts"]), 1)

    def test_stressors_get_their_order_and_values(self):
        """NFR-6: the order is counted per test, so a replay applies them in the recorded order."""
        writer = self.writer()
        self.start(writer, "t1")
        self.start(writer, "t2")
        for test, burst, name, values, effect in [("t1", 1, "rotation", {"degrees": 90}, "applied"),
                                                  ("t2", 1, "font_size", {"scale": 1.3}, "no-effect"),
                                                  ("t1", 2, "offline", {"method": "svc"}, "failed")]:
            writer({"t": 1.0, "type": "stressor", "test": test, "burst": burst, "name": name, "label": name,
                    "effect": effect, "detail": "", "values": values})
        self.assertEqual(self.read("t1")["stressors"],
                         [{"order": 1, "burst": 1, "name": "rotation", "values": {"degrees": 90}, "effect": "applied"},
                          {"order": 2, "burst": 2, "name": "offline", "values": {"method": "svc"}, "effect": "failed"}])
        self.assertEqual(self.read("t2")["stressors"][0]["order"], 1)

    def test_the_note_about_a_failed_undo_is_not_a_second_stressor(self):
        """The undo note repeats the burst and the name; a replay would apply the stressor twice."""
        writer = self.writer()
        self.start(writer)
        base = {"t": 1.0, "type": "stressor", "test": "t1", "burst": 1, "name": "rotation", "label": "rotate",
                "effect": "applied", "values": {"degrees": 90}}
        writer({**base, "detail": ""})
        writer({**base, "detail": "undo: RuntimeError: x"})
        self.assertEqual(len(self.read()["stressors"]), 1)

    def test_the_opened_screen_and_login_state_are_recorded(self):
        writer = self.writer()
        self.start(writer, "t1")
        self.start(writer, "t2")
        writer.opened("t1", Opened("confirmed", f"{PACKAGE}.view.MainActivity", "ok"))
        writer.opened("t1", Opened("unconfirmed", LOGIN, "later reopen"))  # only the first counts
        writer.opened("t2", Opened("unconfirmed", LOGIN, "login screen"))
        first, second = self.read("t1")["start"], self.read("t2")["start"]
        self.assertEqual((first["screen"], first["loggedIn"]), ({"id": "home", "confirmed": "confirmed"}, True))
        self.assertEqual((second["screen"], second["loggedIn"]), ({"id": "home", "confirmed": "unconfirmed"}, False))
        writer.opened("t9", Opened("confirmed", None, ""))  # a test with no manifest is ignored

    def test_logged_in_is_unknown_when_the_front_activity_is_unknown(self):
        """FR-F6, FR-F3 replay class: an unreadable activity must not be recorded as logged in."""
        writer = self.writer()
        self.start(writer, "t1")
        self.start(writer, "t2")
        writer.opened("t1", Opened("unconfirmed", None, ""))
        writer.opened("t2", Opened("unconfirmed", "", ""))
        for test in ("t1", "t2"):
            start = self.read(test)["start"]
            self.assertIsNone(start["loggedIn"])
            self.assertEqual(start["screen"], {"id": "home", "confirmed": "unconfirmed"})

    def test_undo_notes_never_add_a_stressor_even_with_two_in_one_burst(self):
        """FR-F6, NFR-6: the note of an undo is about a stressor already counted, whatever came between."""
        writer = self.writer()
        self.start(writer)
        base = {"t": 1.0, "type": "stressor", "test": "t1", "burst": 1, "effect": "applied", "values": {}}
        writer({**base, "name": "rotation", "label": "rotate", "detail": ""})
        writer({**base, "name": "offline", "label": "offline", "detail": ""})
        writer({**base, "name": "rotation", "label": "rotate", "detail": "undo: undo failed: RuntimeError: x"})
        self.assertEqual([(s["order"], s["name"]) for s in self.read()["stressors"]], [(1, "rotation"), (2, "offline")])

    def test_the_backend_block_is_written_as_given_with_its_calls(self):
        """FR-S2, FR-F6: the manifest holds the same block as results.json; a Backend object is a mistake."""
        writer = self.writer()
        self.start(writer)
        self.assertEqual(self.read()["backend"], BACKEND)
        with self.assertRaises(TypeError):
            self.writer(backend=Backend("test", {"test": ["stg.example.test"]}, [("stg.example.test", "test")]))

    def test_the_last_test_ended_is_the_end_state(self):
        """FR-K6: the engine may end a test again (the device went away); the manifest says the last."""
        writer = self.writer()
        self.start(writer)
        writer({"t": 1.0, "type": "test-ended", "test": "t1", "state": "passed", "reason": None})
        self.assertEqual(self.read()["ended"], {"state": "passed", "reason": None})
        writer({"t": 2.0, "type": "test-ended", "test": "t1", "state": "aborted", "reason": "device disconnected"})
        self.assertEqual(self.read()["ended"], {"state": "aborted", "reason": "device disconnected"})

    def test_snapshot_is_null_until_one_was_loaded_after_a_logout(self):
        """Handoff (p): only an emulator with a profile snapshot loads one, so later tests start from it."""
        writer = self.writer()
        self.start(writer, "t1")
        writer.test_ended(result("passed"))
        self.start(writer, "t2")
        writer.test_ended(result("aborted", "logged-out", "logged out"))
        self.start(writer, "t3")
        self.assertEqual([self.read(t)["start"]["snapshot"] for t in ("t1", "t2", "t3")], [None, None, "logged-in"])
        for name, facts, profile in [("a phone", DeviceFacts(serial="R5", emulator=False), PROFILE),
                                     ("no snapshot in the profile", FACTS, {"login_activities": [LOGIN]})]:
            with self.subTest(name):
                other = self.writer(facts=facts, profile=profile)
                other.test_ended(result("aborted", "logged-out", "logged out"))
                self.start(other, "t4")
                self.assertIsNone(self.read("t4")["start"]["snapshot"])

    def test_a_manifest_write_failure_becomes_one_strata_error(self):
        """FR-K5: the failing write raises once per test (the Recorder turns it into a strata-error); the next write retries."""
        writer = self.writer()
        self.start(writer)
        burst = {"t": 1.0, "type": "burst", "test": "t1", "burst": 1, "events": 1, "rssMb": 1.0, "seed": 1,
                 "eventsFile": "bursts/b001.mks", "injected": 1}
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError) as caught:
                writer(burst)
            self.assertIn("disk full", str(caught.exception))
            writer({**burst, "burst": 2})  # the same test: no second error while the disk stays full
            writer({**burst, "burst": 3})
        writer({**burst, "burst": 4})
        self.assertEqual([b["n"] for b in self.read()["bursts"]], [1, 2, 3, 4])  # nothing was lost: the next write holds all

    def test_a_manifest_that_cannot_be_written_at_the_start_raises_once_for_that_test(self):
        writer = self.writer()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.start(writer, "t1")
            writer({"t": 1.0, "type": "recovery", "test": "t1", "burst": 1, "detail": "x"})  # already reported
            with self.assertRaises(OSError):  # another test, its own report
                self.start(writer, "t2")


class PickersTest(unittest.TestCase):
    def test_manifest_app_gives_the_five_fields(self):
        self.assertEqual(manifest_app(APP), {"package": PACKAGE, "versionName": "5.1", "versionCode": 510,
                                             "buildType": "debug", "installTime": "2026-12-01 09:00:00"})

    def test_manifest_device_prefers_the_override_and_reads_the_environment(self):
        facts = DeviceFacts(serial="S", model="Pixel", android="14", size="1080x2400", size_override="720x1600",
                            density=420, density_override=560)
        device = manifest_device(facts, ENVIRONMENT)
        self.assertEqual((device["widthPx"], device["heightPx"], device["density"]), (720, 1600, 560))
        self.assertEqual((device["rotation"], device["fontScale"], device["language"]), (0, 1.0, "en-US"))

    def test_what_is_not_known_is_none(self):
        device = manifest_device(DeviceFacts(serial="S"), None)
        self.assertIsNone(device["widthPx"])
        self.assertIsNone(device["density"])
        self.assertIsNone(device["rotation"])
        self.assertEqual(manifest_device(DeviceFacts(serial="S", size="garbage"), {})["heightPx"], None)


if __name__ == "__main__":
    unittest.main()
