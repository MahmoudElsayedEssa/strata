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
        self.assertEqual(found, ["Details"])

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


class CoverTest(unittest.TestCase):
    def test_a_centre_covered_by_a_skip_element_is_left_out(self):
        xml = ('<hierarchy><node text="" clickable="false" bounds="[0,0][1080,2400]">'
               '<node text="Bundle 10GB" clickable="true" bounds="[0,1900][1080,2200]"/>'
               '<node text="Buy now" clickable="false" bounds="[0,2000][1080,2200]"/>'
               '<node text="Other" clickable="true" bounds="[0,300][1080,500]"/>'
               '</node></hierarchy>')
        self.assertEqual(_texts(elements.targets(elements.parse(xml), AREA)), ["Other"])

    def test_a_clickable_bar_with_a_skip_child_covers_the_whole_bar(self):
        xml = ('<hierarchy><node text="" clickable="false" bounds="[0,0][1080,2400]">'
               '<node text="Bundle 10GB" clickable="true" bounds="[0,1900][1080,2200]"/>'
               '<node text="" clickable="true" bounds="[0,2000][1080,2200]">'
               '<node text="Buy now" clickable="false" bounds="[400,2080][700,2140]"/></node>'
               '<node text="Other" clickable="true" bounds="[0,300][1080,500]"/>'
               '</node></hierarchy>')
        self.assertEqual(_texts(elements.targets(elements.parse(xml), AREA)), ["Other"])

    def test_a_grid_of_tiles_only_loses_the_skip_tile(self):
        tiles = "".join(
            '<node text="" clickable="true" bounds="[%d,300][%d,500]">'
            '<node text="%s" clickable="false" bounds="[%d,350][%d,450]"/></node>'
            % (left, left + 300, label, left + 20, left + 280)
            for left, label in ((20, "Usage"), (360, "Recharge"), (700, "Settings")))
        xml = '<hierarchy><node text="" clickable="false" bounds="[0,0][1080,2400]">%s</node></hierarchy>' % tiles
        found = elements.targets(elements.parse(xml), AREA)
        self.assertEqual(len(found), 2)
        self.assertEqual([item.centre[0] for item in found], [170, 850])

    def test_the_sibling_rule_only_looks_at_plain_labels_and_unlabelled_targets(self):
        xml = ('<hierarchy><node text="" clickable="false" bounds="[0,0][1080,2400]">'
               '<node text="" clickable="false" bounds="[0,300][1080,500]">'
               '<node text="" clickable="true" bounds="[0,300][200,500]"/>'
               '<node text="Pay" clickable="true" bounds="[300,300][900,500]"/></node>'
               '<node text="" clickable="false" bounds="[0,600][1080,800]">'
               '<node text="" clickable="true" bounds="[0,600][200,800]">'
               '<node text="Info" clickable="false" bounds="[0,600][200,800]"/></node>'
               '<node text="Pay" clickable="false" bounds="[300,600][900,800]"/></node>'
               '</node></hierarchy>')
        found = elements.targets(elements.parse(xml), AREA)
        self.assertEqual([item.bounds[1] for item in found], [300, 600])

    def test_top_up_with_a_hyphen_or_underscore(self):
        for word in ("Top-up", "top_up"):
            xml = ('<hierarchy><node text="%s" clickable="true" bounds="[10,200][900,400]"/></hierarchy>' % word)
            self.assertEqual(elements.targets(elements.parse(xml), AREA), [], word)

    def test_an_icon_beside_a_skip_label_is_left_out(self):
        xml = ('<hierarchy><node text="" clickable="false" bounds="[0,0][1080,2400]">'
               '<node text="" clickable="true" bounds="[0,300][200,500]"/>'
               '<node text="" clickable="false" bounds="[300,300][900,500]">'
               '<node text="Pay" clickable="false" bounds="[300,300][900,500]"/></node>'
               '<node text="Info" clickable="true" bounds="[0,600][1080,800]"/>'
               '</node></hierarchy>')
        found = elements.targets(elements.parse(xml), AREA)
        self.assertEqual([item.text for item in found], ["Info"])

    def test_edges_of_the_area(self):
        xml = ('<hierarchy><node text="L" clickable="true" bounds="[0,300][30,500]"/>'
               '<node text="R" clickable="true" bounds="[1050,300][1079,500]"/>'
               '<node text="M" clickable="true" bounds="[100,300][900,500]"/></hierarchy>')
        self.assertEqual(_texts(elements.targets(elements.parse(xml), AREA)), ["M"])

    def test_more_money_words_in_both_languages(self):
        for word in ("Recharge", "Top up", "RENEW", "Activate", "سداد", "اشحن", "تجديد", "تفعيل", "شحن"):
            xml = ('<hierarchy><node text="%s" clickable="true" bounds="[10,200][900,400]"/></hierarchy>' % word)
            self.assertEqual(elements.targets(elements.parse(xml), AREA), [], word)

    def test_a_very_deep_dump_does_not_raise(self):
        xml = "<hierarchy>" + '<node text="" clickable="true" bounds="[0,0][10,10]">' * 5000 \
              + "</node>" * 5000 + "</hierarchy>"
        found = elements.parse(xml)
        self.assertIsInstance(found, list)
        elements.targets(found, AREA)


class LandsOnSkipTest(unittest.TestCase):
    """T-005 step 2c: the point of a recorded tap against the same rules `targets` holds to."""

    def setUp(self):
        self.items = elements.parse(_load("ui-dump-pay.xml"))

    def test_taps_on_skip_elements_are_found(self):
        for x, y in ((500, 250), (500, 400), (500, 540), (500, 680), (500, 960), (500, 1100), (500, 1240), (500, 1380), (100, 1380)):
            with self.subTest((x, y)):
                self.assertTrue(elements.lands_on_skip(self.items, x, y))

    def test_taps_elsewhere_are_not(self):
        for x, y in ((500, 820), (500, 2390), (500, 1700), (5, 5)):  # Details, Offside, empty space, outside every control
            with self.subTest((x, y)):
                self.assertFalse(elements.lands_on_skip(self.items, x, y))

    def test_the_screens_own_blocked_texts_and_ids_count(self):
        self.assertFalse(elements.lands_on_skip(self.items, 500, 820))
        self.assertTrue(elements.lands_on_skip(self.items, 500, 820, ["details"]))
        self.assertTrue(elements.lands_on_skip(self.items, 500, 820, (), ["btn_details"]))

    def test_a_tap_on_a_label_that_is_not_clickable_is_found(self):
        xml = ("<hierarchy><node text='' resource-id='' clickable='false' bounds='[0,0][1080,2400]'>"
               "<node text='Pay' resource-id='' clickable='false' bounds='[100,100][500,200]'/></node></hierarchy>")
        items = elements.parse(xml)
        self.assertTrue(elements.lands_on_skip(items, 300, 150))
        self.assertFalse(elements.lands_on_skip(items, 800, 150))

    def test_a_dump_with_nothing_to_skip_hits_nothing(self):
        self.assertFalse(elements.lands_on_skip(elements.parse(_load("ui-dump-card-list.xml")), 540, 360))
        self.assertFalse(elements.lands_on_skip([], 1, 1))


class EmptyBoundsTest(unittest.TestCase):
    def test_an_element_without_size_is_not_a_target(self):
        xml = ('<hierarchy><node text="Gone" clickable="true" bounds="[500,500][500,500]"/>'
               '<node text="Nobounds" clickable="true"/></hierarchy>')
        self.assertEqual(elements.targets(elements.parse(xml), AREA), [])


class AccountWordsTest(unittest.TestCase):
    def test_account_changing_words_are_left_out(self):
        found = elements.targets(elements.parse(_load("ui-dump-account.xml")), AREA)
        self.assertEqual(_texts(found), ["Details"])


def _card(children, top=200, bottom=1700, extra=""):
    return ('<hierarchy><node text="" clickable="false" bounds="[0,0][1080,2400]">'
            '<node text="" clickable="true" bounds="[20,%d][1060,%d]">%s</node>%s</node></hierarchy>'
            % (top, bottom, children, extra))


def _label(text, left, top, width=200, height=80):
    return '<node text="%s" clickable="false" bounds="[%d,%d][%d,%d]"/>' % (text, left, top, left + width, top + height)


class InnerPointsTest(unittest.TestCase):
    def test_a_big_clickable_container_offers_its_labelled_children(self):
        found = elements.targets(elements.parse(_load("ui-dump-big-card.xml")), AREA)
        self.assertEqual([item.resource_id for item in found],
                         ["com.etisalat:id/usage_card", "com.etisalat:id/lbl0", "com.etisalat:id/lbl1",
                          "com.etisalat:id/lbl2", "com.etisalat:id/lbl3"])
        self.assertEqual([item.centre for item in found],
                         [(540, 950), (280, 350), (780, 350), (280, 650), (780, 650)])
        self.assertEqual([item.inner for item in found], [False, True, True, True, True])

    def test_a_small_clickable_offers_only_its_centre(self):
        xml = ('<hierarchy><node text="" clickable="true" bounds="[100,300][600,500]">%s</node></hierarchy>'
               % _label("Label", 120, 320))
        self.assertEqual(len(elements.targets(elements.parse(xml), AREA)), 1)

    def test_a_container_with_a_skip_text_inside_offers_nothing(self):
        xml = _card(_label("Data", 60, 300) + _label("Renew", 560, 300))
        self.assertEqual(elements.targets(elements.parse(xml), AREA), [])

    def test_inner_points_are_capped_at_twelve(self):
        children = "".join(_label("L%d" % i, 60 + 100 * (i % 5), 300 + 100 * (i // 5), 80, 60) for i in range(14))
        found = elements.targets(elements.parse(_card(children)), AREA)
        self.assertEqual(len(found), 13)
        self.assertEqual(sum(item.inner for item in found), 12)
        self.assertNotIn("L12", _texts(found))

    def test_inner_points_outside_the_area_are_left_out(self):
        xml = _card(_label("In", 60, 300) + _label("Below", 60, 2310),
                    bottom=2400)
        found = elements.targets(elements.parse(xml), AREA)
        self.assertEqual([item.text for item in found if item.inner], ["In"])

    def test_lands_on_skip_agrees_with_inner_points(self):
        for xml in (_load("ui-dump-big-card.xml"),
                    _card(_label("Data", 60, 300) + _label("Info", 560, 300),
                          extra='<node text="Pay" clickable="false" bounds="[0,290][1080,400]"/>'),
                    # an unlabelled clickable beside (under) a Pay label: no target may land on the label
                    _card(_label("Data", 60, 300),
                          extra='<node text="" clickable="true" bounds="[600,290][1000,400]"/>'
                                '<node text="Pay" clickable="false" bounds="[560,290][1040,400]"/>')):
            items = elements.parse(xml)
            for texts in ((), ("Minutes",)):
                for item in elements.targets(items, AREA, texts):
                    x, y = item.centre
                    self.assertFalse(elements.lands_on_skip(items, x, y, texts), (item.text, x, y))


class CountsTest(unittest.TestCase):
    def test_withheld_count(self):
        items = elements.parse(_load("ui-dump-pay.xml"))
        self.assertEqual(elements.withheld_count(items, AREA), 8)  # four English, three Arabic, one row with Pay
        self.assertEqual(elements.withheld_count(items, AREA, ["details"]), 9)
        self.assertEqual(elements.withheld_count(elements.parse(_load("ui-dump-card-list.xml")), AREA), 0)

    def test_outside_count(self):
        items = elements.parse(_load("ui-dump-pay.xml"))
        self.assertEqual(elements.outside_count(items, AREA), 1)  # Offside
        self.assertEqual(elements.outside_count(items, events.Area(20, 1000, 1060, 2300)), 7)
        xml = '<hierarchy><node text="Gone" clickable="true" bounds="[5,5][5,5]"/></hierarchy>'
        self.assertEqual(elements.outside_count(elements.parse(xml), AREA), 0)

    def test_inner_count(self):
        self.assertEqual(elements.inner_count(elements.parse(_load("ui-dump-big-card.xml")), AREA), 4)
        self.assertEqual(elements.inner_count(elements.parse(_load("ui-dump-pay.xml")), AREA), 0)


class FoldTest(unittest.TestCase):
    def test_folding(self):
        self.assertEqual(elements.fold("إِشْتَرِك"), elements.fold("اشترك"))
        self.assertEqual(elements.fold("PAY"), "pay")
        self.assertEqual(elements.fold("ｐａｙ"), "pay")
        self.assertEqual(elements.fold("pa\u200by"), "pay")
        self.assertEqual(elements.fold("\u0627\u0634\u062a\u0631\u0643"), elements.fold("\u0671\u0634\u062a\u0631\u0643"))


if __name__ == "__main__":
    unittest.main()
