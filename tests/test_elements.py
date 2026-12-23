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
                self.assertTrue(elements.lands_on_skip(self.items, x, y, AREA))

    def test_taps_elsewhere_are_not(self):
        for x, y in ((500, 820), (500, 2390), (500, 1700), (5, 5)):  # Details, Offside, empty space, outside every control
            with self.subTest((x, y)):
                self.assertFalse(elements.lands_on_skip(self.items, x, y, AREA))

    def test_the_screens_own_blocked_texts_and_ids_count(self):
        self.assertFalse(elements.lands_on_skip(self.items, 500, 820, AREA))
        self.assertTrue(elements.lands_on_skip(self.items, 500, 820, AREA, ["details"]))
        self.assertTrue(elements.lands_on_skip(self.items, 500, 820, AREA, (), ["btn_details"]))

    def test_a_tap_on_a_label_that_is_not_clickable_is_found(self):
        xml = ("<hierarchy><node text='' resource-id='' clickable='false' bounds='[0,0][1080,2400]'>"
               "<node text='Pay' resource-id='' clickable='false' bounds='[100,100][500,200]'/></node></hierarchy>")
        items = elements.parse(xml)
        self.assertTrue(elements.lands_on_skip(items, 300, 150, AREA))
        self.assertFalse(elements.lands_on_skip(items, 800, 150, AREA))

    def test_a_dump_with_nothing_to_skip_hits_nothing(self):
        self.assertFalse(elements.lands_on_skip(elements.parse(_load("ui-dump-card-list.xml")), 540, 360, AREA))
        self.assertFalse(elements.lands_on_skip([], 1, 1, AREA))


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
                    self.assertFalse(elements.lands_on_skip(items, x, y, AREA, texts), (item.text, x, y))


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


class FoldTest(unittest.TestCase):
    def test_folding(self):
        self.assertEqual(elements.fold("إِشْتَرِك"), elements.fold("اشترك"))
        self.assertEqual(elements.fold("PAY"), "pay")
        self.assertEqual(elements.fold("ｐａｙ"), "pay")
        self.assertEqual(elements.fold("pa\u200by"), "pay")
        self.assertEqual(elements.fold("\u0627\u0634\u062a\u0631\u0643"), elements.fold("\u0671\u0634\u062a\u0631\u0643"))



def node(text="", bounds="[0,0][0,0]", *children, clickable=False, id="", desc=""):
    return (f'<node text="{text}" content-desc="{desc}" resource-id="{id}" clickable="{str(clickable).lower()}" bounds="{bounds}">'
            f'{"".join(children)}</node>')


def button(text, bounds, **more):
    return node(text, bounds, clickable=True, **more)


FULL = "[0,0][1080,2400]"


def offered(*nodes, texts=(), ids=()):
    """The labels of the elements a tap may go to, and a check that `lands_on_skip` agrees with them at every centre."""
    items = elements.parse("<hierarchy>" + "".join(nodes) + "</hierarchy>")
    found = elements.targets(items, AREA, texts, ids)
    kept = {item.index for item in found}
    for item in items:
        if item.clickable and AREA.left <= item.centre[0] <= AREA.right and AREA.top <= item.centre[1] <= AREA.bottom:
            assert elements.lands_on_skip(items, *item.centre, AREA, texts, ids) == (item.index not in kept), item
    return [item.text or item.desc for item in found]


class ConfirmationTest(unittest.TestCase):
    """A tap must not confirm a purchase, whatever the button of the confirmation says."""

    USAGE = button("Usage", "[40,300][1040,420]")

    PAGE = [button("Row %d" % i, "[40,%d][1040,%d]" % (250 + 90 * i, 330 + 90 * i)) for i in range(6)]
    ROWS = ["Row %d" % i for i in range(6)]

    def test_the_title_and_the_close_button_of_a_sheet_may_be_in_a_row_of_their_own(self):
        for title, close, yes in (("Confirm your purchase", "Close", "Place it"), ("تأكيد الاشتراك", "إغلاق", "يلا"), ("Pay 25 EGP", "✕", "Yalla")):
            header = node("", "[0,1420][1080,1540]", node(title, "[64,1440][700,1520]"), button("", "[760,1430][860,1530]", desc="Help"),
                          button("", "[960,1430][1060,1530]", desc=close))
            sheet = node("", "[0,1400][1080,2400]", header, node("10 GB for 30 days", "[64,1600][1015,1700]"), button(yes, "[64,1960][1015,2100]"))
            with self.subTest(title):
                self.assertEqual(offered(node("", FULL, *self.PAGE, sheet)), self.ROWS)

    def test_a_compose_sheet_in_its_own_window_gets_no_tap(self):
        for scrim, handle, title in (("Close sheet", "Drag handle", "Subscribe to 10 GB"), ("إغلاق الورقة", "مقبض السحب", "تأكيد الدفع"), ("", "Drag handle", "Pay 25 EGP")):
            options = [button("Option %d" % i, "[40,%d][1040,%d]" % (1400 + 90 * i, 1480 + 90 * i)) for i in range(3)]
            sheet = node("", "[0,1200][1080,2400]", node("", "[500,1220][580,1230]", desc=handle), node(title, "[40,1250][1040,1350]"),
                         *options, button("Place it", "[40,2000][1040,2150]"))
            with self.subTest(title):
                self.assertEqual(offered(node("", FULL, button("", FULL, desc=scrim), sheet)), [])
        many = node("", "[0,200][1080,2400]", node("Choose a card to pay with", "[40,210][1040,240]"), *self.PAGE, button("Place it", "[40,2000][1040,2150]"))
        self.assertEqual(offered(node("", FULL, button("", FULL, desc="Close sheet"), many)), [])  # a sheet for certain, however many buttons it has

    def test_a_page_is_not_a_confirmation_because_it_can_be_closed(self):
        page = node("", FULL, button("", "[0,200][100,300]", desc="Close"), *self.PAGE, button("Order history", "[40,1000][1040,1100]"))
        self.assertEqual(offered(page), ["Close"] + self.ROWS)
        letterboxed = node("", "[200,0][880,2400]", node("My line", "[240,200][840,240]"), *self.PAGE, button("Recharge", "[240,1000][840,1100]"))
        self.assertEqual(offered(letterboxed), self.ROWS)  # an app shown with bars beside it is not a dialog

    def offer(self, price, *more):
        """A card with a price and a button that says nothing of buying, on a page of rows."""
        return node("", FULL, *self.PAGE, node("", "[0,1200][1080,1700]", node(price, "[40,1220][500,1300]"), button("Grab it", "[40,1400][500,1500]"),
                                               button("Details", "[560,1400][1040,1500]")), *more)

    def test_a_button_that_stands_with_a_price_is_left_out_whatever_it_says(self):
        for price in ("25 EGP", "EGP 1,250.00", "٥٠ جنيه", "ج.م ٥٠", "$9.99", "from 10 LE a month", "120 ريال", "AED", "Only 5€!"):
            with self.subTest(price):
                self.assertEqual(offered(self.offer(price)), self.ROWS)
        for text in ("25 GB", "50 جم", "Level 5", "Sale 20", "Legal 5", "4 leaves", "2026-12-22", "aedes 5"):
            with self.subTest(text):
                self.assertEqual(offered(self.offer(text)), self.ROWS + ["Grab it", "Details"])

    def test_a_plain_yes_is_left_out_anywhere_on_a_screen_with_a_price(self):
        self.assertEqual(offered(self.offer("25 EGP", button("Continue", "[40,1900][500,2000]"), button("Help", "[560,1900][1040,2000]"))), self.ROWS + ["Help"])

    def test_on_a_flat_page_the_next_button_and_the_last_wide_one_belong_to_the_price(self):
        flat = node("", FULL, *self.PAGE, node("25 EGP", "[40,900][500,960]"), button("+", "[40,1000][140,1100]"), button("Address", "[40,1200][400,1300]"),
                    button("Place it", "[40,1900][1040,2050]"), button("Home", "[0,2100][300,2200]"))
        self.assertEqual(offered(flat), self.ROWS + ["Address", "Home"])

    def test_the_profile_can_call_a_button_safe_but_not_against_a_skip_word(self):
        items = elements.parse("<hierarchy>" + self.offer("25 EGP", button("Pay", "[40,1900][500,2000]")) + "</hierarchy>")
        self.assertEqual([e.text for e in elements.targets(items, AREA, safe_texts=("details", "Pay"))], self.ROWS + ["Details"])
        self.assertTrue(elements.lands_on_skip(items, 270, 1450, AREA))      # a recorded tap on "Grab it"
        self.assertTrue(elements.lands_on_skip(items, 800, 1450, AREA))
        self.assertFalse(elements.lands_on_skip(items, 800, 1450, AREA, safe_texts=("Details",)))
        self.assertFalse(elements.lands_on_skip(items, 540, 290, AREA))      # a row of the page
        self.assertFalse(elements.shows_skip_word(elements.parse("<hierarchy>" + self.offer("25 EGP") + "</hierarchy>"), AREA))

    def test_a_web_view_gets_no_tap_unless_the_profile_says_so(self):
        web = node("", "[0,300][1080,2300]", button("Next page", "[40,400][1040,500]"), clickable=True).replace("<node ", '<node class="android.webkit.WebView" ', 1)
        page = node("", FULL, button("Refresh", "[560,200][1040,290]"), web)
        items = elements.parse("<hierarchy>" + page + "</hierarchy>")
        self.assertEqual([e.text for e in elements.targets(items, AREA)], ["Refresh"])
        self.assertIn("Next page", [e.text for e in elements.targets(items, AREA, web_views=True)])
        self.assertEqual((elements.lands_on_skip(items, 540, 450, AREA), elements.lands_on_skip(items, 540, 450, AREA, web_views=True)), (True, False))

    def test_a_form_is_still_tested_on_a_screen_with_a_skip_word(self):
        tabs = [button("Recharge", "[0,2200][500,2380]"), button("Home", "[520,1900][1060,2100]")]
        for label, sent in (("Save", True), ("Apply", True), ("حفظ", True), ("Next", False), ("Go ahead", False), ("المتابعة", False)):
            with self.subTest(label):
                self.assertEqual(label in offered(node("", FULL, button(label, "[40,600][1040,720]"), *tabs)), sent)

    def test_every_word_that_moves_money_has_its_arabic_twin(self):
        for word in ("Order now", "اطلب الآن", "Upgrade", "ترقية الباقة", "Top up", "تعبئة الرصيد", "Redeem", "استبدل النقاط", "Delete", "امسح الحساب",
                     "Submit", "تقديم الطلب", "Withdraw", "Deposit", "إيداع", "Charge my card", "Donate", "تبرع الآن"):
            with self.subTest(word):
                self.assertEqual(offered(node("", FULL, button(word, "[40,300][1040,420]"), self.USAGE.replace("300", "600").replace("420", "720"))), ["Usage"])

    def test_a_dialog_in_the_apps_window_offers_neither_of_its_buttons(self):
        for yes in ("OK", "Go ahead", "Yalla", ""):
            dialog = node("", "[60,900][1020,1500]", node("Recharge 50 EGP from your wallet?", "[100,950][980,1100]"),
                          node("", "[60,1300][1020,1500]", button("Cancel", "[100,1320][500,1480]"), button(yes, "[560,1320][980,1480]")))
            with self.subTest(yes=yes):
                self.assertEqual(offered(node("", FULL, *self.PAGE, dialog)), self.ROWS)
                self.assertEqual(offered(node("", FULL, self.USAGE, dialog)), [])  # too few buttons to tell the page from the question

    def test_a_window_smaller_than_the_screen_gets_no_tap_when_it_shows_a_skip_word(self):
        def window(text):
            return node("", "[60,900][1020,1500]", node(text, "[100,950][980,1100]"), button("Go ahead", "[560,1320][980,1480]"))
        self.assertEqual(offered(window("Recharge 50 EGP from your wallet?")), [])
        self.assertEqual(offered(window("Rename this device?")), ["Go ahead"])  # nothing to spend: tapped as before
        items = elements.parse("<hierarchy>" + window("Recharge?") + "</hierarchy>")
        self.assertTrue(elements.lands_on_skip(items, 540, 300, AREA))  # beside the dialog too: a tap there closes it

    def test_a_sheet_in_its_own_window_gets_no_tap(self):
        sheet = node("", FULL, button("", FULL, id="com.example.app:id/touch_outside"),
                     node("", "[0,1500][1080,2400]", node("Renew your bundle for 25 EGP", "[40,1550][1040,1650]"),
                          button("Yalla", "[40,2000][1040,2150]"), id="com.example.app:id/design_bottom_sheet"))
        self.assertEqual(offered(sheet), [])

    def test_androids_dialog_and_materials_sheet_inside_the_apps_window_shield_only_themselves(self):
        for name in ("android:id/parentPanel", "com.example.app:id/design_bottom_sheet"):
            panel = node("", "[60,900][1020,1500]", node("Delete this account?", "[100,950][980,1100]"),
                         button("Sure", "[560,1320][980,1480]"), button("Keep", "[100,1320][500,1480]"), id=name)
            with self.subTest(name):
                self.assertEqual(offered(node("", FULL, self.USAGE, panel)), ["Usage"])

    def test_a_page_that_only_asks_to_confirm_gets_no_tap(self):
        page = node("", FULL, node("Renew for 25 EGP", "[40,600][1040,700]"), button("Not now", "[40,900][500,1000]"), button("Let's go", "[560,900][1040,1000]"))
        self.assertEqual(offered(page), [])

    def test_a_skip_word_without_a_no_button_shields_only_itself(self):
        row = node("", "[0,300][1080,500]", button("Usage", "[0,300][300,500]"), button("Recharge", "[320,300][640,500]"), button("Settings", "[660,300][1080,500]"))
        self.assertEqual(offered(node("", FULL, row)), ["Usage", "Settings"])

    def test_a_longer_label_is_not_a_no_button(self):
        for label in ("Close to you: 3 stores", "Notice", "Later today"):
            page = node("", FULL, node("Recharge", "[40,300][500,400]"), button(label, "[40,600][500,700]"), button("Usage", "[40,900][500,1000]"))
            with self.subTest(label):
                self.assertEqual(offered(page), [label, "Usage"])

    def test_a_plain_yes_is_withheld_beside_a_skip_word_and_tapped_without_one(self):
        labels = ["OK", "Yes!", "Continue", "Done", "I agree", "Accept", "نعم", "موافق", "متابعه", "استمرار", "تم", "حسنا"]
        kept = ["Book", "Yesterday", "Abandoned", "Token list", "تمت"]  # whole words only
        buttons = [button(text, f"[40,{250 + 100 * i}][500,{330 + 100 * i}]") for i, text in enumerate(labels + kept)]
        self.assertEqual(offered(node("", FULL, *buttons)), labels + kept)
        self.assertEqual(offered(node("", FULL, node("Balance 12 EGP, Recharge", "[600,250][1040,330]"), *buttons)), kept)

    def test_blocked_words_and_ids_of_the_profile_count_as_skip_words(self):
        page = node("", FULL, button("Gift", "[40,300][500,400]", id="com.x:id/gift"), button("OK", "[40,600][500,700]"))
        self.assertEqual(offered(page), ["Gift", "OK"])
        self.assertEqual(offered(page, texts=["gift"]), [])
        self.assertEqual(offered(page, ids=["gift"]), [])


class SkipWordsTest(unittest.TestCase):
    def assertWithheld(self, *labels):
        for label in labels:
            with self.subTest(label):
                self.assertEqual(offered(node("", FULL, button(label, "[40,300][500,400]"), button("Info", "[40,600][500,700]"))), ["Info"])

    def test_the_commands_of_a_payment_in_both_languages(self):
        self.assertWithheld("سدد", "سدد الفاتورة", "جدد الباقة", "حوّل", "حول الرصيد", "فعّل", "فعل الباقة", "إرسال", "ارسل", "Send", "Submit", "Order now", "Upgrade", "Proceed")

    def test_the_letters_of_a_persian_keyboard(self):
        self.assertWithheld("تجدید", "تفعیل", "تأکید", "أکد")
        self.assertEqual(elements.fold("تجدید"), elements.fold("تجديد"))

    def test_spaces_and_line_breaks_inside_a_word_pair(self):
        self.assertWithheld("top  up", "top&#10;up", "log  out", "sign&#9;out")


if __name__ == "__main__":
    unittest.main()
