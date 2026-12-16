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


class Adb:
    def __init__(self, path: str, serial: str, run=subprocess.run):
        self.path, self.serial, self.run = path, serial, run

    def shell(self, command: str, timeout: float = 30) -> str:
        try:
            done = self.run([self.path, "-s", self.serial, "shell", command], capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as expired:
            raise DeviceTimeout(f"No answer from {self.serial} within {timeout} s: {command}") from expired
        return done.stdout.decode("utf-8", "replace").strip()
