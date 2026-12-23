import datetime
import tempfile
import unittest
from pathlib import Path

from strata import known
from strata.errors import Refused

CRASH = {"id": "F-0001", "kind": "crash", "signature": "IllegalStateException|a.B.c(B.kt)"}
DAY = datetime.date(2026, 12, 22)


class KnownTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "strata-runs"

    def test_a_finding_is_marked_listed_and_forgotten(self):
        self.assertEqual(known.load(self.root), {})
        key = known.mark(self.root, CRASH, "APP-12  see\nthe ticket", "run-1", DAY)
        self.assertEqual(known.load(self.root)[key], {"kind": "crash", "signature": CRASH["signature"], "note": "APP-12 see the ticket",
                                                      "since": "2026-12-22", "runId": "run-1"})
        self.assertEqual((self.root / known.FILE).stat().st_mode & 0o077, 0)
        self.assertRegex(known.short(key), r"^K-[0-9a-f]{8}$")
        known.forget(self.root, key)
        self.assertEqual(known.load(self.root), {})
        with self.assertRaises(Refused):
            known.forget(self.root, key)

    def test_marking_it_again_changes_the_note_and_keeps_the_day(self):
        key = known.mark(self.root, CRASH, "first", "run-1", DAY)
        known.mark(self.root, dict(CRASH, id="F-0009"), None, "run-2", DAY + datetime.timedelta(days=3))
        self.assertEqual((known.load(self.root)[key]["note"], known.load(self.root)[key]["since"]), ("first", "2026-12-22"))
        known.mark(self.root, CRASH, "second", "run-2")
        self.assertEqual((known.load(self.root)[key]["note"], known.load(self.root)[key]["runId"]), ("second", "run-1"))

    def test_a_damaged_file_is_never_replaced_and_hides_nothing(self):
        self.root.mkdir()
        for text in ("", "[]", '{"known": 3}', "{"):
            with self.subTest(text):
                (self.root / known.FILE).write_text(text)
                self.assertEqual(known.load_or_nothing(self.root), {})
                for call in (lambda: known.load(self.root), lambda: known.mark(self.root, CRASH, "", "run-1"), lambda: known.forget(self.root, "x")):
                    with self.assertRaisesRegex(Refused, "cannot be read"):
                        call()
                self.assertEqual((self.root / known.FILE).read_text(), text)


if __name__ == "__main__":
    unittest.main()
