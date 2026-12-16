import unittest

from strata.capabilities import STRESSORS, offline_method, skipped
from strata.device import DeviceFacts


def facts(**changes):
    values = dict(serial="R58N1234ABC", model="25080RABDG", manufacturer="Xiaomi", android="17", api=37, abi="arm64-v8a", emulator=False, network_adb=False, telephony=True)
    values.update(changes)
    return DeviceFacts(**values)


def names(result):
    return [name for name, _reason in result]


class CapabilitiesTest(unittest.TestCase):
    def test_nothing_is_skipped_on_a_usb_phone(self):
        p1 = [s for s in STRESSORS if not s.get("emulator_only")]
        self.assertTrue(p1)
        self.assertEqual(skipped(p1, facts()), [])

    def test_emulator_only_stressor_is_skipped_on_a_real_phone_with_reason(self):
        slow = [s for s in STRESSORS if s["name"] == "slow_network"]
        self.assertEqual(len(slow), 1)
        self.assertTrue(slow[0]["emulator_only"])
        result = skipped(STRESSORS, facts())
        self.assertEqual(names(result), ["slow_network"])
        self.assertIn("emulator", result[0][1])
        self.assertEqual(skipped(slow, facts(emulator=True)), [])

    def test_stressor_above_the_device_api_is_skipped_with_reason(self):
        table = [{"name": "future", "min_api": 40}, {"name": "now", "min_api": 26}]
        result = skipped(table, facts(api=37))
        self.assertEqual(names(result), ["future"])
        self.assertIn("40", result[0][1])
        self.assertIn("37", result[0][1])

    def test_stressor_without_min_api_needs_api_26(self):
        result = skipped([{"name": "x"}], facts(api=25))
        self.assertEqual(names(result), ["x"])
        self.assertIn("26", result[0][1])
        self.assertEqual(skipped([{"name": "x"}], facts(api=26)), [])

    def test_offline_never_turns_wifi_off_over_network_adb(self):
        self.assertEqual(offline_method(facts()), "wifi_and_data")
        self.assertEqual(offline_method(facts(network_adb=True)), "data_only")
        self.assertEqual(offline_method(facts(network_adb=True, emulator=True)), "emulator")
        self.assertEqual(offline_method(facts(emulator=True)), "emulator")

    def test_offline_is_skipped_over_network_adb_without_mobile_data(self):
        wifi_tablet = facts(network_adb=True, telephony=False)
        self.assertIsNone(offline_method(wifi_tablet))
        result = skipped([s for s in STRESSORS if s["name"] == "offline"], wifi_tablet)
        self.assertEqual(names(result), ["offline"])
        self.assertIn("network adb", result[0][1])
        self.assertIn("Wi-Fi", result[0][1])


if __name__ == "__main__":
    unittest.main()
