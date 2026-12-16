"""The lines a run prints (FR-R10, FR-C4): human text or one JSON object per event.

`Console.feed(record)` gives the lines to print for one event record; a burst is held until the next record so
the stressor that follows it can join its line. `Printer` is the recorder listener that writes them.
"""
import json


def _mb(value):
    if value is None:
        return "rss n/a"
    return "rss %g MB" % round(value, 1)


class Console:
    def __init__(self, json_mode=False):
        self.json_mode = json_mode
        self._held = None

    def feed(self, record):
        if self.json_mode:
            return [json.dumps(record, ensure_ascii=False)]
        kind, lines = record.get("type"), []
        if kind == "stressor" and str(record.get("detail") or "").startswith("undo:"):
            lines.extend(self.flush())  # the note of a failed undo is not the effect of the stressor; never joined
            lines.append("  %s b%s undo %s: %s" % (record.get("test"), record.get("burst"), record.get("label"),
                                                    str(record["detail"])[len("undo:"):].lstrip()))
            return lines
        if kind == "stressor" and self._held and self._held.get("test") == record.get("test") \
                and self._held.get("burst") == record.get("burst"):
            line = "%s  %s: %s" % (self._burst_line(self._held), record.get("label"), record.get("effect"))
            self._held = None
            return [line]
        lines.extend(self.flush())
        if kind == "burst":
            self._held = record
        elif kind == "stressor":
            pass  # a stressor with no burst before it has no line of its own (the manifest and results keep it)
        else:
            line = self._line(kind, record)
            if line is not None:
                lines.append(line)
        return lines

    def flush(self):
        """The held burst line, if any."""
        if self._held is None:
            return []
        held, self._held = self._held, None
        return [self._burst_line(held)]

    @staticmethod
    def _burst_line(record):
        return "%s b%s  %s events  %s" % (record.get("test"), record.get("burst"), record.get("events"),
                                          _mb(record.get("rssMb")))

    @staticmethod
    def _line(kind, record):
        test = record.get("test")
        if kind == "run-started":
            return "Run %s: %s tests" % (record.get("runId"), record.get("tests"))
        if kind == "test-started":
            return "%s %s · %s" % (test, record.get("screen"), record.get("recipe"))
        if kind == "finding":
            return "FINDING %s %s %s (%s b%s)" % (record.get("finding"), record.get("kind"), record.get("signature"),
                                                   test, record.get("burst"))
        if kind == "recovery":
            return "  recovery: %s" % record.get("detail")
        if kind == "test-ended":
            reason = record.get("reason")
            return "%s %s%s" % (test, record.get("state"), ": %s" % reason if reason else "")
        if kind == "strata-error":
            return "Strata error (%s): %s" % ("run" if test is None else test, record.get("detail"))
        if kind == "leak-wait":
            return "Waiting up to %s s for the LeakCanary analysis of %s (a stop request ends the wait)" % (
                record.get("limitS"), test)
        if kind == "run-ended":
            reason = record.get("reason")
            if reason:
                return "Run %s, exit code %s: %s" % (record.get("status"), record.get("exitCode"), reason)
            return "Run %s, exit code %s" % (record.get("status"), record.get("exitCode"))
        return None


class Printer:
    """Recorder listener: writes each line `console` gives for a record."""

    def __init__(self, console, write):
        self.console, self.write = console, write

    def __call__(self, record):
        for line in self.console.feed(record):
            self.write(line)

    def flush(self):
        for line in self.console.flush():
            self.write(line)
