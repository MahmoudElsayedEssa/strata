import re
import types
import unittest
from pathlib import Path

from strata import events
from strata.device import DeviceFacts
from strata.events import Area, burst_seed, make_burst, parse_area, position, split_steps, stressor_for, values_rng
from tests.fakes import FakeDevice

FIXTURES = Path(__file__).parent / "fixtures" / "device"
RECORDED = FIXTURES / "xiaomi-25080RABDG-api37"
WRITTEN = FIXTURES / "written" / "input"
AREA = Area(0, 191, 1279, 2700)
FACTS = DeviceFacts(serial="s1", size="1280x2772")
PROBE = (
    "type= raw events\ncount= 1\nspeed= 1.0\nstart data >>\n"
    "RunCmd(log -t STRATA probe-mark-1)\nDrag(640,1900,640,900,12)\nUserWait(600)\nDrag(640,900,640,1900,12)\n"
    "UserWait(600)\nRunCmd(log -t STRATA probe-mark-2)\nDispatchPress(KEYCODE_BACK)\nUserWait(600)\n"
    "RunCmd(log -t STRATA probe-mark-3)\n"
)
ALL_KINDS = {"tap": 10, "doubleTap": 10, "longPress": 10, "scroll": 10, "fling": 10, "pinch": 10, "back": 10, "text": 10}


def body(script):
    lines = script.splitlines()
    assert lines[:4] == ["type= raw events", "count= 1", "speed= 1.0", "start data >>"]
    return lines[4:]


def numbers(line):
    inside = line[line.index("(") + 1 : line.rindex(")")]
    return [int(p) for p in inside.split(",") if re.fullmatch(r"-?\d+", p)]


def body_text(step):
    return step.split("start data >>\n", 1)[1]


def kind(line):
    return line.split("(")[0]


def inputs(script):
    return [l for l in body(script) if kind(l) != "RunCmd"]


def burst(recipe, count=200, seed=7, area=AREA, marker="t1b1"):
    return make_burst(seed, recipe, area, count, marker)


class BurstTests(unittest.TestCase):
    def test_burst_seed_is_derived_from_the_test_seed_and_stable(self):
        self.assertEqual(burst_seed(42, 1), 64878673)
        self.assertEqual(burst_seed(42, 1), burst_seed(42, 1))
        self.assertNotEqual(burst_seed(42, 1), burst_seed(42, 2))
        self.assertNotEqual(burst_seed(42, 1), burst_seed(43, 1))

    def test_same_seed_gives_the_same_list_byte_for_byte(self):
        recipe = {"mix": ALL_KINDS}
        self.assertEqual(burst(recipe, seed=5), burst(recipe, seed=5))
        self.assertNotEqual(burst(recipe, seed=5), burst(recipe, seed=6))

    def test_list_has_the_script_header_and_the_asked_number_of_events(self):
        script = burst({"mix": ALL_KINDS}, count=100)
        self.assertTrue(script.startswith("type= raw events\ncount= 1\nspeed= 1.0\nstart data >>\n"))
        self.assertTrue(script.endswith("\n"))
        self.assertEqual(len(inputs(script)), 100)
        self.assertEqual(events.count_events(script), 100)
        self.assertEqual(burst({"mix": {"tap": 1}}, count=1).count("Tap("), 1)

    def test_mix_follows_the_recipe_weights(self):
        script = burst({"mix": {"tap": 50, "scroll": 50}}, count=1000)
        lines = inputs(script)
        self.assertEqual(len(lines), 1000)
        taps = sum(1 for l in lines if kind(l) == "Tap")
        drags = sum(1 for l in lines if kind(l) == "Drag")
        self.assertEqual(taps + drags, 1000)
        self.assertTrue(400 <= taps <= 600, taps)
        self.assertTrue(400 <= drags <= 600, drags)

    def test_a_recipe_with_no_weights_scrolls_and_presses_back(self):
        lines = inputs(burst({}, count=500))
        self.assertEqual({kind(l) for l in lines}, {"Drag", "DispatchPress"})
        self.assertGreater(sum(1 for l in lines if kind(l) == "Drag"), 400)

    def test_every_touch_stays_inside_the_safe_area(self):
        small = Area(100, 300, 700, 1500)
        for area in (AREA, small):
            for line in inputs(burst({"mix": ALL_KINDS}, count=600, area=area, seed=3)):
                if kind(line) in ("DispatchPress", "DispatchString"):
                    continue
                values = numbers(line)
                if kind(line) == "PressAndHold":
                    values = values[:2]
                elif kind(line) == "Drag":
                    values = values[:4]
                elif kind(line) == "PinchZoom":
                    values = values[:8]
                for x, y in zip(values[0::2], values[1::2]):
                    self.assertTrue(area.left <= x <= area.right and area.top <= y <= area.bottom, (line, area))

    def test_back_presses_are_list_entries_and_home_never_is(self):
        script = burst({"mix": ALL_KINDS}, count=300)
        self.assertIn("DispatchPress(KEYCODE_BACK)", body(script))
        self.assertNotIn("HOME", script)
        self.assertNotIn("KEYCODE_APP_SWITCH", script)

    def test_no_tap_list_holds_only_long_vertical_scrolls_through_the_middle_and_back(self):
        recipe = {"noTap": True, "mix": {"tap": 100, "pinch": 100, "text": 100, "scroll": 80, "back": 20}}
        lines = inputs(burst(recipe, count=300))
        middle = (AREA.left + AREA.right) // 2
        self.assertEqual({kind(l) for l in lines}, {"Drag", "DispatchPress"})
        for line in lines:
            if kind(line) == "DispatchPress":
                self.assertEqual(line, "DispatchPress(KEYCODE_BACK)")
                continue
            x1, y1, x2, y2, steps = numbers(line)
            self.assertEqual((x1, x2), (middle, middle))
            self.assertGreaterEqual(abs(y2 - y1), 0.4 * (AREA.bottom - AREA.top))
            self.assertGreaterEqual(steps, 5)

    def test_no_tap_default_weights_are_scroll_90_back_10(self):
        lines = inputs(burst({"noTap": True, "mix": {"tap": 100}}, count=1000))
        backs = sum(1 for l in lines if kind(l) == "DispatchPress")
        self.assertTrue(50 <= backs <= 150, backs)

    def test_every_drag_has_move_steps_so_it_is_never_a_tap(self):
        drags = [numbers(l) for l in inputs(burst({"mix": ALL_KINDS}, count=600)) if kind(l) == "Drag"]
        self.assertGreater(len(drags), 50)
        for x1, y1, x2, y2, steps in drags:
            self.assertGreaterEqual(steps, 5)
            self.assertNotEqual((x1, y1), (x2, y2))

    def test_scrolls_are_long_and_flings_short_and_fast(self):
        area_height, short_side = AREA.bottom - AREA.top, min(AREA.right - AREA.left, AREA.bottom - AREA.top)
        scrolls = [numbers(l) for l in inputs(burst({"mix": {"scroll": 1}}, count=100))]
        for x1, y1, x2, y2, steps in scrolls:
            self.assertEqual(x1, x2)
            self.assertEqual(steps, 20)
            self.assertGreaterEqual(abs(y2 - y1), 0.4 * area_height)
        for x1, y1, x2, y2, steps in (numbers(l) for l in inputs(burst({"mix": {"fling": 1}}, count=100))):
            self.assertEqual(steps, 5)
            self.assertGreaterEqual(max(abs(x2 - x1), abs(y2 - y1)), 0.1 * short_side)

    def test_typed_text_only_when_the_recipe_asks(self):
        self.assertNotIn("DispatchString", burst({"mix": {"tap": 1, "scroll": 1}}, count=300))
        texts = [l for l in inputs(burst({"mix": {"text": 1}}, count=100)) if kind(l) == "DispatchString"]
        self.assertEqual(len(texts), 100)
        for line in texts:
            typed = line[len("DispatchString(") : -1]
            self.assertRegex(typed, r"^[a-z0-9]{6,12}$")

    def test_markers_are_written_every_n_events(self):
        script = burst({"mix": {"tap": 1}, "markerEvery": 10}, count=25, marker="t3b2")
        lines = body(script)
        markers = [(i, l) for i, l in enumerate(lines) if kind(l) == "RunCmd"]
        self.assertEqual([l for _, l in markers], [f"RunCmd(log -t STRATA t3b2e{e})" for e in (1, 11, 21)])
        self.assertEqual([i for i, _ in markers], [0, 11, 22])
        self.assertEqual(len(inputs(script)), 25)
        self.assertRegex(events.make_burst(1, {}, AREA, 3, "t3b2").splitlines()[4], r"^RunCmd\(log -t STRATA t3b2e1\)$")

    def test_marker_tag_is_letters_and_digits_for_any_test_id_and_burst(self):
        from strata.events import make_burst as make
        for marker in ("t1b1", "t12b345", "t0b9"):
            script = make(3, {"mix": ALL_KINDS, "markerEvery": 3}, AREA, 40, marker)
            marks = [l for l in body(script) if kind(l) == "RunCmd"]
            self.assertGreater(len(marks), 5)
            for line in marks:
                tag = re.fullmatch(r"RunCmd\(log -t STRATA (\w+)\)", line).group(1)
                self.assertRegex(tag, r"^[A-Za-z0-9]+$")
                self.assertTrue(tag.startswith(marker + "e"), tag)

    def test_a_none_marker_spacing_means_the_default(self):
        script = burst({"mix": {"tap": 1}, "markerEvery": None}, count=25)
        self.assertEqual(sum(1 for l in body(script) if kind(l) == "RunCmd"), 3)

    def test_a_marker_never_falls_between_the_two_taps_of_a_double_tap(self):
        for every in (1, 2, 3, 4, 5, 7, 10):
            lines = body(burst({"mix": {"doubleTap": 1}, "markerEvery": every}, count=60, seed=every))
            for i, line in enumerate(lines):
                if kind(line) == "RunCmd" and 0 < i < len(lines) - 1:
                    self.assertNotEqual(lines[i - 1], lines[i + 1], (every, i))
            marks = [l for l in lines if kind(l) == "RunCmd"]
            self.assertGreater(len(marks), 0)
            self.assertEqual(len(inputs("\n".join(["type= raw events", "count= 1", "speed= 1.0", "start data >>"] + lines))), 60)

    def test_a_marker_is_numbered_with_the_first_event_of_the_group_it_precedes(self):
        lines = body(burst({"mix": {"doubleTap": 1}, "markerEvery": 5}, count=20, marker="m"))
        self.assertEqual(lines[0], "RunCmd(log -t STRATA me1)")
        numbers_seen = [int(re.search(r"e(\d+)\)", l).group(1)) for l in lines if kind(l) == "RunCmd"]
        self.assertEqual(numbers_seen[:3], [1, 5, 11])

    def test_default_marker_spacing_is_ten_events(self):
        script = burst({"mix": {"tap": 1}}, count=25, marker="t1b1")
        self.assertEqual(sum(1 for l in body(script) if kind(l) == "RunCmd"), 3)

    def test_double_tap_is_two_tap_lines_and_counts_two_events(self):
        lines = inputs(burst({"mix": {"doubleTap": 1}}, count=20))
        self.assertEqual(len(lines), 20)
        self.assertEqual({kind(l) for l in lines}, {"Tap"})
        self.assertEqual(len(inputs(burst({"mix": {"doubleTap": 1}}, count=3))), 3)

    def test_position_from_events_injected_uses_monkey_event_costs(self):
        self.assertEqual(events.count_events(PROBE), 3)
        self.assertEqual(position(PROBE, 36), 3)
        self.assertEqual(position(PROBE, 36), events.count_events(PROBE))
        self.assertEqual(position(PROBE, 8), 1)
        self.assertEqual(position(PROBE, 15), 1)
        self.assertEqual(position(PROBE, 16), 1)
        self.assertEqual(position(PROBE, 17), 2)
        self.assertEqual(position(PROBE, 30), 2)
        self.assertEqual(position(PROBE, 0), 0)
        self.assertEqual(position(PROBE, 500), 3)

    def test_position_counts_costs_of_every_kind_of_line(self):
        script = "type= raw events\ncount= 1\nspeed= 1.0\nstart data >>\nTap(1,1)\nPressAndHold(1,1,800)\nPinchZoom(1,1,2,2,3,3,4,4,10)\nDispatchString(abc123)\n"
        self.assertEqual([position(script, n) for n in (2, 3, 5, 6, 19, 20)], [1, 2, 2, 3, 3, 4])


class AreaTests(unittest.TestCase):
    def test_safe_area_from_the_recorded_insets(self):
        text = "Physical size: 1280x2772\n---strata---\n" + (RECORDED / "insets.txt").read_text(encoding="utf-8")
        area, note = parse_area(text, FACTS)
        self.assertEqual(area, Area(76, 221, 1203, 2550))  # the phone reports only the top: the fixed margins still hold
        self.assertEqual(note, "")

    def test_a_phone_that_reports_only_the_top_inset_still_keeps_swipes_off_the_bottom_and_side_edges(self):
        # Xiaomi 25080RABDG with gesture navigation (2026-12-19): only TOP insets are listed, and a swipe from y=2740
        # sent the phone home, so the rest of the burst landed on the launcher and Control Center.
        text = ("Physical size: 1280x2772\n---strata---\n"
                "InsetsSource id=1 type=statusBars frame=[0,0][1280,152] visible=true flags= sideHint=TOP\n"
                "InsetsSource id=2 type=mandatorySystemGestures frame=[0,0][1280,191] visible=true flags= sideHint=TOP\n")
        area, _ = parse_area(text, FACTS)
        self.assertLessEqual(area.bottom, 2772 - 2772 * 8 // 100)
        self.assertGreaterEqual(area.left, 1280 * 6 // 100)
        self.assertLessEqual(area.right, 1279 - 1280 * 6 // 100)
        self.assertEqual(area.top, 221)

    def test_rotated_screen_swaps_width_and_height(self):
        area, _ = parse_area((WRITTEN / "window-rotated.txt").read_text(encoding="utf-8"), FACTS)
        self.assertEqual(area, Area(166, 191, 2605, 1177))
        numeric, _ = parse_area("Physical size: 1000x2000\n---strata---\nmCurrentRotation=3\n  InsetsSource id=1 type=statusBars frame=[0,0][2000,50] visible=true flags= sideHint=TOP", FACTS)
        self.assertEqual(numeric, Area(120, 80, 1879, 919))

    def test_override_size_wins_and_facts_size_is_the_last_resort(self):
        override, _ = parse_area("Physical size: 1280x2772\nOverride size: 720x1560\n---strata---\n", FACTS)
        self.assertLess(override.right, 720)
        self.assertLess(override.bottom, 1560)
        from_facts, _ = parse_area("---strata---\n", DeviceFacts(serial="s", size="1080x2400"))
        self.assertLess(from_facts.right, 1080)
        self.assertGreater(from_facts.right, 1000)

    def test_insets_wider_than_the_fixed_margins_win_and_narrower_ones_do_not(self):
        text = (
            "Physical size: 1000x2000\n---strata---\n"
            "InsetsSource id=1 type=navigationBars frame=[0,1900][1000,2000] visible=true flags= sideHint=BOTTOM\n"
            "InsetsSource id=2 type=systemGestures frame=[0,0][40,2000] visible=true flags= sideHint=LEFT\n"
            "InsetsSource id=3 type=systemGestures frame=[960,0][1000,2000] visible=true flags= sideHint=RIGHT\n"
        )
        self.assertEqual(parse_area(text, FACTS)[0], Area(60, 160, 939, 1839))  # every inset is inside the margins
        wide = text.replace("[0,1900][1000,2000]", "[0,1700][1000,2000]").replace("[0,0][40,2000]", "[0,0][100,2000]")
        self.assertEqual(parse_area(wide, FACTS)[0], Area(100, 160, 939, 1699))

    def test_unreadable_insets_fall_back_to_fixed_margins_and_say_so(self):
        area, note = parse_area("Physical size: 1000x2000\n---strata---\nmCurrentRotation=ROTATION_0\n", FACTS)
        self.assertEqual(note, "edge zones not readable; fixed margins used")
        self.assertEqual(area, Area(60, 160, 939, 1839))

    def test_read_area_is_one_call(self):
        device = FakeDevice(answers={events.AREA_COMMAND: "Physical size: 1000x2000\n---strata---\n"})
        area, note = events.read_area(device, FACTS)
        self.assertEqual(device.log, [events.AREA_COMMAND])
        self.assertTrue(note)
        self.assertLess(area.right, 1000)


class StressorChoiceTests(unittest.TestCase):
    RECIPE = {"stressors": {"rotation": 0.5, "dark_mode": 0.5, "font_size": 0.5}}
    AVAILABLE = ["rotation", "dark_mode", "font_size"]

    def test_stressor_choice_follows_chance_seed_and_device(self):
        recipe = self.RECIPE
        never = {"stressors": {"rotation": 0}}
        always = {"stressors": {"rotation": 1}}
        for n in range(2, 40):
            self.assertIsNone(stressor_for(9, n, never, ["rotation"]))
            self.assertEqual(stressor_for(9, n, always, ["rotation"]), "rotation")
            self.assertIsNone(stressor_for(9, n, always, ["dark_mode"]))
        self.assertIsNone(stressor_for(9, 1, always, ["rotation"]))
        picks = [stressor_for(9, n, recipe, self.AVAILABLE) for n in range(2, 60)]
        self.assertEqual(picks, [stressor_for(9, n, recipe, self.AVAILABLE) for n in range(2, 60)])
        self.assertTrue(set(picks) <= set(self.AVAILABLE) | {None})
        self.assertGreater(len(set(picks)), 2)
        other = [stressor_for(10, n, recipe, self.AVAILABLE) for n in range(2, 60)]
        self.assertNotEqual(picks, other)
        without = [stressor_for(9, n, recipe, ["dark_mode"]) for n in range(2, 60)]
        self.assertTrue(set(without) <= {"dark_mode", None})

    def test_each_order_applies_the_listed_stressors_in_turn(self):
        recipe = {"stressorOrder": "each", "stressors": {"font_size": 1, "rotation": 1, "dark_mode": 1}}
        available = ["rotation", "font_size"]
        self.assertIsNone(stressor_for(1, 1, recipe, available))
        self.assertEqual([stressor_for(1, n, recipe, available) for n in (2, 3)], ["font_size", "rotation"])
        self.assertIsNone(stressor_for(1, 4, recipe, available))

    def test_each_order_skips_stressors_without_a_chance(self):
        recipe = {"stressorOrder": "each", "stressors": {
            "font_size": 0, "rotation": 0.5, "dark_mode": True, "offline": "high", "locale": None,
            "animation": 1, "theme": -1}}
        available = ["font_size", "rotation", "dark_mode", "offline", "locale", "animation", "theme"]
        self.assertEqual([stressor_for(1, n, recipe, available) for n in (2, 3)], ["rotation", "animation"])
        self.assertIsNone(stressor_for(1, 4, recipe, available))
        self.assertIsNone(stressor_for(1, 2, {"stressorOrder": "each", "stressors": {"rotation": 0}}, available))

    def test_values_rng_is_seeded_from_test_seed_and_burst(self):
        first = [values_rng(5, 2).random() for _ in range(2)]
        self.assertEqual(first[0], first[1])
        self.assertNotEqual(values_rng(5, 2).random(), values_rng(5, 3).random())


OLD_BURST = (
    events.HEADER + "RunCmd(log -t STRATA o1)\nTap(10,20)\nUserWait(300)\nDispatchPress(KEYCODE_BACK)\nUserWait(600)\n"
    "Drag(1,2,3,4,12)\nRunCmd(log -t STRATA o2)\nTap(5,6)\nDispatchPress(KEYCODE_BACK)\nRunCmd(log -t STRATA o3)\n"
)


class SplitStepsTest(unittest.TestCase):
    def test_a_step_ends_after_each_back(self):
        script = events.HEADER + "Tap(1,2)\nDispatchPress(KEYCODE_BACK)\nDrag(1,2,3,4,12)\nDispatchPress(KEYCODE_BACK)\n"
        steps = split_steps(script)
        self.assertEqual([body(s) for s in steps],
                         [["Tap(1,2)", "DispatchPress(KEYCODE_BACK)"], ["Drag(1,2,3,4,12)", "DispatchPress(KEYCODE_BACK)"]])
        for step in steps:
            self.assertTrue(step.startswith(events.HEADER))

    def test_a_step_holds_at_most_twenty_input_events(self):
        lines = []
        for i in range(45):
            if i in (3, 20):
                lines += ["RunCmd(log -t STRATA m%d)" % i, "UserWait(300)"]
            lines.append("Drag(1,2,3,4,12)")
        steps = split_steps(events.HEADER + "".join(l + "\n" for l in lines))
        self.assertEqual([events.count_events(s) for s in steps], [20, 20, 5])
        self.assertIn("RunCmd(log -t STRATA m3)", body(steps[0]))
        # a marker and a wait before the 21st event stay with it, at the start of the next step
        self.assertEqual(body(steps[1])[:3], ["RunCmd(log -t STRATA m20)", "UserWait(300)", "Drag(1,2,3,4,12)"])

    def test_a_double_tap_is_never_cut(self):
        lines = ["Drag(1,2,3,4,12)"] * 19 + ["Tap(5,6)", "Tap(5,6)", "Drag(1,2,3,4,12)"]
        script = events.HEADER + "".join(l + "\n" for l in lines)
        steps = split_steps(script)
        self.assertEqual([events.count_events(s) for s in steps], [19, 3])
        self.assertEqual([l for s in steps for l in body(s)], body(script))

    def test_generated_double_taps_are_never_cut(self):
        for lead in ("", "Tap(9,9)\nDispatchPress(KEYCODE_BACK)\n"):
            script = burst({"mix": {"doubleTap": 1}}, count=100, seed=4)
            script = events.HEADER + lead + script[len(events.HEADER):]
            steps = split_steps(script)
            self.assertEqual([l for s in steps for l in body(s)], body(script))
            for step in steps:
                self.assertLessEqual(events.count_events(step), 20)
            # no pair straddles two steps: a step's first input line never repeats the previous step's last
            for before, after in zip(steps, steps[1:]):
                last = [l for l in body(before) if kind(l) != "RunCmd"][-1]
                first = [l for l in body(after) if kind(l) != "RunCmd"][0]
                self.assertFalse(last.startswith("Tap(") and last == first)

    def test_the_steps_join_back_into_the_burst(self):
        sweep = burst({"mix": ALL_KINDS}, count=100, seed=3)
        for script in (sweep, OLD_BURST):
            steps = split_steps(script)
            self.assertGreater(len(steps), 1)
            joined = [line for step in steps for line in body(step)]
            self.assertEqual(joined, body(script))

    def test_count_and_position_add_up_over_the_steps(self):
        for script in (burst({"mix": ALL_KINDS}, count=100, seed=3), OLD_BURST):
            steps = split_steps(script)
            self.assertEqual(sum(events.count_events(s) for s in steps), events.count_events(script))
            self.assertEqual(sum(position(s, 10 ** 6) for s in steps), position(script, 10 ** 6))


class AimedStepTest(unittest.TestCase):
    """T-005 step 2b (D4, G5, D6): a burst made step by step, its tap points taken from a list of targets."""

    AREA = Area(64, 192, 1015, 2207)
    MIX = {"tap": 20, "doubleTap": 15, "longPress": 15, "scroll": 20, "fling": 10, "pinch": 5, "back": 10, "text": 5}
    CENTRES = [(100, 300), (540, 800), (900, 1500), (300, 2000)]

    def targets(self):
        return [types.SimpleNamespace(centre=c) for c in self.CENTRES]

    def make(self, count=120, seed=5):
        return events.AimedBurst(seed, {"mix": self.MIX}, self.AREA, count, "t1b1")

    def steps(self, aimed, targets):
        out, left = [], 0
        while True:
            plan = aimed.plan()
            if not plan:
                return out, left
            text, lost = aimed.build(plan, targets)
            out.append(text)
            left += lost

    def test_tap_points_are_target_centres(self):
        aimed = self.make()
        out, left = self.steps(aimed, self.targets())
        self.assertEqual(left, 0)
        lines = [l for step in out for l in body(step) if kind(l) != "RunCmd"]
        kinds = {kind(l) for l in lines}
        self.assertTrue({"Tap", "PressAndHold", "Drag", "PinchZoom", "DispatchString", "DispatchPress"} <= kinds, kinds)
        for line in lines:
            if kind(line) in ("Tap", "PressAndHold"):
                self.assertIn(tuple(numbers(line)[:2]), self.CENTRES, line)
        doubles = events.AimedBurst(3, {"mix": {"doubleTap": 1}}, self.AREA, 30, "m")
        taps = [l for step in self.steps(doubles, self.targets())[0] for l in body(step) if kind(l) == "Tap"]
        self.assertEqual(len(taps), 30)
        self.assertEqual(taps[0::2], taps[1::2])  # both taps of a double tap at one centre
        self.assertEqual(sum(events.count_events(s) for s in out), 120)

    def test_other_kinds_are_as_a_random_burst_draws_them(self):
        aimed = self.make()
        out, _ = self.steps(aimed, self.targets())
        for line in (l for step in out for l in body(step)):
            if kind(line) == "Drag":
                x1, y1, x2, y2, _ = numbers(line)
                self.assertTrue(self.AREA.left <= x1 <= self.AREA.right and self.AREA.top <= min(y1, y2) and max(y1, y2) <= self.AREA.bottom, line)

    def test_no_targets_leaves_the_taps_out(self):
        for empty in ([], None):
            with self.subTest(empty=empty):
                aimed = self.make()
                out, left = self.steps(aimed, empty)
                lines = [l for step in out for l in body(step)]
                self.assertFalse([l for l in lines if kind(l) in ("Tap", "PressAndHold")])
                self.assertGreater(left, 0)
                self.assertEqual(left + sum(events.count_events(s) for s in out), 120)  # a left-out tap still spends its place
                self.assertTrue([l for l in lines if kind(l) == "Drag"])

    def test_holds_tap_says_whether_a_step_needs_targets(self):
        aimed = events.AimedBurst(1, {"mix": {"scroll": 50, "back": 50}}, self.AREA, 60, "m")
        plans = []
        while True:
            plan = aimed.plan()
            if not plan:
                break
            plans.append(plan)
            aimed.build(plan, None)
        self.assertTrue(plans)
        self.assertFalse(any(events.holds_tap(p) for p in plans))
        self.assertTrue(events.holds_tap(events.AimedBurst(1, {"mix": {"tap": 1}}, self.AREA, 5, "m").plan()))

    def test_aimed_steps_join_into_a_burst_that_splits_the_same_way(self):
        for seed in range(8):
            with self.subTest(seed=seed):
                aimed = self.make(count=130, seed=seed)
                out, _ = self.steps(aimed, self.targets())
                joined = events.HEADER + "".join(body_text(step) for step in out)
                self.assertEqual(aimed.text, joined)
                self.assertEqual(split_steps(joined), out)
                self.assertGreater(len(out), 2)

    def test_nothing_moves_the_page_between_the_look_and_a_tap(self):
        """A step looks at the screen before it begins: a scroll, a pinch or typed text before a tap in it would move its target away."""
        for seed in range(20):
            for cap in (None, 1, 3):
                aimed = events.AimedBurst(seed, {"mix": self.MIX, "tapsPerStep": cap} if cap else {"mix": self.MIX}, self.AREA, 100, "t1b1")
                out, _ = self.steps(aimed, self.targets())
                with self.subTest(seed=seed, cap=cap):
                    for step in out:
                        kinds = [kind(l) in ("Tap", "PressAndHold") for l in body(step) if kind(l) != "RunCmd"]
                        self.assertEqual(kinds, sorted(kinds, reverse=True), step)  # taps first, then what moves
                    self.assertEqual(sum(events.count_events(s) for s in out), 100)
                    self.assertEqual(split_steps(aimed.text), out)

    def test_the_same_seed_and_targets_give_the_same_burst(self):
        first, second = self.make(), self.make()
        self.steps(first, self.targets())
        self.steps(second, self.targets())
        self.assertEqual(first.text, second.text)
        third = self.make(seed=6)
        self.steps(third, self.targets())
        self.assertNotEqual(first.text, third.text)

    def test_a_step_holds_at_most_twenty_events_and_ends_after_a_back(self):
        aimed = self.make(count=200)
        out, _ = self.steps(aimed, self.targets())
        for step in out:
            self.assertLessEqual(events.count_events(step), 20)
            inputs_ = inputs(step)
            self.assertNotIn(events.BACK_LINE, inputs_[:-1])


class TapCapTest(unittest.TestCase):
    """T-006 step 1b (D19): `tapsPerStep` ends an aimed step after that many tap groups, with a step mark."""

    AREA = Area(64, 192, 1015, 2207)
    MIX = {"tap": 20, "doubleTap": 15, "longPress": 15, "scroll": 20, "fling": 10, "pinch": 5, "back": 10, "text": 5}
    TARGETS = [types.SimpleNamespace(centre=c) for c in ((100, 300), (540, 800), (900, 1500))]

    def make(self, cap=1, count=130, seed=2, mix=None):
        recipe = {"mix": mix or self.MIX, "tapsPerStep": cap}
        return events.AimedBurst(seed, recipe, self.AREA, count, "t1b1")

    def run_steps(self, aimed):
        out = []
        while True:
            plan = aimed.plan()
            if not plan:
                return out
            out.append(aimed.build(plan, self.TARGETS)[0])

    def taps(self, step):
        """Tap lines of a step (a double tap is two) and presses."""
        return [l for l in body(step) if kind(l) in ("Tap", "PressAndHold")]

    def plain(self, step):
        return [kind(l) for l in body(step) if not l.startswith("RunCmd(log -t STRATA t1b1") and not l.startswith("RunCmd(log -t STRATA m")]

    def test_an_aimed_step_ends_after_its_tap_cap(self):
        out = self.run_steps(self.make(cap=1))
        self.assertGreater(len(out), 5)
        capped = 0
        for step in out:
            lines = body(step)
            self.assertLessEqual(len(self.taps(step)), 2)  # one group: a tap, a press or a double tap
            if self.taps(step):
                capped += 1
                self.assertEqual(lines[-1], events.STEP_MARK)
        self.assertGreater(capped, 3)
        doubles = self.run_steps(self.make(cap=1, mix={"doubleTap": 1}, count=20))
        self.assertEqual(len(doubles), 10)
        for step in doubles:
            self.assertEqual(self.plain(step), ["Tap", "Tap", "RunCmd"])
        three = self.run_steps(self.make(cap=3, mix={"tap": 1}, count=9))
        self.assertEqual([events.count_events(s) for s in three], [3, 3, 3])
        self.assertTrue(all(body(s)[-1] == events.STEP_MARK for s in three))

    def test_split_steps_ends_a_step_after_the_mark(self):
        script = events.HEADER + "".join(l + "\n" for l in (
            "Tap(1,2)", events.STEP_MARK, "Tap(3,4)", "RunCmd(log -t STRATA m1)", "Tap(5,6)", events.STEP_MARK, "Tap(7,8)"))
        steps = split_steps(script)
        self.assertEqual([events.count_events(s) for s in steps], [1, 2, 1])
        self.assertEqual(body(steps[0])[-1], events.STEP_MARK)
        self.assertEqual("".join(body_text(s) for s in steps), body_text(script))
        # a burst without marks splits as before
        plain = make_burst(3, {"mix": self.MIX}, self.AREA, 120, "m")
        self.assertNotIn(events.STEP_MARK, plain)
        self.assertEqual("".join(body_text(s) for s in split_steps(plain)), body_text(plain))

    def test_capped_aimed_steps_join_into_a_burst_that_splits_the_same_way(self):
        tap_only, doubles = {"tap": 1}, {"tap": 1, "doubleTap": 1, "scroll": 1}
        for seed in range(8):
            for cap, mix in ((1, None), (2, None), (20, tap_only), (10, doubles)):
                with self.subTest(seed=seed, cap=cap, mix=mix):
                    aimed = self.make(cap=cap, count=130, seed=seed, mix=mix)
                    out = self.run_steps(aimed)
                    joined = events.HEADER + "".join(body_text(step) for step in out)
                    self.assertEqual(aimed.text, joined)
                    self.assertEqual(split_steps(joined), out)

    def test_the_mark_is_not_input(self):
        script = events.HEADER + "Tap(1,2)\n" + events.STEP_MARK + "\nTap(3,4)\n"
        self.assertEqual(events.count_events(script), 2)
        self.assertEqual(events.position(script, 2), 1)
        self.assertEqual(events.position(script, 3), 1)
        self.assertEqual(events.position(script, 4), 2)


if __name__ == "__main__":
    unittest.main()
