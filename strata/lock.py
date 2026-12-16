"""One run per device at a time (FR-D7): a lock file per serial, created exclusively."""
import json
import os
import re
import time
from pathlib import Path

from strata.errors import Refused

ERROR_ACCESS_DENIED = 5
EMPTY_RETRIES = 10
EMPTY_WAIT = 0.05


def windows_alive(pid: int, kernel32, get_last_error) -> bool:
    handle = kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        # Access denied means the process exists and is not ours to open.
        return get_last_error() == ERROR_ACCESS_DENIED
    kernel32.CloseHandle(handle)
    return True


def windows_pid_alive(pid: int, ctypes_module) -> bool:
    """Set kernel32 up so the error code is the one OpenProcess just set, and the handle is a full pointer."""
    kernel32 = ctypes_module.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes_module.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes_module.c_ulong, ctypes_module.c_int, ctypes_module.c_ulong]
    kernel32.CloseHandle.argtypes = [ctypes_module.c_void_p]
    return windows_alive(pid, kernel32, ctypes_module.get_last_error)


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        return windows_pid_alive(pid, ctypes)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _clean(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", text)


class DeviceLock:
    def __init__(self, serial: str, run_id: str, folder, alive=None):
        self.serial, self.run_id = serial, run_id
        self.alive = alive or pid_alive
        self.path = Path(os.path.abspath(str(folder))) / ("%s.lock" % _clean(serial))
        self.guard = self.path.with_name(self.path.name + ".take")
        self.held = False

    def _record(self) -> str:
        return json.dumps({"run_id": self.run_id, "pid": os.getpid()})

    def _temp(self) -> Path:
        return self.path.with_name("%s.%s.%d.tmp" % (self.path.name, _clean(self.run_id), os.getpid()))

    def _write_temp(self) -> Path:
        temp = self._temp()
        fd = os.open(str(temp), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(self._record())
        return temp

    def _read(self) -> dict:
        """The recorded holder. Raises FileNotFoundError if there is no lock file."""
        text = self.path.read_text(encoding="utf-8")
        for _ in range(EMPTY_RETRIES):
            if text.strip():
                break
            time.sleep(EMPTY_WAIT)  # a run is writing its record right now
            text = self.path.read_text(encoding="utf-8")
        if not text.strip():
            raise Refused(
                "The lock file %s for device %s is empty: a run may be starting. "
                "Try again in a moment. If no run is starting, delete that file." % (self.path, self.serial)
            )
        try:
            data = json.loads(text)
            return {"run_id": str(data["run_id"]), "pid": int(data["pid"])}
        except (ValueError, KeyError, TypeError):
            raise Refused(
                "The lock file %s for device %s cannot be read. If no run is going, delete that file."
                % (self.path, self.serial)
            )

    def _read_held(self) -> dict:
        """The recorded holder of a lock that must exist. If it vanished, refuse with a try-again message."""
        try:
            return self._read()
        except FileNotFoundError:
            raise Refused(
                "The lock file %s for device %s appeared and vanished while it was being read. "
                "Try again." % (self.path, self.serial)
            )

    def _create(self) -> bool:
        """Put the complete record in place, or return False if a lock file exists."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self._write_temp()
        try:
            try:
                os.link(str(temp), str(self.path))  # atomic, and fails if the lock exists
            except FileExistsError:
                return False
            except OSError:
                return self._create_in_place()
        finally:
            try:
                os.remove(str(temp))
            except OSError:
                pass
        self.held = True
        return True

    def _create_in_place(self) -> bool:
        """For file systems without hard links. A reader may see the file empty for a moment."""
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(self._record())
        self.held = True
        return True

    def _refuse(self, other: dict):
        raise Refused(
            "Device %s is already in use by run %s (process %s). Wait for it to finish. "
            "If that run is gone (its process number may have been reused by another program), "
            "delete the file %s and start again."
            % (self.serial, other["run_id"], other["pid"], self.path)
        )

    def _take_over(self, dead: dict) -> None:
        """Replace a dead run's lock. One taker at a time, through a guard file."""
        try:
            fd = os.open(str(self.guard), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise Refused(
                "Another run is taking over the lock for device %s (guard file %s). "
                "Try again in a moment; if no run is starting, delete that file." % (self.serial, self.guard)
            )
        os.close(fd)
        temp = None
        try:
            try:
                now = self._read()
            except FileNotFoundError:
                now = None
            if now is not None and now != dead:
                self._refuse(now)
            temp = self._write_temp()
            if now is None:
                try:
                    os.link(str(temp), str(self.path))
                except FileExistsError:
                    self._refuse(self._read_held())
                except OSError:
                    # No hard links here: never replace, a fresh lock may have appeared since the read.
                    if not self._create_in_place():
                        self._refuse(self._read_held())
            else:
                os.replace(str(temp), str(self.path))
            self.held = True
        finally:
            if temp is not None:
                try:
                    os.remove(str(temp))
                except OSError:
                    pass
            try:
                os.remove(str(self.guard))
            except OSError:
                pass

    def acquire(self) -> "DeviceLock":
        if self._create():
            return self
        try:
            other = self._read()
        except FileNotFoundError:
            if self._create():
                return self
            other = self._read_held()
        if self.alive(other["pid"]):
            self._refuse(other)
        self._take_over(other)
        return self

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        try:
            if self._read()["run_id"] != self.run_id:
                return
        except (FileNotFoundError, Refused):
            return
        try:
            os.remove(str(self.path))
        except FileNotFoundError:
            pass

    def __enter__(self) -> "DeviceLock":
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()
