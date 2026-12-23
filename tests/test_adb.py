import io
import os
import subprocess
import threading
import unittest
from pathlib import Path
from unittest import mock

from strata.adb import (OWN_GROUP, Adb, AdbNotFound, DeviceError, DeviceLost, DeviceTimeout, NoDevice, SeveralDevices, choose_device,
                        find_adb, parse_devices)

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


def local_shell(calls=None):
    """`popen` for `Adb`: this computer's `sh` in place of `adb shell`, so the framing meets a real shell."""
    def popen(argv, **options):
        if calls is not None:
            calls.append(argv)
        return subprocess.Popen(["/bin/sh"], **options)
    return popen


@unittest.skipUnless(os.path.exists("/bin/sh"), "needs a POSIX shell")
class ShellTest(unittest.TestCase):
    def adb(self, popen=None, calls=None):
        adb = Adb("/usr/local/bin/adb", "phone-1", popen=popen or local_shell(calls))
        self.addCleanup(adb.close)
        return adb

    def test_the_output_is_trimmed_and_the_errors_are_left_out(self):
        self.assertEqual(self.adb().shell("echo ' 1.0 '; echo oops >&2"), "1.0")

    def test_many_commands_use_one_open_shell_of_the_chosen_serial(self):
        calls = []
        adb = self.adb(calls=calls)
        self.assertEqual([adb.shell("echo %d" % n) for n in range(20)], [str(n) for n in range(20)])
        self.assertEqual(calls, [["/usr/local/bin/adb", "-s", "phone-1", "shell", "-T"]])

    def test_a_command_with_no_output_answers_an_empty_text(self):
        self.assertEqual(self.adb().shell("true"), "")

    def test_a_command_that_fails_is_still_an_answer(self):
        adb = self.adb()
        self.assertEqual(adb.shell("echo before; false"), "before")
        self.assertEqual(adb.shell("no-such-command-here"), "")
        self.assertEqual(adb.shell("echo still here"), "still here")

    def test_a_command_of_many_lines_and_output_without_a_last_newline(self):
        script = "cat <<'EOF'\none $HOME `x`\n  two\nEOF"
        adb = self.adb()
        self.assertEqual(adb.shell(script), "one $HOME `x`\n  two")
        self.assertEqual(adb.shell("printf 'no newline'"), "no newline")

    def test_a_command_cannot_read_the_commands_after_it(self):
        adb = self.adb()
        self.assertEqual(adb.shell("cat; echo read"), "read")
        self.assertEqual(adb.shell("echo next"), "next")

    def test_large_output_and_other_languages_come_through_whole(self):
        adb = self.adb()
        self.assertEqual(len(adb.shell("i=0; while [ $i -lt 3000 ]; do echo 0123456789012345678901234567890123456789; i=$((i+1)); done")), 3000 * 41 - 1)
        self.assertEqual(adb.shell("echo '\u062a\u0623\u0643\u064a\u062f'"), "\u062a\u0623\u0643\u064a\u062f")

    def test_a_shell_that_ends_during_a_command_is_device_lost_not_an_empty_answer(self):
        adb = self.adb()
        for command in ("exit 0", "echo half; exit 0", "kill -9 $$"):
            with self.subTest(command=command), self.assertRaises(DeviceLost) as caught:
                adb.shell(command)
            self.assertIn("phone-1", str(caught.exception))
        self.assertEqual(adb.shell("echo back"), "back")  # the next command opens a new one

    def test_a_device_that_cannot_be_reached_says_what_adb_said(self):
        def refused(argv, **options):
            return subprocess.Popen(["/bin/sh", "-c", "echo \"error: device 'phone-1' not found\" >&2; exit 1"], **options)
        with self.assertRaises(DeviceLost) as caught:
            self.adb(popen=refused).shell("settings get system font_scale")
        self.assertIn("error: device 'phone-1' not found", str(caught.exception))
        self.assertIn("settings get system font_scale", str(caught.exception))

    def test_a_connection_that_ended_between_two_commands_is_opened_again(self):
        opened = []

        def popen(argv, **options):
            opened.append(subprocess.Popen(["/bin/sh"], **options))
            return opened[-1]
        adb = self.adb(popen=popen)
        adb.shell("echo one")
        opened[0].kill()  # nobody was using it: no answer is lost
        opened[0].wait()
        self.assertEqual(adb.shell("echo two"), "two")
        self.assertEqual(len(opened), 2)

    def test_no_answer_in_time_is_a_timeout_and_the_next_command_is_not_confused_by_it(self):
        adb = self.adb()
        with self.assertRaises(DeviceTimeout) as caught:
            adb.shell("echo early; sleep 5; echo late", timeout=0.3)
        self.assertIn("within 0.3 s", str(caught.exception))
        self.assertEqual(adb.shell("echo next"), "next")

    def test_a_long_command_is_named_by_its_first_line(self):
        with self.assertRaises(DeviceTimeout) as caught:
            self.adb().shell("cat > /dev/null <<'EOF'\nTap(1,2)\nEOF\nsleep 5", timeout=0.2)
        self.assertNotIn("Tap(1,2)", str(caught.exception))

    def test_two_threads_each_get_their_own_answer(self):
        adb = self.adb()
        slow = []
        thread = threading.Thread(target=lambda: slow.append(adb.shell("sleep 0.4; echo slow")))
        thread.start()
        self.assertEqual([adb.shell("echo %d" % n) for n in range(5)], list("01234"))
        self.assertEqual(slow, [])  # the quick ones did not wait for it
        thread.join(5)
        self.assertEqual(slow, ["slow"])

    def test_an_interrupted_command_gives_its_shell_to_nobody(self):
        adb = self.adb()
        adb.shell("echo warm")
        shell = adb._idle[0]
        shell._chunks.get = mock.Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            adb.shell("echo x")
        self.assertEqual(adb._idle, [])
        self.assertEqual(adb.shell("echo again"), "again")

    def test_close_ends_the_open_shells(self):
        opened = []

        def popen(argv, **options):
            opened.append(subprocess.Popen(["/bin/sh"], **options))
            return opened[-1]
        adb = self.adb(popen=popen)
        adb.shell("true")
        adb.close()
        self.assertIsNotNone(opened[0].poll())

    def test_a_lost_device_is_not_a_timeout_and_both_are_device_errors(self):
        self.assertTrue(issubclass(DeviceLost, DeviceError) and issubclass(DeviceTimeout, DeviceError))
        self.assertFalse(issubclass(DeviceLost, DeviceTimeout))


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


    def test_a_failed_connection_is_device_lost_not_an_empty_picture(self):
        def lost(args, **kwargs):
            return subprocess.CompletedProcess(args, 1, stdout=b"", stderr=b"error: device offline\n")
        for call in (lambda adb: adb.exec_out("screencap"), lambda adb: adb.emu("avd name")):
            with self.assertRaises(DeviceLost) as caught:
                call(Adb("/usr/local/bin/adb", "phone-1", run=lost))
            self.assertIn("error: device offline", str(caught.exception))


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
        self.assertEqual(kwargs, {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, **OWN_GROUP})

    def test_every_adb_has_a_group_of_its_own(self):
        """Ctrl-C in a terminal goes to every program of its group; Strata still needs adb then, to put the phone back."""
        seen = []

        def start(args, **options):
            seen.append(options)
            raise OSError("not started")
        adb = Adb("/usr/local/bin/adb", "phone-1", popen=start, run=start)
        for call in (lambda: adb.shell("true"), lambda: adb.stream("logcat"), lambda: adb.exec_out("screencap"), lambda: adb.emu("avd name")):
            with self.assertRaises(OSError):
                call()
        self.assertEqual(len(seen), 4)
        for options in seen:
            self.assertEqual({name: options.get(name) for name in OWN_GROUP}, OWN_GROUP)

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
