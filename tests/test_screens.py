import tempfile
import unittest
from pathlib import Path

from strata.adb import DeviceTimeout
from strata.captures import CapturePolicy
from strata.device import AppFacts
from strata.journal import Journal
from strata.screens import FRONT_TASK_COMMAND, front_task, check_marker, marker_seen, open_screen, top_activity
from tests.fakes import FakeDevice

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written" / "screens"
FRONT = "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity:'"
DUMP_FILE = "/data/local/tmp/strata-ui.xml"
DUMP_READ = f"ls {DUMP_FILE} 2>/dev/null"
DUMP_APPLY = f"uiautomator dump {DUMP_FILE}"
DUMP_RESTORE = f"rm -f {DUMP_FILE}"
DUMP_CAT = f"cat {DUMP_FILE}"
PROFILE = {"open": {"entry_activity": "com.etisalat.view.splash.SplashActivity",
                    "deeplink_template": "https://app.eand.com.eg/?appScreen={id}"}}
USAGE = "com.etisalat.view.usage.UsageActivity"
URL = "https://app.eand.com.eg/?appScreen=MyUsage"
DEEPLINK = ("am start -W -n com.etisalat/com.etisalat.view.splash.SplashActivity "
            f"-a android.intent.action.VIEW -d '{URL}'")


def fixture(name):
    return (WRITTEN / name).read_text(encoding="utf-8")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def usage_entry(**extra):
    entry = {"id": "MyUsage", "name": "My usage", "open": {"kind": "deeplink", "url": URL},
             "expectedActivity": USAGE, "confirm": "activity"}
    entry.update(extra)
    return entry


def card_entry(**extra):
    entry = {"id": "CardList", "name": "Cards", "open": {"kind": "deeplink", "url": "https://app.eand.com.eg/?appScreen=CardList"},
             "expectedActivity": "com.etisalat.view.MainActivity", "confirm": "marker",
             "marker": {"ids": ["AdminTool.CardList"], "texts": []}}
    entry.update(extra)
    return entry


class ScreensTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.clock = Clock()
        self.app = AppFacts("com.etisalat", "88.8.8", 888, True, "com.etisalat/.view.splash.SplashActivity")
        self.policy = CapturePolicy([], False)
        self.device = FakeDevice()
        self.journal = Journal(self.device, "phone-1", self.folder)

    def front(self, *names):
        """The front-activity answer for each read; the last one repeats."""
        reads = []

        def answer():
            index = min(len(reads), len(names) - 1)
            reads.append(index)
            self.device.answers[FRONT] = fixture(f"activities-{names[index]}.txt")
        self.device.on(FRONT, answer)
        return reads

    def dump_on_device(self, xml_name):
        """uiautomator dump writes the file; rm -f removes it; ls shows whether it is there."""
        def write():
            self.device.answers[DUMP_READ] = DUMP_FILE
            self.device.answers[DUMP_CAT] = fixture(xml_name)

        def remove():
            self.device.answers[DUMP_READ] = ""
            self.device.answers.pop(DUMP_CAT, None)
        self.device.answers[DUMP_READ] = ""
        self.device.on(DUMP_APPLY, write)
        self.device.on(DUMP_RESTORE, remove)

    def open(self, entry, timeout=10, policy=None):
        return open_screen(self.device, entry, "com.etisalat", PROFILE, self.app, self.journal,
                           policy or self.policy, self.clock, self.clock.sleep, timeout)

    def test_deeplink_is_sent_to_the_entry_activity_by_name(self):
        self.front("usage")
        self.open(usage_entry())
        self.assertIn(DEEPLINK, self.device.log)
        self.device.log.clear()
        self.device.answers[FRONT] = fixture("activities-usage.txt")
        open_screen(self.device, usage_entry(), "com.etisalat_testing", PROFILE, self.app, self.journal,
                    self.policy, self.clock, self.clock.sleep)
        self.assertEqual(self.device.log[0], DEEPLINK.replace(
            "com.etisalat/com.etisalat.view", "com.etisalat_testing/com.etisalat.view"))
        self.assertIn("com.etisalat_testing/com.etisalat.view.splash.SplashActivity", self.device.log[0])

    def test_deeplink_url_is_always_quoted(self):
        self.front("usage")
        self.open(usage_entry(open={"kind": "deeplink", "url": "https://app.eand.com.eg/screen"}))
        self.assertEqual(self.device.log[0], "am start -W -n com.etisalat/com.etisalat.view.splash.SplashActivity "
                         "-a android.intent.action.VIEW -d 'https://app.eand.com.eg/screen'")

    def test_entry_with_open_null_does_not_crash(self):
        self.front("usage")
        entry = usage_entry(open=None, confirm="unconfirmed")
        self.assertEqual(self.open(entry).state, "unconfirmed")

    def test_activity_screen_is_opened_by_name_with_its_extras_in_order(self):
        self.front("usage")
        entry = usage_entry(open={"kind": "activity", "activity": USAGE, "extras": {"mode": "bill", "tab": "two words"}})
        self.open(entry)
        self.assertEqual(self.device.log[0], f"am start -W -n com.etisalat/{USAGE} --es mode bill --es tab 'two words'")

    def test_app_screen_opens_through_the_named_launcher(self):
        self.front("home")
        entry = {"id": "app", "name": "App", "open": {"kind": "app"}, "confirm": "unconfirmed"}
        opened = self.open(entry)
        self.assertEqual(self.device.log[0], "am start -W -n com.etisalat/.view.splash.SplashActivity")
        self.assertEqual(self.device.log[0], self.app.launch_command)
        self.assertEqual(opened.state, "confirmed")
        self.assertEqual(opened.activity, "com.etisalat.view.home.HomeActivity")

    def test_screen_is_confirmed_when_the_expected_activity_is_in_front(self):
        self.device.answers[self.app.launch_command] = ""
        self.device.answers[DEEPLINK] = fixture("am-start-ok.txt")
        reads = self.front("home", "usage")
        opened = self.open(usage_entry())
        self.assertEqual((opened.state, opened.activity, opened.launch_ms), ("confirmed", USAGE, 812))
        self.assertEqual(len(reads), 2)
        self.assertEqual(self.clock.now, 1.0)

    def test_shared_activity_screen_without_marker_is_opened_not_confirmed(self):
        self.front("main")
        entry = card_entry(confirm="unconfirmed")
        entry.pop("marker")
        opened = self.open(entry)
        self.assertEqual(opened.state, "unconfirmed")
        self.assertIn("not confirmed", opened.reason)
        self.assertEqual([c for c in self.device.log if c.startswith(("uiautomator", "cat "))], [])

    def test_marker_confirms_a_screen_inside_one_activity(self):
        self.front("main")
        self.dump_on_device("ui-dump-card-list.xml")
        opened = self.open(card_entry())
        self.assertEqual(opened.state, "confirmed")
        self.assertEqual([e.key for e in self.journal.pending()], [f"file:{DUMP_FILE}"])
        self.assertEqual(self.journal.restore(), [])
        self.assertEqual(self.device.answers[DUMP_READ], "")
        self.assertIn(DUMP_RESTORE, self.device.log)

    def test_dump_file_is_removed_after_it_is_read_so_an_old_one_cannot_confirm_a_screen(self):
        self.front("main")
        writes = []

        def write_once():
            if not writes:
                writes.append(1)
                self.device.answers[DUMP_READ] = DUMP_FILE
                self.device.answers[DUMP_CAT] = fixture("ui-dump-card-list.xml")
        self.device.answers[DUMP_READ] = ""
        self.device.on(DUMP_APPLY, write_once)
        self.device.on(DUMP_RESTORE, lambda: self.device.answers.pop(DUMP_CAT, None))
        self.assertEqual(self.open(card_entry()).state, "confirmed")
        last_remove = len(self.device.log) - 1 - self.device.log[::-1].index(DUMP_RESTORE)
        self.assertLess(self.device.log.index(DUMP_CAT), last_remove)
        self.clock.now = 0.0
        second = self.open(card_entry())
        self.assertEqual(second.state, "not-opened")

    def test_a_leftover_dump_file_is_removed_before_the_journal_reads_it(self):
        # FR-S4: the journal's original is "absent", so restore has nothing to report
        self.front("main")
        self.device.answers[DUMP_READ] = DUMP_FILE  # a crashed session left it
        self.device.on(DUMP_RESTORE, lambda: self.device.answers.update({DUMP_READ: ""}))
        self.device.on(DUMP_APPLY, lambda: self.device.answers.update({DUMP_READ: DUMP_FILE, DUMP_CAT: fixture("ui-dump-card-list.xml")}))
        self.assertEqual(self.open(card_entry()).state, "confirmed")
        self.assertLess(self.device.log.index(DUMP_RESTORE), self.device.log.index(DUMP_READ))
        self.assertEqual([e.original for e in self.journal.pending()], [""])
        self.assertEqual(self.journal.restore(), [])

    def test_a_dump_whose_cat_times_out_is_still_removed(self):
        # FR-S12: the timeout reaches the caller, but the file does not stay for the next dump to read
        self.front("main")
        self.dump_on_device("ui-dump-card-list.xml")
        calls = []

        def timeout():
            calls.append(1)
            if len(calls) == 1:
                raise DeviceTimeout("cat took too long")
        self.device.on(DUMP_CAT, timeout)
        with self.assertRaises(DeviceTimeout):
            self.open(card_entry())
        self.assertIn(DUMP_RESTORE, self.device.log[self.device.log.index(DUMP_CAT) + 1:])
        self.device.on(DUMP_APPLY, lambda: None)  # the next dump writes nothing
        self.clock.now = 0.0
        self.assertNotEqual(self.open(card_entry()).state, "confirmed")

    def test_check_marker_reads_one_dump_or_withholds(self):
        # FR-I4, FR-S12: the stay-on-screen check looks for the marker with one journaled dump
        self.front("main")
        self.dump_on_device("ui-dump-card-list.xml")
        seen, reason = check_marker(self.device, self.journal, card_entry(), "com.etisalat", self.policy)
        self.assertEqual((seen, reason), (True, ""))
        self.assertEqual(self.device.log.count(DUMP_APPLY), 1)
        self.assertEqual([e.key for e in self.journal.pending()], [f"file:{DUMP_FILE}"])
        self.dump_on_device("ui-dump-home.xml")
        seen, reason = check_marker(self.device, self.journal, card_entry(), "com.etisalat", self.policy)
        self.assertIs(seen, False)
        self.assertEqual(self.journal.restore(), [])
        # withheld: no dump at all
        self.device.log.clear()
        refused = CapturePolicy(["com.etisalat.view.MainActivity"], False)
        for entry, policy in ((card_entry(noCapture=True), self.policy), (card_entry(), refused)):
            seen, reason = check_marker(self.device, self.journal, entry, "com.etisalat", policy)
            self.assertIsNone(seen)
            self.assertIn("capture withheld", reason)
        self.assertNotIn(DUMP_APPLY, self.device.log)
        self.assertEqual(self.journal.restore(), [])

    def test_check_marker_withholds_when_the_front_became_a_refused_screen_after_the_dump(self):
        # FR-S12: the screen in front is read again after the dump; a refused one drops the dump
        self.front("main", "pin")
        self.dump_on_device("ui-dump-card-list.xml")
        policy = CapturePolicy(["com.etisalat.view.pin.PinEntryActivity"], False)
        seen, reason = check_marker(self.device, self.journal, card_entry(), "com.etisalat", policy)
        self.assertIsNone(seen)
        self.assertIn("capture withheld", reason)

    def test_check_marker_says_not_seen_when_the_front_became_another_allowed_screen(self):
        # FR-I4: the dump may show the screen before the change, so the marker is not confirmed
        self.front("main", "home")
        self.dump_on_device("ui-dump-card-list.xml")
        seen, reason = check_marker(self.device, self.journal, card_entry(), "com.etisalat", self.policy)
        self.assertEqual((seen, reason), (False, ""))

    def test_dump_is_dropped_when_the_front_screen_became_a_refused_one(self):
        self.front("main", "pin")
        self.dump_on_device("ui-dump-card-list.xml")
        policy = CapturePolicy(["com.etisalat.view.pin.PinEntryActivity"], False)
        opened = self.open(card_entry(), policy=policy)
        self.assertEqual(opened.state, "unconfirmed")
        self.assertIn("capture withheld", opened.reason)

    def test_arabic_text_marker_confirms_too(self):
        self.front("main")
        self.dump_on_device("ui-dump-card-list.xml")
        opened = self.open(card_entry(marker={"ids": [], "texts": ["بطاقاتي"]}))
        self.assertEqual(opened.state, "confirmed")

    def test_marker_seen_reads_ids_and_texts_from_the_xml(self):
        xml = fixture("ui-dump-card-list.xml")
        self.assertTrue(marker_seen(xml, {"ids": ["AdminTool.CardList"], "texts": []}))
        self.assertTrue(marker_seen(xml, {"ids": [], "texts": ["بطاقاتي"]}))
        self.assertTrue(marker_seen(fixture("ui-dump-home.xml"), {"ids": ["home_title"], "texts": []}))
        self.assertFalse(marker_seen(xml, {"ids": ["AdminTool.Other"], "texts": ["Home"]}))
        self.assertFalse(marker_seen("", {"ids": ["AdminTool.CardList"], "texts": []}))
        self.assertFalse(marker_seen(xml, {"ids": [], "texts": []}))

    def test_marker_not_seen_means_not_opened(self):
        self.front("main")
        self.dump_on_device("ui-dump-home.xml")
        opened = self.open(card_entry())
        self.assertEqual(opened.state, "not-opened")
        self.assertIn("marker", opened.reason)
        self.assertIn("not seen", opened.reason)

    def test_screen_that_does_not_open_ends_with_a_reason_not_a_finding(self):
        self.front("home")
        opened = self.open(usage_entry())
        self.assertEqual(opened.state, "not-opened")
        self.assertIn(USAGE, opened.reason)
        self.assertIn("com.etisalat.view.home.HomeActivity", opened.reason)
        self.assertEqual(self.clock.now, 10.0)

    def test_failed_start_is_not_opened_and_does_not_wait(self):
        self.device.answers[DEEPLINK] = fixture("am-start-error.txt")
        self.front("home")
        opened = self.open(usage_entry())
        self.assertEqual(opened.state, "not-opened")
        self.assertIn("does not exist", opened.reason)
        self.assertEqual(self.clock.now, 0.0)

    def test_reason_names_the_flags_that_gate_the_screen(self):
        self.front("home")
        gate = [{"flag": "Data_Advocate_Enable", "default": False}]
        opened = self.open(usage_entry(gatedBy=gate))
        self.assertIn("`Data_Advocate_Enable` is false by default", opened.reason)
        self.assertIn("com.etisalat.view.home.HomeActivity", opened.reason)

    def test_no_ui_dump_while_a_no_capture_screen_is_in_front(self):
        self.front("main")
        self.dump_on_device("ui-dump-card-list.xml")
        policy = CapturePolicy(["com.etisalat.view.MainActivity"], False)
        opened = self.open(card_entry(), policy=policy)
        self.assertEqual(opened.state, "unconfirmed")
        self.assertIn("capture withheld", opened.reason)
        self.assertNotIn(DUMP_APPLY, self.device.log)
        self.assertEqual(self.journal.pending(), [])

    def test_a_screen_marked_no_capture_in_the_catalogue_is_not_dumped(self):
        self.front("main")
        opened = self.open(card_entry(noCapture=True))
        self.assertEqual(opened.state, "unconfirmed")
        self.assertNotIn(DUMP_APPLY, self.device.log)

    def test_waiting_reads_the_device_a_bounded_number_of_times(self):
        reads = self.front("home")
        self.open(usage_entry(), timeout=10)
        self.assertLessEqual(len(reads), 11)
        self.assertGreaterEqual(len(reads), 10)
        self.assertEqual(len([c for c in self.device.log if c == FRONT]), len(reads))

    def test_top_activity_reads_the_full_class_name(self):
        self.device.answers[FRONT] = fixture("activities-usage.txt")
        self.assertEqual(top_activity(self.device), USAGE)
        self.device.answers[FRONT] = "  topResumedActivity=ActivityRecord{1a2 u0 com.etisalat/.view.MainActivity t3}"
        self.assertEqual(top_activity(self.device), "com.etisalat.view.MainActivity")
        self.device.answers[FRONT] = ""
        self.assertIsNone(top_activity(self.device))


class FrontTaskTest(unittest.TestCase):
    def read(self, text):
        device = FakeDevice(answers={FRONT_TASK_COMMAND: text})
        return front_task(device)

    def test_api37_depth_counts_the_resumed_task_only(self):
        self.assertEqual(self.read(fixture("front-task-api37.txt")),
                         ("com.etisalat", "com.etisalat.SettingActivity", 2))

    def test_api26_form_is_read(self):
        self.assertEqual(self.read(fixture("front-task-api26.txt")),
                         ("com.etisalat", "com.etisalat.view.home.HomeActivity", 1))

    def test_top_resumed_line_wins_over_other_resumed_lines(self):
        self.assertEqual(self.read(fixture("front-task-api37-two-resumed.txt")),
                         ("com.etisalat", "com.etisalat.view.MainActivity", 1))

    def test_unreadable_answer_gives_none(self):
        for text in ("", "Unknown command\n"):
            self.assertEqual(self.read(text), (None, None, 0))


if __name__ == "__main__":
    unittest.main()
