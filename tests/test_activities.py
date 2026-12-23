import unittest

from strata import activities


class NamesTest(unittest.TestCase):
    def test_every_way_to_write_a_name_gives_one_full_name(self):
        for written in ("com.x/.view.Home", "com.x/com.x.view.Home", "com.x.view.Home", " com.x.view.Home "):
            self.assertEqual((activities.full(written), activities.simple(written)), ("com.x.view.Home", "Home"), written)
        self.assertEqual(activities.full(".view.Home", "com.x"), "com.x.view.Home")
        self.assertEqual(activities.full("com.other/.Home", "com.x"), "com.other.Home")  # the name says whose it is
        for nothing in (None, "", "  "):
            self.assertEqual((activities.full(nothing), activities.simple(nothing)), ("", ""))

    def test_a_list_names_an_activity_by_its_full_name_or_the_end_of_it(self):
        shown = "com.x.view.login.LoginActivity"
        for name in (shown, "com.x/.view.login.LoginActivity", ".login.LoginActivity", "login.LoginActivity", "LoginActivity"):
            self.assertTrue(activities.listed(["Other", name], shown), name)
            self.assertTrue(activities.listed([name], "com.x/.view.login.LoginActivity"), name)
        for name in ("inActivity", "Login", "com.y.view.login.LoginActivity", "", None, "."):  # never part of a word
            self.assertFalse(activities.listed([name], shown), name)
        self.assertFalse(activities.listed(None, shown))
        self.assertFalse(activities.listed(["LoginActivity"], None))


if __name__ == "__main__":
    unittest.main()
