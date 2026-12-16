import io
import os
import subprocess
import threading
import unittest
from pathlib import Path

from strata.adb import Adb, AdbNotFound, DeviceTimeout, NoDevice, SeveralDevices, choose_device, find_adb, parse_devices

FIXTURES = Path(__file__).parent / "fixtures" / "adb"


def listing(name):
    return (FIXTURES / name).read_text()


class FindAdbTest(unittest.TestCase):
    def test_finds_adb_on_path_first(self):
        found = find_adb(env={"ANDROID_HOME": "/sdk"}, which=lambda _: "/usr/local/bin/adb", exists=lambda _: True)
        self.assertEqual(found, "/usr/local/bin/adb")

    def test_falls_back_to_android_home_then_sdk_root(self):
        home = find_adb(env={"ANDROID_HOME": "/sdk", "ANDROID_SDK_ROOT": "/root-sdk"}, which=lambda _: None, exists=lambda p: True)
        self.assertEqual(Path(home), Path("/sdk/platform-tools/adb"))
        root = find_adb(env={"ANDROID_SDK_ROOT": "/root-sdk"}, which=lambda _: None, exists=lambda p: True)
        self.assertEqual(Path(root), Path("/root-sdk/platform-tools/adb"))

    def test_missing_adb_says_how_to_fix(self):
        with self.assertRaises(AdbNotFound) as caught:
            find_adb(env={}, which=lambda _: None, exists=lambda _: False)
        self.assertIn("PATH", str(caught.exception))
        self.assertIn("ANDROID_HOME", str(caught.exception))


class ChooseDeviceTest(unittest.TestCase):
    def test_one_device_is_chosen(self):
        devices = parse_devices(listing("devices-one.txt"))
        self.assertEqual([(d.serial, d.model) for d in devices], [("rwjjs4emin5pqsuk", "25080RABDG")])
        self.assertEqual(choose_device(devices), "rwjjs4emin5pqsuk")

    def test_several_devices_need_a_serial(self):
        devices = parse_devices(listing("devices-two.txt"))
        with self.assertRaises(SeveralDevices) as caught:
            choose_device(devices)
        self.assertIn("rwjjs4emin5pqsuk", str(caught.exception))
        self.assertIn("emulator-5554", str(caught.exception))
        self.assertEqual(choose_device(devices, "emulator-5554"), "emulator-5554")

    def test_no_device_is_an_error(self):
        with self.assertRaises(NoDevice):
            choose_device(parse_devices(listing("devices-unusable.txt")))
        with self.assertRaises(NoDevice):
            choose_device(parse_devices("List of devices attached\n\n"))
        with self.assertRaises(NoDevice):
            choose_device(parse_devices(listing("devices-one.txt")), "emulator-5554")


class ShellTest(unittest.TestCase):
    def test_shell_timeout_becomes_device_timeout(self):
        def hung(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
        adb = Adb("/usr/local/bin/adb", "phone-1", run=hung)
        with self.assertRaises(DeviceTimeout) as caught:
            adb.shell("dumpsys meminfo com.example", timeout=5)
        self.assertIn("dumpsys meminfo com.example", str(caught.exception))

    def test_shell_returns_trimmed_output_for_the_chosen_serial(self):
        calls = []

        def ok(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout=b"1.0\r\n", stderr=b"")
        adb = Adb("/usr/local/bin/adb", "phone-1", run=ok)
        self.assertEqual(adb.shell("settings get system font_scale"), "1.0")
        self.assertEqual(calls[0], ["/usr/local/bin/adb", "-s", "phone-1", "shell", "settings get system font_scale"])


class ExecOutTest(unittest.TestCase):
    def test_exec_out_returns_raw_bytes(self):
        calls = []
        raw = b"\x89PNG\r\n\x1a\n\x00\xff\r\n"

        def ok(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout=raw, stderr=b"")
        adb = Adb("/usr/local/bin/adb", "phone-1", run=ok)
        self.assertEqual(adb.exec_out("screencap"), raw)
        self.assertEqual(calls[0], ["/usr/local/bin/adb", "-s", "phone-1", "exec-out", "screencap"])

    def test_exec_out_timeout_becomes_device_timeout(self):
        def hung(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
        adb = Adb("/usr/local/bin/adb", "phone-1", run=hung)
        with self.assertRaises(DeviceTimeout) as caught:
            adb.exec_out("screencap", timeout=5)
        self.assertIn("screencap", str(caught.exception))


class EmuTest(unittest.TestCase):
    def test_emu_sends_a_console_command(self):
        calls = []

        def ok(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout=b"OK\r\n", stderr=b"")
        adb = Adb("/usr/local/bin/adb", "emulator-5554", run=ok)
        self.assertEqual(adb.emu("avd snapshot load clean"), "OK")
        self.assertEqual(calls[0], ["/usr/local/bin/adb", "-s", "emulator-5554", "emu", "avd", "snapshot", "load", "clean"])

    def test_emu_timeout_becomes_device_timeout(self):
        def hung(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
        adb = Adb("/usr/local/bin/adb", "emulator-5554", run=hung)
        with self.assertRaises(DeviceTimeout):
            adb.emu("avd snapshot load clean", timeout=5)


class FakeProcess:
    def __init__(self, data, stderr=b"", code=0, wait_timeouts=0):
        self.stdout = io.BytesIO(data)
        self.stderr = stderr if hasattr(stderr, "read") else io.BytesIO(stderr)
        self.finished = False
        self.code = code
        self.terminated = False
        self.killed = False
        self.waits = []
        self.wait_timeouts = wait_timeouts

    def poll(self):
        if self.finished or self.terminated or self.stdout.tell() >= len(self.stdout.getvalue()):
            return self.code
        return None

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.wait_timeouts:
            self.wait_timeouts -= 1
            raise subprocess.TimeoutExpired("adb", timeout)
        return self.code


def stream_of(process, calls=None):
    def popen(args, **kwargs):
        if calls is not None:
            calls.append((args, kwargs))
        return process
    return Adb("/usr/local/bin/adb", "phone-1", popen=popen).stream("logcat")


class StreamTest(unittest.TestCase):
    def test_stream_yields_utf8_lines_and_says_when_it_ended(self):
        calls = []
        process = FakeProcess("12-16 10:00:00.000 E/App: \u0645\u0631\u062d\u0628\u0627\r\nsecond line\n".encode("utf-8") + b"bad \xff byte\n")
        stream = stream_of(process, calls)
        self.assertTrue(stream.alive())
        lines = list(stream.lines())
        self.assertEqual(lines[0], "12-16 10:00:00.000 E/App: \u0645\u0631\u062d\u0628\u0627")
        self.assertEqual(lines[1], "second line")
        self.assertTrue(all(isinstance(line, str) for line in lines))
        self.assertIn("\ufffd", lines[2])
        self.assertFalse(stream.alive())

    def test_stream_runs_exactly_this_command_with_both_pipes_captured(self):
        calls = []
        adb = Adb("/usr/local/bin/adb", "phone-1", popen=lambda args, **kwargs: calls.append((args, kwargs)) or FakeProcess(b""))
        adb.stream("logcat -v threadtime")
        args, kwargs = calls[0]
        self.assertEqual(args, ["/usr/local/bin/adb", "-s", "phone-1", "shell", "logcat -v threadtime"])
        self.assertEqual(kwargs, {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE})

    def test_leaving_the_loop_early_does_not_say_the_stream_ended(self):
        process = FakeProcess(b"one\ntwo\nthree\n")
        stream = stream_of(process)
        lines = stream.lines()
        self.assertEqual(next(lines), "one")
        lines.close()
        self.assertTrue(stream.alive())
        self.assertEqual(list(stream.lines()), ["two", "three"])
        self.assertFalse(stream.alive())

    def test_stop_terminates_the_process_and_ends_the_stream(self):
        process = FakeProcess(b"line\n")
        stream = stream_of(process)
        self.assertTrue(stream.alive())
        stream.stop()
        self.assertTrue(process.terminated)
        self.assertFalse(process.killed)
        self.assertFalse(stream.alive())
        self.assertTrue(process.stdout.closed)
        stream._drain.join(2)  # stderr is closed by the drain thread at its end, not by stop()
        self.assertTrue(process.stderr.closed)
        stream.stop()

    def test_lines_after_stop_end_cleanly_instead_of_raising_on_the_closed_pipe(self):
        stream = stream_of(FakeProcess(b"one\ntwo\n"))
        stream.stop()
        self.assertEqual(list(stream.lines()), [])

    def test_stop_between_two_lines_of_a_running_loop_ends_the_loop_cleanly(self):
        stream = stream_of(FakeProcess(b"one\ntwo\nthree\n"))
        seen = []
        for line in stream.lines():
            seen.append(line)
            stream.stop()
        self.assertEqual(seen, ["one"])

    def test_a_pipe_closed_by_stop_during_a_read_ends_the_loop_cleanly_but_other_errors_surface(self):
        class Pipe:
            def __init__(self, stream_holder, error):
                self.holder, self.error = stream_holder, error

            def readline(self):
                if self.error is ValueError:
                    self.holder[0].stop()  # stop() closes the pipe while we are reading
                raise self.error("closed" if self.error is ValueError else "broken")

        for error, ends_cleanly in ((ValueError, True), (OSError, False)):
            process = FakeProcess(b"")
            holder = []
            process.stdout = Pipe(holder, error)
            process.stdout.close = lambda: None
            process.poll = lambda: None
            stream = stream_of(process)
            holder.append(stream)
            if ends_cleanly:
                self.assertEqual(list(stream.lines()), [])
            else:
                with self.assertRaises(OSError):
                    list(stream.lines())

    def test_alive_follows_the_end_of_output_and_stop_not_the_process(self):
        process = FakeProcess(b"one\n")
        stream = stream_of(process)
        process.finished = True
        self.assertTrue(stream.alive())
        list(stream.lines())
        self.assertFalse(stream.alive())

    def test_reason_survives_stop_when_the_process_had_already_died(self):
        process = FakeProcess(b"", stderr=b"error: closed\n", code=1)
        stream = stream_of(process)
        list(stream.lines())
        stream.stop()
        self.assertIn("error: closed", stream.reason())
        self.assertIn("1", stream.reason())

    def test_a_chatty_stderr_is_drained_while_the_command_runs_and_reason_never_blocks(self):
        read_end, write_end = os.pipe()
        reader = os.fdopen(read_end, "rb")
        process = FakeProcess(b"line\n", stderr=reader, code=2)
        stream = stream_of(process)
        self.assertIsNone(stream.reason())  # still running, nothing is read
        writer = os.fdopen(write_end, "wb")
        writer.write(b"START" + b"x" * 300000 + b"the end")  # more than a pipe holds: would block without a drain
        writer.close()
        process.finished = True
        reason = stream.reason()
        self.assertIn("the end", reason)
        self.assertNotIn("START", reason)
        self.assertLess(len(reason), 1000)
        reader.close()

    def test_stop_kills_and_reaps_a_process_that_will_not_end(self):
        process = FakeProcess(b"line\n", wait_timeouts=1)
        stream = stream_of(process)
        stream.stop()
        self.assertTrue(process.terminated)
        self.assertTrue(process.killed)
        self.assertEqual(len(process.waits), 2)
        self.assertTrue(process.stdout.closed)
        self.assertFalse(stream.alive())

    def test_stop_still_closes_the_pipes_when_the_process_cannot_be_reaped(self):
        process = FakeProcess(b"line\n", wait_timeouts=2)
        stream = stream_of(process)
        stream.stop()
        self.assertTrue(process.killed)
        self.assertTrue(process.stdout.closed)
        stream._drain.join(2)
        self.assertTrue(process.stderr.closed)

    def test_reason_is_none_while_running_and_after_a_clean_end_or_a_stop(self):
        running = FakeProcess(b"line\n", stderr=b"noise", code=1)
        stream = stream_of(running)
        self.assertIsNone(stream.reason())
        stream.stop()
        self.assertIsNone(stream.reason())
        clean = stream_of(FakeProcess(b"line\n"))
        list(clean.lines())
        self.assertIsNone(clean.reason())

    def test_reason_gives_the_return_code_and_the_end_of_stderr(self):
        process = FakeProcess(b"", stderr=b"error: device offline\n", code=1)
        stream = stream_of(process)
        list(stream.lines())
        reason = stream.reason()
        self.assertIn("1", reason)
        self.assertIn("error: device offline", reason)
        self.assertEqual(stream.reason(), reason)

    def test_reason_with_no_stderr_still_names_the_code_and_a_long_stderr_is_cut_to_its_tail(self):
        bare = stream_of(FakeProcess(b"", code=255))
        list(bare.lines())
        self.assertIn("255", bare.reason())
        noisy = stream_of(FakeProcess(b"", stderr=b"START" + b"x" * 100000 + b"the end", code=1))
        list(noisy.lines())
        self.assertIn("the end", noisy.reason())
        self.assertNotIn("START", noisy.reason())
        self.assertLess(len(noisy.reason()), 1000)

    def test_stop_returns_quickly_while_the_drain_thread_is_blocked_on_a_held_stderr(self):
        read_end, write_end = os.pipe()
        reader = os.fdopen(read_end, "rb")
        process = FakeProcess(b"", stderr=reader)
        process.poll = lambda: None
        stream = stream_of(process)
        stopper = threading.Thread(target=stream.stop, daemon=True)
        stopper.start()
        stopper.join(2)
        try:
            self.assertFalse(stopper.is_alive(), "stop() hung on a stderr another process still holds")
            self.assertTrue(process.stdout.closed)
        finally:
            os.close(write_end)
        stream._drain.join(2)
        self.assertTrue(reader.closed)  # the drain thread closed it at the end of the output

    def test_stop_returns_quickly_while_a_reader_is_blocked_in_lines(self):
        read_end, write_end = os.pipe()
        reader = os.fdopen(read_end, "rb")
        process = FakeProcess(b"")
        process.stdout = reader
        process.poll = lambda: None
        stream = stream_of(process)
        os.write(write_end, b"one\n")
        got, errors, first = [], [], threading.Event()

        def read():
            try:
                for line in stream.lines():
                    got.append(line)
                    first.set()
            except BaseException as error:
                errors.append(error)

        thread = threading.Thread(target=read, daemon=True)
        thread.start()
        try:
            self.assertTrue(first.wait(2))
            stopper = threading.Thread(target=stream.stop, daemon=True)
            stopper.start()
            stopper.join(2)
            self.assertFalse(stopper.is_alive(), "stop() hung on a read in flight")
            self.assertFalse(stream.alive())
            os.write(write_end, b"late\n")
        finally:
            os.close(write_end)
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(got, ["one"])
        self.assertEqual(errors, [])
        self.assertTrue(reader.closed)

    @unittest.skipUnless(os.name == "posix", "needs sh and a grandchild")
    def test_stop_returns_quickly_when_a_real_child_leaves_a_grandchild_holding_the_pipes(self):
        process = subprocess.Popen(["sh", "-c", "echo one; (sleep 3) & exec sleep 30"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stream = stream_of(process)
        try:
            self.assertEqual(process.stdout.readline(), b"one\n")
            thread = threading.Thread(target=lambda: list(stream.lines()), daemon=True)
            thread.start()
            stopper = threading.Thread(target=stream.stop, daemon=True)
            stopper.start()
            stopper.join(2)
            self.assertFalse(stopper.is_alive(), "stop() hung while a grandchild holds the pipes")
            self.assertIsNotNone(process.poll())
        finally:
            if process.poll() is None:
                process.kill()

    def test_reason_copies_stderr_while_the_drain_thread_writes(self):
        stream = stream_of(FakeProcess(b"", stderr=b"boom", code=1))
        stream._drain.join(2)
        results = []
        with stream._stderr_lock:
            asker = threading.Thread(target=lambda: results.append(stream.reason()), daemon=True)
            asker.start()
            asker.join(0.2)
            self.assertTrue(asker.is_alive(), "the copy of stderr must be taken under the lock")
        asker.join(2)
        self.assertFalse(asker.is_alive())
        self.assertIn("boom", results[0])


if __name__ == "__main__":
    unittest.main()
