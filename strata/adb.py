"""The one way to the device (FR-D1, D2): every device call goes through `Adb`, and every call has a time limit.

`Adb.shell` keeps one `adb shell` open and writes its commands to it, instead of starting an `adb` process on the
computer and a shell on the device for each one. Two marks frame a command's output, so an answer that was cut short (a
pulled cable, a device that restarts) is `DeviceLost` and never an empty text: the journal would keep "" as a setting's
original value, and a restore would read it as "put back".
"""
import collections
import itertools
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Mapping, Optional

from strata.errors import DeviceTrouble


class AdbNotFound(DeviceTrouble):
    pass


class NoDevice(DeviceTrouble):
    pass


class SeveralDevices(DeviceTrouble):
    pass


class DeviceError(DeviceTrouble):
    """The device gave no complete answer, so nothing is known about what was asked."""


class DeviceTimeout(DeviceError):
    """No complete answer within the time limit; the command may still be running on the device."""


class DeviceLost(DeviceError):
    """The connection ended before the answer was complete."""


@dataclass(frozen=True)
class DeviceEntry:
    serial: str
    state: str
    model: Optional[str]


def find_adb(env: Mapping[str, str] = os.environ, which: Callable[[str], Optional[str]] = shutil.which, exists: Callable[[Path], bool] = Path.exists) -> str:
    on_path = which("adb")
    if on_path:
        return on_path
    for variable in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if env.get(variable):
            candidate = Path(env[variable]) / "platform-tools" / "adb"
            if exists(candidate):
                return str(candidate)
    raise AdbNotFound("adb was not found. Put Android SDK platform-tools on PATH, or set ANDROID_HOME (or ANDROID_SDK_ROOT) to the SDK folder.")


def parse_devices(text: str) -> List[DeviceEntry]:
    devices = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2 or line.startswith("List of devices") or line.startswith("*"):
            continue
        model = re.search(r"\bmodel:(\S+)", line)
        devices.append(DeviceEntry(parts[0], parts[1], model.group(1) if model else None))
    return devices


def choose_device(devices: List[DeviceEntry], serial: Optional[str] = None) -> str:
    ready = [d.serial for d in devices if d.state == "device"]
    if serial:
        if serial not in ready:
            raise NoDevice(f"Device {serial} is not connected and ready. Ready: {', '.join(ready) or 'none'}.")
        return serial
    if not ready:
        unusable = [f"{d.serial} ({d.state})" for d in devices]
        raise NoDevice("No device is connected and ready." + (f" Not usable: {', '.join(unusable)}." if unusable else ""))
    if len(ready) > 1:
        raise SeveralDevices(f"{len(ready)} devices are connected: {', '.join(ready)}. Choose one with --device <serial>.")
    return ready[0]


# Ctrl-C in a terminal goes to every program of its group. adb gets a group of its own: Strata alone decides how to stop, and
# needs adb for putting the phone back.
OWN_GROUP = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
STDERR_KEEP = 2000
STDERR_TAIL = 500
DRAIN_WAIT = 1.0


class LineStream:
    """Lines from a long-running adb command (for example logcat), as text."""

    def __init__(self, process):
        self.process = process
        self._ended = False
        self._stopped = False
        self._reason = None
        self._reason_read = False
        self._stderr = collections.deque(maxlen=STDERR_KEEP)
        self._stderr_lock = threading.Lock()
        self._guard = threading.Lock()  # protects _stopped and _reading, so stop() and a read agree who closes stdout
        self._reading = False
        self._drain = threading.Thread(target=self._drain_stderr, daemon=True)
        self._drain.start()

    def _drain_stderr(self):
        pipe = self.process.stderr
        read = getattr(pipe, "read1", None) or pipe.read
        try:
            while True:
                chunk = read(4096)
                if not chunk:
                    return
                with self._stderr_lock:
                    self._stderr.extend(chunk)
        except (OSError, ValueError, AttributeError):
            return
        finally:
            try:
                pipe.close()  # only this thread closes stderr: it is the one that may be blocked in a read
            except (OSError, ValueError, AttributeError):
                pass

    def _close_stdout(self):
        try:
            self.process.stdout.close()
        except (OSError, ValueError, AttributeError):
            pass

    def lines(self):
        while True:
            with self._guard:
                if self._stopped:
                    return
                self._reading = True
            raw, failure = None, None
            try:
                raw = self.process.stdout.readline()
            except (ValueError, OSError) as error:
                failure = error
            finally:
                with self._guard:
                    self._reading = False
                    stopped = self._stopped
            if stopped:
                self._close_stdout()  # stop() left the pipe to us; the line just read, if any, is dropped
                return
            if failure:
                raise failure
            if not raw:
                self._ended = True  # real end of output; leaving the loop early does not end the stream
                return
            yield raw.decode("utf-8", "replace").rstrip("\r\n")

    def alive(self) -> bool:
        return not self._ended and not self._stopped

    def reason(self):
        """Why the command ended by itself: its return code and the end of its stderr.

        None while it runs, after a clean exit with empty stderr, and after stop() unless it had already exited.
        """
        if not self._reason_read:
            if self._stopped or self.process.poll() is None:
                return None
            self._capture_reason()
        return self._reason

    def _capture_reason(self):
        self._reason_read = True
        code = self.process.poll()
        self._drain.join(DRAIN_WAIT)
        with self._stderr_lock:
            data = bytes(self._stderr)
        text = data.decode("utf-8", "replace").strip()[-STDERR_TAIL:]
        if code == 0 and not text:
            return
        self._reason = "adb exited with code %s%s" % (code, ": " + text if text else "")

    def stop(self) -> None:
        if self._stopped:
            return
        if not self._reason_read and self.process.poll() is not None:
            self._capture_reason()  # it died by itself: keep why, before the pipes are closed
        with self._guard:
            self._stopped = True
            close_now = not self._reading  # a read in flight holds the pipe's lock: close would wait for it
        try:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if close_now:
                self._close_stdout()


class _NotStarted(Exception):
    """The connection had ended before the device's shell began this command."""


class _Shell:
    """One open `adb shell`. It runs one command at a time; `Adb` lends it to one caller at a time."""

    _numbers = itertools.count(1)

    def __init__(self, process):
        self.process = process
        self.used = False
        self._chunks = queue.Queue()  # of bytes; b"" is the end of the output
        self._stderr = collections.deque(maxlen=STDERR_KEEP)
        self._pumps = [threading.Thread(target=self._pump, args=args, daemon=True) for args in (
            (process.stdout, self._chunks.put), (process.stderr, self._stderr.extend))]
        for pump in self._pumps:
            pump.start()

    @staticmethod
    def _pump(pipe, put):
        """Hand over what a pipe gives as it comes. Its own thread: on Windows a pipe cannot be read with a time limit."""
        try:
            while True:
                chunk = pipe.read1(65536)
                put(chunk)
                if not chunk:
                    return
        except (OSError, ValueError):
            put(b"")
        finally:
            pipe.close()

    def run(self, command: str, timeout: float) -> str:
        number = next(self._numbers)
        begin, end = b"<strata %d" % number, b"strata %d>" % number
        deadline = time.monotonic() + timeout
        # The command never reads the shell's own input (`</dev/null`), and the empty `echo` puts the end mark on its own
        # line whatever the output ends with. `echo` and the braces are built into the shell: no process is started.
        script = "echo '%s'\n{ %s\n} </dev/null\necho; echo '%s'\n" % (begin.decode(), command, end.decode())
        self.used, data = True, bytearray()
        try:
            self.process.stdin.write(script.encode("utf-8"))
            self.process.stdin.flush()
        except (OSError, ValueError):
            pass  # the shell is gone: what it said before that is read below, and says how far it came
        while not bytes(data[-len(end) - 2:]).rstrip(b"\r\n").endswith(end):
            try:
                chunk = self._chunks.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                raise DeviceTimeout("no answer within %g s" % timeout) from None
            if not chunk:
                raise (DeviceLost if begin in data else _NotStarted)(self.reason())
            data += chunk
        output = data[data.index(begin) + len(begin):]
        return output[:output.rindex(end)].decode("utf-8", "replace").strip()

    def reason(self) -> str:
        """What `adb` said when the connection ended."""
        self._pumps[1].join(DRAIN_WAIT)
        return bytes(self._stderr).decode("utf-8", "replace").strip()[-STDERR_TAIL:] or "the connection ended"

    def close(self) -> None:
        """End it without waiting for the command it may be running; the device's shell ends with the connection."""
        try:
            self.process.stdin.close()
        except (OSError, ValueError):
            pass
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()


def _brief(command: str) -> str:
    """The command for a message: its first line, cut (an event list is a command of many lines)."""
    first = command.split("\n", 1)[0]
    return first[:160] + ("..." if len(first) > 160 or first != command else "")


class Adb:
    """One device. Safe to call from several threads: each call has a shell of its own while it runs."""

    def __init__(self, path: str, serial: str, run=subprocess.run, popen=subprocess.Popen):
        self.path, self.serial, self.run, self.popen = path, serial, run, popen
        self._idle = []  # open shells nobody is using, the one used last at the end
        self._idle_lock = threading.Lock()

    def _open(self) -> _Shell:
        # -T: no terminal on the device, so nothing echoes the commands back or turns \n into \r\n
        return _Shell(self.popen([self.path, "-s", self.serial, "shell", "-T"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **OWN_GROUP))

    def shell(self, command: str, timeout: float = 30) -> str:
        """What the command writes to its standard output, trimmed; `DeviceError` when the answer is not complete."""
        while True:
            with self._idle_lock:
                shell = self._idle.pop() if self._idle else None
            shell = shell or self._open()
            was_open = shell.used
            try:
                answer = shell.run(command, timeout)
            except _NotStarted as ended:
                shell.close()
                if was_open:
                    continue  # it ended while nobody used it and the command was never begun: ask on a new one
                raise DeviceLost("%s cannot be reached (%s): %s" % (self.serial, ended, _brief(command))) from None
            except DeviceError as error:
                shell.close()
                raise type(error)("%s gave no complete answer (%s): %s" % (self.serial, error, _brief(command))) from None
            except BaseException:
                shell.close()  # an interrupt: the command may still be running, so this shell answers nobody else
                raise
            with self._idle_lock:
                self._idle.append(shell)
            return answer

    def close(self) -> None:
        """End the open shells. The object still works: the next command opens a new one."""
        with self._idle_lock:
            shells, self._idle = self._idle, []
        for shell in shells:
            shell.close()

    def _run(self, args: List[str], command: str, timeout: float) -> bytes:
        try:
            done = self.run([self.path, "-s", self.serial] + args, capture_output=True, timeout=timeout, **OWN_GROUP)
        except subprocess.TimeoutExpired as expired:
            raise DeviceTimeout("%s gave no complete answer (no answer within %g s): %s"
                                % (self.serial, timeout, _brief(command))) from expired
        if done.returncode:
            said = (done.stderr or b"").decode("utf-8", "replace").strip()[-STDERR_TAIL:]
            raise DeviceLost("%s gave no complete answer (%s): %s"
                             % (self.serial, said or "adb exited with code %s" % done.returncode, _brief(command)))
        return done.stdout

    def exec_out(self, command: str, timeout: float = 30) -> bytes:
        """The exact bytes a command writes (a picture)."""
        return self._run(["exec-out", command], command, timeout)

    def emu(self, command: str, timeout: float = 30) -> str:
        return self._run(["emu"] + command.split(), command, timeout).decode("utf-8", "replace").strip()

    def stream(self, command: str) -> LineStream:
        return LineStream(self.popen([self.path, "-s", self.serial, "shell", command],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, **OWN_GROUP))
