"""One run per device at a time (FR-D7): a lock file per serial, created exclusively."""
import json
import os
import re
from pathlib import Path

from strata.errors import Refused


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class DeviceLock:
    def __init__(self, serial: str, run_id: str, folder, alive=None):
        self.serial, self.run_id = serial, run_id
        self.alive = alive or pid_alive
        name = re.sub(r"[^A-Za-z0-9._-]", "_", serial)
        self.path = Path(folder) / ("%s.lock" % name)
        self.held = False

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {"run_id": str(data["run_id"]), "pid": int(data["pid"])}
        except FileNotFoundError:
            raise
        except (OSError, ValueError, KeyError, TypeError):
            raise Refused(
                "The lock file %s for device %s cannot be read. If no run is going, delete that file."
                % (self.path.name, self.serial)
            )

    def _create(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"run_id": self.run_id, "pid": os.getpid()}, handle)
        self.held = True
        return True

    def _refuse(self, other: dict):
        raise Refused(
            "Device %s is already in use by run %s (process %s). Wait for it to finish."
            % (self.serial, other["run_id"], other["pid"])
        )

    def acquire(self) -> "DeviceLock":
        if self._create():
            return self
        try:
            other = self._read()
        except FileNotFoundError:
            other = None
        if other is not None:
            if self.alive(other["pid"]):
                self._refuse(other)
            # The first run is gone: move its file aside (only one taker can), then try again.
            grave = self.path.with_name("%s.dead-%s-%d" % (self.path.name, self.run_id, os.getpid()))
            try:
                os.replace(str(self.path), str(grave))
            except FileNotFoundError:
                pass
            else:
                try:
                    os.remove(str(grave))
                except OSError:
                    pass
        if self._create():
            return self
        try:
            self._refuse(self._read())
        except FileNotFoundError:
            raise Refused("Device %s lock changed while starting; try again." % self.serial)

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
