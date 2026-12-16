"""The run's event log (FR-K5, FR-R6): one JSON line per event, on disk before `emit` returns."""
import json
import os
import re
from pathlib import Path

from strata import captures

_TEST_ID = re.compile(r"[A-Za-z0-9_-]+")


class RunLog:
    """`events.ndjson` of one run, plus the private folders of its tests."""

    def __init__(self, folder, clock):
        self.folder = Path(folder)
        self.clock = clock
        captures.make_private_folder(self.folder, root=self.folder.parent)
        self.began = clock()
        descriptor = os.open(self.folder / "events.ndjson", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self._file = os.fdopen(descriptor, "a", encoding="utf-8", newline="\n")

    def emit(self, type, **fields):
        """Append `{"t": seconds since the log began, "type": ..., **fields}`, force it to disk, return the record."""
        line = {"t": round(self.clock() - self.began, 3), "type": type}
        line.update({key: value for key, value in fields.items() if key not in line})  # a field `t` cannot replace the time
        self._file.write(json.dumps(line, ensure_ascii=False) + "\n")
        self._file.flush()
        os.fsync(self._file.fileno())
        return line

    def test_folder(self, test_id) -> Path:
        """`tests/<id>/` with its `bursts/` folder, private; made on first use."""
        if not isinstance(test_id, str) or not _TEST_ID.fullmatch(test_id):
            raise ValueError(f"A test id is letters, digits, - and _ only, not {test_id!r}.")
        test = self.folder / "tests" / test_id
        captures.make_private_folder(test / "bursts", root=self.folder)
        return test

    def close(self):
        if not self._file.closed:
            self._file.close()
