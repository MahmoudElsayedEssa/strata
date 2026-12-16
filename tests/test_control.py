import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from strata import control, runfolder
from strata.errors import Refused

RUN_ID = "run-20261216-155502"
FOLDER_NAME = "2026-12-16_15-55-02"


class FakeProcess:
    pid = 4242


class FakePopen:
    """Records the call; never starts anything."""

    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return FakeProcess()


class FakeClock:
    """Time moves only when the code sleeps."""

    def __init__(self):
        self.now = 100.0
        self.sleeps = []
        self.on_sleep = None

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        if self.on_sleep:
            self.on_sleep(len(self.sleeps))


class FakeSignal:
    """A `signal` module; `SIGBREAK` exists only when asked (Windows)."""
    SIGINT = 2

    def __init__(self, with_break=True):
        self.handlers = {self.SIGINT: "old-int"}
        if with_break:
            self.SIGBREAK = 21
            self.handlers[21] = "old-break"

    def getsignal(self, number):
        return self.handlers[number]

    def signal(self, number, handler):
        self.handlers[number] = handler


class ControlTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "strata-runs"
        self.folder = self.root / FOLDER_NAME
        self.folder.mkdir(parents=True)

    def events(self, *records):
        with open(self.folder / runfolder.EVENTS, "w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record) + "\n")

    def results(self, **fields):
        data = {"schema": "strata/1", "runId": RUN_ID, "folder": FOLDER_NAME, "status": "completed", "reason": None,
                "exitCode": 0, "restored": True, "tests": [], "findings": []}
        data.update(fields)
        runfolder.write_json(self.folder / runfolder.RESULTS, data)

    def status(self, alive=lambda pid: True, ref="latest"):
        return control.status(self.root, ref, alive=alive)

    # detach

    def test_detach_starts_its_own_process_and_returns_at_once(self):
        """FR-C6"""
        popen = FakePopen()
        pid = control.detach(self.folder, popen=popen, os_name="posix", executable="/py/python")
        self.assertEqual(pid, 4242)
        self.assertEqual(len(popen.calls), 1)
        argv, kwargs = popen.calls[0]
        self.assertEqual(argv, ["/py/python", "-m", "strata", "run", "--from-request", str(self.folder)])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue((self.folder / runfolder.LOG).exists())
        self.assertIs(kwargs["stdout"], kwargs["stderr"])
        if os.name != "nt":
            mode = stat.S_IMODE(os.stat(self.folder / runfolder.LOG).st_mode)
            self.assertEqual(mode, 0o600)

    def test_detach_appends_to_the_log_of_the_folder(self):
        """FR-C6: a log that is already there is not cut."""
        (self.folder / runfolder.LOG).write_bytes(b"before\n")

        class Writing(FakePopen):
            def __call__(inner, argv, **kwargs):
                kwargs["stdout"].write(b"after\n")
                kwargs["stdout"].flush()
                return super().__call__(argv, **kwargs)

        control.detach(self.folder, popen=Writing(), os_name="posix", executable="python")
        self.assertEqual((self.folder / runfolder.LOG).read_bytes(), b"before\nafter\n")

    def test_detach_uses_a_new_session_on_posix_and_detached_flags_on_windows(self):
        """NFR-4"""
        posix = FakePopen()
        control.detach(self.folder, popen=posix, os_name="posix", executable="python")
        kwargs = posix.calls[0][1]
        self.assertTrue(kwargs["start_new_session"])
        self.assertNotIn("creationflags", kwargs)
        windows = FakePopen()
        control.detach(self.folder, popen=windows, os_name="nt", executable="python")
        kwargs = windows.calls[0][1]
        self.assertEqual(kwargs["creationflags"], 0x00000008 | 0x00000200 | 0x08000000)
        self.assertTrue(kwargs["close_fds"])
        self.assertNotIn("start_new_session", kwargs)

    # status

    def test_status_of_a_finished_run_comes_from_results_json(self):
        """FR-R9"""
        self.results(
            status="completed-with-findings", reason="2 findings", exitCode=1, restored=True,
            tests=[{"id": "t1", "state": "found"}, {"id": "t2", "state": "passed"}, {"id": "t3", "state": "found"}],
            findings=[{"id": "F-0001", "kind": "crash"}, {"id": "F-0002", "kind": "anr"}, {"id": "F-0003", "kind": "crash"}])
        self.events({"type": "run-ended", "status": "completed-with-findings", "exitCode": 1})
        result = self.status(alive=lambda pid: self.fail("a finished run needs no process check"))
        self.assertEqual(result["runId"], RUN_ID)
        self.assertEqual(result["folder"], FOLDER_NAME)
        self.assertEqual(result["status"], "completed-with-findings")
        self.assertEqual(result["reason"], "2 findings")
        self.assertEqual(result["exitCode"], 1)
        self.assertIs(result["restored"], True)
        self.assertEqual(result["tests"], {"found": 2, "passed": 1})
        self.assertEqual(result["findings"], {"crash": 2, "anr": 1})
        self.assertFalse(result["alive"])
        self.assertEqual(result["stopRequested"], 0)
        self.assertIsNone(result["current"])

    def test_status_of_a_running_run_names_the_current_test_and_burst(self):
        """FR-U7"""
        self.results(status="running", reason=None, exitCode=None, restored=None,
                     tests=[{"id": "t1", "state": "passed"}])
        runfolder.write_pid(self.folder, 77)
        self.events(
            {"type": "run-started", "runId": RUN_ID, "tests": 3},
            {"type": "test-started", "test": "t1"}, {"type": "burst", "test": "t1", "burst": 1},
            {"type": "test-ended", "test": "t1", "state": "passed", "reason": None},
            {"type": "test-started", "test": "t2"}, {"type": "burst", "test": "t2", "burst": 1},
            {"type": "burst", "test": "t2", "burst": 2})
        runfolder.request_stop(self.folder)
        seen = []
        result = self.status(alive=lambda pid: seen.append(pid) or True)
        self.assertEqual(result["status"], "running")
        self.assertEqual(result["current"], {"test": "t2", "burst": 2})
        self.assertTrue(result["alive"])
        self.assertEqual(result["stopRequested"], 1)
        self.assertEqual(result["tests"], {"passed": 1})
        self.assertEqual(seen, [77])

    def test_a_run_whose_process_is_gone_is_reported_interrupted(self):
        """FR-R9: files unchanged."""
        self.results(status="running", reason=None, exitCode=None, restored=None)
        runfolder.write_pid(self.folder, 77)
        self.events({"type": "run-started", "runId": RUN_ID, "tests": 1}, {"type": "test-started", "test": "t1"})
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        result = self.status(alive=lambda pid: False)
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["reason"], "The run process (pid 77) ended without closing the run; "
                                           "run `strata restore` if the device was not put back.")
        self.assertEqual(result["exitCode"], 3)
        self.assertIsNone(result["restored"])
        self.assertFalse(result["alive"])
        self.assertEqual(result["current"], {"test": "t1", "burst": None})
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, before)

    def test_a_run_with_a_closed_run_log_is_not_called_interrupted(self):
        """FR-R9: `run-ended` written, results.json still being finished: the event's status counts."""
        self.results(status="running", reason=None, exitCode=None, restored=None)
        runfolder.write_pid(self.folder, 77)
        self.events({"type": "run-ended", "status": "completed", "exitCode": 0})
        result = self.status(alive=lambda pid: False)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["exitCode"], 0)

    def test_a_run_not_started_yet_is_running_starting(self):
        self.assertEqual(self.status()["status"], "running")
        self.assertEqual(self.status()["reason"], "starting")
        self.assertFalse(self.status()["alive"])
        self.assertIsNone(self.status()["current"])

    # wait

    def test_wait_returns_when_the_run_ends(self):
        """FR-C6"""
        fake = FakeClock()
        runfolder.write_pid(self.folder, 77)

        def finish(count):
            if count == 3:
                self.results()

        fake.on_sleep = finish
        result = control.wait(self.root, "latest", 60, fake.clock, fake.sleep, poll=2.0, alive=lambda pid: True)
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("waited", result)
        self.assertEqual(fake.sleeps, [2.0, 2.0, 2.0])

    def test_wait_timeout_returns_the_running_status(self):
        """FR-C6"""
        fake = FakeClock()
        runfolder.write_pid(self.folder, 77)
        result = control.wait(self.root, "latest", 5, fake.clock, fake.sleep, poll=2.0, alive=lambda pid: True)
        self.assertEqual(result["status"], "running")
        self.assertEqual(result["waited"], "timeout")
        self.assertEqual(sum(fake.sleeps), 6.0)

    def test_wait_never_touches_a_device(self):
        """NFR-3: no device or adb is given; only the clock moves and files are read."""
        fake = FakeClock()
        runfolder.write_pid(self.folder, 77)
        before = fake.now
        control.wait(self.root, "latest", 3, fake.clock, fake.sleep, poll=1.0, alive=lambda pid: True)
        self.assertGreater(fake.now, before)
        imported = [name for name in vars(control) if name in ("adb", "device", "prepare", "journal")]
        self.assertEqual(imported, [])

    # stop

    def test_the_first_stop_asks_to_finish_and_the_second_to_stop_at_once(self):
        """FR-K4"""
        runfolder.write_pid(self.folder)  # this process: alive
        first = control.stop(self.root, "latest")
        self.assertEqual(first, {"runId": RUN_ID, "level": 1,
                                 "meaning": "finish the current step, put the device back, write the report"})
        second = control.stop(self.root, "latest")
        self.assertEqual(second["level"], 2)
        self.assertEqual(second["meaning"], "stop at once; the device is still put back")
        self.assertEqual(runfolder.stop_level(self.folder), 2)

    def test_stop_of_an_ended_run_is_refused(self):
        self.results(status="completed", exitCode=0)
        with self.assertRaises(Refused) as caught:
            control.stop(self.root, RUN_ID)
        self.assertEqual(str(caught.exception), "Run %s has already ended (completed)." % RUN_ID)
        self.assertEqual(runfolder.stop_level(self.folder), 0)

    def test_stop_source_reads_the_file_and_ctrl_c(self):
        """FR-K4"""
        source = control.StopSource(self.folder)
        self.assertEqual(source(), 0)
        runfolder.request_stop(self.folder)
        self.assertEqual(source(), 1)
        other = control.StopSource(self.folder)
        runfolder.request_stop(self.folder)
        self.assertEqual(other(), 2)
        fresh_folder = self.root / "2026-12-16_16-00-00"
        fresh_folder.mkdir()
        interrupt = control.StopSource(fresh_folder)
        interrupt.interrupted()
        self.assertEqual(interrupt(), 1)
        with self.assertRaises(KeyboardInterrupt):
            interrupt.interrupted()
        self.assertEqual(interrupt(), 2)

    def test_stop_source_install_handles_ctrl_c_and_puts_the_old_handlers_back(self):
        """FR-K4"""
        for with_break in (True, False):
            with self.subTest(sigbreak=with_break):
                fake = FakeSignal(with_break)
                source = control.StopSource(self.folder)
                restore = source.install(fake)
                self.assertTrue(callable(fake.handlers[2]))
                if with_break:
                    self.assertTrue(callable(fake.handlers[21]))
                fake.handlers[2](2, None)
                self.assertEqual(source(), 1)
                restore()
                self.assertEqual(fake.handlers[2], "old-int")
                if with_break:
                    self.assertEqual(fake.handlers[21], "old-break")

    # refusals

    def test_an_unknown_run_is_refused(self):
        """FR-R8"""
        for call in (lambda: control.status(self.root, "run-20000101-000000"),
                     lambda: control.stop(self.root, "nope"),
                     lambda: control.wait(self.root, "nope", 1, lambda: 0.0, lambda s: None)):
            with self.subTest(call=call):
                with self.assertRaises(Refused):
                    call()
        with self.assertRaises(Refused):
            control.status(self.root / "empty", "latest")


if __name__ == "__main__":
    unittest.main()
