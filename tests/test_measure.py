import threading
import unittest
from pathlib import Path

from strata import measure
from strata.measure import (
    Meter,
    parse_gfxinfo,
    parse_launch_ms,
    parse_meminfo_pss,
    parse_proc_lives,
    parse_proc_stat,
    parse_ps_rss,
)
from tests.fakes import FakeDevice

FIXTURES = Path(__file__).parent / "fixtures" / "device"
RECORDED = FIXTURES / "xiaomi-25080RABDG-api37"
WRITTEN = FIXTURES / "written" / "measure"
PACKAGE = "com.etisalat"
SEP = "\n---strata---\n"


def recorded(name):
    return (RECORDED / name).read_text(encoding="utf-8")


def written(name):
    return (WRITTEN / name).read_text(encoding="utf-8")


def gfx_text(pid, total, janky, histogram, legacy=None, **causes):
    """Made-up gfxinfo text for one process life."""
    lines = [
        f"** Graphics info for pid {pid} [{PACKAGE}] **",
        f"Total frames rendered: {total}",
        f"Janky frames: {janky} (1.00%)",
    ]
    if legacy is not None:
        lines.append(f"Janky frames (legacy): {legacy} (50.00%)")
    for label, value in causes.items():
        lines.append(f"Number {label.replace('_', ' ')}: {value}")
    lines.append("HISTOGRAM: " + " ".join(f"{ms}ms={n}" for ms, n in histogram.items()))
    return "\n".join(lines)


def stat_line(pid, utime, stime, name=PACKAGE, start=5):
    return f"{pid} ({name}) S 1648 1648 0 0 -1 4194624 269624 0 68 0 {utime} {stime} 0 0 10 -10 119 0 {start} 5 191114 5 1 1 0 0 0 0 4612 1 5 0 0 0 17 6 0 0 0 0 0 0 0 0 0 0 0 0 0"


def ps_text(*rows):
    return "PID    RSS NAME\n" + "\n".join(f"{pid} {rss} {name}" for pid, rss, name in rows)


def joined(gfx="", stat="", ps="", meminfo=None):
    parts = [gfx, stat, ps] + ([meminfo] if meminfo is not None else [])
    return SEP.join(parts)


def meter_with(*answers_by_pids, **kwargs):
    """A Meter on a FakeDevice; each item is (pids, output, pss) for one boundary."""
    device = FakeDevice()
    for pids, output, pss in answers_by_pids:
        device.answers[measure.boundary_command(PACKAGE, pids, pss=pss)] = output
    return Meter(device, PACKAGE, **kwargs), device


class ParseTest(unittest.TestCase):
    def test_gfxinfo_headline_is_the_deadline_janky_figure(self):
        # FR-M1
        figures = parse_gfxinfo(recorded("gfxinfo.txt"))
        self.assertEqual(figures["total"], 10697)
        self.assertEqual(figures["janky"], 30)
        self.assertEqual(figures["janky_pct"], 0.28)
        self.assertEqual(figures["janky_legacy"], 9117)
        self.assertEqual(figures["janky_legacy_pct"], 85.23)
        self.assertEqual(figures["pid"], 31687)
        meter, _ = meter_with(([31687], joined(recorded("gfxinfo.txt")), False))
        meter.boundary([31687], 100)
        frames = meter.summary()["frames"]
        self.assertEqual((frames["total"], frames["janky"], frames["jankyPct"]), (10697, 30, 0.28))
        self.assertEqual((frames["jankyLegacy"], frames["jankyLegacyPct"]), (9117, 85.23))
        self.assertEqual([frames[k] for k in ("p50Ms", "p90Ms", "p95Ms", "p99Ms")], [14, 18, 22, 48])

    def test_gfxinfo_before_android_12_has_one_janky_figure(self):
        # FR-M1
        figures = parse_gfxinfo(written("gfxinfo-api30.txt"))
        self.assertEqual((figures["total"], figures["janky"], figures["janky_pct"]), (1200, 36, 3.0))
        self.assertIsNone(figures["janky_legacy"])
        meter, _ = meter_with(([4100], joined(written("gfxinfo-api30.txt")), False))
        meter.boundary([4100], 10)
        frames = meter.summary()["frames"]
        self.assertEqual((frames["janky"], frames["jankyPct"]), (36, 3.0))
        self.assertIsNone(frames["jankyLegacy"])
        self.assertIsNone(frames["jankyLegacyPct"])

    def test_slow_frame_causes_are_read(self):
        # FR-M1
        figures = parse_gfxinfo(recorded("gfxinfo.txt"))
        self.assertEqual(
            figures["causes"],
            {"missedVsync": 27, "highInputLatency": 21302, "slowUiThread": 29, "slowBitmapUploads": 0, "slowDraw": 30},
        )
        self.assertEqual(parse_gfxinfo(written("gfxinfo-api30.txt"))["causes"]["slowDraw"], 9)

    def test_gfxinfo_without_figures_is_none(self):
        self.assertIsNone(parse_gfxinfo("No process found for: com.etisalat"))
        self.assertIsNone(parse_gfxinfo(""))

    def test_cpu_ticks_from_proc_stat(self):
        # FR-M2
        self.assertEqual(parse_proc_stat(recorded("proc-stat.txt")), {31687: 8609 + 2269})

    def test_starttime_is_read_from_field_22(self):
        # FR-M2: the start time tells one life of a pid from the next
        self.assertEqual(parse_proc_lives(stat_line(7, 10, 5, start=123)), {7: (123, 15)})
        self.assertEqual(parse_proc_lives(recorded("proc-stat.txt")), {31687: (None, 8609 + 2269)})
        self.assertEqual(parse_proc_stat(stat_line(7, 10, 5, start=123)), {7: 15})

    def test_proc_stat_name_with_spaces_and_brackets_and_noise(self):
        text = stat_line(5, 10, 5, name="a b) c") + "\ncat: /proc/9/stat: No such file or directory\n" + stat_line(6, 1, 1)
        self.assertEqual(parse_proc_stat(text), {5: 15, 6: 2})

    def test_rss_peak_and_trend_from_ps(self):
        # FR-M3 (parse side)
        self.assertEqual(parse_ps_rss(recorded("ps-rss.txt"), PACKAGE), {31687: 764456})
        text = ps_text((10, 1000, PACKAGE), (11, 500, PACKAGE + ":push"), (12, 9999, "com.other"), (13, 7, PACKAGE + "x"))
        self.assertEqual(parse_ps_rss(text, PACKAGE), {10: 1000, 11: 500})

    def test_total_pss_from_meminfo(self):
        # FR-M3 (parse side)
        self.assertEqual(parse_meminfo_pss(recorded("meminfo.txt")), 563032)
        older = "** MEMINFO in pid 1 [x] **\n        TOTAL   4321    1000     500     0   9000   100   50   50\n"
        self.assertEqual(parse_meminfo_pss(older), 4321)
        self.assertIsNone(parse_meminfo_pss("No process found for: com.etisalat"))

    def test_start_time_from_am_start(self):
        # FR-M4
        self.assertIsNone(parse_launch_ms(recorded("am-start-launch.txt")))
        self.assertEqual(parse_launch_ms("Status: ok\nLaunchState: COLD\nTotalTime: 432\nWaitTime: 440\nComplete"), 432)
        self.assertIsNone(parse_launch_ms(""))


class MeterTest(unittest.TestCase):
    def test_frame_counters_are_reset_at_test_start(self):
        # FR-M1
        device = FakeDevice()
        meter = Meter(device, PACKAGE)
        meter.start_test()
        self.assertEqual(len(device.log), 1)  # the reset, the starting CPU reading and the start PSS share one call (NFR-3)
        self.assertTrue(device.log[0].startswith(f"dumpsys gfxinfo {PACKAGE} reset; "))
        self.assertEqual(device.log[0], measure.start_command(PACKAGE, []))

    def test_start_test_forgets_the_last_test(self):
        meter, _ = meter_with(([1], joined(gfx_text(1, 100, 1, {10: 100})), False))
        meter.boundary([1], 50)
        meter.start_test()
        frames = meter.summary()["frames"]
        self.assertIsNone(frames["total"])

    def test_frames_are_summed_over_process_lives_and_percentiles_come_from_the_summed_histogram(self):
        # FR-M1
        life1 = gfx_text(100, 1000, 10, {10: 900, 50: 100}, legacy=100, Slow_UI_thread=4)
        life2 = gfx_text(200, 400, 3, {20: 400}, legacy=40, Slow_UI_thread=1)
        life2_later = gfx_text(200, 500, 5, {20: 500}, legacy=50, Slow_UI_thread=2)
        meter, _ = meter_with(
            ([100], joined(life1), False),
            ([100, 200], joined(life2), False),
            ([200], joined(life2_later), False),
        )
        meter.boundary([100], 300)
        meter.boundary([100, 200], 300)
        meter.boundary([200], 300)
        frames = meter.summary()["frames"]
        # the later reading of the same life replaces the earlier one; lives are added
        self.assertEqual(frames["total"], 1500)
        self.assertEqual(frames["janky"], 15)
        self.assertEqual(frames["jankyPct"], 1.0)
        self.assertEqual(frames["jankyLegacy"], 150)
        self.assertEqual(frames["causes"]["slowUiThread"], 6)
        # summed histogram {10: 900, 20: 500, 50: 100}; per-life percentiles averaged would not give these
        self.assertEqual((frames["p50Ms"], frames["p90Ms"], frames["p95Ms"], frames["p99Ms"]), (10, 20, 50, 50))

    def test_a_counter_that_goes_down_in_the_same_process_starts_a_new_life(self):
        meter, _ = meter_with(
            ([7], joined(gfx_text(7, 1000, 10, {10: 1000})), False),
        )
        meter.boundary([7], 10)
        meter.device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined(gfx_text(7, 200, 2, {10: 200}))
        meter.boundary([7], 10)
        self.assertEqual(meter.summary()["frames"]["total"], 1200)

    def test_cpu_is_summed_over_process_lives_and_marked_at_least_when_a_process_died(self):
        # FR-M2: 8609 + 2269 ticks = 108.78 s at 100 ticks a second
        first = joined("", recorded("proc-stat.txt"), recorded("ps-rss.txt"))
        meter, _ = meter_with(([31687], first, False))
        meter.boundary([31687], 2000)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 108.78)
        self.assertFalse(cpu["atLeast"])
        self.assertEqual(cpu["per1kEvents"], 54.39)
        # the process dies; a new one starts and burns 1000 + 500 ticks
        second = joined("", stat_line(32001, 1000, 500), ps_text((32001, 1000, PACKAGE)))
        meter.device.answers[measure.boundary_command(PACKAGE, [32001], pss=False)] = second
        meter.boundary([32001], 2000)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 123.78)
        self.assertTrue(cpu["atLeast"])
        self.assertEqual(cpu["per1kEvents"], 30.95)

    def test_cpu_counts_only_what_a_process_adds_during_the_test(self):
        # FR-M2: /proc/<pid>/stat counts from process start, so the starting reading is taken away
        start = measure.start_command(PACKAGE, [7])
        device = FakeDevice(answers={start: joined("", stat_line(7, 4000, 1000), "")})
        device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined("", stat_line(7, 4200, 1100), ps_text((7, 1000, PACKAGE)))
        meter = Meter(device, PACKAGE)
        meter.start_test([7])
        meter.boundary([7], 100)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 3.0)
        self.assertFalse(cpu["atLeast"])
        self.assertEqual(cpu["per1kEvents"], 30.0)
        # the next test on the same process starts from where this one ended
        device.answers[measure.start_command(PACKAGE, [7])] = joined("", stat_line(7, 4200, 1100), "")
        device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined("", stat_line(7, 4250, 1150), ps_text((7, 1000, PACKAGE)))
        meter.start_test([7])
        meter.boundary([7], 100)
        self.assertEqual(meter.summary()["cpu"]["seconds"], 1.0)

    def test_a_process_first_seen_after_test_start_counts_from_zero(self):
        # FR-M2
        device = FakeDevice(answers={measure.start_command(PACKAGE, [7]): joined("", stat_line(7, 4000, 0), "")})
        device.answers[measure.boundary_command(PACKAGE, [7, 8], pss=False)] = joined(
            "", stat_line(7, 4100, 0) + "\n" + stat_line(8, 150, 50), ps_text((7, 1, PACKAGE))
        )
        meter = Meter(device, PACKAGE)
        meter.start_test([7])
        meter.boundary([7, 8], 100)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 3.0)  # 100 ticks of pid 7 after the start, 200 ticks of pid 8 from zero
        self.assertFalse(cpu["atLeast"])

    def test_a_pid_that_fell_below_its_starting_value_was_reused_and_counts_from_zero(self):
        device = FakeDevice(answers={measure.start_command(PACKAGE, [7]): joined("", stat_line(7, 4000, 0), "")})
        device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined("", stat_line(7, 120, 30), "")
        meter = Meter(device, PACKAGE)
        meter.start_test([7])
        meter.boundary([7], 100)
        self.assertEqual(meter.summary()["cpu"]["seconds"], 1.5)

    def test_a_pid_reused_after_the_first_boundary_closes_the_old_life_and_marks_at_least(self):
        # FR-M2: same pid, another start time: the old life keeps its ticks, the new one counts from 0
        meter, _ = meter_with(([7], joined("", stat_line(7, 100, 0, start=5), ps_text((7, 1, PACKAGE))), False))
        meter.boundary([7], 10)
        meter.device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined(
            "", stat_line(7, 30, 10, start=900), ps_text((7, 1, PACKAGE)))
        meter.boundary([7], 10)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 1.4)  # 100 ticks of the old life plus 40 of the new one
        self.assertTrue(cpu["atLeast"])

    def test_a_pid_reused_after_test_start_takes_the_starting_value_from_the_old_life_only(self):
        device = FakeDevice(answers={measure.start_command(PACKAGE, [7]): joined("", stat_line(7, 4000, 0, start=5), "")})
        device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined("", stat_line(7, 5000, 0, start=5), "")
        meter = Meter(device, PACKAGE)
        meter.start_test([7])
        meter.boundary([7], 10)
        device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined("", stat_line(7, 6000, 0, start=900), "")
        meter.boundary([7], 10)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 70.0)  # 1000 ticks of the old life after the start, 6000 of the new one
        self.assertTrue(cpu["atLeast"])

    def test_package_name_is_checked_before_it_reaches_a_shell_string(self):
        # NFR-3: the name goes into a shell string
        for bad in ("com.x; rm -r /", "com", "com.x\n", "1com.x", "", "com..x", "$(id).x", "com.x\u0661"):
            with self.subTest(package=bad):
                with self.assertRaises(ValueError) as caught:
                    Meter(FakeDevice(), bad)
                self.assertIn("package", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            Meter(FakeDevice(), "com.x; rm -r /")
        self.assertIn("com.x; rm -r /", str(caught.exception))
        Meter(FakeDevice(), "com.etisalat_testing.x1")

    def test_app_pids_come_from_one_ps_call(self):
        # FR-M2: pids for the start call come from one ps
        device = FakeDevice(answers={"ps -A -o PID,RSS,NAME": ps_text((11, 5, PACKAGE), (12, 5, PACKAGE + ":remote"), (13, 5, PACKAGE + ".other"), (14, 5, "x"))})
        self.assertEqual(sorted(measure.app_pids(device, PACKAGE)), [11, 12])
        self.assertEqual(device.log, ["ps -A -o PID,RSS,NAME"])
        self.assertEqual(measure.app_pids(FakeDevice(), PACKAGE), [])

    def test_meter_remembers_the_pids_of_the_last_boundary(self):
        # FR-M3: the pids of the last boundary
        meter, _ = meter_with(([1, 2], joined("", "", ps_text((9, 5, PACKAGE + ":remote"), (3, 5, PACKAGE), (4, 5, "x"))), False))
        self.assertEqual(meter.pids, [])
        meter.boundary([1, 2], 10)
        self.assertEqual(meter.pids, [3, 9])

    def test_a_failed_boundary_call_keeps_the_pids_seen_before(self):
        # NFR-3: pids come from a ps that returned rows; a failed call says nothing about them
        meter, device = meter_with(([1], joined("", "", ps_text((3, 5, PACKAGE), (9, 5, PACKAGE + ":remote"))), False))
        meter.boundary([1], 10)
        device.on(measure.boundary_command(PACKAGE, [1], pss=False), lambda: (_ for _ in ()).throw(TimeoutError("no answer")))
        meter.boundary([1], 10)
        self.assertEqual(meter.pids, [3, 9])

    def test_a_ps_that_worked_but_shows_no_process_of_the_app_clears_the_pids(self):
        # FR-M3: the app died; rows of other apps prove the call worked, so the old pids are gone
        meter, device = meter_with(([1], joined("", "", ps_text((3, 5, PACKAGE), (9, 5, PACKAGE + ":remote"))), False))
        meter.boundary([1], 10)
        self.assertEqual(meter.pids, [3, 9])
        device.answers[measure.boundary_command(PACKAGE, [1], pss=False)] = joined("", "", ps_text((4, 5, "x"), (5, 5, "y")))
        meter.boundary([1], 10)
        self.assertEqual(meter.pids, [])

    def test_a_ps_without_a_well_formed_row_keeps_the_pids_seen_before(self):
        # NFR-3: empty or garbled output is a failed call, not proof that the app is gone
        meter, device = meter_with(([1], joined("", "", ps_text((3, 5, PACKAGE))), False))
        meter.boundary([1], 10)
        for text in ("", "PID RSS NAME", "ps: not found\nsomething odd"):
            device.answers[measure.boundary_command(PACKAGE, [1], pss=False)] = joined("", "", text)
            meter.boundary([1], 10)
            self.assertEqual(meter.pids, [3], text)

    def test_an_unreadable_start_time_with_ticks_below_the_life_seen_last_is_a_new_life(self):
        # FR-M2: pid reused and its start time unreadable: 30 < 150 cannot be the old life; count it from 0, at least
        device = FakeDevice(answers={measure.start_command(PACKAGE, [7]): joined("", stat_line(7, 100, 0, start=5), "")})
        meter = Meter(device, PACKAGE)
        meter.start_test([7])
        for stat in (stat_line(7, 150, 0, start=5), stat_line(7, 30, 0, start="x")):
            device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined("", stat, "")
            meter.boundary([7], 10)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 0.8)  # 50 ticks of the old life after the start plus 30 of the new one
        self.assertTrue(cpu["atLeast"])

    def test_a_start_time_read_again_after_an_unreadable_one_is_not_counted_twice(self):
        # FR-M2: 5/100, 5/150, unreadable/30 (a new life), then 9/45: the 30 ticks held without a start time
        # are the ones the later readable start time carries on, not a second count
        device = FakeDevice(answers={measure.start_command(PACKAGE, [7]): joined("", stat_line(7, 100, 0, start=5), "")})
        meter = Meter(device, PACKAGE)
        meter.start_test([7])
        for stat in (stat_line(7, 150, 0, start=5), stat_line(7, 30, 0, start="x"), stat_line(7, 45, 0, start=9)):
            device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined("", stat, "")
            meter.boundary([7], 10)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 0.95)  # 50 ticks of the first life plus 45 of the last
        self.assertTrue(cpu["atLeast"])

    def test_a_start_time_that_cannot_be_read_keeps_the_life_seen_last(self):
        # FR-M2: a start time that is None at a boundary is the same life as before, not a new process with all its ticks
        device = FakeDevice(answers={measure.start_command(PACKAGE, [7]): joined("", stat_line(7, 100, 0, start=5), "")})
        meter = Meter(device, PACKAGE)
        meter.start_test([7])
        for stat in (stat_line(7, 150, 0, start=5), stat_line(7, 200, 0, start="x")):
            device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined("", stat, "")
            meter.boundary([7], 10)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 1.0)  # 200 - 100 ticks of the one life
        self.assertFalse(cpu["atLeast"])

    def test_a_failed_boundary_call_keeps_device_call_failed_in_the_notes(self):
        # NFR-3: a failed call says why
        device = FakeDevice()
        device.on(measure.boundary_command(PACKAGE, [5], pss=True), lambda: (_ for _ in ()).throw(TimeoutError("no answer")))
        meter = Meter(device, PACKAGE)
        meter.boundary([5], 100, pss=True)
        notes = meter.summary()["notes"]
        for figure in ("frames", "cpu", "rssPeakMb", "pssEndMb"):
            self.assertIn("device call failed", notes[figure], figure)

    def test_no_end_reading_asked_says_why_in_the_notes(self):
        meter, _ = meter_with(([7], joined(gfx_text(7, 10, 0, {10: 10})), False))
        meter.boundary([7], 10)
        self.assertEqual(meter.summary()["notes"]["pssEndMb"],
                         "the test ended before the boundary after its last burst; the end reading was not taken")

    def test_no_histogram_note_when_no_frame_was_drawn(self):
        # FR-M1: total 0 has its own note; a percentile note on top would be noise
        meter, _ = meter_with(([7], joined(gfx_text(7, 0, 0, {})), False))
        meter.boundary([7], 10)
        notes = meter.summary()["notes"]
        self.assertNotIn("percentiles", notes)
        self.assertIn("frames", notes)

    def test_launch_ms_can_be_recorded_directly(self):
        # FR-M4
        meter, _ = meter_with()
        meter.record_launch_ms(812)
        self.assertEqual(meter.summary()["launchMs"], [812])
        self.assertNotIn("launchMs", meter.summary()["notes"])
        meter.record_launch_ms(None)
        summary = meter.summary()
        self.assertEqual(summary["launchMs"], [812, None])
        self.assertTrue(summary["notes"]["launchMs"])

    def test_a_process_gone_at_the_first_boundary_marks_cpu_at_least(self):
        device = FakeDevice(answers={measure.start_command(PACKAGE, [7, 8]): joined("", stat_line(7, 10, 0) + "\n" + stat_line(8, 10, 0), "")})
        device.answers[measure.boundary_command(PACKAGE, [8], pss=False)] = joined("", stat_line(8, 60, 0), "")
        meter = Meter(device, PACKAGE)
        meter.start_test([7, 8])
        meter.boundary([8], 100)
        cpu = meter.summary()["cpu"]
        self.assertEqual(cpu["seconds"], 0.5)
        self.assertTrue(cpu["atLeast"])

    def test_a_failed_start_call_becomes_a_note_on_frames_and_cpu(self):
        # FR-M1, FR-M2: the reset or the starting reading did not happen, so the figures may include earlier activity
        device = FakeDevice()
        device.on(measure.start_command(PACKAGE, [7]), lambda: (_ for _ in ()).throw(TimeoutError("reset refused")))
        device.answers[measure.boundary_command(PACKAGE, [7], pss=False)] = joined(
            gfx_text(7, 100, 1, {10: 100}), stat_line(7, 100, 0), ps_text((7, 1000, PACKAGE))
        )
        meter = Meter(device, PACKAGE)
        meter.start_test([7])
        meter.boundary([7], 100)
        notes = meter.summary()["notes"]
        self.assertIn("reset refused", notes["frames"])
        self.assertIn("reset refused", notes["cpu"])
        self.assertIn("reset refused", notes["pssStartMb"])

    def test_a_partial_histogram_gives_null_percentiles_and_a_note(self):
        # schema metrics: null with a note, never percentiles of part of the frames
        with_histogram = gfx_text(100, 1000, 10, {10: 900, 50: 100})
        without = gfx_text(200, 400, 3, {})
        meter, _ = meter_with(([100], joined(with_histogram), False), ([200], joined(without), False))
        meter.boundary([100], 100)
        meter.boundary([200], 100)
        summary = meter.summary()
        self.assertEqual(summary["frames"]["total"], 1400)
        for key in ("p50Ms", "p90Ms", "p95Ms", "p99Ms"):
            self.assertIsNone(summary["frames"][key])
        self.assertTrue(summary["notes"]["percentiles"])

    def test_a_cause_missing_in_one_process_life_is_null_with_a_note(self):
        first = gfx_text(100, 1000, 10, {10: 1000}, Slow_UI_thread=4, Missed_Vsync=2)
        second = gfx_text(200, 400, 3, {10: 400}, Slow_UI_thread=1)
        meter, _ = meter_with(([100], joined(first), False), ([200], joined(second), False))
        meter.boundary([100], 100)
        meter.boundary([200], 100)
        summary = meter.summary()
        self.assertEqual(summary["frames"]["causes"]["slowUiThread"], 5)
        self.assertIsNone(summary["frames"]["causes"]["missedVsync"])
        self.assertIn("missedVsync", summary["notes"]["causes"])

    def test_a_tick_rate_of_zero_falls_back_to_100(self):
        meter, _ = meter_with(([31687], joined("", recorded("proc-stat.txt")), False), clk_tck=0)
        meter.boundary([31687], 1000)
        self.assertEqual(meter.summary()["cpu"]["seconds"], 108.78)

    def test_pids_in_the_command_are_whole_numbers(self):
        self.assertIn("cat /proc/12/stat", measure.boundary_command(PACKAGE, ["12"], pss=False))
        with self.assertRaises(ValueError):
            measure.boundary_command(PACKAGE, ["1; reboot"], pss=False)

    def test_cpu_uses_the_tick_rate_the_caller_gives(self):
        meter, _ = meter_with(([31687], joined("", recorded("proc-stat.txt")), False), clk_tck=1000)
        meter.boundary([31687], 1000)
        self.assertEqual(meter.summary()["cpu"]["seconds"], 10.88)

    def test_a_requested_process_with_no_stat_marks_cpu_at_least(self):
        meter, _ = meter_with(([1, 2], joined("", stat_line(1, 100, 0)), False))
        meter.boundary([1, 2], 10)
        self.assertTrue(meter.summary()["cpu"]["atLeast"])

    def test_rss_peak_and_trend_from_ps(self):
        # FR-M3
        meter, _ = meter_with(
            ([1], joined("", "", ps_text((1, 512 * 1024, PACKAGE), (2, 256 * 1024, PACKAGE + ":push"), (3, 999999, "other"))), False)
        )
        first = meter.boundary([1], 10)
        self.assertEqual(first["rssMb"], 768.0)
        meter.device.answers[measure.boundary_command(PACKAGE, [1], pss=False)] = joined("", "", ps_text((1, 640 * 1024, PACKAGE)))
        second = meter.boundary([1], 10)
        self.assertEqual(second["rssMb"], 640.0)
        meter.device.answers[measure.boundary_command(PACKAGE, [1], pss=False)] = joined("", "", ps_text((1, 700 * 1024, PACKAGE)))
        meter.boundary([1], 10)
        memory = meter.summary()["memory"]
        self.assertEqual(memory["rssPeakMb"], 768.0)
        self.assertEqual(memory["rssTrendMb"], -68.0)

    def test_pss_at_test_start_and_at_a_boundary_that_asks_for_it(self):
        # FR-M3
        device = FakeDevice(answers={measure.start_command(PACKAGE, []): joined("", "", recorded("meminfo.txt"))})
        meter = Meter(device, PACKAGE)
        meter.start_test()
        device.answers[measure.boundary_command(PACKAGE, [1], pss=True)] = joined("", "", "", recorded("meminfo.txt").replace("563032", "600000"))
        meter.boundary([1], 10, pss=True)
        memory = meter.summary()["memory"]
        self.assertEqual(memory["pssStartMb"], 549.8)
        self.assertEqual(memory["pssEndMb"], 585.9)

    def test_start_time_recorded_per_launch(self):
        # FR-M4
        meter = Meter(FakeDevice(), PACKAGE)
        meter.start_test()
        meter.record_launch(recorded("am-start-launch.txt"))
        meter.record_launch("Status: ok\nTotalTime: 432\nComplete")
        summary = meter.summary()
        self.assertEqual(summary["launchMs"], [None, 432])
        self.assertIn("already running", summary["notes"]["launchMs"])

    def test_unreadable_figure_is_none_with_a_note_never_zero(self):
        # schema metrics
        answer = joined("No process found for: com.etisalat", "", "")
        meter, _ = meter_with(([5], answer, False))
        meter.boundary([5], 100)
        summary = meter.summary()
        self.assertIsNone(summary["frames"]["total"])
        self.assertIsNone(summary["frames"]["jankyPct"])
        self.assertIsNone(summary["frames"]["p50Ms"])
        self.assertIsNone(summary["cpu"]["seconds"])
        self.assertIsNone(summary["cpu"]["per1kEvents"])
        self.assertIsNone(summary["memory"]["rssPeakMb"])
        self.assertIsNone(summary["memory"]["rssTrendMb"])
        self.assertIsNone(summary["memory"]["pssEndMb"])
        for figure in ("frames", "cpu", "rssPeakMb", "pssEndMb"):
            self.assertTrue(summary["notes"][figure], figure)

    def test_a_failed_device_call_gives_none_and_a_note_not_an_error(self):
        device = FakeDevice()
        device.on(measure.boundary_command(PACKAGE, [5], pss=False), lambda: (_ for _ in ()).throw(TimeoutError("no answer")))
        meter = Meter(device, PACKAGE)
        result = meter.boundary([5], 100)
        self.assertIsNone(result["rssMb"])
        summary = meter.summary()
        self.assertIsNone(summary["frames"]["total"])
        self.assertIn("no answer", summary["notes"]["frames"])

    def test_summary_is_none_when_nothing_ran(self):
        self.assertIsNone(Meter(FakeDevice(), PACKAGE).summary())

    def test_one_device_call_per_boundary(self):
        # NFR-3
        meter, device = meter_with(([1, 2], joined(), False), ([1], joined("", "", "", ""), True))
        meter.boundary([1, 2], 10)
        self.assertEqual(
            device.log,
            [f"dumpsys gfxinfo {PACKAGE}; echo ---strata---; cat /proc/1/stat /proc/2/stat; echo ---strata---; ps -A -o PID,RSS,NAME"],
        )
        meter.boundary([1], 10, pss=True)
        self.assertEqual(len(device.log), 2)
        self.assertTrue(device.log[1].endswith(f"; echo ---strata---; dumpsys meminfo {PACKAGE}"))

    def test_a_boundary_with_no_pids_does_not_wait_on_input(self):
        self.assertIn("cat /dev/null", measure.boundary_command(PACKAGE, [], pss=False))

    def test_nothing_is_read_between_boundaries(self):
        # AGENTS: measuring never polls
        meter, device = meter_with(([1], joined(gfx_text(1, 10, 0, {10: 10})), False))
        meter.start_test()
        meter.boundary([1], 10)
        calls = list(device.log)
        threads = threading.active_count()
        for _ in range(3):
            meter.summary()
        self.assertEqual(device.log, calls)
        self.assertEqual(threading.active_count(), threads)

    def test_context_says_numbers_compare_only_on_the_same_device_and_build(self):
        # FR-M6
        meter = Meter(FakeDevice(), PACKAGE)
        context = meter.context("debug", 8888, "test", 31.5, 36.0, model="25080RABDG")
        self.assertEqual(
            (context["buildType"], context["versionCode"], context["backend"], context["batteryTempStartC"], context["batteryTempEndC"]),
            ("debug", 8888, "test", 31.5, 36.0),
        )
        self.assertEqual(context["device"], "25080RABDG")
        self.assertIn("same device and build type", context["note"])
        self.assertIn("debug builds are slower than release", context["note"])
        self.assertEqual(measure.context("release", 1, "test", None, None)["batteryTempStartC"], None)
        self.assertIn("battery temperature", measure.context("release", 1, "test", None, None)["notes"]["batteryTempStartC"])

    def test_noise_flag_for_heap_dump_or_hot_device(self):
        # FR-M7
        self.assertEqual(measure.noise(False, 30, 35), [])
        self.assertEqual(measure.noise(True, 30, 35), ["heap-dump"])
        self.assertEqual(measure.noise(False, 30, 41), ["hot-device"])
        self.assertEqual(measure.noise(False, 40, 30), ["hot-device"])
        self.assertEqual(measure.noise(True, 45, 45), ["heap-dump", "hot-device"])
        self.assertEqual(measure.noise(False, 38, 41, hot_c=45), [])
        self.assertEqual(measure.noise(False, None, None), [])
        meter = Meter(FakeDevice(), PACKAGE)
        meter.start_test()
        self.assertEqual(meter.noise(True, 30, 45), ["heap-dump", "hot-device"])
        self.assertEqual(meter.summary()["noise"], ["heap-dump", "hot-device"])


if __name__ == "__main__":
    unittest.main()
