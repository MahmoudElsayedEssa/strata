import os
import unittest

from strata import elements, events

SCREENS = os.path.join(os.path.dirname(__file__), "fixtures", "device", "written", "screens")


def _load(name):
    with open(os.path.join(SCREENS, name), encoding="utf-8") as handle:
        return handle.read()


AREA = events.Area(20, 100, 1060, 2300)


def _texts(found):
    return [item.text for item in found]


class ParseTest(unittest.TestCase):
    def test_reads_bounds_text_id_and_clickable(self):
        found = elements.parse(_load("ui-dump-card-list.xml"))
        by_id = {item.resource_id: item for item in found}
        row = by_id["com.etisalat:id/card_row"]
        self.assertEqual(row.bounds, (40, 260, 1040, 460))
        self.assertEqual(row.text, "بطاقة 1")
        self.assertTrue(row.clickable)
        self.assertEqual(row.centre, (540, 360))
        self.assertFalse(by_id["AdminTool.CardList"].clickable)
        self.assertEqual(by_id["AdminTool.Title"].text, "بطاقاتي")

    def test_a_broken_dump_gives_no_elements(self):
        whole = _load("ui-dump-card-list.xml")
        self.assertEqual(elements.parse(whole[:len(whole) // 2]), [])
        self.assertEqual(elements.parse(""), [])
        self.assertEqual(elements.parse(None), [])


class TargetsTest(unittest.TestCase):
    def setUp(self):
        self.dump = _load("ui-dump-pay.xml")

    def test_only_clickable_elements_inside_the_area(self):
        found = elements.targets(elements.parse(_load("ui-dump-card-list.xml")), AREA)
        self.assertEqual([item.resource_id for item in found], ["com.etisalat:id/card_row"])
        outside = elements.targets(elements.parse(_load("ui-dump-card-list.xml")),
                                   events.Area(20, 1000, 1060, 2300))
        self.assertEqual(outside, [])
        found = elements.targets(elements.parse(self.dump), AREA)
        self.assertNotIn("Offside", _texts(found))

    def test_english_skip_texts_are_left_out(self):
        found = _texts(elements.targets(elements.parse(self.dump), AREA))
        for text in ("Pay now", "CONFIRM", "Buy bundle", "Subscribe"):
            self.assertNotIn(text, found)
        self.assertIn("Details", found)

    def test_arabic_skip_texts_are_left_out(self):
        found = _texts(elements.targets(elements.parse(self.dump), AREA))
        for text in ("ادفع الآن", "تأكيد", "إِشْتَرِك"):
            self.assertNotIn(text, found)

    def test_a_skip_text_on_a_child_or_parent_leaves_the_element_out(self):
        found = elements.targets(elements.parse(self.dump), AREA)
        self.assertNotIn("com.example.app:id/row", [item.resource_id for item in found])
        xml = ('<hierarchy><node text="Checkout" clickable="false" bounds="[0,0][1000,1000]">'
               '<node text="Item" clickable="true" bounds="[10,200][900,400]"/></node></hierarchy>')
        self.assertEqual(elements.targets(elements.parse(xml), AREA), [])

    def test_content_desc_counts_as_text(self):
        xml = ('<hierarchy><node text="" content-desc="Purchase" clickable="true" '
               'bounds="[10,200][900,400]"/></hierarchy>')
        self.assertEqual(elements.targets(elements.parse(xml), AREA), [])

    def test_profile_blocked_ids_and_texts_are_left_out(self):
        parsed = elements.parse(self.dump)
        found = elements.targets(parsed, AREA)
        self.assertIn("Details", _texts(found))
        for blocked in ("btn_details", "com.example.app:id/btn_details", "other:id/btn_details"):
            found = elements.targets(parsed, AREA, blocked_ids=[blocked])
            self.assertNotIn("Details", _texts(found), blocked)
        found = elements.targets(parsed, AREA, blocked_texts=["detAILS"])
        self.assertNotIn("Details", _texts(found))
        found = elements.targets(parsed, AREA, blocked_texts=["Det"], blocked_ids=["nothing"])
        self.assertNotIn("Details", _texts(found))

    def test_targets_are_in_a_fixed_order(self):
        xml = ('<hierarchy>'
               '<node text="b" clickable="true" bounds="[10,600][900,700]"/>'
               '<node text="a" clickable="true" bounds="[10,200][900,300]"/>'
               '<node text="c" clickable="true" bounds="[10,200][500,300]"/>'
               '</hierarchy>')
        first = _texts(elements.targets(elements.parse(xml), AREA))
        again = _texts(elements.targets(elements.parse(xml), AREA))
        self.assertEqual(first, again)
        self.assertEqual(first, ["a", "c", "b"])


class EmptyBoundsTest(unittest.TestCase):
    def test_an_element_without_size_is_not_a_target(self):
        xml = ('<hierarchy><node text="Gone" clickable="true" bounds="[500,500][500,500]"/>'
               '<node text="Nobounds" clickable="true"/></hierarchy>')
        self.assertEqual(elements.targets(elements.parse(xml), AREA), [])


class FoldTest(unittest.TestCase):
    def test_folding(self):
        self.assertEqual(elements.fold("إِشْتَرِك"), elements.fold("اشترك"))
        self.assertEqual(elements.fold("PAY"), "pay")


if __name__ == "__main__":
    unittest.main()
