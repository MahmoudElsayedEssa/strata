import json
import os
import tempfile
import threading
import types
import unittest
from pathlib import Path
import time
from unittest import mock

from strata.errors import Refused
from strata import lock as lock_module
from strata.lock import DeviceLock, windows_alive, windows_pid_alive


def alive(_pid):
    return True


class DeviceLockTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def lock(self, serial="R5CT1234", run_id="run-1", is_alive=alive):
        return DeviceLock(serial, run_id, self.folder, alive=is_alive)

    def test_second_run_on_the_same_device_is_refused_with_the_first_run_id(self):
        first = self.lock(run_id="run-1")
        first.acquire()
        with self.assertRaises(Refused) as caught:
            self.lock(run_id="run-2").acquire()
        self.assertIn("run-1", str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_lock_is_per_device(self):
        self.lock("R5CT1234", "run-1").acquire()
        self.lock("emulator-5554", "run-2").acquire()
        self.lock("192.168.0.7:5555", "run-3").acquire()

    def test_release_frees_the_device(self):
        first = self.lock(run_id="run-1")
        first.acquire()
        first.release()
        self.lock(run_id="run-2").acquire()

    def test_release_is_safe_to_repeat_and_never_frees_another_runs_lock(self):
        first = self.lock(run_id="run-1")
        first.release()
        first.acquire()
        first.release()
        first.release()
        second = self.lock(run_id="run-2")
        second.acquire()
        first.release()
        with self.assertRaises(Refused) as caught:
            self.lock(run_id="run-3").acquire()
        self.assertIn("run-2", str(caught.exception))

    def test_lock_of_a_dead_process_is_taken_over(self):
        self.lock(run_id="run-1").acquire()
        seen = []

        def dead(pid):
            seen.append(pid)
            return False

        self.lock(run_id="run-2", is_alive=dead).acquire()
        self.assertEqual(seen, [os.getpid()])
        with self.assertRaises(Refused) as caught:
            self.lock(run_id="run-3").acquire()
        self.assertIn("run-2", str(caught.exception))

    def test_lock_file_is_created_exclusively(self):
        flags = []
        real_open = os.open

        def spy(path, flag, *args, **kwargs):
            flags.append(flag)
            return real_open(path, flag, *args, **kwargs)

        outcomes, barrier = [], threading.Barrier(2)

        def race(run_id):
            lock = self.lock(run_id=run_id)
            barrier.wait()
            try:
                lock.acquire()
                outcomes.append(("won", run_id))
            except Refused as refusal:
                outcomes.append(("refused", str(refusal)))

        with mock.patch("strata.lock.os.open", spy):
            threads = [threading.Thread(target=race, args=("run-%d" % n,)) for n in (1, 2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(sorted(o[0] for o in outcomes), ["refused", "won"])
        winner = next(o[1] for o in outcomes if o[0] == "won")
        loser_message = next(o[1] for o in outcomes if o[0] == "refused")
        self.assertIn(winner, loser_message)
        self.assertTrue(all(flag & os.O_EXCL for flag in flags))
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["R5CT1234.lock"])

    def test_lock_file_records_run_and_process(self):
        self.lock(run_id="run-1").acquire()
        files = list(self.folder.glob("*.lock"))
        self.assertEqual(len(files), 1)
        data = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(data, {"run_id": "run-1", "pid": os.getpid()})

    def test_unreadable_lock_file_is_refused_naming_the_file(self):
        self.lock(run_id="run-1").acquire()
        path = next(self.folder.glob("*.lock"))
        path.write_text("not json", encoding="utf-8")
        with self.assertRaises(Refused) as caught:
            self.lock(run_id="run-2").acquire()
        self.assertIn(path.name, str(caught.exception))

    def write_dead_lock(self, serial="R5CT1234"):
        path = self.folder / ("%s.lock" % serial)
        path.write_text(json.dumps({"run_id": "dead-run", "pid": 999999}), encoding="utf-8")
        return path

    def test_two_takers_of_one_dead_lock_at_once_give_exactly_one_winner(self):
        self.write_dead_lock()
        barrier = threading.Barrier(2)

        def alive_unless_dead_run(pid):
            if pid == 999999:
                barrier.wait(timeout=5)  # both judge the old lock dead before either takes it
                return False
            return True

        outcomes = []

        def take(run_id):
            try:
                self.lock(run_id=run_id, is_alive=alive_unless_dead_run).acquire()
                outcomes.append("won")
            except Refused:
                outcomes.append("refused")

        threads = [threading.Thread(target=take, args=("run-%d" % n,)) for n in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(outcomes), ["refused", "won"])
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["R5CT1234.lock"])

    def test_takeover_is_refused_when_the_lock_changed_under_the_guard(self):
        path = self.write_dead_lock()

        def alive_and_swap(pid):
            # Someone else took the dead lock between our read and our takeover.
            path.write_text(json.dumps({"run_id": "run-9", "pid": os.getpid()}), encoding="utf-8")
            return False

        with self.assertRaises(Refused) as caught:
            self.lock(run_id="run-2", is_alive=alive_and_swap).acquire()
        self.assertIn("run-9", str(caught.exception))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["run_id"], "run-9")
        self.assertFalse((self.folder / "R5CT1234.lock.take").exists())

    def test_takeover_guard_that_already_exists_is_refused_naming_it(self):
        self.write_dead_lock()
        guard = self.folder / "R5CT1234.lock.take"
        guard.write_text("", encoding="utf-8")
        with self.assertRaises(Refused) as caught:
            self.lock(run_id="run-2", is_alive=lambda pid: False).acquire()
        self.assertIn(guard.name, str(caught.exception))
        self.assertEqual(json.loads((self.folder / "R5CT1234.lock").read_text(encoding="utf-8"))["run_id"], "dead-run")

    def test_takeover_leaves_no_guard_or_temp_file(self):
        self.write_dead_lock()
        self.lock(run_id="run-2", is_alive=lambda pid: False).acquire()
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["R5CT1234.lock"])

    def test_a_reader_never_sees_a_half_written_lock(self):
        seen = []
        real_replace, real_link = os.replace, os.link

        def peek_link(src, dst, *args, **kwargs):
            # The record is complete in the temp file before it is linked into place.
            seen.append(json.loads(Path(src).read_text(encoding="utf-8")))
            return real_link(src, dst, *args, **kwargs)

        with mock.patch("strata.lock.os.link", peek_link):
            self.lock(run_id="run-1").acquire()
        self.assertEqual(seen, [{"run_id": "run-1", "pid": os.getpid()}])

    def test_an_empty_lock_file_is_a_run_being_created_so_wait_then_refuse(self):
        path = self.folder / "R5CT1234.lock"
        path.write_text("", encoding="utf-8")

        def finish():
            time.sleep(0.1)
            path.write_text(json.dumps({"run_id": "run-1", "pid": os.getpid()}), encoding="utf-8")

        worker = threading.Thread(target=finish)
        worker.start()
        with self.assertRaises(Refused) as caught:
            self.lock(run_id="run-2").acquire()
        worker.join()
        self.assertIn("run-1", str(caught.exception))

    def test_an_empty_lock_file_that_stays_empty_is_refused(self):
        (self.folder / "R5CT1234.lock").write_text("", encoding="utf-8")
        with mock.patch("strata.lock.time.sleep"):
            with self.assertRaises(Refused) as caught:
                self.lock(run_id="run-2").acquire()
        self.assertIn("R5CT1234.lock", str(caught.exception))

    def test_lock_still_works_where_hard_links_are_not_supported(self):
        with mock.patch("strata.lock.os.link", side_effect=OSError("no links here")):
            self.lock(run_id="run-1").acquire()
            with self.assertRaises(Refused) as caught:
                self.lock(run_id="run-2").acquire()
        self.assertIn("run-1", str(caught.exception))

    def test_refusal_says_how_to_clear_a_lock_left_by_a_reused_process_number(self):
        self.lock(run_id="run-1").acquire()
        with self.assertRaises(Refused) as caught:
            self.lock(run_id="run-2").acquire()
        message = str(caught.exception)
        self.assertIn("R5CT1234.lock", message)
        self.assertIn("delete", message)

    def test_windows_access_denied_means_the_process_is_alive(self):
        class Kernel32:
            def __init__(self, handle, error):
                self.handle, self.error, self.closed = handle, error, []

            def OpenProcess(self, access, inherit, pid):
                return self.handle

            def CloseHandle(self, handle):
                self.closed.append(handle)

        denied = Kernel32(0, 5)
        self.assertTrue(windows_alive(42, denied, lambda: denied.error))
        gone = Kernel32(0, 87)
        self.assertFalse(windows_alive(42, gone, lambda: gone.error))
        found = Kernel32(77, 0)
        self.assertTrue(windows_alive(42, found, lambda: 0))
        self.assertEqual(found.closed, [77])

    def test_takeover_without_hard_links_never_overwrites_a_fresh_lock(self):
        path = self.write_dead_lock()
        fresh = json.dumps({"run_id": "run-9", "pid": os.getpid()})

        def link_fails(src, dst, *args, **kwargs):
            if not Path(dst).exists():  # the dead lock is gone: another run puts its own in place now
                Path(dst).write_text(fresh, encoding="utf-8")
            raise OSError("no links here")

        def gone_when_judged(pid):
            path.unlink()
            return False

        with mock.patch("strata.lock.os.link", link_fails):
            with self.assertRaises(Refused) as caught:
                self.lock(run_id="run-2", is_alive=gone_when_judged).acquire()
        self.assertIn("run-9", str(caught.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), fresh)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["R5CT1234.lock"])

    def test_windows_kernel32_is_set_up_for_last_error(self):
        class Function:
            def __init__(self, result):
                self.result, self.restype, self.argtypes = result, None, None

            def __call__(self, *args):
                return self.result

        class Kernel32:
            def __init__(self):
                self.OpenProcess, self.CloseHandle = Function(0), Function(1)

        class FakeCtypes:
            c_void_p, c_ulong, c_int = "void*", "ulong", "int"

            def __init__(self):
                self.loaded, self.kernel32, self.error_reads = [], Kernel32(), 0

            def WinDLL(self, name, use_last_error=False):
                self.loaded.append((name, use_last_error))
                return self.kernel32

            def get_last_error(self):
                self.error_reads += 1
                return 5

        fake = FakeCtypes()
        self.assertTrue(windows_pid_alive(42, fake))
        self.assertEqual(fake.loaded, [("kernel32", True)])
        self.assertEqual(fake.kernel32.OpenProcess.restype, "void*")
        self.assertEqual(fake.kernel32.OpenProcess.argtypes, ["ulong", "int", "ulong"])
        self.assertEqual(fake.kernel32.CloseHandle.argtypes, ["void*"])
        self.assertEqual(fake.error_reads, 1)
        calls = []
        with mock.patch.object(lock_module, "os", types.SimpleNamespace(name="nt")):
            with mock.patch.object(lock_module, "windows_pid_alive", lambda pid, module: calls.append(pid) or True):
                self.assertTrue(lock_module.pid_alive(7))
        self.assertEqual(calls, [7])

    def test_empty_lock_file_message_says_how_to_get_out(self):
        lock = self.lock(run_id="run-2")
        lock.path.write_text("", encoding="utf-8")
        with mock.patch("strata.lock.time.sleep"):
            with self.assertRaises(Refused) as caught:
                lock.acquire()
        message = str(caught.exception)
        self.assertIn(str(lock.path), message)
        self.assertIn("delete", message)

    def test_lock_messages_name_the_full_path(self):
        self.lock(run_id="run-1").acquire()
        second = self.lock(run_id="run-2")
        with self.assertRaises(Refused) as caught:
            second.acquire()
        self.assertTrue(os.path.isabs(str(second.path)))
        self.assertIn(str(second.path), str(caught.exception))

    def test_lock_that_vanishes_while_being_read_is_refused(self):
        lock = self.lock(run_id="run-1")
        with mock.patch.object(DeviceLock, "_create", return_value=False):
            with self.assertRaises(Refused) as caught:
                lock.acquire()
        self.assertIn("try again", str(caught.exception).lower())

    def test_a_fresh_lock_that_vanishes_during_takeover_is_refused_not_a_raw_error(self):
        # The dead lock is gone when judged, a fresh holder appears for the link, then releases before we read it.
        path = self.write_dead_lock()

        def gone_when_judged(pid):
            path.unlink()
            return False

        with mock.patch("strata.lock.os.link", side_effect=FileExistsError):
            with self.assertRaises(Refused) as caught:
                self.lock(run_id="run-2", is_alive=gone_when_judged).acquire()
        self.assertIn("try again", str(caught.exception).lower())
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), [])

    def test_the_same_holds_where_hard_links_are_not_supported(self):
        path = self.write_dead_lock()

        def gone_when_judged(pid):
            path.unlink()
            return False

        with mock.patch("strata.lock.os.link", side_effect=OSError("no links here")):
            with mock.patch.object(DeviceLock, "_create_in_place", return_value=False):
                with self.assertRaises(Refused) as caught:
                    self.lock(run_id="run-2", is_alive=gone_when_judged).acquire()
        self.assertIn("try again", str(caught.exception).lower())
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), [])

    def test_default_alive_check_knows_this_process_and_a_gone_one(self):
        self.lock(run_id="run-1", is_alive=None).acquire()
        with self.assertRaises(Refused):
            self.lock(run_id="run-2", is_alive=None).acquire()

    def test_context_manager_acquires_and_releases(self):
        with self.lock(run_id="run-1"):
            with self.assertRaises(Refused):
                self.lock(run_id="run-2").acquire()
        self.lock(run_id="run-3").acquire()


if __name__ == "__main__":
    unittest.main()
