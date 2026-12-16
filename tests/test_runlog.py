import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strata.runlog import RunLog


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class RunLogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "strata-runs"
        self.folder = self.root / "run-1"
        self.clock = Clock()

    def test_each_event_is_one_json_line_on_disk_at_once(self):
        log = RunLog(self.folder, self.clock)
        self.addCleanup(log.close)
        with mock.patch("strata.runlog.os.fsync", wraps=os.fsync) as synced:
            self.clock.now = 102.5
            log.emit("recovery", test="t1", burst=2, detail="ظهر خطأ")
            self.assertEqual(synced.call_count, 1)
            # another open sees the line before the log is closed
            lines = (self.folder / "events.ndjson").read_bytes().decode("utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0]), {"t": 2.5, "type": "recovery", "test": "t1", "burst": 2, "detail": "ظهر خطأ"})
            self.assertIn("ظهر خطأ", lines[0])  # kept as written, not \u escapes
            log.emit("test-ended", test="t1", state="passed", reason=None)
            self.assertEqual(synced.call_count, 2)
        lines = (self.folder / "events.ndjson").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x)["type"] for x in lines], ["recovery", "test-ended"])

    def test_emit_returns_the_record_it_wrote(self):
        log = RunLog(self.folder, self.clock)
        self.addCleanup(log.close)
        self.clock.now = 101.25
        record = log.emit("burst", test="t1", burst=1, t=999)
        line = json.loads((self.folder / "events.ndjson").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(record, line)
        self.assertEqual(record, {"t": 1.25, "type": "burst", "test": "t1", "burst": 1})
        record["burst"] = 7  # the caller's copy is its own: the log's line was already written
        self.assertEqual(line["burst"], 1)

    def test_a_field_named_t_or_type_cannot_overwrite_the_time_and_type(self):
        log = RunLog(self.folder, self.clock)
        self.addCleanup(log.close)
        self.clock.now = 101.0
        log.emit("recovery", t=999, detail="x")
        line = json.loads((self.folder / "events.ndjson").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((line["t"], line["type"], line["detail"]), (1.0, "recovery", "x"))
        with self.assertRaises(TypeError):  # `type` is the first argument, so it cannot also be a field
            log.emit("recovery", type="evil")

    def test_a_second_log_on_the_same_folder_appends(self):
        first = RunLog(self.folder, self.clock)
        first.emit("run-started", runId="r", tests=1)
        first.close()
        second = RunLog(self.folder, self.clock)
        second.emit("run-ended", status="completed", exitCode=0)
        second.close()
        text = (self.folder / "events.ndjson").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x)["type"] for x in text], ["run-started", "run-ended"])

    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_run_and_test_folders_are_private(self):
        self.root.mkdir(parents=True)
        os.chmod(self.root, 0o755)
        log = RunLog(self.folder, self.clock)
        self.addCleanup(log.close)
        log.emit("run-started", runId="r", tests=1)
        test = log.test_folder("t1")
        for path in (self.root, self.folder, self.folder / "tests", test, test / "bursts"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700, path)
        self.assertEqual(stat.S_IMODE((self.folder / "events.ndjson").stat().st_mode) & 0o077, 0)

    def test_test_folder_has_a_bursts_folder(self):
        log = RunLog(self.folder, self.clock)
        self.addCleanup(log.close)
        test = log.test_folder("t7")
        self.assertEqual(test, self.folder / "tests" / "t7")
        self.assertTrue((test / "bursts").is_dir())
        self.assertEqual(log.test_folder("t7"), test)  # asking twice is fine

    def test_a_test_id_cannot_leave_the_run_folder(self):
        log = RunLog(self.folder, self.clock)
        self.addCleanup(log.close)
        for bad in ("../x", "a/b", "", "t1\\..", "."):
            with self.assertRaises(ValueError, msg=bad):
                log.test_folder(bad)
        self.assertFalse((self.folder.parent / "x").exists())


if __name__ == "__main__":
    unittest.main()
