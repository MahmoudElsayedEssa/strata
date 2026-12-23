import random
import unittest
from pathlib import Path

from strata.device import DeviceFacts
from strata.stress_app import offline_method
from strata.stressors import STRESSORS, skipped


def facts(**changes):
    values = dict(serial="R58N1234ABC", model="25080RABDG", manufacturer="Xiaomi", android="17", api=37, abi="arm64-v8a", emulator=False, network_adb=False, telephony=True)
    values.update(changes)
    return DeviceFacts(**values)


def names(result):
    return [name for name, _reason in result]


class StressorsTest(unittest.TestCase):
    def test_every_entry_can_be_drawn_and_applied(self):
        for name, stressor in STRESSORS.items():
            with self.subTest(name):
                self.assertTrue(callable(stressor["apply"]))
                self.assertIsInstance(stressor["pick"](random.Random(1), facts()), dict)
                self.assertLessEqual(set(stressor), {"pick", "apply", "undo", "display", "changes", "min_api"})

    def test_a_usb_phone_can_do_all_of_them(self):
        self.assertEqual(skipped(facts()), [])

    def test_a_stressor_above_the_devices_api_is_skipped_with_the_reason(self):
        result = skipped(facts(api=28))
        self.assertEqual(names(result), ["dark_mode"])
        self.assertIn("29", result[0][1])
        self.assertIn("28", result[0][1])

    def test_the_page_names_every_stressor(self):
        script = (Path(__file__).parent.parent / "strata" / "web" / "app.js").read_text(encoding="utf-8")
        for name in STRESSORS:
            self.assertIn(name, script)

    def test_offline_never_turns_wifi_off_over_network_adb(self):
        self.assertEqual(offline_method(facts()), "wifi_and_data")
        self.assertEqual(offline_method(facts(network_adb=True)), "data_only")
        self.assertEqual(offline_method(facts(network_adb=True, emulator=True)), "emulator")
        self.assertEqual(offline_method(facts(emulator=True)), "emulator")

    def test_offline_is_skipped_over_network_adb_without_mobile_data(self):
        wifi_tablet = facts(network_adb=True, telephony=False)
        self.assertIsNone(offline_method(wifi_tablet))
        result = skipped(wifi_tablet)
        self.assertEqual(names(result), ["offline"])
        self.assertIn("network adb", result[0][1])
        self.assertIn("Wi-Fi", result[0][1])


if __name__ == "__main__":
    unittest.main()
