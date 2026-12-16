import json
import os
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


class Journal:
    def __init__(self, device, serial: str, folder: Optional[Path] = None):
        self.device, self.serial = device, serial
        self.folder = Path(folder) if folder else default_folder()
        self.file = self.folder / f"{serial}.json"
        self.entries = self.load()

    def load(self) -> List[Entry]:
        if not self.file.exists():
            return []
        return [Entry(**e) for e in json.loads(self.file.read_text())["entries"]]

    def save(self):
        if not self.entries:
            self.file.unlink(missing_ok=True)
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.file.with_suffix(".json.tmp")
        temporary.write_text(json.dumps({"serial": self.serial, "entries": [asdict(e) for e in self.entries]}, indent=1))
        os.replace(temporary, self.file)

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
