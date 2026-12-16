import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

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
        if any(c in serial for c in ("/", "\\", os.sep)) or os.path.isabs(serial) or old.parent != self.folder:
            return self.file
        try:
            os.fsencode(old)
        except UnicodeError:  # a lone surrogate: no such file name could ever have been written
            return self.file
        return old

    def load(self) -> List[Entry]:
        entries = self._read(self.file)
        if self.old_file != self.file:
            # Both files can exist (an older build wrote the old name after a newer one wrote the
            # new): merge, new entries first, old ones whose key is not there yet.
            known = {e.key for e in entries}
            entries += [e for e in self._read(self.old_file) if e.key not in known]
        return entries

    def _read(self, source: Path) -> List[Entry]:
        if not self._exists(source):
            return []
        return [Entry(**e) for e in json.loads(source.read_text())["entries"]]

    @staticmethod
    def _exists(path: Path) -> bool:
        try:
            return path.exists()
        except OSError:  # a raw serial is not always a valid file name (Windows)
            return False

    def _drop_old(self):
        if self.old_file != self.file:
            try:
                self.old_file.unlink(missing_ok=True)
            except OSError:
                pass

    def save(self):
        if not self.entries:
            self.file.unlink(missing_ok=True)
            self._drop_old()
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.file.with_suffix(".json.tmp")
        temporary.write_text(json.dumps({"serial": self.serial, "entries": [asdict(e) for e in self.entries]}, indent=1))
        os.replace(temporary, self.file)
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
        problems, kept = [], []
        for entry in reversed(self.entries):
            self.device.shell(entry.restore.replace("{original}", entry.original))
            actual = self.device.shell(entry.read)
            if actual != entry.original:
                problems.append(Problem(entry.key, entry.original, actual))
                kept.insert(0, entry)
        self.entries = kept
        self.save()
        return problems
