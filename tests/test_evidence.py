import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from strata import redact
from strata.captures import CapturePolicy
from strata.evidence import Evidence, parse_screencap, png_bytes
from strata.logstream import Keeper
from tests.fakes import FakeDevice

PACKAGE = "com.etisalat"
HOME = "com.etisalat/.mvvm.presentation.screens.home.MainActivity"
CARD = "com.etisalat/com.etisalat.view.pay.SubscribeUsingNewCardActivity"
PID = 31687


def raw(width=4, height=3, pixel=(10, 20, 30), header=12, fmt=1):
    head = struct.pack("<III", width, height, fmt) + (b"\0\0\0\0" if header == 16 else b"")
    return head + bytes(pixel + (255,)) * (width * height)


def log(time, message, tag="App", pid=PID, level="I"):
    return "%s %5d %5d %s %s: %s" % ("12-16 " + time, pid, pid, level, tag, message)


def profile():
    return {"http_patterns": dict(redact.DEFAULT_HTTP_PATTERNS), "http_tags": list(redact.HTTP_TAGS),
            "redact_patterns": []}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "tests" / "t1"

    def make(self, policy=None, device=None, keeper=None, ui_dump=None):
        self.device = device or FakeDevice(binary={"screencap": raw()})
        self.policy = policy or CapturePolicy([], False)
        return Evidence(self.device, self.policy, self.folder, keeper=keeper, ui_dump=ui_dump)

    def files(self):
        return sorted(str(p.relative_to(self.folder)) for p in self.folder.rglob("*") if p.is_file()) \
            if self.folder.exists() else []


class ScreenshotTest(Case):
    def test_screenshot_is_taken_raw_with_exec_out(self):
        evidence = self.make()
        evidence.boundary(HOME, "home", "12-16 10:00:01.000")
        self.assertEqual(self.device.log, ["exec-out screencap"])
        self.assertFalse(any("-p" in entry.split() for entry in self.device.log))
        # the 12-byte and the 16-byte header (a colour-space field on newer Android) both read
        for header in (12, 16):
            width, height, pixels = parse_screencap(raw(5, 2, header=header))
            self.assertEqual((width, height, len(pixels)), (5, 2, 40))
        with self.assertRaises(ValueError):
            parse_screencap(b"\x01\x02")
        with self.assertRaises(ValueError):
            parse_screencap(raw(5, 2)[:-3])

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
        evidence = self.make(device=FakeDevice(binary={"screencap": raw(pixel=(0, 0, 0))}))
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
        self.assertEqual((self.folder / result["file"]).read_text(encoding="utf-8"), "<hierarchy/>")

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

    def test_a_failing_dump_is_recorded_not_raised(self):
        def dump():
            raise RuntimeError("uiautomator died")

        result = self.make(ui_dump=dump).ui_dump_after_finding("F-0001", HOME, "home")
        self.assertEqual(result["state"], "withheld")
        self.assertIn("uiautomator died", result["reason"])
        self.assertIsNone(result["file"])


class LogWindowTest(Case):
    def keeper(self):
        keeper = Keeper(PACKAGE, profile())
        keeper.see_pids([PID])
        return keeper

    def test_log_window_is_30_seconds_before_to_5_after(self):
        evidence = self.make(keeper=self.keeper())
        for time in ("10:00:00.000", "10:00:29.999", "10:00:30.000", "10:00:55.000", "10:01:00.000",
                     "10:01:05.000", "10:01:05.001"):
            evidence.add_log(log(time, "line " + time))
        evidence.add_log(log("10:00:40.000", "other app", pid=999))
        window = evidence.log_window("12-16 10:00:30.000")
        self.assertEqual([line.split()[-1] for line in window], ["10:00:00.000", "10:00:29.999", "10:00:30.000"])
        window = evidence.log_window("12-16 10:01:00.000")
        self.assertEqual([line.split()[-1] for line in window], ["10:00:30.000", "10:00:55.000", "10:01:00.000", "10:01:05.000"])

    def test_old_lines_are_dropped_so_memory_stays_bounded(self):
        evidence = self.make(keeper=self.keeper())
        evidence.add_log(log("10:00:00.000", "old"))
        evidence.add_log(log("10:05:00.000", "new"))
        self.assertEqual(evidence.log_window("12-16 10:00:00.000"), [])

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
            evidence.add_log(line)
        window = evidence.log_window("12-16 10:00:02.000")
        text = "\n".join(window)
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
        width, height, pixels = parse_screencap(raw(7, 5, pixel=(9, 8, 7)))
        self.assertEqual(_unpng(png_bytes(width, height, pixels)), (7, 5, pixels))


if __name__ == "__main__":
    unittest.main()
