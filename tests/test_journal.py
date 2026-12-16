import json
import tempfile
import unittest
from pathlib import Path

from strata.journal import Journal
from tests.fakes import FakeDevice

FONT = ("settings get system font_scale", "settings put system font_scale 1.5", "settings put system font_scale {original}")
WIFI = ("settings get global wifi_on", "settings put global wifi_on 0", "settings put global wifi_on {original}")


class JournalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.device = FakeDevice({"system font_scale": "1.0", "global wifi_on": "1"})

    def journal(self, serial="phone-1", device=None):
        return Journal(device or self.device, serial, self.folder)

    def change(self, journal, key, commands):
        read, apply, restore = commands
        return journal.change(key, read=read, apply=apply, restore=restore)

    def test_original_is_saved_before_the_change_reaches_the_device(self):
        journal = self.journal()
        seen = {}
        self.device.on("settings put system font_scale 1.5", lambda: seen.update(json.loads((self.folder / "phone-1.json").read_text())))
        self.change(journal, "font", FONT)
        self.assertEqual(seen["entries"][0]["key"], "font")
        self.assertEqual(seen["entries"][0]["original"], "1.0")

    def test_change_is_read_back_after_applying(self):
        took = self.change(self.journal(), "font", FONT)
        self.assertEqual((took.original, took.now, took.took), ("1.0", "1.5", True))
        refused = FakeDevice({"system font_scale": "1.0"}, refuse={"system font_scale"})
        result = self.change(self.journal("phone-2", refused), "font", FONT)
        self.assertFalse(result.took)

    def test_restore_puts_every_original_back_in_reverse_order_and_empties_the_journal(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.change(journal, "wifi", WIFI)
        self.device.log.clear()
        problems = journal.restore()
        self.assertEqual(problems, [])
        self.assertEqual(self.device.settings, {"system font_scale": "1.0", "global wifi_on": "1"})
        puts = [c for c in self.device.log if c.startswith("settings put")]
        self.assertEqual(puts, ["settings put global wifi_on 1", "settings put system font_scale 1.0"])
        self.assertFalse((self.folder / "phone-1.json").exists())
        self.assertEqual(journal.pending(), [])

    def test_entry_stays_when_restore_cannot_be_confirmed(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.device.refuse.add("system font_scale")
        problems = journal.restore()
        self.assertEqual(len(problems), 1)
        self.assertEqual((problems[0].key, problems[0].expected, problems[0].actual), ("font", "1.0", "1.5"))
        saved = json.loads((self.folder / "phone-1.json").read_text())
        self.assertEqual([e["key"] for e in saved["entries"]], ["font"])

    def test_original_is_never_overwritten_by_a_later_change(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        journal.change("font", read=FONT[0], apply="settings put system font_scale 2.0", restore=FONT[2])
        self.assertEqual([e.original for e in journal.pending()], ["1.0"])
        journal.restore()
        self.assertEqual(self.device.settings["system font_scale"], "1.0")

    def test_leftover_journal_is_restored_by_the_next_run(self):
        self.change(self.journal(), "font", FONT)
        self.change(self.journal(), "wifi", WIFI)
        next_run = self.journal()
        self.assertEqual([e.key for e in next_run.pending()], ["font", "wifi"])
        self.assertEqual(next_run.restore(), [])
        self.assertEqual(self.device.settings, {"system font_scale": "1.0", "global wifi_on": "1"})

    def test_journals_are_kept_per_device(self):
        other = FakeDevice({"system font_scale": "1.3"})
        self.change(self.journal("phone-1"), "font", FONT)
        self.change(self.journal("phone-2", other), "font", FONT)
        self.assertEqual([e.original for e in self.journal("phone-1").pending()], ["1.0"])
        self.assertEqual([e.original for e in self.journal("phone-2", other).pending()], ["1.3"])

    def test_restore_stops_monkey_before_anything_else(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.device.log.clear()
        journal.restore()
        self.assertEqual(self.device.log[0], "pkill -f com.android.commands.monkey")

    def test_restore_is_safe_to_repeat(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        journal.restore()
        self.device.log.clear()
        self.assertEqual(journal.restore(), [])
        self.assertEqual([c for c in self.device.log if c.startswith("settings put")], [])

    def test_journal_file_is_written_atomically(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.change(journal, "wifi", WIFI)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["phone-1.json"])
        saved = json.loads((self.folder / "phone-1.json").read_text())
        self.assertEqual(saved["serial"], "phone-1")


if __name__ == "__main__":
    unittest.main()
