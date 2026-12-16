import tempfile
import unittest
from pathlib import Path

from strata.errors import Refused
from strata.rules import (
    NOT_ALLOWED,
    allowed,
    consent_needed,
    consent_question,
    ensure_consent,
    record_consent,
)

SWEEP = {"name": "sweep", "no_tap": True}
MONKEY = {"name": "monkey", "no_tap": False}
NO_KEY = {"name": "mystery"}
FLAG = "--allow-production-backend"


class AllowedTest(unittest.TestCase):
    def test_test_backend_runs_every_recipe(self):
        tests = [SWEEP, MONKEY, NO_KEY]
        self.assertEqual(allowed(tests, "test", False, False), (tests, []))

    def test_production_without_acknowledgement_is_refused(self):
        for plan in ([SWEEP], [SWEEP, MONKEY]):
            with self.assertRaises(Refused) as caught:
                allowed(plan, "production", False, False)
            self.assertIn(FLAG, str(caught.exception))
            self.assertEqual(caught.exception.exit_code, 2)

    def test_unknown_gets_production_rules(self):
        with self.assertRaises(Refused) as caught:
            allowed([SWEEP], "unknown", False, False)
        self.assertIn(FLAG, str(caught.exception))
        self.assertEqual(allowed([SWEEP], "unknown", True, False), ([SWEEP], []))
        with self.assertRaises(Refused):
            allowed([MONKEY], "unknown", True, False)

    def test_a_class_nobody_knows_is_not_test(self):
        with self.assertRaises(Refused):
            allowed([SWEEP], "staging", False, False)

    def test_tap_recipe_is_refused_on_production_even_with_acknowledgement(self):
        with self.assertRaises(Refused) as caught:
            allowed([SWEEP, MONKEY], "production", True, False)
        self.assertIn("monkey", str(caught.exception))
        self.assertNotIn("sweep", str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_recipe_without_no_tap_key_counts_as_taps(self):
        with self.assertRaises(Refused) as caught:
            allowed([NO_KEY], "production", True, False)
        self.assertIn("mystery", str(caught.exception))

    def test_skip_refused_runs_the_allowed_tests_and_marks_the_others(self):
        other = {"name": "scrolls", "no_tap": True}
        to_run, not_run = allowed([SWEEP, MONKEY, other, NO_KEY], "production", True, True)
        self.assertEqual(to_run, [SWEEP, other])
        self.assertEqual(not_run, [(MONKEY, NOT_ALLOWED), (NO_KEY, NOT_ALLOWED)])
        self.assertEqual(NOT_ALLOWED, "not run: not allowed on this backend")

    def test_skip_refused_with_nothing_allowed_is_refused(self):
        with self.assertRaises(Refused) as caught:
            allowed([MONKEY], "production", True, True)
        self.assertEqual(caught.exception.exit_code, 2)

    def test_skip_refused_does_not_hide_the_missing_acknowledgement(self):
        with self.assertRaises(Refused) as caught:
            allowed([SWEEP], "production", False, True)
        self.assertIn(FLAG, str(caught.exception))


class ConsentTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.settings = ["animator_duration_scale", "accelerometer_rotation"]

    def test_real_phone_asks_once_and_lists_the_settings(self):
        self.assertTrue(consent_needed("R5CT1234", False, self.folder))
        question = consent_question(self.settings)
        for key in self.settings:
            self.assertIn(key, question)
        record_consent("R5CT1234", self.folder)
        self.assertFalse(consent_needed("R5CT1234", False, self.folder))
        self.assertTrue(consent_needed("OTHER-PHONE", False, self.folder))

    def test_never_needed_on_an_emulator(self):
        self.assertFalse(consent_needed("emulator-5554", True, self.folder))

    def test_consent_survives_a_new_process_and_odd_serials(self):
        serial = "192.168.0.7:5555"
        record_consent(serial, self.folder)
        self.assertFalse(consent_needed(serial, False, self.folder))

    def test_missing_consent_without_a_terminal_is_refused_naming_yes(self):
        for kwargs in ({"interactive": False, "json_mode": False}, {"interactive": True, "json_mode": True}):
            with self.assertRaises(Refused) as caught:
                ensure_consent("R5CT1234", False, self.folder, self.settings, yes=False, **kwargs)
            self.assertIn("--yes", str(caught.exception))
            self.assertEqual(caught.exception.exit_code, 2)
        self.assertTrue(consent_needed("R5CT1234", False, self.folder))

    def test_yes_flag_records_consent_without_asking(self):
        def ask(_question):
            raise AssertionError("must not ask")

        ensure_consent("R5CT1234", False, self.folder, self.settings, yes=True,
                       interactive=False, json_mode=True, ask=ask)
        self.assertFalse(consent_needed("R5CT1234", False, self.folder))

    def test_a_terminal_is_asked_once_and_a_no_is_a_refusal(self):
        asked = []

        def ask(question):
            asked.append(question)
            return "y"

        ensure_consent("R5CT1234", False, self.folder, self.settings, yes=False,
                       interactive=True, json_mode=False, ask=ask)
        ensure_consent("R5CT1234", False, self.folder, self.settings, yes=False,
                       interactive=True, json_mode=False, ask=ask)
        self.assertEqual(len(asked), 1)
        with self.assertRaises(Refused):
            ensure_consent("OTHER", False, self.folder, self.settings, yes=False,
                           interactive=True, json_mode=False, ask=lambda q: "n")
        self.assertTrue(consent_needed("OTHER", False, self.folder))

    def test_emulator_is_never_asked(self):
        ensure_consent("emulator-5554", True, self.folder, self.settings, yes=False,
                       interactive=False, json_mode=True)


if __name__ == "__main__":
    unittest.main()
