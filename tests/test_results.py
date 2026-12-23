import copy
import json
import re
import tempfile
import unittest
from datetime import datetime, time
from pathlib import Path
from unittest import mock

from strata import results, runfolder
from strata.backend import Backend
from strata.device import AppFacts, DeviceFacts

ROOT = Path(__file__).resolve().parent.parent
RUN = "run-20261216-155502"
FOLDER = "2026-12-16_15-55-02"
STARTED = "2026-12-16T15:55:02"
ENDED = "2026-12-16T16:20:44"


def facts(**changes):
    values = dict(serial="emulator-5554", model="Pixel 8", manufacturer="Google", android="15", api=35,
                  abi="arm64-v8a", size="1080x2400", density=420, battery_level=100, battery_temp_c=25.0, emulator=True)
    values.update(changes)
    return DeviceFacts(**values)


def app(**changes):
    values = dict(package="com.etisalat", version_name="37.6.0", version_code=10789, debuggable=True,
                  launcher="com.etisalat/.Main")
    values.update(changes)
    return AppFacts(**values)


def backend(cls="test"):
    return Backend(cls, {"production": [], "test": ["stg.etisalat.eg"], "neutral": ["analytics.etisalat.eg"], "unlisted": []},
                   [("stg.etisalat.eg", "test"), ("analytics.etisalat.eg", "neutral")])


def context(**changes):
    values = {"device": results.device_block(facts()), "app": results.app_block(app()),
              "backend": results.backend_block(backend(), {"stg.etisalat.eg": 14, "analytics.etisalat.eg": 3}, "14:02:09"),
              "plan": {"name": None, "tests": 2}, "skipped": [{"stressor": "rotation", "reason": "no accelerometer"}],
              "notes": ["Redaction is best effort."], "startedAt": STARTED}
    values.update(changes)
    return values


def plan_tests():
    return [
        {"id": "t1", "n": 1, "screen": {"id": "Home"}, "recipe": {"name": "taps", "noTap": False, "digest": "aaaa1111aaaa1111"},
         "seed": 11, "events": 200},
        {"id": "t2", "n": 2, "screen": {"id": "Bills"}, "recipe": {"name": "restore", "noTap": False, "digest": "bbbb2222bbbb2222"},
         "seed": 22, "events": 400},
    ]


def result(test_id="t1", state="passed", **changes):
    value = {
        "id": test_id, "n": int(test_id[1:]), "screen": {"id": "Home", "confirmed": "confirmed"},
        "recipe": {"name": "taps", "noTap": False}, "seed": 11, "events": {"planned": 200, "sent": 200},
        "state": state, "reason": None, "findingIds": [], "findings": [], "metrics": None,
        "bursts": [{"n": 1, "seed": 5, "events": 200, "rssMb": 200}], "stressors": [], "recoveries": [], "reopens": 0,
        "signal": None, "flow": {"screens": [], "moves": [], "maxLevel": 0},
    }
    value.update(changes)
    return value


def summary(tests, status="completed", exit_code=0, restored=True, reason=None, problems=()):
    return {"runId": RUN, "status": status, "reason": reason, "exitCode": exit_code, "restored": restored,
            "tests": tests, "problems": list(problems)}


def schema_keys():
    """The keys in the first column of the `results.json` table of docs/schema.md."""
    text = (ROOT / "docs" / "schema.md").read_text(encoding="utf-8")
    section = text.split("## results.json", 1)[1].split("### tests[]", 1)[0]
    keys = []
    for line in section.splitlines():
        if line.startswith("| `"):
            keys += re.findall(r"`([A-Za-z]+)(?:\[\])?`", line.split("|")[1])
    return keys


class BlocksTest(unittest.TestCase):
    def test_device_app_and_backend_blocks(self):
        """FR-D4, FR-S2"""
        self.assertEqual(results.device_block(facts()), {
            "serial": "emulator-5554", "model": "Pixel 8", "manufacturer": "Google", "android": "15", "api": 35,
            "abi": "arm64-v8a", "emulator": True, "connection": "usb",
            "screen": {"widthPx": 1080, "heightPx": 2400, "density": 420}, "battery": {"level": 100, "tempC": 25.0}})
        net = results.device_block(facts(serial="192.168.1.5:5555", network_adb=True, size=None, density=None,
                                         battery_level=None, battery_temp_c=None))
        self.assertEqual(net["connection"], "network")
        self.assertEqual(net["screen"], {"widthPx": None, "heightPx": None, "density": None})  # unknown, never 0
        self.assertEqual(net["battery"], {"level": None, "tempC": None})
        changed = results.device_block(facts(size_override="720x1600", density_override=320))
        self.assertEqual(changed["screen"], {"widthPx": 720, "heightPx": 1600, "density": 320})  # what the run starts with
        self.assertEqual(results.app_block(app()), {
            "package": "com.etisalat", "versionName": "37.6.0", "versionCode": 10789, "buildType": "debug",
            "flavor": None, "debuggable": True})
        block = results.backend_block(backend(), {"stg.etisalat.eg": 14}, datetime(2026, 12, 16, 14, 2, 9))
        self.assertEqual(block["class"], "test")
        self.assertEqual(block["decidedAt"], "14:02:09")
        self.assertEqual(block["evidence"], [{"host": "stg.etisalat.eg", "kind": "test", "calls": 14},
                                             {"host": "analytics.etisalat.eg", "kind": "neutral", "calls": 0}])
        self.assertEqual(block["notSeen"], backend().note)
        self.assertIsInstance(block["reason"], str)
        self.assertEqual(results.backend_block(backend(), {}, time(14, 2, 9))["decidedAt"], "14:02:09")
        self.assertEqual(results.backend_block(backend(), {}, "14:02:09")["decidedAt"], "14:02:09")
        self.assertIsNone(results.backend_block(backend(), {}, None)["decidedAt"])
        production = results.backend_block(Backend("production", {"production": ["api.etisalat.eg"]}, [("api.etisalat.eg", "production")]),
                                           {"api.etisalat.eg": 3}, "14:02:09")
        self.assertIn("api.etisalat.eg", production["reason"])

    def test_flow_is_copied(self):
        flow_data = {"screens": [{"activity": "A", "screen": None, "level": 0, "visits": 1, "steps": 2, "events": 9,
                                  "left": {}, "tree": None}], "moves": [], "maxLevel": 0}
        found = result("t1", flow=flow_data)
        entry = results.test_entry(found, None)
        self.assertEqual(entry["flow"], flow_data)
        self.assertIsNot(entry["flow"], flow_data)

    def test_test_entries_carry_finding_ids_and_the_recipe_digest_not_hook_dicts(self):
        """FR-F2, FR-R5"""
        hook_dict = {"id": "F-0001", "kind": "crash", "signature": "x", "stack": ["a"]}
        crashed = result("t2", "found", findingIds=["F-0001"], findings=[hook_dict],
                         bursts=[{"n": 1, "seed": 1, "events": 100, "rssMb": 190, "findings": ["F-0001"], "cut": "screen locked"}])
        entry = results.test_entry(crashed, "bbbb2222bbbb2222")
        self.assertNotIn("findings", entry)
        self.assertEqual(entry["findingIds"], ["F-0001"])
        self.assertEqual(entry["recipe"], {"name": "taps", "noTap": False, "digest": "bbbb2222bbbb2222"})
        self.assertEqual(entry["bursts"][0]["cut"], "screen locked")
        self.assertNotIn("capture", entry)
        self.assertNotIn("notes", entry)
        for key in ("id", "n", "screen", "seed", "events", "state", "reason", "metrics", "bursts", "stressors",
                    "recoveries", "reopens", "signal", "flow"):
            self.assertEqual(entry[key], crashed[key])
        aborted = result("t1", "aborted", reason="screen locked", capture={"state": "withheld", "reason": "screen"},
                         notes=["no capture"])
        entry = results.test_entry(aborted, None)
        self.assertEqual(entry["capture"], {"state": "withheld", "reason": "screen"})
        self.assertEqual(entry["notes"], ["no capture"])
        self.assertIsNone(entry["recipe"]["digest"])
        self.assertEqual(aborted["recipe"], {"name": "taps", "noTap": False})  # the input is not changed
        entry["bursts"].append("x")
        self.assertEqual(len(aborted["bursts"]), 1)  # nor shared


class BuildTest(unittest.TestCase):
    def build(self, **changes):
        tests = [result("t1"), result("t2", "found", findingIds=["F-0001"])]
        values = dict(run_id=RUN, folder_name=FOLDER, context=context(), tests=plan_tests(), findings=[{"id": "F-0001"}],
                      summary=summary(tests, exit_code=1), strata_errors=[], started_at=STARTED, ended_at=ENDED)
        values.update(changes)
        return results.build(**values)

    def test_results_hold_every_schema_key(self):
        """FR-R6"""
        keys = schema_keys()
        self.assertIn("stratErrors", keys)
        data = self.build()
        self.assertEqual(data["schema"], results.SCHEMA)
        self.assertEqual(results.SCHEMA, "strata/1")
        self.assertEqual(set(data) - {"acknowledged"}, set(keys) - {"acknowledged"})
        self.assertIn("problems", data)
        self.assertNotIn("acknowledged", data)
        shown = self.build(context=context(acknowledged="--allow-production-backend"))
        self.assertEqual(shown["acknowledged"], "--allow-production-backend")
        refused = results.refused(RUN, FOLDER, {}, "no")
        self.assertEqual(set(refused) - {"acknowledged"}, set(data) - {"acknowledged"})
        json.dumps(data)  # plain data only

    def test_the_schema_lists_the_step_loop_keys(self):
        """T-005 step 1b: `backSkipped` and the texts of `cut` are written down."""
        text = (Path(__file__).resolve().parent.parent / "docs" / "schema.md").read_text(encoding="utf-8")
        for word in ("backSkipped", "input left the app:", "front not readable"):
            self.assertIn(word, text)

    def test_status_exit_code_and_restored_come_from_the_engine_summary(self):
        """FR-R8, FR-R9"""
        problem = {"key": "font_scale", "expected": "1.0", "actual": "1.3", "test": "t2"}
        data = self.build(summary=summary([result("t1"), result("t2", "found", findingIds=["F-0001"])], status="stopped",
                                          exit_code=4, restored=False, reason="stopped on request", problems=[problem]))
        self.assertEqual((data["status"], data["exitCode"], data["restored"], data["reason"]),
                         ("stopped", 4, False, "stopped on request"))
        self.assertEqual(data["problems"], [problem])
        self.assertEqual((data["runId"], data["folder"], data["startedAt"], data["endedAt"]), (RUN, FOLDER, STARTED, ENDED))
        self.assertEqual([t["id"] for t in data["tests"]], ["t1", "t2"])
        self.assertEqual(data["tests"][0]["recipe"]["digest"], "aaaa1111aaaa1111")
        self.assertEqual(data["tests"][1]["recipe"]["digest"], "bbbb2222bbbb2222")
        self.assertEqual(data["plan"], {"name": None, "tests": 2})
        self.assertEqual(data["skipped"], [{"stressor": "rotation", "reason": "no accelerometer"}])
        self.assertEqual(data["notes"], ["Redaction is best effort."])
        self.assertEqual(data["findings"], [{"id": "F-0001"}])
        self.assertEqual(data["device"]["model"], "Pixel 8")

    def test_a_refused_run_has_status_refused_and_its_exit_code(self):
        """FR-R9"""
        data = results.refused(RUN, FOLDER, context(), "Tap tests are not allowed on a production backend.",
                               started_at=STARTED)
        self.assertEqual((data["status"], data["exitCode"], data["restored"]), ("refused", 2, True))
        self.assertEqual(data["reason"], "Tap tests are not allowed on a production backend.")
        self.assertEqual((data["tests"], data["findings"], data["stratErrors"], data["problems"]), ([], [], [], []))
        self.assertEqual((data["startedAt"], data["runId"], data["folder"]), (STARTED, RUN, FOLDER))
        self.assertEqual(data["device"]["serial"], "emulator-5554")
        stuck = results.refused(RUN, FOLDER, {}, "leftovers: font_scale", exit_code=4)
        self.assertEqual((stuck["status"], stuck["exitCode"], stuck["restored"]), ("refused", 4, False))
        self.assertIsNone(stuck["device"])  # nothing was read yet
        self.assertEqual(stuck["plan"], {"name": None, "tests": 0})


class WriterTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.found = []
        self.writer = results.ResultsWriter(self.folder, RUN, FOLDER, context(), plan_tests(), lambda: copy.deepcopy(self.found))

    def feed(self, *records):
        for record in records:
            self.writer(record)

    def read(self):
        return json.loads((self.folder / runfolder.RESULTS).read_text(encoding="utf-8"))

    def test_results_are_rewritten_while_the_run_goes_on(self):
        """FR-K5"""
        self.assertFalse((self.folder / runfolder.RESULTS).exists())
        self.feed({"t": 0, "type": "run-started", "runId": RUN, "tests": 2})
        data = self.read()
        self.assertEqual((data["status"], data["exitCode"], data["restored"], data["tests"]), ("running", None, None, []))
        self.assertEqual((data["runId"], data["folder"], data["startedAt"], data["endedAt"]), (RUN, FOLDER, STARTED, None))
        self.assertEqual(data["device"]["model"], "Pixel 8")
        self.assertEqual(data["plan"], {"name": None, "tests": 2})
        self.feed({"t": 1, "type": "test-started", "test": "t1", "screen": "Home", "recipe": "taps", "bursts": 2},
                  {"t": 2, "type": "burst", "test": "t1", "burst": 1, "events": 100, "rssMb": 200, "seed": 5,
                   "eventsFile": "bursts/b001.mks", "injected": 100})
        self.assertEqual(self.read()["tests"], [])  # a test appears when it ends
        self.feed({"t": 3, "type": "stressor", "test": "t1", "burst": 1, "name": "darkmode", "label": "Dark mode",
                   "effect": "applied", "detail": None, "values": {}},
                  {"t": 4, "type": "burst", "test": "t1", "burst": 2, "events": 100, "rssMb": 210, "seed": 6,
                   "eventsFile": "bursts/b002.mks", "injected": 100},
                  {"t": 5, "type": "recovery", "test": "t1", "burst": 2, "detail": "process restarted"})
        self.found.append({"id": "F-0001", "kind": "crash", "tests": ["t1"], "count": 1})
        self.feed({"t": 6, "type": "finding", "test": "t1", "burst": 2, "finding": "F-0001", "kind": "crash",
                   "signature": "x", "frame": "y"},
                  {"t": 7, "type": "test-ended", "test": "t1", "state": "found", "reason": None})
        data = self.read()
        self.assertEqual(data["status"], "running")
        self.assertEqual(data["findings"], [{"id": "F-0001", "kind": "crash", "tests": ["t1"], "count": 1}])
        (entry,) = data["tests"]
        self.assertEqual((entry["id"], entry["n"], entry["state"], entry["reason"]), ("t1", 1, "found", None))
        self.assertEqual(entry["screen"]["id"], "Home")
        self.assertEqual(entry["recipe"], {"name": "taps", "noTap": False, "digest": "aaaa1111aaaa1111"})
        self.assertEqual((entry["seed"], entry["events"]), (11, {"planned": 200, "sent": 200}))
        self.assertEqual(entry["findingIds"], ["F-0001"])
        self.assertEqual(entry["flow"], {"screens": [], "moves": [], "maxLevel": 0})  # the final entry replaces it
        self.assertEqual([b["n"] for b in entry["bursts"]], [1, 2])
        self.assertEqual(entry["bursts"][0]["eventsFile"], "bursts/b001.mks")
        self.assertEqual(entry["stressors"][0]["name"], "darkmode")
        self.assertEqual(entry["recoveries"], [{"burst": 2, "detail": "process restarted"}])
        self.assertIsNone(entry["metrics"])
        # a later test-ended for the same test replaces the entry (latest state wins)
        self.feed({"t": 8, "type": "test-ended", "test": "t1", "state": "error", "reason": "Strata error: x"})
        data = self.read()
        self.assertEqual([(t["id"], t["state"]) for t in data["tests"]], [("t1", "error")])
        self.feed({"t": 9, "type": "test-ended", "test": "t2", "state": "notrun", "reason": "not run: stopped"})
        self.assertEqual([(t["id"], t["state"]) for t in self.read()["tests"]], [("t1", "error"), ("t2", "notrun")])
        self.assertEqual(self.read()["tests"][1]["events"], {"planned": 400, "sent": 0})

    def test_a_test_lists_every_finding_that_hit_it(self):
        self.found.append({"id": "F-0001", "tests": ["t1", "t2"]})
        self.found.append({"id": "F-0002", "tests": ["t2"]})
        self.feed({"t": 1, "type": "test-ended", "test": "t2", "state": "found", "reason": None})
        self.assertEqual(self.read()["tests"][0]["findingIds"], ["F-0001", "F-0002"])

    def test_strata_errors_are_listed_apart_from_findings(self):
        """FR-K3"""
        self.feed({"t": 12.5, "type": "strata-error", "test": "t1", "detail": "metrics: boom"})
        data = self.read()
        self.assertEqual(data["stratErrors"], [{"test": "t1", "detail": "metrics: boom", "t": 12.5}])
        self.assertEqual(data["findings"], [])
        self.assertEqual(self.writer.strata_errors, [{"test": "t1", "detail": "metrics: boom", "t": 12.5}])
        self.feed({"t": 13, "type": "strata-error", "detail": "run-level"})
        self.assertEqual(self.read()["stratErrors"][1], {"test": None, "detail": "run-level", "t": 13})

    def test_events_that_change_nothing_do_not_write(self):
        self.feed({"t": 1, "type": "burst", "test": "t1", "burst": 1, "events": 1}, {"t": 2, "type": "stressor", "test": "t1"},
                  {"t": 3, "type": "recovery", "test": "t1"}, {"t": 4, "type": "run-ended", "status": "completed", "exitCode": 0})
        self.assertFalse((self.folder / runfolder.RESULTS).exists())

    def test_a_results_write_failure_never_raises(self):
        """FR-K5"""
        self.assertIsNone(self.writer.error)
        with mock.patch("strata.results.runfolder.write_json", side_effect=OSError("disk full")) as patched:
            self.feed({"t": 0, "type": "run-started", "runId": RUN, "tests": 2})
            self.feed({"t": 1, "type": "test-started", "test": "t1"})
            self.feed({"t": 1, "type": "burst", "test": "t1", "burst": 1, "events": 1})  # changes nothing the file shows
        self.assertEqual(patched.call_count, 2)
        self.assertIsInstance(self.writer.error, OSError)
        self.assertIn("disk full", str(self.writer.error))
        # the next write, once the disk works, succeeds; the first error stays
        self.feed({"t": 2, "type": "test-ended", "test": "t1", "state": "passed", "reason": None})
        self.assertTrue((self.folder / runfolder.RESULTS).exists())
        self.assertIn("disk full", str(self.writer.error))

    def test_a_findings_source_that_fails_never_raises(self):
        writer = results.ResultsWriter(self.folder, RUN, FOLDER, context(), plan_tests(), mock.Mock(side_effect=RuntimeError("no")))
        writer({"t": 0, "type": "run-started", "runId": RUN, "tests": 2})
        self.assertIsInstance(writer.error, RuntimeError)


if __name__ == "__main__":
    unittest.main()
