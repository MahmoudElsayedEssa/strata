import hashlib
import json
import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

from strata.errors import NotRestored, Refused

STOP_MONKEY = "pkill -f com.android.commands.monkey"


def default_folder() -> Path:
    return Path.home() / ".strata" / "journal"


@dataclass(frozen=True)
class Entry:
    key: str
    read: str
    restore: str
    original: str


@dataclass(frozen=True)
class Change:
    original: str
    now: str
    took: bool


@dataclass(frozen=True)
class Problem:
    key: str
    expected: str
    actual: str


def file_name(serial: str) -> str:
    """File name for a serial. Same cleaning rule as the lock and consent names
    (strata/lock.py `_clean`, strata/rules.py): anything but [A-Za-z0-9._-] becomes `_`.
    A serial that needed cleaning also gets a short hash of the raw serial, so `a:b` and
    `a_b` never share a file; a serial that is already clean keeps its old name."""
    clean = re.sub(r"[^A-Za-z0-9._-]", "_", serial)
    if clean == serial:
        return serial + ".json"
    return "%s-%s.json" % (clean, hashlib.sha1(serial.encode("utf-8", "backslashreplace")).hexdigest()[:8])


class Journal:
    def __init__(self, device, serial: str, folder: Optional[Path] = None):
        self.device, self.serial = device, serial
        self.folder = Path(folder) if folder else default_folder()
        self.file = self.folder / file_name(serial)
        # Before the name was cleaned the file used the raw serial: a leftover there is still read
        # and restored, and removed once its entries are saved in the new file (leftovers are never
        # lost). The old name is used only when it stays inside the folder (no path in the serial).
        self.old_file = self._old_file(serial)
        self.entries = self.load()

    def _old_file(self, serial: str) -> Path:
        old = self.folder / f"{serial}.json"
        if "\x00" in serial or any(c in serial for c in ("/", "\\", os.sep)) or os.path.isabs(serial) or old.parent != self.folder:
            return self.file
        try:
            os.fsencode(old)
        except UnicodeError:  # a lone surrogate: no such file name could ever have been written
            return self.file
        return old

    def reload(self):
        """Read the file(s) again. The lock holder calls it once it holds the lock: another run may have
        journaled a change since this object was made, and `save()` would otherwise drop it."""
        self.entries = self.load()

    def load(self) -> List[Entry]:
        entries = self._read(self.file, own=True)
        if self.old_file != self.file:
            # Both files can exist (an older build wrote the old name after a newer one wrote the
            # new): merge, new entries first, old ones whose key is not there yet.
            known = {e.key for e in entries}
            entries += [e for e in self._read(self.old_file) if e.key not in known]
        return entries

    def _read(self, source: Path, own: bool = False) -> List[Entry]:
        if not self._exists(source, own):
            return []
        try:
            entries = json.loads(source.read_text(encoding="utf-8"))["entries"]
            if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
                raise TypeError("entries is not a list of objects")
            for e in entries:
                if not all(isinstance(e[name], str) for name in ("key", "read", "restore", "original")):
                    raise TypeError("an entry field is not text")
            return [Entry(**e) for e in entries]
        except (ValueError, KeyError, TypeError, OSError, RecursionError) as error:  # ValueError covers bad JSON and bad bytes
            raise Refused("The journal file %s cannot be read (%s: %s). It may hold changes still to be put back "
                          "on the device: fix the file or move it away, then try again. Strata does not delete it."
                          % (source, type(error).__name__, error)) from error

    @staticmethod
    def _exists(path: Path, own: bool = False) -> bool:
        if not own:
            try:  # an old raw serial is not always a valid file name (Windows): then there is no such file
                return path.exists()
            except (OSError, ValueError):
                return False
        try:
            os.stat(path)  # not `Path.exists`: that swallows other errors on newer Pythons
            return True
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError as error:
            raise Refused("The journal file %s cannot be checked (%s: %s). It may hold changes still to be put back "
                          "on the device: check the folder and the file, then try again."
                          % (path, type(error).__name__, error)) from error

    def _drop_old(self):
        if self.old_file != self.file:
            try:
                self.old_file.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass

    def _prepare_folder(self):
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            try:
                info = os.lstat(self.folder)
                if (not stat.S_ISLNK(info.st_mode) and info.st_uid == os.getuid()
                        and info.st_mode & 0o777 != 0o700):
                    os.chmod(self.folder, 0o700)
            except OSError:
                pass  # not ours or not changeable: the files inside are 0600 anyway

    def _sync_folder(self):
        """Make the rename itself durable (POSIX; a folder cannot be opened this way on Windows)."""
        if os.name == "nt":
            return
        try:
            fd = os.open(self.folder, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def save(self):
        if not self.entries:
            self.file.unlink(missing_ok=True)
            self._drop_old()
            return
        self._prepare_folder()
        temporary = self.file.with_suffix(".json.tmp")
        text = json.dumps({"serial": self.serial, "entries": [asdict(e) for e in self.entries]}, indent=1)
        # FR-S5: the journal is on disk before the change is sent, so the data is flushed before the rename.
        # No symbolic link is followed: a link left at the temporary name makes the save fail, so no change is sent.
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), 0o600)  # a temporary file left by a crash may have another mode
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.file)
        self._sync_folder()
        self._drop_old()

    def pending(self) -> List[Entry]:
        return list(self.entries)

    def change(self, key: str, read: str, apply: str, restore: str) -> Change:
        current = self.device.shell(read)
        known = next((e for e in self.entries if e.key == key), None)
        if not known:
            self.entries.append(Entry(key, read, restore, current))
            self.save()
        self.device.shell(apply)
        now = self.device.shell(read)
        return Change(known.original if known else current, now, now != current)

    def restore(self) -> List[Problem]:
        self.device.shell(STOP_MONKEY)
        problems, failed = [], None
        try:
            for entry in reversed(list(self.entries)):
                self.device.shell(entry.restore.replace("{original}", entry.original))
                actual = self.device.shell(entry.read)
                if actual != entry.original:
                    problems.append(Problem(entry.key, entry.original, actual))
                else:
                    # Saved after each entry: a timeout later on leaves only the entries not yet put back.
                    self.entries = [e for e in self.entries if e is not entry]
                    try:
                        self.save()
                    except OSError as error:  # the other entries still go back; the file is tried again below
                        failed = error
        except BaseException:
            if failed is not None:  # the file must match memory on the way out; never mask what is raised
                try:
                    self.save()
                except Exception:
                    pass
            raise
        if failed is not None:
            try:
                self.save()
                failed = None
            except OSError as error:
                failed = error
        if failed is not None:
            saved = "the journal file could not be saved: %s (%s: %s)" % (self.file, type(failed).__name__, failed)
            if problems:
                raise NotRestored("Changes are still on the device and could not be put back; not put back: %s; %s. "
                                  "Run `strata restore` when the folder can be written."
                                  % (", ".join(p.key for p in problems), saved)) from failed
            raise Refused("The device was put back, but %s. The file may still list changes that are already "
                          "undone; running `strata restore` again is harmless." % saved) from failed
        return problems
