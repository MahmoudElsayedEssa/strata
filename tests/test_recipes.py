"""Recipes: the built-in files, the checks and the digest (FR-C8, FR-I7, FR-R8, FR-R5)."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from strata import recipes
from strata.errors import Refused
from strata.stressors import STRESSORS

KNOWN_STRESSORS = STRESSORS


class RecipeCase(unittest.TestCase):
    def folder(self, **files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, data in files.items():
            (Path(tmp.name) / (name + ".json")).write_text(
                data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return Path(tmp.name)

    def refused(self, data):
        with self.assertRaises(Refused) as caught:
            recipes.check_recipe(data, "r.json")
        self.assertIn("r.json", str(caught.exception))
        return str(caught.exception)


class BuiltInTest(unittest.TestCase):
    def test_every_built_in_recipe_loads_and_says_whether_it_is_no_tap(self):
        for name in recipes.BUILT_IN:
            with self.subTest(name):
                recipe = recipes.load_recipe(name)
                self.assertEqual(recipe["name"], name)
                self.assertIsInstance(recipe["noTap"], bool)
                self.assertTrue(recipe["description"])
        listing = recipes.list_recipes()
        self.assertEqual(listing["problems"], [])
        self.assertEqual([r["name"] for r in listing["recipes"]], sorted(recipes.BUILT_IN))

    def test_sweep_is_the_only_built_in_no_tap_recipe_and_has_no_tap_weight(self):
        no_tap = [name for name in recipes.BUILT_IN if recipes.load_recipe(name)["noTap"]]
        self.assertEqual(no_tap, ["sweep"])
        sweep = recipes.load_recipe("sweep")
        self.assertEqual(sweep["stressorOrder"], "each")
        self.assertGreater(-(-sweep["events"] // sweep["burst"]), len(sweep["stressors"]))  # one is applied between two bursts
        self.assertEqual(set(sweep["mix"]), {"scroll", "back"})
        for name in recipes.BUILT_IN:
            if name != "sweep":
                self.assertGreater(recipes.load_recipe(name)["mix"].get("tap", 0), 0, name)

    def test_built_in_stressor_names_are_ones_strata_can_apply(self):
        used = set()
        for name in recipes.BUILT_IN:
            used |= set(recipes.load_recipe(name)["stressors"])
        self.assertLessEqual(used, set(KNOWN_STRESSORS))
        self.assertNotIn("language", used)
        self.assertEqual(set(recipes.load_recipe("sweep")["stressors"]),
                         {"rotation", "large_screen", "process_death", "background", "dark_mode", "font_size",
                          "offline", "permission_revoke"})

    def test_a_recipe_that_takes_a_picture_every_burst_says_so(self):
        self.assertTrue(recipes.load_recipe("bigtext")["capturesEveryBurst"])


class TypesTextTest(unittest.TestCase):
    def test_only_a_text_weight_above_zero_counts_as_typing(self):
        cases = [({"name": "r"}, False), ({"mix": "tap"}, False), ({"mix": None}, False), ({"mix": {"tap": 1}}, False),
                 ({"mix": {"text": 0}}, False), ({"mix": {"text": True}}, False), ({"mix": {"text": "1"}}, False),
                 ({"mix": {"text": -1}}, False), ({"mix": {"text": 1}}, True), ({"mix": {"text": 0.5}}, True),
                 (None, False), ("recipe", False)]
        for recipe, expected in cases:
            with self.subTest(recipe=recipe):
                self.assertIs(bool(recipes.types_text(recipe)), expected)


class CheckTest(RecipeCase):
    def test_defaults_are_filled(self):
        recipe = recipes.check_recipe({"name": "mine", "mix": {"tap": 1}}, "r.json")
        self.assertEqual(
            (recipe["events"], recipe["burst"], recipe["throttleMs"], recipe["markerEvery"],
             recipe["stressorOrder"], recipe["stressors"], recipe["noTap"]),
            (1000, 100, 250, 10, "random", {}, False))
        self.assertEqual(recipes.check_recipe({}, "r.json")["mix"], {})

    def test_unknown_key_is_refused_with_the_closest_name(self):
        message = self.refused({"throttleMS": 5})
        self.assertIn("throttleMS", message)
        self.assertIn("throttleMs", message)

    def test_bad_values_are_refused(self):
        bad = {
            "burst 0": {"burst": 0},
            "burst 501": {"burst": recipes.MAX_BURST + 1},
            "chance 1.5": {"stressors": {"rotation": 1.5}},
            "events -1": {"events": -1},
            "events too many": {"events": 1000001},
            "throttle 10001": {"throttleMs": 10001},
            "language stressor": {"stressors": {"language": 1}},
            "order": {"stressorOrder": "sometimes"},
            "noTap text": {"noTap": "yes"},
            "stay": {"stay": "wander"},
            "maxMinutes 0": {"maxMinutes": 0},
            "captures text": {"capturesEveryBurst": "yes"},
            "mix key": {"mix": {"kick": 1}},
            "negative weight": {"mix": {"tap": -1}},
            "events bool": {"events": True},
            "maxMinutes NaN": {"maxMinutes": float("nan")},
            "maxMinutes Infinity": {"maxMinutes": float("inf")},
            "weight NaN": {"mix": {"tap": float("nan")}},
            "weight Infinity": {"mix": {"tap": float("inf")}},
            "maxMinutes huge int": {"maxMinutes": 10 ** 400},
            "weight huge int": {"mix": {"tap": 10 ** 400}},
            "chance huge int": {"stressors": {"rotation": 10 ** 400}},
            "maxMinutes over a week": {"maxMinutes": recipes.MAX_MINUTES + 1},
            "weight over the cap": {"mix": {"tap": recipes.MAX_WEIGHT + 1}},
        }
        for label, data in bad.items():
            with self.subTest(label):
                self.refused(data)

    def test_the_limits_are_stated_and_allowed(self):
        self.assertIn("10080", self.refused({"maxMinutes": 10 ** 400}))
        self.assertNotIn("above 0.", self.refused({"maxMinutes": 10 ** 400}))
        self.assertIn("mix.tap", self.refused({"mix": {"tap": 1e308, "scroll": 1e308}}))
        self.assertIn(str(recipes.MAX_WEIGHT), self.refused({"mix": {"tap": 1e308, "scroll": 1e308}}))
        ok = recipes.check_recipe({"maxMinutes": recipes.MAX_MINUTES,
                                   "mix": {"tap": recipes.MAX_WEIGHT, "scroll": recipes.MAX_WEIGHT}}, "r.json")
        self.assertEqual(ok["maxMinutes"], 10080)

    def test_non_finite_numbers_in_a_recipe_file_are_refused(self):
        for text in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(text):
                folder = self.folder(r='{"maxMinutes": %s}' % text)
                with self.assertRaises(Refused) as caught:
                    recipes.load_recipe(str(folder / "r.json"), None)
                self.assertIn("maxMinutes", str(caught.exception))

    def test_a_name_with_a_trailing_newline_is_not_a_name(self):
        # the old pattern `^[a-z0-9_-]+$` let "$" match before the newline; only fullmatch refuses it
        self.assertIsNotNone(re.match(r"^[a-z0-9_-]+$", "taps\n"))
        self.assertIsNone(recipes.NAME.fullmatch("taps\n"))
        self.assertIsNotNone(recipes.NAME.fullmatch("taps"))
        folder = self.folder(taps={"events": 5})
        with self.assertRaises(Refused):
            recipes.load_recipe("taps\n", folder)

    def test_a_no_tap_recipe_with_tap_weights_is_refused(self):
        self.refused({"noTap": True, "mix": {"scroll": 5, "tap": 1}})
        ok = recipes.check_recipe({"noTap": True, "mix": {"scroll": 5, "back": 1, "tap": 0}}, "r.json")
        self.assertTrue(ok["noTap"])

    def test_digest_changes_with_content_not_with_description(self):
        base = recipes.check_recipe({"name": "a", "events": 10}, "r.json")
        same = recipes.check_recipe({"name": "a", "events": 10, "description": "words"}, "r.json")
        other = recipes.check_recipe({"name": "a", "events": 11}, "r.json")
        self.assertEqual(recipes.digest(base), recipes.digest(same))
        self.assertNotEqual(recipes.digest(base), recipes.digest(other))
        self.assertRegex(recipes.digest(base), r"^[0-9a-f]{16}$")


class LoadTest(RecipeCase):
    def test_recipe_by_name_and_by_path(self):
        folder = self.folder(mine={"events": 7})
        self.assertEqual(recipes.load_recipe("mine", folder)["events"], 7)
        self.assertEqual(recipes.load_recipe("mine", folder)["name"], "mine")
        path = folder / "mine.json"
        self.assertEqual(recipes.load_recipe(str(path), None)["events"], 7)

    def test_a_missing_or_broken_file_is_refused_naming_it(self):
        folder = self.folder(broken="{not json", list=[1])
        for ref in ("nothing", "broken", "list"):
            with self.subTest(ref):
                with self.assertRaises(Refused) as caught:
                    recipes.load_recipe(ref, folder)
                self.assertIn(ref, str(caught.exception))
        with self.assertRaises(Refused) as caught:
            recipes.load_recipe("nothing", folder)
        self.assertIn("taps", str(caught.exception))

    def test_a_path_that_cannot_be_read_is_refused_naming_it(self):
        with self.assertRaises(Refused) as caught:
            recipes.load_recipe("some\0folder/x.json", None)
        self.assertIn("x.json", str(caught.exception))

    def test_a_recipe_path_with_a_nul_is_shown_escaped(self):
        with self.assertRaises(Refused) as caught:
            recipes.load_recipe("some\0folder/x.json", None)
        self.assertIn("\\x00", str(caught.exception))
        self.assertNotIn("\0", str(caught.exception))

    def test_chance_above_zero(self):
        for value in (0.5, 1):
            with self.subTest(value=value):
                self.assertIs(recipes.chance_above_zero(value), True)
        for value in (0, -1, True, "1", float("nan"), 10 ** 400):
            with self.subTest(value=value):
                self.assertIs(recipes.chance_above_zero(value), False)

    def test_a_file_nested_too_deep_is_refused_and_listed_under_problems(self):
        folder = self.folder(deep="[" * 100000, fine={"events": 3})
        with self.subTest("file"):
            with self.assertRaises(Refused) as caught:
                recipes.load_recipe("deep", folder)
            self.assertIn("not valid JSON", str(caught.exception))
        with self.subTest("listing"):
            listing = recipes.list_recipes(folder)
            self.assertEqual([r["name"] for r in listing["recipes"]], ["fine"])
            self.assertEqual([p["file"] for p in listing["problems"]], ["deep.json"])
            self.assertIn("not valid JSON", listing["problems"][0]["error"])

    def test_list_recipes_reports_the_files_it_could_not_use(self):
        folder = self.folder(zeta={"events": 3}, alpha={"events": 4}, bad={"burst": 0})
        listing = recipes.list_recipes(folder)
        self.assertEqual([r["name"] for r in listing["recipes"]], ["alpha", "zeta"])
        self.assertEqual([p["file"] for p in listing["problems"]], ["bad.json"])
        self.assertIn("burst", listing["problems"][0]["error"])


class AimTest(RecipeCase):
    """T-005 step 2b (G4): `aim` is `random` (default) or `elements`; only the built-in `taps` aims at elements."""

    def test_aim_accepts_random_and_elements_only(self):
        for value in ("random", "elements"):
            self.assertEqual(recipes.check_recipe({"aim": value}, "r.json")["aim"], value)
        for value in ("Elements", "", None, 1, True, ["elements"], "all"):
            with self.subTest(value=value):
                text = self.refused({"aim": value})
                self.assertIn("aim", text)
                self.assertIn('"random" or "elements"', text)
        self.assertEqual(recipes.aim(recipes.check_recipe({}, "r.json")), "random")
        self.assertNotIn("aim", recipes.check_recipe({}, "r.json"))  # the default does not change any digest
        self.assertEqual(recipes.digest(recipes.check_recipe({}, "r.json")),
                         recipes.digest(recipes.check_recipe({"mix": {}}, "r.json")))

    def test_every_recipe_with_taps_aims_at_elements_but_fast(self):
        for name in recipes.BUILT_IN:
            with self.subTest(name=name):
                recipe = recipes.load_recipe(name)
                self.assertEqual(recipes.aim(recipe), "random" if name in ("fast", "sweep") else "elements")
                if recipes.aim(recipe) == "elements":
                    self.assertEqual(recipes.taps_per_step(recipe), 1)  # one look, one tap
        self.assertTrue(recipes.load_recipe("sweep")["noTap"])


class FollowKeyTest(RecipeCase):
    """T-006 step 1b (D03, D19): the keys `follow` and `tapsPerStep`."""

    AIMED = {"aim": "elements"}

    def test_follow_takes_depth_and_steps_per_screen(self):
        for follow in ({"depth": 0}, {"depth": 2, "stepsPerScreen": 5}, {"depth": 5, "stepsPerScreen": 50},
                       {"stepsPerScreen": 1}, {}):
            with self.subTest(follow=follow):
                recipe = recipes.check_recipe({**self.AIMED, "follow": follow}, "r.json")
                self.assertEqual(recipe["follow"], follow)

    def test_follow_out_of_range_or_unknown_inner_key_is_refused(self):
        bad = [{"depth": -1}, {"depth": 6}, {"depth": "2"}, {"depth": True}, {"stepsPerScreen": -1},
               {"stepsPerScreen": 51}, {"stepsPerScreen": True}, {"levels": 2}, "2", None, [1]]
        for follow in bad:
            with self.subTest(follow=follow):
                self.assertIn("follow", self.refused({**self.AIMED, "follow": follow}))
        self.assertIn('Did you mean "depth"?', self.refused({**self.AIMED, "follow": {"depht": 2}}))

    def test_follow_needs_aim_elements(self):
        for extra in ({}, {"aim": "random"}):
            with self.subTest(extra=extra):
                self.assertIn('follow needs "aim": "elements".', self.refused({**extra, "follow": {"depth": 1}}))

    def test_follow_helper(self):
        def follow(value):
            return recipes.follow(recipes.check_recipe({**self.AIMED, **value}, "r.json"))
        self.assertEqual(follow({"follow": {"depth": 2, "stepsPerScreen": 5}}), (2, 5))
        self.assertIsNone(follow({}))
        self.assertIsNone(follow({"follow": {"depth": 0, "stepsPerScreen": 5}}))
        self.assertIsNone(follow({"follow": {}}))
        self.assertEqual(follow({"follow": {"depth": 1}}), (1, 5))

    def test_taps_per_step_range(self):
        for value in (1, 5, 20):
            with self.subTest(value=value):
                recipe = recipes.check_recipe({**self.AIMED, "tapsPerStep": value}, "r.json")
                self.assertEqual(recipes.taps_per_step(recipe), value)
        for value in (0, 21, -1, 1.5, "1", True, None):
            with self.subTest(value=value):
                self.assertIn("tapsPerStep", self.refused({**self.AIMED, "tapsPerStep": value}))
        self.assertIsNone(recipes.taps_per_step(recipes.check_recipe({}, "r.json")))
        self.assertNotIn("tapsPerStep", recipes.check_recipe({}, "r.json"))

    def test_taps_per_step_needs_aim_elements(self):
        for extra in ({}, {"aim": "random"}):
            with self.subTest(extra=extra):
                self.assertIn('tapsPerStep needs "aim": "elements".', self.refused({**extra, "tapsPerStep": 1}))
        self.assertEqual(recipes.check_recipe({**self.AIMED, "tapsPerStep": 1}, "r.json")["tapsPerStep"], 1)

    def test_taps_recipe_follows_and_taps_once_per_step(self):
        recipe = recipes.load_recipe("taps")
        self.assertEqual(recipe["follow"], {"depth": 2, "stepsPerScreen": 5})
        self.assertEqual(recipe["tapsPerStep"], 1)
        self.assertEqual(recipes.load_recipe("check")["follow"], {"depth": 1, "stepsPerScreen": 0})  # Back at once
        with self.assertRaisesRegex(Refused, 'coverage needs "aim": "elements"'):
            recipes.check_recipe({"coverage": True}, "here")
        for name in recipes.BUILT_IN:
            if name not in ("taps", "check"):
                self.assertNotIn("follow", recipes.load_recipe(name))


if __name__ == "__main__":
    unittest.main()
