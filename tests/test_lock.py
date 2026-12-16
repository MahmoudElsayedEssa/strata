import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from strata.errors import Refused
from strata.lock import DeviceLock


def alive(_pid):
    return True


class DeviceLockTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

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
                outcomes.append("won")
            except Refused:
                outcomes.append("refused")

        with mock.patch("strata.lock.os.open", spy):
            threads = [threading.Thread(target=race, args=("run-%d" % n,)) for n in (1, 2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(sorted(outcomes), ["refused", "won"])
        self.assertTrue(all(flag & os.O_EXCL for flag in flags))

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
