import hashlib
import json
import os
import re
import shlex
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

from strata.adb import DeviceError
from strata.errors import NotRestored, Refused
from strata.files import make_private_folder, write_private

STOP_MONKEY = "pkill -f com.android.commands.monkey"
# Strata's own files on the device have fixed names and nothing to put back: they need no entry, `restore` removes them.
SCRIPT_FILE = "/data/local/tmp/strata-burst.mks"  # the event list Monkey runs
DUMP_FILE = "/data/local/tmp/strata-ui.xml"  # the UI tree read last
# A dump that outlived its shell would write its file after it was removed.
CLEAN_UP = f"{STOP_MONKEY}; pkill -f com.android.commands.uiautomator; rm -f {SCRIPT_FILE} {DUMP_FILE}"
_SETTING = re.compile(r"null|-?[0-9]+(?:\.[0-9]+)?")


LATE_TRIES, LATE_STEP_S = 20, 0.25  # 5 s: Android answers `svc wifi enable` before the radio has changed


def read_until(device, read: str, wanted: str, sleep=None) -> str:
    """What `read` answers, asked again for a few seconds while it is not `wanted` yet; the last answer."""
    sleep = sleep or time.sleep
    answer = device.shell(read)
    for _ in range(LATE_TRIES):
        if answer == wanted:
            break
        sleep(LATE_STEP_S)
        answer = device.shell(read)
    return answer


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


def file_name(key: str) -> str:
    """The key with anything but [A-Za-z0-9._-] as `_`, as in the names of the lock and the consent. A key that needed it
    also gets a short hash of itself, so `a:b` and `a_b` never share a file."""
    clean = re.sub(r"[^A-Za-z0-9._-]", "_", key)
    if clean == key:
        return key + ".json"
    return "%s-%s.json" % (clean, hashlib.sha1(key.encode("utf-8", "backslashreplace")).hexdigest()[:8])


class Journal:
    def __init__(self, device, key: str, folder: Optional[Path] = None):
        """`key` names the device whatever way it is connected (`strata.device.DeviceFacts.key`)."""
        self.device, self.key = device, key
        self.folder = Path(folder) if folder else default_folder()
        self.file = self.folder / file_name(key)
        self.entries = self.load()

    def reload(self):
        """Read the file again. The lock holder calls it once it holds the lock: another run may have
        journaled a change since this object was made, and `save()` would otherwise drop it."""
        self.entries = self.load()

    def load(self) -> List[Entry]:
        if not self._exists():
            return []
        try:
            entries = json.loads(self.file.read_text(encoding="utf-8"))["entries"]
            if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
                raise TypeError("entries is not a list of objects")
            for e in entries:
                if not all(isinstance(e[name], str) for name in ("key", "read", "restore", "original")):
                    raise TypeError("an entry field is not text")
            return [Entry(**e) for e in entries]
        except (ValueError, KeyError, TypeError, OSError, RecursionError) as error:  # ValueError covers bad JSON and bad bytes
            raise Refused("The journal file %s cannot be read (%s: %s). It may hold changes still to be put back "
                          "on the device: fix the file or move it away, then try again. Strata does not delete it."
                          % (self.file, type(error).__name__, error)) from error

    def _exists(self) -> bool:
        try:
            os.stat(self.file)  # not `Path.exists`: that swallows other errors on newer Pythons
            return True
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError as error:
            raise Refused("The journal file %s cannot be checked (%s: %s). It may hold changes still to be put back "
                          "on the device: check the folder and the file, then try again."
                          % (self.file, type(error).__name__, error)) from error

    def save(self):
        if not self.entries:
            self.file.unlink(missing_ok=True)
            return
        make_private_folder(self.folder, root=self.folder)
        # FR-S5: on the disk before the change is sent
        write_private(self.file, json.dumps({"device": self.key, "entries": [asdict(e) for e in self.entries]}, indent=1))

    def pending(self) -> List[Entry]:
        return list(self.entries)

    def change(self, key: str, read: str, apply: str, restore) -> Change:
        """Apply one change: its original value is on disk first, and what the device says after it is the answer. `restore`
        is the command that puts it back, or makes it from what `read` answered just now: what was read earlier may be a
        change that an interrupted run had left and that went back since."""
        current = self.device.shell(read)
        return self._change(key, read, apply, restore(current) if callable(restore) else restore, current)

    def _change(self, key, read, apply, restore, current) -> Change:
        original = self._remember(key, read, restore, current)
        self.device.shell(apply)
        now = self.device.shell(read)
        return Change(original, now, now != current)

    def change_setting(self, namespace: str, name: str, value) -> Change:
        """Write one of Android's settings; one that was not set is deleted again, never put back as the text "null"."""
        read, current, back = self._setting(namespace, name)
        return self._change(f"settings {namespace} {name}", read, f"settings put {namespace} {name} {value}", back, current)

    def keep_setting(self, namespace: str, name: str) -> None:
        """Remember a setting that something Strata runs will change, so that `restore` puts it back."""
        read, current, back = self._setting(namespace, name)
        self._remember(f"settings {namespace} {name}", read, back, current)

    def _setting(self, namespace, name):
        """`(the command that reads it, its value, the command that puts it back)`. All settings Strata changes are numbers, so
        any other text is an error of a device that is starting or stopping, not a value."""
        read = f"settings get {namespace} {name}"
        current = self.device.shell(read)
        if not _SETTING.fullmatch(current):
            raise DeviceError("%s answered %r, which is no value" % (read, current[:200]))
        return read, current, f"settings delete {namespace} {name}" if current == "null" else f"settings put {namespace} {name} {{original}}"

    def _remember(self, key, read, restore, current) -> str:
        """The original value under `key`: on disk before anything is changed, and written once (FR-S5)."""
        known = next((e for e in self.entries if e.key == key), None)
        if known:
            return known.original
        if not current:  # a tool that fails says so on its error output: the value is unknown, so it is not changed
            raise DeviceError("the device did not say what %s is" % key)
        self.entries.append(Entry(key, read, restore, current))
        self.save()
        return current

    def restore(self) -> List[Problem]:
        """Every change goes back, the last one first; the ones that did not, with what the device says instead."""
        try:
            self.device.shell(CLEAN_UP)
        except DeviceError:
            if self.entries:
                raise
            return []  # nothing is changed on it, and the files go with the next run
        problems, failed = [], None
        try:
            for entry in reversed(list(self.entries)):
                self.device.shell(entry.restore.replace("{original}", shlex.quote(entry.original)))
                actual = read_until(self.device, entry.read, entry.original)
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
