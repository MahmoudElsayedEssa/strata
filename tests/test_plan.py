"""Plans: grid, plan files, checks, estimate and dry run (FR-C2, C3, C8, R8, U6, NFR-6)."""
import copy
import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from strata import plan, recipes
from strata.errors import Refused
from strata.profile import load_catalogue, load_profile

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "profiles" / "sample"
PLANS = ROOT / "tests" / "fixtures" / "plans"


class FakeRng:
    def __init__(self, *values):
        self.values = list(values)
        self.calls = 0

    def randrange(self, stop):
        self.calls += 1
        return self.values.pop(0)


class PlanCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = load_profile(str(SAMPLE))
        cls.catalogue = load_catalogue(cls.profile)

    def write(self, data, name="plan.json"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def load(self, ref, rng=None):
        return plan.load_plan(str(ref), self.profile, self.catalogue, rng=rng)

    def refused(self, ref):
        with self.assertRaises(Refused) as caught:
            self.load(ref)
        return str(caught.exception)


class GridTest(PlanCase):
    def test_grid_makes_one_test_per_screen_and_recipe(self):
        tests = plan.grid(self.catalogue, ["MyUsage", "Home"], ["taps", "sweep"], seed=5)
        self.assertEqual([t["id"] for t in tests], ["t1", "t2", "t3", "t4"])
        self.assertEqual([t["n"] for t in tests], [1, 2, 3, 4])
        self.assertEqual([(t["screen"]["id"], t["recipe"]["name"]) for t in tests],
                         [("MyUsage", "taps"), ("MyUsage", "sweep"), ("Home", "taps"), ("Home", "sweep")])
        self.assertEqual([t["events"] for t in tests], [1000, 120, 1000, 120])
        self.assertEqual({t["seed"] for t in tests}, {5})
        self.assertIsNot(tests[0]["recipe"], tests[2]["recipe"])
        plan.check_tests(tests)

    def test_a_huge_events_is_refused_not_an_overflow(self):
        for events in (10 ** 400, plan.MAX_EVENTS + 1):
            with self.subTest(events):
                with self.assertRaises(Refused) as caught:
                    plan.grid(self.catalogue, ["Home"], ["taps"], events=events, seed=1)
                self.assertIn("--events", str(caught.exception))

    def test_events_given_overrides_every_recipe(self):
        tests = plan.grid(self.catalogue, ["Home"], ["taps", "fast"], events=40, seed=1)
        self.assertEqual([t["events"] for t in tests], [40, 40])

    def test_a_given_seed_is_used_and_a_missing_one_is_drawn_and_kept(self):
        drawn = plan.grid(self.catalogue, ["Home", "MyUsage"], ["taps"], rng=FakeRng(11, 22))
        self.assertEqual([t["seed"] for t in drawn], [11, 22])
        given = FakeRng()
        same = plan.grid(self.catalogue, ["Home", "MyUsage"], ["taps"], seed=0, rng=given)
        self.assertEqual([t["seed"] for t in same], [0, 0])
        self.assertEqual(given.calls, 0)
        for seed in (-1, True, "3", 2 ** 53):
            with self.subTest(seed), self.assertRaises(Refused):
                plan.grid(self.catalogue, ["Home"], ["taps"], seed=seed)
        top = plan.grid(self.catalogue, ["Home"], ["taps"], seed=2 ** 53 - 1)
        self.assertEqual(top[0]["seed"], plan.MAX_SEED)

    def test_unknown_screen_or_recipe_is_refused_naming_it(self):
        with self.assertRaises(Refused) as caught:
            plan.grid(self.catalogue, ["MyUsag"], ["taps"], seed=1)
        self.assertIn("MyUsag", str(caught.exception))
        self.assertIn("MyUsage", str(caught.exception))
        with self.assertRaises(Refused) as caught:
            plan.grid(self.catalogue, ["Home"], ["tapz"], seed=1)
        self.assertIn("tapz", str(caught.exception))
        self.assertIn("taps", str(caught.exception))
        with self.assertRaises(Refused):
            plan.grid(self.catalogue, [], ["taps"], seed=1)
        with self.assertRaises(Refused):
            plan.grid(self.catalogue, ["Home"], ["taps"], events=0, seed=1)


class PlanFileTest(PlanCase):
    def test_plan_file_overrides_events_and_recipe_per_test(self):
        header, tests = self.load(PLANS / "two-tests.json")
        self.assertEqual(header, {"name": "checkout", "maxMinutes": 30})
        first, second = tests
        self.assertEqual((first["id"], first["screen"]["id"], first["recipe"]["name"], first["events"], first["seed"]),
                         ("t1", "MyUsage", "taps", 300, 7))
        self.assertEqual((second["id"], second["screen"]["id"], second["recipe"]["name"], second["events"],
                          second["seed"]), ("t2", "PayBill", "gentle", 50, 99))
        self.assertEqual(second["recipe"]["burst"], 25)
        self.assertEqual(second["recipe"]["throttleMs"], 250)
        self.assertEqual(second["recipe"]["maxMinutes"], 5)
        plan.check_tests(tests)

    def test_a_plan_by_name_is_read_from_the_profile_plans_folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        (folder / "plans").mkdir()
        (folder / "plans" / "mine.json").write_text(
            json.dumps({"schema": "strata/1", "tests": [{"screen": "Home", "recipe": "fast", "seed": 2}]}),
            encoding="utf-8")
        profile = dict(self.profile, _folder=str(folder))
        header, tests = plan.load_plan("mine", profile, self.catalogue)
        self.assertEqual((header["name"], header["maxMinutes"], tests[0]["events"]), ("mine", None, 2000))

    def test_a_missing_seed_is_the_plan_seed_else_drawn(self):
        path = self.write({"schema": "strata/1", "tests": [
            {"screen": "Home", "recipe": "taps"}, {"screen": "Home", "recipe": "taps", "seed": 4}]})
        _, tests = self.load(path, rng=FakeRng(31))
        self.assertEqual([t["seed"] for t in tests], [31, 4])
        path = self.write({"schema": "strata/1", "seed": 0, "tests": [{"screen": "Home", "recipe": "taps"}]})
        _, tests = self.load(path, rng=FakeRng())
        self.assertEqual(tests[0]["seed"], 0)

    def test_bad_plans_are_refused(self):
        good = {"screen": "Home", "recipe": "taps"}
        base = {"schema": "strata/1", "tests": [good]}
        bad = {
            "no tests": dict(base, tests=[]),
            "seed text": dict(base, seed="7"),
            "seed true": dict(base, seed=True),
            "seed negative": dict(base, seed=-1),
            "test seed negative": dict(base, tests=[dict(good, seed=-1)]),
            "events 0": dict(base, tests=[dict(good, events=0)]),
            "unknown key": dict(base, colour="red"),
            "unknown test key": dict(base, tests=[dict(good, evnts=3)]),
            "other schema": dict(base, schema="strata/2"),
            "unknown screen": dict(base, tests=[dict(good, screen="Nowhere")]),
            "no recipe": dict(base, tests=[{"screen": "Home"}]),
            "bad inline recipe": dict(base, tests=[dict(good, recipe={"burst": 0})]),
            "maxMinutes": dict(base, maxMinutes=0),
            "not an object": [1],
            "no schema": {"tests": [good]},
            "maxMinutes NaN": dict(base, maxMinutes=float("nan")),
            "maxMinutes Infinity": dict(base, maxMinutes=float("inf")),
            "test maxMinutes Infinity": dict(base, tests=[dict(good, maxMinutes=float("inf"))]),
            "maxMinutes huge int": dict(base, maxMinutes=10 ** 400),
            "test maxMinutes huge int": dict(base, tests=[dict(good, maxMinutes=10 ** 400)]),
            "recipe maxMinutes huge int": dict(base, tests=[dict(good, recipe={"maxMinutes": 10 ** 400})]),
            "events huge int": dict(base, tests=[dict(good, events=10 ** 400)]),
            "events over the limit": dict(base, tests=[dict(good, events=plan.MAX_EVENTS + 1)]),
            "maxMinutes over a week": dict(base, maxMinutes=recipes.MAX_MINUTES + 1),
            "test maxMinutes over a week": dict(base, tests=[dict(good, maxMinutes=recipes.MAX_MINUTES + 1)]),
            "seed too big": dict(base, seed=2 ** 53),
            "test seed too big": dict(base, tests=[dict(good, seed=2 ** 53)]),
        }
        for label, data in bad.items():
            with self.subTest(label):
                self.refused(self.write(data))
        with self.subTest("bad JSON"):
            self.refused(self.write("{nope"))
        with self.subTest("nested too deep"):
            self.assertIn("not valid JSON", self.refused(self.write("[" * 100000)))
        with self.subTest("a NUL in the path"):
            with self.assertRaises(Refused) as caught:
                plan.load_plan("a\0b/p.json", self.profile, self.catalogue)
            self.assertIn("p.json", str(caught.exception))
        with self.subTest("maxMinutes message states the limit"):
            self.assertIn("10080", self.refused(self.write(dict(base, maxMinutes=10 ** 400))))
        with self.subTest("missing file"):
            self.assertIn("nothing.json", self.refused(Path(tempfile.gettempdir()) / "strata-no-such" / "nothing.json"))
        with self.subTest("missing plan by name"):
            with self.assertRaises(Refused):
                plan.load_plan("nothing-here", self.profile, self.catalogue)

    def test_check_tests_refuses_a_test_without_a_seed(self):
        tests = plan.grid(self.catalogue, ["Home"], ["taps"], seed=1)
        plan.check_tests(tests)
        broken = {
            "no seed": lambda t: t.pop("seed"),
            "seed text": lambda t: t.update(seed="1"),
            "seed bool": lambda t: t.update(seed=True),
            "seed negative": lambda t: t.update(seed=-1),
            "seed too big": lambda t: t.update(seed=2 ** 53),
            "screen text": lambda t: t.update(screen="Home"),
            "recipe text": lambda t: t.update(recipe="taps"),
            "events 0": lambda t: t.update(events=0),
            "events huge int": lambda t: t.update(events=10 ** 400),
        }
        for label, change in broken.items():
            with self.subTest(label):
                copied = copy.deepcopy(tests)
                change(copied[0])
                with self.assertRaises(Refused):
                    plan.check_tests(copied)
        with self.assertRaises(Refused):
            plan.check_tests([])
        with self.assertRaises(Refused) as caught:
            plan.check_tests(tests + copy.deepcopy(tests))
        self.assertIn("t1", str(caught.exception))

    def test_a_recipe_file_is_read_once_per_plan(self):
        tests = [{"screen": "Home", "recipe": "taps", "seed": n} for n in range(50)]
        path = self.write({"schema": "strata/1", "tests": tests})
        with mock.patch.object(recipes, "_read", wraps=recipes._read) as read:
            _, loaded = self.load(path)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(len(loaded), 50)
        loaded[0]["recipe"]["mix"]["tap"] = -5  # a change in one test must not leak into another
        self.assertNotEqual(loaded[1]["recipe"]["mix"].get("tap"), -5)

    def test_a_cached_recipe_keeps_each_tests_own_time_limit(self):
        path = self.write({"schema": "strata/1", "tests": [
            {"screen": "Home", "recipe": "taps", "maxMinutes": 5, "seed": 1},
            {"screen": "Home", "recipe": "taps", "seed": 2}]})
        _, tests = self.load(path)
        self.assertEqual(tests[0]["recipe"]["maxMinutes"], 5)
        self.assertNotIn("maxMinutes", tests[1]["recipe"])

    def test_a_plan_path_with_a_nul_is_shown_escaped(self):
        with self.assertRaises(Refused) as caught:
            plan.load_plan("a\0b/p.json", self.profile, self.catalogue)
        self.assertIn("\\x00", str(caught.exception))
        self.assertNotIn("\0", str(caught.exception))

    def test_a_relative_recipe_path_in_a_plan_is_read_from_the_plan_folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        (folder / "mine").mkdir()
        slow = folder / "mine" / "slow.json"
        slow.write_text(json.dumps({"throttleMs": 900}), encoding="utf-8")
        for label, reference in (("relative", "mine/slow.json"), ("absolute", str(slow))):
            with self.subTest(label):
                (folder / "plan.json").write_text(json.dumps({"schema": "strata/1", "tests": [
                    {"screen": "Home", "recipe": reference, "seed": 1}]}), encoding="utf-8")
                _, tests = self.load(folder / "plan.json")
                self.assertEqual((tests[0]["recipe"]["name"], tests[0]["recipe"]["throttleMs"]), ("slow", 900))

    def test_a_saved_plan_loads_back_to_the_same_tests(self):
        header, tests = self.load(PLANS / "two-tests.json")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "more" / "saved.json"
        plan.save_plan(path, header["name"], tests, header["maxMinutes"])
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["tests"][0]["recipe"], "taps")
        self.assertIsInstance(saved["tests"][1]["recipe"], dict)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["saved.json"])
        again_header, again = self.load(path)
        self.assertEqual((again_header, again), (header, tests))

    def test_a_changed_built_in_recipe_is_saved_inline(self):
        tests = plan.grid(self.catalogue, ["Home"], ["taps"], seed=3)
        tests[0]["recipe"]["throttleMs"] = 10
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "p.json"
        plan.save_plan(path, "p", tests)
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["tests"][0]["recipe"]["throttleMs"], 10)
        self.assertNotIn("maxMinutes", saved)
        self.assertEqual(self.load(path)[1], tests)


class EstimateTest(PlanCase):
    def test_estimate_shows_its_sum(self):
        tests = plan.grid(self.catalogue, ["Home"], ["taps"], seed=1)
        estimate = plan.estimate(tests)
        self.assertEqual(estimate["seconds"], 281)
        self.assertEqual(estimate["parts"], [
            {"test": "t1", "events": 1000, "paceS": 250, "bursts": 10, "boundaryS": 25, "openS": 6, "seconds": 281}])
        self.assertEqual(estimate["formula"], "events × pace + bursts × boundary + open")
        self.assertEqual(estimate["note"], "an estimate")
        self.assertEqual((plan.OPEN_S, plan.BOUNDARY_S), (6.0, 2.5))

    def test_the_last_short_burst_counts_and_tests_add_up(self):
        tests = plan.grid(self.catalogue, ["Home", "MyUsage"], ["sweep"], events=130, seed=1)
        estimate = plan.estimate(tests)
        self.assertEqual([p["bursts"] for p in estimate["parts"]], [7, 7])
        self.assertEqual(estimate["seconds"], sum(p["seconds"] for p in estimate["parts"]))
        self.assertEqual(estimate["parts"][0]["paceS"], 130 * 0.6)


class DryRunTest(PlanCase):
    def test_dry_run_lists_refused_recipes_skipped_stressors_and_capture_notes(self):
        tests = plan.grid(self.catalogue, ["Home"], ["sweep", "taps", "restore", "bigtext"], seed=1)
        skipped = [("dark_mode", "needs Android API 29; this device runs API 28"),
                   ("process_death", "pretend"), ("slow_network", "works only on an emulator")]
        report = plan.dry_run(tests, "production", True, skipped)
        self.assertEqual([t["id"] for t in report["tests"]], ["t1"])
        self.assertEqual(report["tests"][0]["recipe"], "sweep")
        self.assertEqual(report["refused"], [
            {"test": "t2", "recipe": "taps", "reason": "not run: not allowed on this backend"},
            {"test": "t3", "recipe": "restore", "reason": "not run: not allowed on this backend"},
            {"test": "t4", "recipe": "bigtext", "reason": "not run: not allowed on this backend"}])
        self.assertEqual(sorted(s["stressor"] for s in report["skipped"]), ["dark_mode", "process_death"])
        self.assertIn("API 29", [s["reason"] for s in report["skipped"] if s["stressor"] == "dark_mode"][0])
        self.assertEqual(report["captureNotes"], [])
        self.assertEqual(report["estimate"], plan.estimate([tests[0]]))

    def test_dry_run_with_taps_flag_lists_tap_recipes_as_running(self):
        tests = plan.grid(self.catalogue, ["Home"], ["sweep", "taps"], seed=1)
        ready = {"blocked_screens": ["a.B"], "login_activities": ["a.L"]}
        report = plan.dry_run(tests, "production", True, [], taps=True, profile=ready)
        self.assertEqual([t["recipe"] for t in report["tests"]], ["sweep", "taps"])
        self.assertEqual(report["refused"], [])

    def test_capture_notes_come_from_the_recipes_that_will_run(self):
        tests = plan.grid(self.catalogue, ["Home"], ["bigtext", "bigtext", "taps"], seed=1)
        report = plan.dry_run(tests, "test", False, [])
        self.assertEqual(len(report["captureNotes"]), 1)
        self.assertIn("bigtext", report["captureNotes"][0])
        self.assertEqual(report["refused"], [])
        self.assertEqual(report["skipped"], [])

    def test_dry_run_with_captures_off_says_reduced_evidence(self):
        tests = plan.grid(self.catalogue, ["Home"], ["bigtext"], seed=1)
        report = plan.dry_run(tests, "test", False, [], captures_off=True)
        self.assertEqual(len(report["captureNotes"]), 1)
        self.assertIn("--no-captures", report["captureNotes"][0])
        self.assertNotIn("takes a capture at every burst", report["captureNotes"][0])
        default = plan.dry_run(tests, "test", False, [])
        self.assertIn("takes a capture at every burst", default["captureNotes"][0])

    def test_dry_run_takes_a_recipe_without_a_name(self):
        tests = plan.grid(self.catalogue, ["Home"], ["sweep", "taps"], seed=1)
        for t in tests:
            del t["recipe"]["name"]
        report = plan.dry_run(tests, "production", True, [])
        self.assertEqual(report["tests"][0]["recipe"], "custom")
        self.assertEqual(report["refused"][0]["recipe"], "custom")

    def test_a_production_backend_without_the_flag_is_refused_like_a_run(self):
        tests = plan.grid(self.catalogue, ["Home"], ["sweep"], seed=1)
        with self.assertRaises(Refused):
            plan.dry_run(tests, "unknown", False, [])


if __name__ == "__main__":
    unittest.main()
