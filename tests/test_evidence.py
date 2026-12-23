import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from strata import redact
from strata.adb import DeviceLost
from strata.captures import CapturePolicy
from strata import elements
from strata import evidence as evidence_module
from strata.logline import CLOCK_COMMAND, parse
from strata.evidence import Evidence, parse_screencap, png_bytes
from strata.logstream import Keeper
from strata.screens import FRONT_COMMAND
from tests.fakes import FakeDevice

PACKAGE = "com.etisalat"
HOME = "com.etisalat/.mvvm.presentation.screens.home.MainActivity"
CARD = "com.etisalat/com.etisalat.view.pay.SubscribeUsingNewCardActivity"
PID = 31687


def raw(width=4, height=3, pixel=(10, 20, 30), header=12, fmt=1):
    head = struct.pack("<III", width, height, fmt) + (b"\0\0\0\0" if header == 16 else b"")
    return head + bytes(pixel + (255,)) * (width * height)


def log(time, message, tag="App", pid=PID, level="I", day="12-16"):
    return "%s %5d %5d %s %s: %s" % (day + " " + time, pid, pid, level, tag, message)


def front(cls):
    return "  topResumedActivity=ActivityRecord{1a2 u0 com.etisalat/%s t3}" % cls


def profile():
    return {"http_patterns": dict(redact.DEFAULT_HTTP_PATTERNS), "http_tags": list(redact.HTTP_TAGS),
            "redact_patterns": []}


def see(evidence, text):
    """One line of the log, as the observer hands it on."""
    line = parse(text)
    evidence.keeper.learn(line)
    evidence.see(line, evidence.keeper.owns(line))


def window(evidence, time):
    """`(texts, how many left out)` of the log around `time`, from what was seen so far."""
    return evidence.window(time).read(evidence.keeper.text)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "tests" / "t1"

    def make(self, policy=None, device=None, keeper=None, ui_dump=None, patterns=()):
        self.device = device or FakeDevice(binary={"screencap": raw()}, answers={
            FRONT_COMMAND: front("com.etisalat.mvvm.presentation.screens.home.MainActivity")})
        self.policy = policy or CapturePolicy([], False)
        return Evidence(self.device, PACKAGE, self.policy, self.folder, keeper=keeper, ui_dump=ui_dump, patterns=patterns)

    def keeper(self):
        keeper = Keeper(PACKAGE, profile())
        keeper.see_pids([PID])
        return keeper

    def files(self):
        return sorted(str(p.relative_to(self.folder)) for p in self.folder.rglob("*") if p.is_file()) \
            if self.folder.exists() else []


class ScreenshotTest(Case):
    def test_screenshot_is_taken_raw_with_exec_out(self):
        evidence = self.make()
        evidence.boundary(HOME, "home", "12-16 10:00:01.000")
        # the picture, then one read of the front (the screen can change while it is taken); no clock read when
        # the caller gives the time
        self.assertEqual(self.device.log, ["exec-out screencap", FRONT_COMMAND])
        self.assertFalse(any("-p" in entry.split() for entry in self.device.log))
        # the 12-byte and the 16-byte header (a colour-space field on newer Android) both read
        for header in (12, 16):
            width, height, pixels = parse_screencap(raw(5, 2, header=header))
            self.assertEqual((width, height, len(pixels)), (5, 2, 40))
        with self.assertRaises(ValueError):
            parse_screencap(b"\x01\x02")
        with self.assertRaises(ValueError):
            parse_screencap(raw(5, 2)[:-3])

    def test_another_app_is_never_shown(self):  # FR-S12: a chat or a mail in front at that moment is nobody's evidence
        other = "  topResumedActivity=ActivityRecord{1a2 u0 com.chat/com.chat.TalkActivity t9}"
        evidence = self.make(ui_dump=lambda: self.fail("the tree of another app was read"))
        evidence.boundary("com.chat.TalkActivity", "home", "12-16 10:00:01.000", package="com.chat")
        self.assertEqual(self.device.log, [])  # known before: no picture is taken at all
        self.device.answers[FRONT_COMMAND] = other
        evidence.boundary(HOME, "home", "12-16 10:00:02.000", package=PACKAGE)  # it came up while the picture was taken
        self.assertEqual([(shot.state, shot.reason, shot.pixels) for shot in evidence.held], [("withheld", "another app was in front", None)] * 2)
        self.assertEqual(evidence.capture_for("F-0001", "finding", "12-16 10:00:03.000")["state"], "withheld")
        self.assertEqual(evidence.ui_dump_after_finding("F-0001", HOME, "home"), {"state": "withheld", "reason": "another app was in front", "file": None})

        def dump():
            self.device.answers[FRONT_COMMAND] = other
            return "<hierarchy><node text='private' /></hierarchy>"
        self.device.answers[FRONT_COMMAND] = front("com.etisalat.view.MainActivity")
        evidence = self.make(device=self.device, ui_dump=dump)  # it comes up during the dump
        self.assertEqual(evidence.ui_dump_after_finding("F-0002", HOME, "home")["reason"], "another app was in front")
        self.assertEqual(self.files(), [])

    def test_a_front_that_cannot_be_read_shows_nothing(self):
        def lost():
            raise DeviceLost("offline")
        for policy in (None, CapturePolicy(["SubscribeUsingNewCardActivity"], False)):  # with a no-capture list and without one
            for answer in ("", lost):
                evidence = self.make(policy=policy, ui_dump=lambda: self.fail("a tree of nobody knows what was read"))
                self.device.answers[FRONT_COMMAND] = ""
                if answer is lost:
                    self.device.on(FRONT_COMMAND, lost)
                self.assertEqual(evidence.boundary(HOME, "home", "12-16 10:00:01.000").state, "withheld")
                self.assertEqual(evidence.ui_dump_after_finding("F-0001", HOME, "home")["state"], "withheld")
        self.assertEqual(self.files(), [])

    def test_only_the_last_two_screenshots_are_held(self):
        evidence = self.make()
        for second in ("01", "02", "03"):
            evidence.boundary(HOME, "home", "12-16 10:00:%s.000" % second)
        self.assertEqual([shot.time for shot in evidence.held], ["12-16 10:00:02.000", "12-16 10:00:03.000"])
        self.assertEqual(self.files(), [])

    def test_finding_evidence_is_the_last_screenshot_before_it(self):
        evidence = self.make()
        for second, color in (("01", (1, 1, 1)), ("05", (2, 2, 2)), ("09", (3, 3, 3))):
            self.device.binary["screencap"] = raw(pixel=color)
            evidence.boundary(HOME, "home", "12-16 10:00:%s.000" % second)
        capture = evidence.capture_for("F-0001", "finding", "12-16 10:00:07.000")
        self.assertEqual(capture["state"], "kept")
        self.assertEqual(capture["file"], "evidence/F-0001.png")
        self.assertEqual(capture["screen"], HOME)
        self.assertEqual(capture["offsetS"], 2.0)
        data = (self.folder / capture["file"]).read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        _, _, pixels = parse_screencap(raw(pixel=(2, 2, 2)))
        self.assertEqual(_unpng(data), (4, 3, pixels))
        # a finding after the last boundary gets the last screenshot
        later = evidence.capture_for("F-0002", "finding", "12-16 10:00:10.500")
        self.assertEqual(_unpng((self.folder / later["file"]).read_bytes())[2], parse_screencap(raw(pixel=(3, 3, 3)))[2])
        self.assertEqual(later["offsetS"], 1.5)

    def test_finding_evidence_across_new_year_is_still_the_screenshot_before_it(self):
        evidence = self.make()
        for time, color in (("12-31 23:59:58.000", (1, 1, 1)), ("01-01 00:00:03.000", (2, 2, 2))):
            self.device.binary["screencap"] = raw(pixel=color)
            evidence.boundary(HOME, "home", time)
        capture = evidence.capture_for("F-0001", "finding", "01-01 00:00:01.000")
        self.assertEqual((capture["state"], capture["offsetS"]), ("kept", 3.0))
        _, _, pixels = parse_screencap(raw(pixel=(1, 1, 1)))
        self.assertEqual(_unpng((self.folder / capture["file"]).read_bytes())[2], pixels)

    def test_boundary_comes_after_the_log_lines_already_read(self):
        # the order the engine follows: drain the log into add_log, then boundary(time=<last line's time>)
        evidence = self.make(keeper=self.keeper())
        self.device.binary["screencap"] = raw(pixel=(1, 1, 1))
        evidence.boundary(HOME, "home", "12-16 10:00:01.000")
        for time in ("10:00:03.000", "10:00:05.000", "10:00:06.000"):  # a crash at :05 is among them
            see(evidence, log(time, "line " + time))
        self.device.binary["screencap"] = raw(pixel=(2, 2, 2))
        evidence.boundary(HOME, "home", "12-16 10:00:06.000")  # the last line's time
        capture = evidence.capture_for("F-0001", "finding", "12-16 10:00:05.000")
        # the picture taken after the crash is not offered for it: the one before is
        self.assertEqual(capture["offsetS"], 4.0)
        _, _, pixels = parse_screencap(raw(pixel=(1, 1, 1)))
        self.assertEqual(_unpng((self.folder / capture["file"]).read_bytes())[2], pixels)

    def test_boundary_without_a_time_is_stamped_with_the_device_clock_read_after_the_picture(self):
        evidence = self.make(keeper=self.keeper())
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:06.512345678"
        see(evidence, log("10:00:03.000", "line"))
        shot = evidence.boundary(HOME, "home")
        self.assertEqual(shot.time, "12-16 10:00:06.512")
        self.assertEqual(self.device.log, ["exec-out screencap", CLOCK_COMMAND, FRONT_COMMAND])
        # a clock with whole seconds only is stamped at the end of that second (the picture was taken within it)
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:07"
        self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:07.999")

    def test_a_log_line_that_arrives_after_the_boundary_is_not_before_a_picture_taken_after_it(self):
        # a crash at :05 was still in flight when the log was drained (last line :03); the picture is taken at :06
        evidence = self.make(keeper=self.keeper())
        self.device.binary["screencap"] = raw(pixel=(1, 1, 1))
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:02.000"
        see(evidence, log("10:00:01.000", "line"))
        evidence.boundary(HOME, "home")
        see(evidence, log("10:00:03.000", "line"))
        self.device.binary["screencap"] = raw(pixel=(2, 2, 2))
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:06.000"
        evidence.boundary(HOME, "home")
        see(evidence, log("10:00:05.000", "FATAL EXCEPTION"))  # arrives late, after the picture
        capture = evidence.capture_for("F-0001", "finding", "12-16 10:00:05.000")
        _, _, pixels = parse_screencap(raw(pixel=(1, 1, 1)))
        self.assertEqual(capture["state"], "kept")
        self.assertEqual(_unpng((self.folder / capture["file"]).read_bytes())[2], pixels)  # not the one at :06
        self.assertEqual(capture["offsetS"], 3.0)

    def test_without_a_readable_clock_the_last_log_line_time_is_used(self):
        evidence = self.make(keeper=self.keeper())
        see(evidence, log("10:00:06.000", "line"))
        self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:06.000")
        self.device.answers[CLOCK_COMMAND] = "date: bad format %N"
        self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:06.000")
        self.assertIsNone(self.make().boundary(HOME, "home").time)  # no clock and no log read: no time

    def test_a_withheld_shot_is_stamped_with_the_device_clock(self):
        # a listed screen at the second boundary, after a kept picture; a crash line at :05 is still in flight
        policy = CapturePolicy(["SubscribeUsingNewCardActivity"], False)
        home = front("com.etisalat.mvvm.presentation.screens.home.MainActivity")
        device = FakeDevice(binary={"screencap": raw()}, answers={FRONT_COMMAND: home})
        evidence = self.make(policy=policy, device=device, keeper=self.keeper())
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:02.000"
        see(evidence, log("10:00:01.000", "line"))
        self.assertEqual(evidence.boundary(HOME, "home").state, "kept")
        see(evidence, log("10:00:03.000", "line"))
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:06.000"
        shot = evidence.boundary(CARD, "card")  # the policy lists this screen: no picture is taken
        self.assertEqual((shot.state, shot.time), ("withheld", "12-16 10:00:06.000"))  # not the last line's :03
        see(evidence, log("10:00:05.000", "FATAL EXCEPTION"))  # arrives late, after the withheld shot
        capture = evidence.capture_for("F-0001", "finding", "12-16 10:00:05.000")
        self.assertEqual((capture["state"], capture["offsetS"]), ("kept", 3.0))  # the kept picture at :02, not the later one
        # a screencap that fails is stamped the same way, and without a readable clock the last line's time stays
        self.device.binary.pop("screencap")
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:09.000"
        failed = evidence.boundary(HOME, "home")
        self.assertEqual((failed.state, failed.time), ("withheld", "12-16 10:00:09.000"))
        self.device.answers[CLOCK_COMMAND] = "garbage"
        self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:05.000")

    def test_a_clock_without_fractions_is_the_end_of_that_second_and_noted_once(self):
        for answer in ("12-16 10:00:00", "12-16 10:00:00.%N"):
            with self.subTest(answer):
                evidence = self.make()
                self.device.answers[CLOCK_COMMAND] = answer
                self.assertEqual(evidence.notes, [])
                self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:00.999")
                self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:00.999")
                self.assertEqual(evidence.notes, ["device clock has whole seconds only"])
        evidence = self.make()  # a clock with fractions adds no note
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:00.250000000"
        evidence.boundary(HOME, "home")
        self.assertEqual(evidence.notes, [])

    def test_a_clock_with_a_trailing_dot_is_read_as_the_end_of_that_second_and_noted_once(self):
        evidence = self.make()
        self.device.answers[CLOCK_COMMAND] = "12-16 10:00:00."
        self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:00.999")
        self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:00.999")
        self.assertEqual(evidence.notes, ["device clock has whole seconds only"])

    def test_a_clock_with_non_ascii_digits_is_not_read(self):
        evidence = self.make(keeper=self.keeper())
        see(evidence, log("10:00:06.000", "line"))
        self.device.answers[CLOCK_COMMAND] = "12-16 \u0661\u0660:00:00.000"
        self.assertEqual(evidence.boundary(HOME, "home").time, "12-16 10:00:06.000")  # the last line's time
        self.assertEqual(evidence.notes, [])

    def test_a_screen_that_comes_up_while_the_picture_is_taken_is_withheld(self):
        policy = CapturePolicy(["SubscribeUsingNewCardActivity"], False)
        card = front("com.etisalat.view.pay.SubscribeUsingNewCardActivity")
        device = FakeDevice(binary={"screencap": raw()}, answers={FRONT_COMMAND: card})
        evidence = self.make(policy=policy, device=device)
        shot = evidence.boundary(HOME, "home", "12-16 10:00:01.000")  # the caller's activity is stale
        self.assertEqual((shot.state, shot.reason, shot.pixels), ("withheld", "capture withheld", None))
        capture = evidence.capture_for("F-0001", "finding", "12-16 10:00:02.000")
        self.assertEqual((capture["state"], capture["file"]), ("withheld", None))
        self.assertEqual(self.files(), [])
        # and an allowed front keeps the picture
        device.answers[FRONT_COMMAND] = front("com.etisalat.mvvm.presentation.screens.home.MainActivity")
        self.assertEqual(evidence.boundary(HOME, "home", "12-16 10:00:03.000").state, "kept")

    def test_passing_test_leaves_no_capture_on_disk(self):
        evidence = self.make()
        evidence.boundary(HOME, "home", "12-16 10:00:01.000")
        evidence.boundary(HOME, "home", "12-16 10:00:02.000")
        capture = evidence.capture_for("t1", "passed", "12-16 10:00:03.000")
        self.assertNotEqual(capture["state"], "kept")
        self.assertIsNone(capture["file"])
        evidence.end_test()
        self.assertEqual(evidence.held, [])
        self.assertEqual(self.files(), [])

    def test_aborted_test_keeps_its_last_screenshot(self):
        evidence = self.make()
        evidence.boundary(HOME, "home", "12-16 10:00:01.000")
        capture = evidence.capture_for("aborted", "aborted")
        self.assertEqual((capture["state"], capture["file"]), ("kept", "evidence/aborted.png"))
        self.assertEqual(self.files(), ["evidence/aborted.png"])

    def test_black_screenshot_is_recorded_as_blocked(self):
        evidence = self.make()
        self.device.binary["screencap"] = raw(pixel=(0, 0, 0))
        shot = evidence.boundary(HOME, "home", "12-16 10:00:01.000")
        self.assertEqual(shot.state, "blocked")
        capture = evidence.capture_for("F-0001", "finding", "12-16 10:00:02.000")
        self.assertEqual(capture["state"], "blocked")
        self.assertEqual(capture["reason"], "screenshot blocked")
        self.assertIsNone(capture["file"])
        self.assertEqual(self.files(), [])
        # one lit pixel is not a black screen
        lit = bytearray(raw(pixel=(0, 0, 0)))
        lit[12] = 1
        self.device.binary["screencap"] = bytes(lit)
        self.assertEqual(evidence.boundary(HOME, "home", "12-16 10:00:03.000").state, "kept")

    def test_no_capture_screen_gives_withheld_and_captures_off_gives_off(self):
        evidence = self.make(policy=CapturePolicy(["SubscribeUsingNewCardActivity"], False))
        shot = evidence.boundary(CARD, "card", "12-16 10:00:01.000")
        self.assertEqual(shot.state, "withheld")
        self.assertEqual(self.device.log, [])
        capture = evidence.capture_for("F-0001", "finding", "12-16 10:00:02.000")
        self.assertEqual((capture["state"], capture["reason"], capture["file"]), ("withheld", "capture withheld", None))
        self.assertEqual(capture["screen"], CARD)
        self.assertEqual(self.files(), [])

        off = self.make(policy=CapturePolicy([], True))
        off.boundary(HOME, "home", "12-16 10:00:01.000")
        self.assertEqual(self.device.log, [])
        capture = off.capture_for("F-0001", "finding", "12-16 10:00:02.000")
        self.assertEqual((capture["state"], capture["file"]), ("off", None))
        self.assertIn("--no-captures", capture["reason"])

    def test_failed_screenshot_is_recorded_not_raised(self):
        evidence = self.make(device=FakeDevice(binary={"screencap": b"garbage"}))
        shot = evidence.boundary(HOME, "home", "12-16 10:00:01.000")
        self.assertEqual(shot.state, "withheld")
        self.assertIn("not taken", shot.reason)

    def test_no_screenshot_before_the_finding_is_said(self):
        evidence = self.make()
        capture = evidence.capture_for("F-0001", "finding", "12-16 10:00:02.000")
        self.assertEqual((capture["state"], capture["file"]), ("withheld", None))
        self.assertIn("no screenshot", capture["reason"])


class UiDumpTest(Case):
    def test_ui_dump_only_after_a_finding(self):
        calls = []

        def dump():
            calls.append(1)
            return "<hierarchy/>"

        evidence = self.make(ui_dump=dump)
        for second in ("01", "02", "03"):
            evidence.boundary(HOME, "home", "12-16 10:00:%s.000" % second)
        evidence.capture_for("F-0001", "finding", "12-16 10:00:03.500")
        self.assertEqual(calls, [])
        result = evidence.ui_dump_after_finding("F-0001", HOME, "home")
        self.assertEqual(calls, [1])
        self.assertEqual((result["state"], result["file"]), ("kept", "evidence/F-0001.ui.xml"))
        self.assertEqual((self.folder / result["file"]).read_text(encoding="utf-8"), "<hierarchy />")

    def test_a_ui_dump_is_written_redacted_and_one_that_is_no_tree_is_not_written(self):
        answers = ['<hierarchy><node text="Ahmed a@example.com" bounds="[0,0][9,9]" password="false" /></hierarchy>', "ERROR: could not get idle state"]
        evidence = self.make(ui_dump=lambda: answers.pop(0), patterns=("Ahmed",))
        kept = evidence.ui_dump_after_finding("F-0001", HOME, "home")
        text = (self.folder / kept["file"]).read_text(encoding="utf-8")
        self.assertEqual([item.text for item in elements.parse(text)], ["<redacted> <redacted>"])
        refused = evidence.ui_dump_after_finding("F-0002", HOME, "home")
        self.assertEqual((refused["state"], refused["file"]), ("withheld", None))
        self.assertFalse((self.folder / "evidence" / "F-0002.ui.xml").exists())

    def test_ui_dump_follows_the_capture_policy(self):
        calls = []
        evidence = self.make(policy=CapturePolicy(["SubscribeUsingNewCardActivity"], False),
                             ui_dump=lambda: calls.append(1) or "<x/>")
        result = evidence.ui_dump_after_finding("F-0001", CARD, "card")
        self.assertEqual((result["state"], calls), ("withheld", []))
        off = self.make(policy=CapturePolicy([], True), ui_dump=lambda: calls.append(1) or "<x/>")
        self.assertEqual(off.ui_dump_after_finding("F-0001", HOME, "home")["state"], "off")
        self.assertEqual(calls, [])
        self.assertEqual(self.files(), [])

    def test_ui_dump_is_withheld_when_a_no_capture_screen_comes_up_during_it(self):
        device = FakeDevice(answers={FRONT_COMMAND: front("com.etisalat.mvvm.presentation.screens.home.MainActivity")})

        def dump():
            device.answers[FRONT_COMMAND] = front("com.etisalat.view.pay.SubscribeUsingNewCardActivity")
            return "<card number='1234'/>"

        evidence = self.make(policy=CapturePolicy(["SubscribeUsingNewCardActivity"], False), device=device, ui_dump=dump)
        result = evidence.ui_dump_after_finding("F-0001", HOME, "home")
        self.assertEqual((result["state"], result["reason"], result["file"]), ("withheld", "capture withheld", None))
        self.assertEqual(self.files(), [])
        self.assertEqual(device.log.count(FRONT_COMMAND), 2)  # read before and after the dump

    def test_ui_dump_is_not_taken_when_the_front_already_is_a_no_capture_screen(self):
        calls = []
        device = FakeDevice(answers={FRONT_COMMAND: front("com.etisalat.view.pay.SubscribeUsingNewCardActivity")})
        evidence = self.make(policy=CapturePolicy(["SubscribeUsingNewCardActivity"], False), device=device,
                             ui_dump=lambda: calls.append(1) or "<x/>")
        result = evidence.ui_dump_after_finding("F-0001", HOME, "home")  # the caller's activity is stale
        self.assertEqual((result["state"], calls, self.files()), ("withheld", [], []))

    def test_a_failing_dump_is_recorded_not_raised(self):
        def dump():
            raise RuntimeError("uiautomator died")

        result = self.make(ui_dump=dump).ui_dump_after_finding("F-0001", HOME, "home")
        self.assertEqual(result["state"], "withheld")
        self.assertIn("uiautomator died", result["reason"])
        self.assertIsNone(result["file"])


class LogWindowTest(Case):
    def test_log_window_is_30_seconds_before_to_5_after(self):
        evidence = self.make(keeper=self.keeper())
        for time in ("10:00:00.000", "10:00:29.999", "10:00:30.000", "10:00:55.000", "10:01:00.000",
                     "10:01:05.000", "10:01:05.001"):
            see(evidence, log(time, "line " + time))
        see(evidence, log("10:00:40.000", "other app", pid=999))
        shown = window(evidence, "12-16 10:00:30.000")[0]
        self.assertEqual([line.split()[-1] for line in shown], ["10:00:00.000", "10:00:29.999", "10:00:30.000"])
        shown = window(evidence, "12-16 10:01:00.000")[0]
        self.assertEqual([line.split()[-1] for line in shown], ["10:00:30.000", "10:00:55.000", "10:01:00.000", "10:01:05.000"])

    def test_log_window_across_new_year(self):
        evidence = self.make(keeper=self.keeper())
        for day, time in (("12-31", "23:59:30.000"), ("12-31", "23:59:40.000"), ("12-31", "23:59:58.000"),
                          ("01-01", "00:00:03.000"), ("01-01", "00:00:09.000")):
            see(evidence, log(time, "line " + day + " " + time, day=day))
        shown = window(evidence, "01-01 00:00:01.000")[0]
        self.assertEqual([line.split()[-1] for line in shown], ["23:59:40.000", "23:59:58.000", "00:00:03.000"])

    def test_log_window_is_capped_around_the_finding_and_the_count_is_a_field_not_a_line(self):
        evidence = self.make(keeper=self.keeper())
        for n in range(1000):  # a flood: 50 lines a second for 20 seconds
            see(evidence, log("10:%02d:%02d.%03d" % (0, n // 50, n % 50 * 20), "line %d" % n))
        shown = window(evidence, "12-16 10:00:10.000")[0]  # line 500; lines 0 to 750 are in the shown
        self.assertEqual(len(shown), evidence_module.LOG_WINDOW_MAX)
        self.assertTrue(all("line " in line for line in shown))  # every entry is a real log line
        self.assertEqual(window(evidence, "12-16 10:00:10.000")[1], 751 - evidence_module.LOG_WINDOW_MAX)
        text = "\n".join(shown)
        self.assertIn("line 500", text)
        self.assertNotIn("line 0\n", text + "\n")
        self.assertNotIn("line 750", text)
        numbers = [int(line.split("line ")[1]) for line in shown]
        self.assertEqual(numbers, sorted(numbers))
        self.assertEqual(numbers[-1] - numbers[0], evidence_module.LOG_WINDOW_MAX - 1)  # one run around the finding
        self.assertEqual(window(evidence, "12-16 10:00:00.000")[1], 0)  # a small shown omits nothing

    def test_old_lines_are_dropped_so_memory_stays_bounded(self):
        evidence = self.make(keeper=self.keeper())
        see(evidence, log("10:00:00.000", "old"))
        see(evidence, log("10:05:00.000", "new"))
        self.assertEqual(window(evidence, "12-16 10:00:00.000")[0], [])

    def test_stored_evidence_holds_no_http_header_or_body(self):
        evidence = self.make(keeper=self.keeper())
        secret = "Bearer " + "abcdefghijklmnop"
        lines = [
            log("10:00:01.000", "--> GET https://api.staging.example.test/v1/users?token=abc1234 HTTP/1.1", tag="OkHttp"),
            log("10:00:01.100", "Authorization: " + secret, tag="OkHttp"),
            log("10:00:01.200", '{"balance": 1234, "name": "Sample Person"}', tag="OkHttp"),
            log("10:00:01.300", "<-- 500 https://api.staging.example.test/v1/users (120ms)", tag="OkHttp"),
            log("10:00:02.000", "FATAL EXCEPTION: main", tag="AndroidRuntime", level="E"),
        ]
        for line in lines:
            see(evidence, line)
        shown = window(evidence, "12-16 10:00:02.000")[0]
        text = "\n".join(shown)
        for forbidden in ("Authorization", "abcdefghijklmnop", "balance", "Sample Person", "abc1234"):
            self.assertNotIn(forbidden, text)
        self.assertIn("api.staging.example.test/v1/users", text)
        self.assertIn("FATAL EXCEPTION", text)
        # nothing of it reaches the disk through a kept capture either
        evidence.boundary(HOME, "home", "12-16 10:00:01.500")
        evidence.capture_for("F-0001", "finding", "12-16 10:00:02.000")
        for path in self.folder.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"Authorization", path.read_bytes())


def _unpng(data):
    """(width, height, RGBA pixels with alpha 255) from the PNG this module writes."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    position, parts, size = 8, [], None
    while position < len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        body = data[position + 8:position + 8 + length]
        assert zlib.crc32(kind + body) & 0xFFFFFFFF == struct.unpack(">I", data[position + 8 + length:position + 12 + length])[0]
        if kind == b"IHDR":
            size = struct.unpack(">IIBBBBB", body)
            assert size[2:] == (8, 2, 0, 0, 0)
        elif kind == b"IDAT":
            parts.append(body)
        position += 12 + length
    scan = zlib.decompress(b"".join(parts))
    width, height = size[0], size[1]
    rows = [scan[i * (width * 3 + 1) + 1:(i + 1) * (width * 3 + 1)] for i in range(height)]
    flat = b"".join(rows)
    rgba = bytearray(width * height * 4)
    rgba[0::4], rgba[1::4], rgba[2::4], rgba[3::4] = flat[0::3], flat[1::3], flat[2::3], b"\xff" * (width * height)
    return width, height, bytes(rgba)


class PngTest(unittest.TestCase):
    def test_png_round_trip(self):
        width, height, pixels = parse_screencap(raw(7, 5, pixel=(9, 8, 7), header=16))
        self.assertEqual(_unpng(png_bytes(width, height, pixels)), (7, 5, pixels))


if __name__ == "__main__":
    unittest.main()
