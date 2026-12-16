import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata.errors import NotRestored, Refused
from strata.journal import Entry, Journal, file_name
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

    def test_serial_with_colon_makes_a_file_name_without_colon(self):
        for serial in ("192.168.1.5:5555", "adb-XXXX._adb-tls-connect._tcp", "[fe80::1]:5555"):
            with self.subTest(serial=serial):
                self.change(self.journal(serial), "font", FONT)
                names = [p.name for p in self.folder.iterdir()]
                self.assertTrue(all(":" not in n and "[" not in n for n in names), names)
                self.assertEqual([e.key for e in self.journal(serial).pending()], ["font"])
                self.journal(serial).restore()

    def test_plain_serial_keeps_its_file_name(self):
        self.change(self.journal("emulator-5554"), "font", FONT)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["emulator-5554.json"])

    def test_different_serials_never_share_a_file(self):
        self.change(self.journal("a:b"), "font", FONT)
        self.change(self.journal("a_b"), "wifi", WIFI)
        self.assertEqual(len(list(self.folder.iterdir())), 2)
        self.assertEqual([e.key for e in self.journal("a:b").pending()], ["font"])
        self.assertEqual([e.key for e in self.journal("a_b").pending()], ["wifi"])

    @unittest.skipIf(os.name == "nt", "a colon in a file name is not possible on Windows")
    def test_leftover_under_the_old_raw_serial_name_is_found_restored_and_moved(self):
        serial = "192.168.1.5:5555"
        entry = {"key": "font", "read": FONT[0], "restore": FONT[2], "original": "1.0"}
        old = self.folder / (serial + ".json")
        old.write_text(json.dumps({"serial": serial, "entries": [entry]}))
        self.device.settings["system font_scale"] = "1.5"
        journal = self.journal(serial)
        self.assertEqual([e.key for e in journal.pending()], ["font"])
        self.assertEqual(journal.restore(), [])
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertFalse(old.exists())

    @unittest.skipIf(os.name == "nt", "a colon in a file name is not possible on Windows")
    def test_leftover_under_the_old_name_moves_to_the_new_name_on_the_next_change(self):
        serial = "10.0.0.2:5555"
        entry = {"key": "font", "read": FONT[0], "restore": FONT[2], "original": "1.0"}
        old = self.folder / (serial + ".json")
        old.write_text(json.dumps({"serial": serial, "entries": [entry]}))
        journal = self.journal(serial)
        self.change(journal, "wifi", WIFI)
        self.assertFalse(old.exists())
        self.assertEqual([e.key for e in self.journal(serial).pending()], ["font", "wifi"])

    def _write_old(self, serial, entry):
        old = self.folder / (serial + ".json")
        old.write_text(json.dumps({"serial": serial, "entries": [entry]}))
        return old

    @unittest.skipIf(os.name == "nt", "a colon in a file name is not possible on Windows")
    def test_old_and_new_file_together_are_merged_and_both_restored(self):
        serial = "10.0.0.2:5555"
        self.change(self.journal(serial), "font", FONT)
        # an older build writes the old name after the newer code wrote the new one
        old = self._write_old(serial, {"key": "wifi", "read": WIFI[0], "restore": WIFI[2], "original": "1"})
        self.device.settings["global wifi_on"] = "0"
        journal = self.journal(serial)
        self.assertEqual([e.key for e in journal.pending()], ["font", "wifi"])
        self.assertEqual(journal.restore(), [])
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertEqual(self.device.settings["global wifi_on"], "1")
        self.assertFalse(old.exists())
        self.assertEqual(list(self.folder.iterdir()), [])

    @unittest.skipIf(os.name == "nt", "a colon in a file name is not possible on Windows")
    def test_the_new_entry_wins_when_both_files_hold_the_same_key(self):
        serial = "10.0.0.2:5555"
        self.change(self.journal(serial), "font", FONT)
        self._write_old(serial, {"key": "font", "read": FONT[0], "restore": FONT[2], "original": "9.9"})
        pending = self.journal(serial).pending()
        self.assertEqual([(e.key, e.original) for e in pending], [("font", "1.0")])

    @unittest.skipIf(os.name == "nt", "a colon in a file name is not possible on Windows")
    def test_old_file_is_deleted_only_after_its_entries_are_in_the_new_file(self):
        serial = "10.0.0.2:5555"
        self.change(self.journal(serial), "font", FONT)
        old = self._write_old(serial, {"key": "wifi", "read": WIFI[0], "restore": WIFI[2], "original": "1"})
        journal = self.journal(serial)
        new = journal.file
        seen = {}
        original_unlink = Path.unlink

        def spy(path, *args, **kwargs):
            if path == old:
                seen["new"] = [e["key"] for e in json.loads(new.read_text())["entries"]]
            return original_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", spy):
            journal.save()
        self.assertEqual(seen["new"], ["font", "wifi"])
        self.assertFalse(old.exists())

    @unittest.skipIf(os.name == "nt", "a colon in a file name is not possible on Windows")
    def test_a_crash_between_the_write_and_the_delete_loses_nothing_and_loads_the_same(self):
        serial = "10.0.0.2:5555"
        self.change(self.journal(serial), "font", FONT)
        old = self._write_old(serial, {"key": "wifi", "read": WIFI[0], "restore": WIFI[2], "original": "1"})
        journal = self.journal(serial)
        original_unlink = Path.unlink

        def crash(path, *args, **kwargs):  # the crash: the old file cannot be deleted
            if path == old:
                raise PermissionError("crash")
            return original_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", crash):
            journal.save()
        self.assertTrue(old.exists())
        again = self.journal(serial)
        self.assertEqual([e.key for e in again.pending()], ["font", "wifi"])
        again.save()
        self.assertFalse(old.exists())
        self.assertEqual([e.key for e in self.journal(serial).pending()], ["font", "wifi"])

    @unittest.skipIf(os.name == "nt", "path separators in a serial differ on Windows")
    def test_a_serial_that_looks_like_a_path_never_reads_or_deletes_outside_the_folder(self):
        with tempfile.TemporaryDirectory() as outside:
            outer = Path(outside)
            folder = outer / "journal"
            folder.mkdir()
            entry = {"key": "font", "read": FONT[0], "restore": FONT[2], "original": "1.0"}
            victim = outer / "x.json"
            victim.write_text(json.dumps({"serial": "x", "entries": [entry]}))
            absolute = outer / "abs"
            absolute_file = outer / "abs.json"
            absolute_file.write_text(json.dumps({"serial": "abs", "entries": [entry]}))
            for serial in ("../x", str(absolute)):
                with self.subTest(serial=serial):
                    journal = Journal(self.device, serial, folder)
                    self.assertEqual(journal.pending(), [])
                    self.change(journal, "wifi", WIFI)
                    self.assertEqual([e.key for e in Journal(self.device, serial, folder).pending()], ["wifi"])
                    journal.restore()
                    self.assertTrue(victim.exists())
                    self.assertTrue(absolute_file.exists())
                    self.assertTrue(all(p.parent == folder for p in folder.iterdir()))

    def test_a_serial_with_a_lone_surrogate_gets_a_stable_file_name(self):
        serial = "ab\ud800cd:1"
        self.assertEqual(file_name(serial), file_name(serial))
        self.assertTrue(file_name(serial).endswith(".json"))
        self.change(self.journal(serial), "font", FONT)
        self.assertEqual([e.key for e in self.journal(serial).pending()], ["font"])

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


    # -- durability, modes, bad files ------------------------------------------------------------

    def test_the_file_is_flushed_to_disk_before_it_replaces_the_journal(self):
        journal = self.journal()
        calls = []
        real_fsync, real_replace = os.fsync, os.replace
        with mock.patch("strata.journal.os.fsync", lambda fd: (calls.append("fsync"), real_fsync(fd))[1]), \
                mock.patch("strata.journal.os.replace",
                           lambda a, b: (calls.append("replace"), real_replace(a, b))[1]):
            self.change(journal, "font", FONT)
        self.assertIn("replace", calls)
        self.assertEqual(calls[0], "fsync")  # the temporary file is flushed first
        self.assertLess(calls.index("fsync"), calls.index("replace"))
        if os.name != "nt":
            self.assertEqual(calls[-1], "fsync")  # then the folder

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_the_file_is_private_and_so_is_a_new_folder(self):
        folder = self.folder / "journal"
        journal = Journal(self.device, "phone-1", folder)
        self.change(journal, "font", FONT)
        self.assertEqual(os.stat(journal.file).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_an_existing_folder_we_own_is_tightened(self):
        folder = self.folder / "journal"
        folder.mkdir(mode=0o755)
        os.chmod(folder, 0o755)
        self.change(Journal(self.device, "phone-1", folder), "font", FONT)
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)

    @unittest.skipIf(os.name == "nt", "a colon in a file name is not possible on Windows")
    def test_a_corrupt_old_file_refuses_naming_it_and_changes_nothing(self):
        serial = "10.0.0.2:5555"
        self.change(self.journal(serial), "font", FONT)
        new = self.journal(serial).file
        old = self.folder / (serial + ".json")
        old.write_text("{not json")
        before = (new.read_bytes(), old.read_bytes())
        with self.assertRaises(Refused) as caught:
            self.journal(serial)
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertIn(str(old), str(caught.exception))
        self.assertEqual((new.read_bytes(), old.read_bytes()), before)

    def test_a_journal_file_that_cannot_be_read_refuses_naming_it_and_stays(self):
        path = self.folder / "phone-1.json"
        for name, text in (("not json", "{nope"), ("a list", "[]"), ("no entries", "{}"),
                           ("entry of the wrong shape", '{"entries": [{"key": "font"}]}'),
                           ("entries not a list", '{"entries": 5}'), ("entry not an object", '{"entries": [1]}')):
            with self.subTest(name):
                path.write_text(text)
                with self.assertRaises(Refused) as caught:
                    self.journal()
                self.assertIn(str(path), str(caught.exception))
                self.assertEqual(path.read_text(), text)

    def test_an_unreadable_journal_file_refuses_naming_it(self):
        path = self.folder / "phone-1.json"
        path.write_bytes(b"\xff\xfe\x00bad")
        with self.assertRaises(Refused) as caught:
            self.journal()
        self.assertIn(str(path), str(caught.exception))
        self.assertTrue(path.exists())

    def test_a_serial_with_a_nul_character_does_not_crash(self):
        serial = "ab\x00cd"
        journal = self.journal(serial)
        self.change(journal, "font", FONT)
        self.assertEqual([e.key for e in self.journal(serial).pending()], ["font"])
        self.assertEqual(self.journal(serial).restore(), [])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_reload_reads_the_file_again(self):
        journal = self.journal()
        self.assertEqual(journal.pending(), [])
        self.change(self.journal(), "font", FONT)  # another run writes
        journal.reload()
        self.assertEqual([e.key for e in journal.pending()], ["font"])

    def test_entry_fields_of_the_wrong_type_are_refused_naming_the_file(self):
        path = self.folder / "phone-1.json"
        good = {"key": "font", "read": "r", "restore": "s", "original": "1.0"}
        for field, value in (("read", 1), ("restore", None), ("key", []), ("original", {})):
            with self.subTest(field):
                path.write_text(json.dumps({"entries": [dict(good, **{field: value})]}), encoding="utf-8")
                with self.assertRaises(Refused) as caught:
                    self.journal()
                self.assertIn(str(path), str(caught.exception))
                self.assertTrue(path.exists())

    def test_a_very_deep_journal_is_refused(self):
        path = self.folder / "phone-1.json"
        path.write_text('{"entries": ' + "[" * 100000 + "]" * 100000 + "}", encoding="utf-8")
        with self.assertRaises(Refused) as caught:
            self.journal()
        self.assertIn(str(path), str(caught.exception))

    def test_a_journal_that_cannot_be_checked_is_refused_not_empty(self):
        path = self.folder / "phone-1.json"
        real = os.stat

        def stat(target, *args, **options):
            if str(target) == str(path):
                raise PermissionError(13, "Permission denied")
            return real(target, *args, **options)

        with mock.patch("os.stat", stat):
            with self.assertRaises(Refused) as caught:
                self.journal()
        self.assertIn(str(path), str(caught.exception))

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "folder modes are not enforced on Windows or for root")
    def test_a_journal_folder_that_cannot_be_entered_is_refused_not_empty(self):
        self.change(self.journal(), "font", FONT)
        os.chmod(self.folder, 0)
        self.addCleanup(os.chmod, self.folder, 0o700)
        with self.assertRaises(Refused) as caught:
            self.journal()
        self.assertIn(str(self.folder / "phone-1.json"), str(caught.exception))

    def test_an_old_raw_serial_file_that_cannot_be_checked_counts_as_no_file(self):
        serial = "10.0.0.2:5555"
        journal = self.journal(serial)
        old, real = journal.old_file, Path.exists

        def exists(this, *args, **options):
            if this == old:
                raise PermissionError(13, "Permission denied")
            return real(this, *args, **options)

        with mock.patch.object(Path, "exists", exists):
            self.assertEqual(self.journal(serial).pending(), [])

    def test_entries_that_are_not_a_list_of_objects_are_refused_naming_the_file(self):
        path = self.folder / "phone-1.json"
        for text in ('{"entries": {}}', '{"entries": ""}', '{"entries": ["x"]}', '{"entries": [1]}'):
            with self.subTest(text):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(Refused) as caught:
                    self.journal()
                self.assertIn(str(path), str(caught.exception))

    def test_a_save_that_fails_after_one_entry_does_not_stop_the_others_going_back(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.change(journal, "wifi", WIFI)
        real, calls = journal.save, []

        def save():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("disk full")
            real()

        journal.save = save
        self.assertEqual(journal.restore(), [])
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertEqual(self.device.settings["global wifi_on"], "1")
        self.assertEqual(self.journal().pending(), [])

    def test_a_save_that_keeps_failing_after_restore_is_refused_naming_the_file(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        journal.save = mock.Mock(side_effect=OSError("disk full"))
        with self.assertRaises(Refused) as caught:
            journal.restore()
        self.assertIn(str(journal.file), str(caught.exception))
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertEqual([e.key for e in self.journal().pending()], ["font"])  # a later restore is harmless

    def test_a_failed_save_with_an_entry_that_stayed_changed_is_not_restored_naming_it(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.change(journal, "wifi", WIFI)
        self.device.refuse.add("global wifi_on")  # wifi is restored first and does not go back
        journal.save = mock.Mock(side_effect=OSError("disk full"))
        with self.assertRaises(NotRestored) as caught:
            journal.restore()
        self.assertEqual(caught.exception.exit_code, 4)
        text = str(caught.exception)
        self.assertIn("not put back: wifi", text)
        self.assertNotIn("font", text)
        self.assertIn(str(journal.file), text)
        self.assertNotIn("was put back", text)

    def test_a_timeout_after_a_failed_save_still_leaves_the_file_matching_what_is_left(self):
        from strata.adb import DeviceTimeout
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.change(journal, "wifi", WIFI)
        real, calls = journal.save, []

        def save():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("disk full")
            real()

        journal.save = save
        # wifi goes back first (its save fails), then the font command times out.
        self.device.on("settings put system font_scale 1.0",
                       lambda: (_ for _ in ()).throw(DeviceTimeout("no answer")))
        with self.assertRaises(DeviceTimeout):
            journal.restore()
        self.assertEqual([e.key for e in self.journal().pending()], ["font"])

    def test_a_timeout_is_not_masked_when_the_retry_save_fails_too(self):
        from strata.adb import DeviceTimeout
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.change(journal, "wifi", WIFI)
        journal.save = mock.Mock(side_effect=OSError("disk full"))
        self.device.on("settings put system font_scale 1.0",
                       lambda: (_ for _ in ()).throw(DeviceTimeout("no answer")))
        with self.assertRaises(DeviceTimeout):
            journal.restore()

    def test_a_timeout_on_the_second_restore_keeps_only_that_entry(self):
        from strata.adb import DeviceTimeout
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.change(journal, "wifi", WIFI)
        # Restore goes last entry first: wifi goes back, then the font command times out.
        self.device.on("settings put system font_scale 1.0",
                       lambda: (_ for _ in ()).throw(DeviceTimeout("no answer")))
        with self.assertRaises(DeviceTimeout):
            journal.restore()
        self.assertEqual([e.key for e in self.journal().pending()], ["font"])
        self.assertEqual(self.device.settings["global wifi_on"], "1")

    def test_a_failing_retry_save_never_replaces_the_error_being_raised(self):
        from strata.adb import DeviceTimeout
        journal = self.journal()
        self.change(journal, "font", FONT)
        self.change(journal, "wifi", WIFI)
        calls = []

        def save():
            calls.append(1)
            raise OSError("disk full") if len(calls) == 1 else ValueError("odd")

        journal.save = save
        self.device.on("settings put system font_scale 1.0",
                       lambda: (_ for _ in ()).throw(DeviceTimeout("no answer")))
        with self.assertRaises(DeviceTimeout):
            journal.restore()
        self.assertEqual(len(calls), 2)  # the retry save was tried

    @unittest.skipIf(os.name == "nt", "symbolic links need rights on Windows")
    def test_a_journal_that_cannot_be_written_sends_no_change(self):
        journal = self.journal()
        self.change(journal, "font", FONT)
        before = journal.file.read_bytes()
        target = self.folder / "elsewhere.txt"
        target.write_text("keep me")
        os.symlink(target, self.folder / "phone-1.json.tmp")
        self.device.log.clear()
        with self.assertRaises(OSError):
            self.change(journal, "wifi", WIFI)
        self.assertNotIn(WIFI[1], self.device.log)
        self.assertEqual(self.device.settings["global wifi_on"], "1")
        self.assertEqual(journal.file.read_bytes(), before)
        self.assertEqual(target.read_text(), "keep me")

    def test_the_descriptor_is_closed_when_fdopen_fails(self):
        journal = self.journal()
        journal.entries.append(Entry("font", *FONT[:1], FONT[2], "1.0"))
        real_close, closed = os.close, []

        def close(fd):
            closed.append(fd)
            real_close(fd)

        with mock.patch("strata.journal.os.fdopen", side_effect=OSError("no memory")), \
                mock.patch("strata.journal.os.close", close):
            with self.assertRaises(OSError):
                journal.save()
        self.assertEqual(len(closed), 1)

    @unittest.skipIf(os.name == "nt", "POSIX modes and links")
    def test_a_symlinked_journal_folder_is_not_chmodded(self):
        real = self.folder / "real"
        real.mkdir()
        os.chmod(real, 0o755)
        link = self.folder / "link"
        os.symlink(real, link)
        journal = Journal(self.device, "phone-1", link)
        self.change(journal, "font", FONT)
        self.assertEqual(os.stat(real).st_mode & 0o777, 0o755)


if __name__ == "__main__":
    unittest.main()
