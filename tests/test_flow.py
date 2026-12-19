import json
import unittest

from strata import elements, flow

CAT = {"screens": [
    {"id": "MyUsage", "expectedActivity": "com.etisalat.view.consumption.ConsumptionActivity", "confirm": "activity"},
    {"id": "A", "expectedActivity": "com.etisalat.view.MainActivity", "confirm": "unconfirmed"},
    {"id": "B", "expectedActivity": "com.etisalat.view.MainActivity", "confirm": "marker"},
    {"id": "Dev", "expectedActivity": "x.Other", "alsoActivities": ["com.etisalat.view.MyDevicesActivity"],
     "confirm": "activity"},
]}


class FlowTest(unittest.TestCase):
    def test_steps_count_on_the_screen_they_were_sent_on(self):
        f = flow.Flow()
        f.seen("com.a.A", 0)
        f.sent("com.a.A", 4)
        f.sent("com.a.A", [1, 2, 3])
        f.sent("com.a.B", 2)
        screens = {s["activity"]: s for s in f.to_dict()["screens"]}
        self.assertEqual((screens["A"]["steps"], screens["A"]["events"]), (2, 7))
        self.assertEqual((screens["B"]["steps"], screens["B"]["events"]), (1, 2))

    def test_a_move_is_counted_once_per_from_to_and_outcome(self):
        f = flow.Flow()
        for via in (["a", "b"], ["b", "c", "d"], ["e", "f", "g"]):
            f.move("p.A", "p.B", 1, "followed", "tap", via)
        f.move("p.A", "p.B", 1, "cut", "tap", [])
        moves = f.to_dict()["moves"]
        self.assertEqual(len(moves), 2)
        self.assertEqual(moves[0]["count"], 3)
        self.assertEqual(moves[0]["via"], ["a", "b", "c", "d", "e"])
        self.assertEqual(moves[1]["outcome"], "cut")

    def test_visits_count_each_return(self):
        f = flow.Flow()
        for name in ("p.A", "p.A", "p.B", "p.A"):
            f.seen(name, 0)
        screens = {s["activity"]: s for s in f.to_dict()["screens"]}
        self.assertEqual((screens["A"]["visits"], screens["B"]["visits"]), (2, 1))
        self.assertEqual([s["activity"] for s in f.to_dict()["screens"]], ["A", "B"])

    def test_left_reasons_are_counted(self):
        f = flow.Flow()
        f.left("p.B", "budget")
        f.left("p.B", "budget")
        f.left("p.B", "money")
        self.assertEqual(f.to_dict()["screens"][0]["left"], {"budget": 2, "money": 1})

    def test_levels_and_max_level(self):
        f = flow.Flow()
        f.seen("p.A", 2, "id1")
        f.seen("p.B", 1)
        f.seen("p.A", 0)
        f.tree("p.A", "tests/t1/screens/A.ui.xml")
        d = f.to_dict()
        self.assertEqual(d["screens"][0]["level"], 0)
        self.assertEqual(d["screens"][0]["screen"], "id1")
        self.assertEqual(d["screens"][0]["tree"], "tests/t1/screens/A.ui.xml")
        self.assertEqual(d["maxLevel"], 2)

    def test_to_dict_is_plain_json_with_exactly_the_contract_keys(self):
        f = flow.Flow()
        f.seen("p.A", 0)
        f.move("p.A", "p.B", 1, "followed", "tap", ["x"])
        d = json.loads(json.dumps(f.to_dict()))
        self.assertEqual(set(d), {"screens", "moves", "maxLevel"})
        self.assertEqual(set(d["screens"][0]),
                         {"activity", "screen", "level", "visits", "steps", "events", "left", "tree"})
        self.assertEqual(set(d["moves"][0]), {"from", "to", "level", "count", "by", "via", "outcome"})

    def test_an_empty_flow(self):
        self.assertEqual(flow.Flow().to_dict(), {"screens": [], "moves": [], "maxLevel": 0})


class LevelTest(unittest.TestCase):
    def test_level_is_depth_above_the_opened_depth(self):
        self.assertEqual(flow.level(3, 2), 1)
        self.assertEqual(flow.level(1, 2), -1)
        self.assertIsNone(flow.level(2, None))
        self.assertIsNone(flow.level(0, 2))


class MoneyNameTest(unittest.TestCase):
    def test_payment_names_are_money(self):
        for name in ("RechargeOrPaymentActivity", "CashRoutingFlutterActivity", "BuyAddonsActivity",
                     "PayBillActivity", "RenewBundleWalletPinCodeActivity", "OTPWebViewActivity",
                     "BalanceTransferActivity"):
            self.assertTrue(flow.money_name("com.etisalat." + name), name)
        for name in ("ConsumptionActivity", "MobileInternetActivity", "NotificationsActivity",
                     "MyDevicesActivity", "BundlesActivity", "DisplaySettingsActivity"):
            self.assertFalse(flow.money_name("com.etisalat." + name), name)


class EntryForTest(unittest.TestCase):
    def test_a_confirmed_entry_is_found_by_full_or_listed_name(self):
        self.assertEqual(flow.entry_for(CAT, "com.etisalat.view.consumption.ConsumptionActivity")["id"], "MyUsage")
        self.assertEqual(flow.entry_for(CAT, "com.etisalat/.view.consumption.ConsumptionActivity")["id"], "MyUsage")
        self.assertEqual(flow.entry_for(CAT, "ConsumptionActivity")["id"], "MyUsage")

    def test_also_activities_match(self):
        self.assertEqual(flow.entry_for(CAT, "com.etisalat.view.MyDevicesActivity")["id"], "Dev")

    def test_a_host_activity_of_many_unconfirmed_entries_gives_none(self):
        self.assertIsNone(flow.entry_for(CAT, "com.etisalat.view.MainActivity"))
        self.assertIsNone(flow.entry_for(CAT, "com.etisalat.view.Unknown"))


class LabelTest(unittest.TestCase):
    def test_text_then_desc_then_short_id_then_point(self):
        def el(**kw):
            return elements.Element(0, (0, 0, 10, 20), **kw)
        self.assertEqual(flow.label(el(text="Hi", desc="d", resource_id="p:id/x")), "Hi")
        self.assertEqual(flow.label(el(desc="d", resource_id="p:id/x")), "d")
        self.assertEqual(flow.label(el(resource_id="p:id/x")), "x")
        self.assertEqual(flow.label(el()), "5,10")
        self.assertEqual(len(flow.label(el(text="w" * 100))), 40)


if __name__ == "__main__":
    unittest.main()
