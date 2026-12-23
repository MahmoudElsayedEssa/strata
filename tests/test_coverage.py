import json
import tempfile
import unittest
from pathlib import Path

from strata import coverage, elements
from strata.coverage import Coverage

PACKAGE, HOME = "com.example.app", "com.example.app.HomeActivity"


def tree(*names, ids=()):
    """The elements of a screen with one button per name, from top to bottom; a tuple is a box around two texts."""
    nodes = []
    for i, name in enumerate(names):
        place = 'bounds="[0,%d][1000,%d]"' % (i * 100, i * 100 + 90)
        rid = ids[i] if i < len(ids) else ""
        if isinstance(name, tuple):
            inside = "".join('<node text="%s" clickable="false" %s/>' % (text, place) for text in name)
            nodes.append('<node text="" resource-id="%s" clickable="true" %s>%s</node>' % (rid, place, inside))
        else:
            nodes.append('<node text="%s" resource-id="%s" clickable="true" %s/>' % (name, rid, place))
    return elements.parse('<hierarchy><node text="" clickable="false" bounds="[0,0][1000,2000]">%s</node></hierarchy>' % "".join(nodes))


class CoverageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def new(self, **options):
        return Coverage(self.root, PACKAGE, **options)

    def step(self, seen, *names, sent=True, **options):
        """The label of the button chosen on a screen with these buttons, or "scroll"."""
        items = tree(*names, **options)
        pick = seen.choose(HOME, items, [item for item in items if item.clickable])
        if pick and sent:
            seen.tapped(HOME, pick)
        return pick.label if pick else "scroll"

    def test_each_button_once_from_the_top_then_the_screen_is_scrolled_on(self):
        seen = self.new()
        self.assertEqual([self.step(seen, "A", "B") for _ in range(3)], ["A", "B", "scroll"])
        self.assertEqual([self.step(seen, "B", "C") for _ in range(2)], ["C", "scroll"])  # it moved: only C is new
        self.assertFalse(seen.complete(HOME))
        self.assertTrue(seen.down(HOME))
        self.assertEqual(self.step(seen, "B", "C"), "B")  # it did not move: the end, and a second round begins, upwards
        self.assertTrue(seen.complete(HOME))
        self.assertFalse(seen.down(HOME))
        self.assertEqual(seen.summary(HOME), {"seen": 3, "tapped": 3, "firstTime": 3, "complete": True})

    def test_a_screen_with_nothing_to_tap_comes_to_an_end_too(self):
        seen = self.new()
        self.assertEqual([self.step(seen) for _ in range(2)], ["scroll", "scroll"])
        self.assertTrue(seen.complete(HOME))
        self.assertEqual(seen.summary(HOME)["seen"], 0)

    def test_a_tap_that_was_not_sent_is_chosen_again(self):
        seen = self.new()
        self.assertEqual(self.step(seen, "A", "B", sent=False), "A")
        self.assertEqual(self.step(seen, "A", "B"), "A")
        self.assertEqual(seen.summary(HOME)["tapped"], 1)

    def test_what_earlier_runs_never_tapped_comes_first(self):
        first = self.new()
        self.step(first, "A", "B", "C")
        self.step(first, "A", "B", "C")
        first.save()
        second = self.new()
        self.assertEqual([self.step(second, "A", "B", "C") for _ in range(3)], ["C", "A", "B"])
        self.assertEqual(second.summary(HOME)["firstTime"], 1)

    def test_a_figure_that_changes_leaves_the_button_the_same_one(self):
        first = self.new()
        self.step(first, "Balance 120.50", "Offers")
        first.save()
        self.assertEqual(self.step(self.new(), "Balance 80.00", "Offers"), "Offers")

    def test_a_row_is_known_by_the_texts_in_it_and_equal_buttons_by_their_order(self):
        seen = self.new()
        rows = (("Bundle A", "20 GB"), ("Bundle B", "20 GB"), "Buy more", "Buy more")
        self.assertEqual([self.step(seen, *rows) for _ in range(5)], ["Bundle A 20 GB", "Bundle B 20 GB", "Buy more", "Buy more", "scroll"])

    def test_the_file_holds_no_text_of_the_screen_and_only_its_owner_can_read_it(self):
        seen = self.new()
        self.step(seen, "Salem Ahmed", ids=["com.example.app:id/owner"])
        seen.save()
        text = (self.root / coverage.FILE).read_text()
        for word in ("Salem", "Ahmed", "owner"):
            self.assertNotIn(word, text)
        self.assertEqual((self.root / coverage.FILE).stat().st_mode & 0o077, 0)

    def test_a_label_for_the_report_is_redacted_short_and_never_empty(self):
        self.assertNotIn("01012345678", self.step(self.new(), "Call 01012345678"))
        self.assertEqual(self.step(self.new(patterns=("Salem",)), "Hi Salem").count("Salem"), 0)
        self.assertEqual(len(self.step(self.new(), "x " * 100)), coverage.LABEL_MAX)
        self.assertEqual(self.step(self.new(), ""), "a button without a text")

    def test_two_runs_at_one_time_lose_nothing(self):
        one, two = self.new(), self.new()
        self.step(one, "A", "B")
        self.step(two, "A", "B")
        one.save()
        two.save()
        known = json.loads((self.root / coverage.FILE).read_text())["apps"][PACKAGE][HOME]
        self.assertEqual(list(known.values()), [2])

    def test_a_test_without_a_tap_writes_nothing(self):
        seen = self.new()
        self.step(seen)
        seen.save()
        self.assertFalse((self.root / coverage.FILE).exists())

    def test_the_file_does_not_grow_for_ever_and_keeps_the_newest(self):
        limit, coverage.MAX_BUTTONS = coverage.MAX_BUTTONS, 2
        self.addCleanup(setattr, coverage, "MAX_BUTTONS", limit)
        for name in ("A", "B", "C"):
            seen = self.new()
            self.step(seen, name)
            seen.save()
        self.assertEqual([self.step(self.new(), name, "never tapped") for name in ("A", "B", "C")], ["A", "never tapped", "never tapped"])

    def test_a_damaged_file_counts_as_nothing_and_is_replaced(self):
        for text in ("", "[]", "{", '{"apps": 3}', '{"apps": {"com.example.app": []}}', '{"apps": {"com.example.app": {"x": {"k": "many", "l": true, "m": -1}}}}',
                     "[" * 100000):
            with self.subTest(text[:40]):
                (self.root / coverage.FILE).write_text(text)
                seen = self.new()
                self.assertEqual(self.step(seen, "A"), "A")
                seen.save()
                self.assertEqual(self.step(self.new(), "A", "B"), "B")


if __name__ == "__main__":
    unittest.main()
