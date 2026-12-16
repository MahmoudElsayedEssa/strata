import os
import re
import shutil
import subprocess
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


STDERR_READ = 1 << 20
STDERR_TAIL = 500


class LineStream:
    """Lines from a long-running adb command (for example logcat), as text."""

    def __init__(self, process):
        self.process = process
        self._ended = False
        self._stopped = False
        self._reason = None
        self._reason_read = False

    def lines(self):
        for raw in self.process.stdout:
            yield raw.decode("utf-8", "replace").rstrip("\r\n")
        self._ended = True  # real end of output; leaving the loop early does not end the stream

    def alive(self) -> bool:
        return not self._ended and not self._stopped and self.process.poll() is None

    def reason(self):
        """Why the command ended by itself: its return code and the end of its stderr. None while it runs, after stop(), or after a clean end."""
        if self._stopped or self.process.poll() is None:
            return None
        if not self._reason_read:
            self._reason_read = True
            self._reason = self._describe_exit(self.process.poll())
        return self._reason

    def _describe_exit(self, code):
        text = ""
        try:
            text = self.process.stderr.read(STDERR_READ).decode("utf-8", "replace").strip()[-STDERR_TAIL:]
        except (OSError, ValueError, AttributeError):
            pass
        if code == 0 and not text:
            return None
        return "adb exited with code %s%s" % (code, ": " + text if text else "")

    def stop(self) -> None:
        self._stopped = True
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
            for pipe in (self.process.stdout, self.process.stderr):
                try:
                    pipe.close()
                except (OSError, ValueError, AttributeError):
                    pass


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
