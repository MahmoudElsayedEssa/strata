import collections
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Mapping, Optional


class AdbNotFound(Exception):
    pass


class NoDevice(Exception):
    pass


class SeveralDevices(Exception):
    pass


class DeviceTimeout(Exception):
    pass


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


class Adb:
    def __init__(self, path: str, serial: str, run=subprocess.run, popen=subprocess.Popen):
        self.path, self.serial, self.run, self.popen = path, serial, run, popen

    def _run(self, args: List[str], command: str, timeout: float) -> bytes:
        try:
            done = self.run([self.path, "-s", self.serial] + args, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as expired:
            raise DeviceTimeout(f"No answer from {self.serial} within {timeout} s: {command}") from expired
        return done.stdout

    def shell(self, command: str, timeout: float = 30) -> str:
        return self._run(["shell", command], command, timeout).decode("utf-8", "replace").strip()

    def exec_out(self, command: str, timeout: float = 30) -> bytes:
        return self._run(["exec-out", command], command, timeout)

    def emu(self, command: str, timeout: float = 30) -> str:
        return self._run(["emu"] + command.split(), command, timeout).decode("utf-8", "replace").strip()

    def stream(self, command: str) -> LineStream:
        return LineStream(self.popen([self.path, "-s", self.serial, "shell", command], stdout=subprocess.PIPE, stderr=subprocess.PIPE))
