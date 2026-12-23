import json
import os
import stat
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from strata import runfolder
from strata.errors import Refused


class RunFolderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "strata-runs"

    def make(self, *stamps):
        return [runfolder.new_run(self.root, datetime(*stamp)) for stamp in stamps]

    def test_run_folder_and_id_follow_the_clock(self):
        """FR-R1"""
        run_id, folder = runfolder.new_run(self.root, datetime(2026, 12, 16, 15, 55, 2))
        self.assertEqual(run_id, "run-20261216-155502")
        self.assertEqual(Path(folder), self.root / "2026-12-16_15-55-02")
        self.assertTrue(Path(folder).is_dir())

    def test_a_second_run_in_the_same_second_gets_its_own_folder(self):
        """FR-R1: `-2` on the folder and on the id; a third gets `-3`."""
        stamp = (2026, 12, 16, 15, 55, 2)
        first, second, third = self.make(stamp, stamp, stamp)
        self.assertEqual(first[0], "run-20261216-155502")
        self.assertEqual(second[0], "run-20261216-155502-2")
        self.assertEqual(Path(second[1]).name, "2026-12-16_15-55-02-2")
        self.assertEqual(third[0], "run-20261216-155502-3")
        self.assertEqual(len({str(first[1]), str(second[1]), str(third[1])}), 3)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_run_folders_are_private(self):
        """FR-S13"""
        self.addCleanup(os.umask, os.umask(0o022))
        _, folder = runfolder.new_run(self.root, datetime(2026, 12, 16, 15, 55, 2))
        self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)

    def test_a_run_is_found_by_id_folder_or_latest(self):
        first, second, other = self.make((2026, 12, 16, 9, 39, 0), (2026, 12, 16, 10, 0, 0), (2026, 12, 16, 10, 0, 0))
        (self.root / "index.json").write_text("{}")  # a file in the runs folder is not a run
        self.assertEqual(runfolder.find_run(self.root, first[0]), Path(first[1]))
        self.assertEqual(runfolder.find_run(self.root, Path(second[1]).name), Path(second[1]))
        self.assertEqual(runfolder.find_run(self.root, "latest"), Path(other[1]))
        self.assertEqual(runfolder.find_run(self.root, other[0]), Path(other[1]))

    def test_latest_counts_suffixes_as_numbers(self):
        stamp = (2026, 12, 16, 10, 0, 0)
        runs = self.make(*[stamp] * 11)
        self.assertEqual(runfolder.find_run(self.root, "latest"), Path(runs[-1][1]))
        self.assertEqual(Path(runs[-1][1]).name, "2026-12-16_10-00-00-11")

    def test_an_unknown_run_is_refused_naming_the_runs_folder(self):
        """FR-R8"""
        self.make((2026, 12, 16, 9, 39, 0))
        for ref in ("run-20200101-000000", "../x", ""):
            with self.subTest(ref=ref):
                with self.assertRaises(Refused) as caught:
                    runfolder.find_run(self.root, ref)
                self.assertIn(str(self.root), str(caught.exception))
        with self.assertRaises(Refused) as caught:  # no runs folder at all
            runfolder.find_run(self.root / "none", "latest")
        self.assertIn("none", str(caught.exception))

    def test_json_is_written_whole_or_not_at_all(self):
        """FR-K5"""
        self.root.mkdir()
        path = self.root / "results.json"
        runfolder.write_json(path, {"a": "ظهر", "n": 1})
        self.assertEqual(path.read_bytes().decode("utf-8"), '{"a": "ظهر", "n": 1}')
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with mock.patch("strata.files.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                runfolder.write_json(path, {"a": "new"})
        self.assertEqual(runfolder.read_json(path), {"a": "ظهر", "n": 1})
        self.assertEqual([p.name for p in self.root.iterdir()], ["results.json"])

    def test_a_locked_file_is_replaced_after_a_retry_on_windows(self):
        """FR-K5"""
        self.root.mkdir()
        path = self.root / "results.json"
        runfolder.write_json(path, {"a": "old"})
        real = os.replace
        calls = []

        def replace(source, target):
            calls.append(source)
            if len(calls) <= 2:
                raise PermissionError("in use by another process")
            real(source, target)

        sleeps = []
        with mock.patch("strata.files.os.replace", side_effect=replace):
            runfolder.write_json(path, {"a": "new"}, os_name="nt", sleep=sleeps.append)
        self.assertEqual(sleeps, [0.05, 0.05])
        self.assertEqual(runfolder.read_json(path), {"a": "new"})
        self.assertEqual([p.name for p in self.root.iterdir()], ["results.json"])

    def test_a_file_that_stays_locked_raises_and_keeps_the_old_one(self):
        """FR-K5"""
        self.root.mkdir()
        path = self.root / "results.json"
        runfolder.write_json(path, {"a": "old"})
        sleeps = []
        with mock.patch("strata.files.os.replace", side_effect=PermissionError("locked")) as replace:
            with self.assertRaises(PermissionError):
                runfolder.write_json(path, {"a": "new"}, os_name="nt", sleep=sleeps.append)
        self.assertEqual(replace.call_count, 10)
        self.assertEqual(len(sleeps), 9)
        self.assertEqual(runfolder.read_json(path), {"a": "old"})
        self.assertEqual([p.name for p in self.root.iterdir()], ["results.json"])

    def test_posix_does_not_retry(self):
        """FR-K5"""
        self.root.mkdir()
        path = self.root / "results.json"
        runfolder.write_json(path, {"a": "old"})
        sleeps = []
        with mock.patch("strata.files.os.replace", side_effect=PermissionError("denied")) as replace:
            with self.assertRaises(PermissionError):
                runfolder.write_json(path, {"a": "new"}, os_name="posix", sleep=sleeps.append)
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(sleeps, [])
        self.assertEqual([p.name for p in self.root.iterdir()], ["results.json"])

    def test_non_finite_numbers_are_written_as_null(self):
        """FR-K5"""
        self.root.mkdir()
        path = self.root / "r.json"
        data = {"a": float("nan"), "b": [1, float("inf"), {"c": float("-inf"), "d": 2.5}], "e": {"f": [float("nan")]}}
        runfolder.write_json(path, data)

        def refuse(name):
            raise AssertionError("not JSON: " + name)

        loaded = json.loads(path.read_text(encoding="utf-8"), parse_constant=refuse)
        self.assertEqual(loaded, {"a": None, "b": [1, None, {"c": None, "d": 2.5}], "e": {"f": [None]}})

    def test_a_symlinked_folder_is_not_a_run(self):
        """FR-R1"""
        if os.name == "nt":
            self.skipTest("symlinks need a privilege on Windows")
        self.root.mkdir()
        real = self.root / "2026-12-16_10-00-00"
        real.mkdir()
        (self.root / "2026-12-16_11-00-00").symlink_to(real, target_is_directory=True)
        self.assertEqual(runfolder._runs(self.root), ["2026-12-16_10-00-00"])

    def test_a_junction_is_not_a_run_where_python_can_tell(self):
        """FR-R1"""
        self.root.mkdir()
        (self.root / "2026-12-16_10-00-00").mkdir()
        with mock.patch.object(os.path, "isjunction", create=True, return_value=True):
            self.assertEqual(runfolder._runs(self.root), [])

    def test_non_ascii_digits_do_not_make_a_run_folder(self):
        """FR-R1"""
        self.root.mkdir()
        name = "\u0662\u0660\u0662\u0666-12-16_10-00-00"
        (self.root / name).mkdir()
        self.assertEqual(runfolder._runs(self.root), [])
        self.assertIsNone(runfolder.run_id_of(name))

    def test_very_deep_json_is_refused_naming_the_file(self):
        self.root.mkdir()
        path = self.root / "deep.json"
        path.write_text("[" * 100000, encoding="utf-8")
        with self.assertRaises(Refused) as caught:
            runfolder.read_json(path)
        self.assertIn("deep.json", str(caught.exception))

    def test_json_that_cannot_be_encoded_leaves_the_old_file(self):
        self.root.mkdir()
        path = self.root / "r.json"
        runfolder.write_json(path, {"a": 1})
        with self.assertRaises(TypeError):
            runfolder.write_json(path, {"a": object()})
        self.assertEqual(runfolder.read_json(path), {"a": 1})
        self.assertEqual([p.name for p in self.root.iterdir()], ["r.json"])

    def test_reading_a_missing_or_broken_json_is_refused_naming_the_file(self):
        self.root.mkdir()
        broken = self.root / "results.json"
        broken.write_text("{not json")
        for path in (broken, self.root / "missing.json"):
            with self.subTest(path=path.name):
                with self.assertRaises(Refused) as caught:
                    runfolder.read_json(path)
                self.assertIn(path.name, str(caught.exception))

    def test_events_are_read_on_from_where_the_last_read_ended_and_a_partial_line_waits(self):
        """FR-C6, FR-U7"""
        folder = self.root / "r"
        folder.mkdir(parents=True)
        self.assertEqual(runfolder.read_events(folder), ([], 0))  # not created yet
        log = folder / runfolder.EVENTS
        log.write_bytes(b'{"type": "run-started", "tests": 1}\n{"type": "burst", "n"')
        events, next_index = runfolder.read_events(folder)
        self.assertEqual(events, [{"type": "run-started", "tests": 1}])
        self.assertEqual(next_index, len(b'{"type": "run-started", "tests": 1}\n'))
        with log.open("ab") as handle:
            handle.write(b': 1}\nthis is not json\n{"type": "run-ended"}\n')
        events, next_index = runfolder.read_events(folder, next_index)
        self.assertEqual(events, [{"type": "burst", "n": 1}, {"type": "run-ended"}])  # the unreadable line is skipped
        self.assertEqual(next_index, log.stat().st_size)  # and not read again
        self.assertEqual(runfolder.read_events(folder, next_index), ([], next_index))
        self.assertEqual(runfolder.read_events(folder, 10 ** 9), ([], 10 ** 9))  # a number the page made up
        everything, _ = runfolder.read_events(folder)
        self.assertEqual(len(everything), 3)

    def test_a_line_that_is_not_an_object_is_skipped(self):
        folder = self.root / "r"
        folder.mkdir(parents=True)
        (folder / runfolder.EVENTS).write_bytes(b'[1]\n"x"\n{"type": "a"}\n\xff\xfe\n')
        self.assertEqual(runfolder.read_events(folder)[0], [{"type": "a"}])

    def test_the_last_events_are_found_from_the_end_of_a_long_file(self):
        folder = self.root / "r"
        folder.mkdir(parents=True)
        lines = ['{"type": "test-started", "test": "t1"}'] + ['{"type": "burst", "n": %d}' % n for n in range(5000)] + ['{"type": "finding"}']
        (folder / runfolder.EVENTS).write_text("\n".join(lines) + "\n")
        self.assertEqual(runfolder.last_events(folder, ("burst",)), [{"type": "burst", "n": 4999}, {"type": "finding"}])
        self.assertEqual(runfolder.last_events(folder, ("test-started",))[0], {"type": "test-started", "test": "t1"})  # far from the end
        self.assertEqual(len(runfolder.last_events(folder, ("run-ended",))), 5002)
        self.assertEqual(runfolder.last_events(self.root / "none", ("burst",)), [])

    def test_stop_requests_count_up_to_two(self):
        """FR-K4"""
        folder = self.root / "r"
        folder.mkdir(parents=True)
        self.assertEqual(runfolder.stop_level(folder), 0)
        self.assertEqual(runfolder.request_stop(folder), 1)
        self.assertEqual(runfolder.stop_level(folder), 1)
        self.assertEqual(runfolder.request_stop(folder), 2)
        self.assertEqual(runfolder.request_stop(folder), 2)
        self.assertEqual(runfolder.stop_level(folder), 2)
        self.assertEqual((folder / runfolder.STOP).read_text().count("\n"), 3)  # one line per request

    def test_the_pid_file_holds_the_pid_of_the_running_process(self):
        folder = self.root / "r"
        folder.mkdir(parents=True)
        self.assertIsNone(runfolder.read_pid(folder))
        runfolder.write_pid(folder, 4321)
        self.assertEqual(json.loads((folder / runfolder.PID).read_text()), {"pid": 4321})
        self.assertEqual(runfolder.read_pid(folder), 4321)
        runfolder.write_pid(folder)
        self.assertEqual(runfolder.read_pid(folder), os.getpid())
        (folder / runfolder.PID).write_text("garbage")
        self.assertIsNone(runfolder.read_pid(folder))

    def test_clear_pid_removes_the_file_and_is_quiet_when_it_is_missing(self):
        folder = self.root / "r"
        folder.mkdir(parents=True)
        runfolder.clear_pid(folder)
        runfolder.write_pid(folder, 4321)
        runfolder.clear_pid(folder)
        self.assertFalse((folder / runfolder.PID).exists())

    def test_file_names_are_the_shared_names(self):
        self.assertEqual(
            [runfolder.EVENTS, runfolder.RESULTS, runfolder.REPORT, runfolder.REPORT_SHAREABLE, runfolder.REQUEST,
             runfolder.PID, runfolder.STOP, runfolder.LOG, runfolder.TESTS, runfolder.INDEX],
            ["events.ndjson", "results.json", "report.html", "report-shareable.html", "request.json",
             "run.pid", "stop", "strata.log", "tests", "index.json"])


if __name__ == "__main__":
    unittest.main()
