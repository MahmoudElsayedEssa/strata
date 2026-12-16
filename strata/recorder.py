"""One event stream to many listeners (FR-K5, spec section 6).

`Recorder` wraps the run log: every event is on disk first, then each listener sees the record that was written (the
console, the results file, the manifests, the observer). `Hooks` does the same for the hooks the engine calls.
"""


def _name(listener):
    owner = getattr(listener, "__self__", None)
    name = getattr(listener, "__name__", None)
    if owner is not None and name:
        return "%s.%s" % (type(owner).__name__, name)
    return name or type(listener).__name__


def type_name(error):
    return type(error).__name__


def _message(error):
    try:
        return str(error)
    except Exception:  # an error that cannot print itself is still reported
        return "<unprintable>"


def _test_id(args):
    first = args[0] if args else None
    if isinstance(first, str):
        return first
    if isinstance(first, dict):
        return first.get("id")
    return None


MAX_KEYS_PER_LISTENER = 20  # distinct (error type, message) first lines per listener; the rest is counted


class Recorder:
    """The run log plus listeners; it has the run log's `emit`, `test_folder`, `folder` and `close`.

    Each listener gets its own shallow copy of the record, so one that changes it changes nothing for the others,
    the caller or the file. The record `emit` returns is the run log's own.
    """

    def __init__(self, runlog, listeners=()):
        self.runlog = runlog
        self.listeners = list(listeners)
        # (listener name, error type, message) -> [listener, repeats not yet said, deliver count lines]
        self._errors = {}
        self._keys = {}  # listener name -> number of keys in _errors
        self._overflow = {}  # listener name -> [listener, errors of other kinds not yet said]

    @property
    def folder(self):
        return self.runlog.folder

    def add(self, listener):
        self.listeners.append(listener)

    def test_folder(self, test_id):
        return self.runlog.test_folder(test_id)

    def emit(self, type, **fields):
        """The run log first (its exceptions reach the caller); then each listener, in order.

        A listener's `Exception` is held until every listener had the event; then it becomes one `strata-error` in
        the run log, also sent to every listener but the one that failed. The same error again is
        only counted and said once before `run-ended` and at `close`. Counts are failures on the run's own events:
        a listener failing on a `strata-error` line (a first line or a count line) is never counted; a new kind is
        written once to the run log only (no count line is ever sent to listeners for it). A listener has at most
        `MAX_KEYS_PER_LISTENER` kinds, and kinds first seen on Strata's own lines count toward the same limit; later
        new ones are counted in one line ("N more errors of other kinds").
        `KeyboardInterrupt` passes, after the failures held so far are reported.
        """
        if type == "run-ended":
            self._say_counts()
        record = self.runlog.emit(type, **fields)
        failures = []
        try:
            for listener in list(self.listeners):
                try:
                    listener(dict(record))
                except Exception as error:  # FR-K3: one listener failing never stops the others or the plan
                    failures.append((listener, error))
        finally:
            self._report_all(failures)
        return record

    def _report_all(self, failures):
        written = []
        for listener, error in failures:
            line = self._report(listener, error)
            if line is not None:
                written.append((listener, line))
        for listener, line in written:  # after all first lines are in the log, so no failure is counted twice
            self._deliver(line, listener)

    def _report(self, failed, error):
        """Count a failure on a run event; the record of a new first line, else None."""
        name = _name(failed)
        key = (name, type_name(error), _message(error))
        entry = self._errors.get(key)
        if entry is not None:
            if entry[2]:
                entry[1] += 1
                return None
            line = self._write("%s: %s: %s" % key)  # first seen on a Strata line: delivered once, now
            if line is not None:
                entry[2] = True
            return line
        if self._keys.get(name, 0) >= MAX_KEYS_PER_LISTENER:
            self._overflow.setdefault(name, [failed, 0])[1] += 1
            return None
        line = self._write("%s: %s: %s" % key)
        if line is not None:  # a first line that was not written is tried again next time
            self._add_key(key, failed, True)
        return line

    def _add_key(self, key, failed, deliver):
        self._errors[key] = [failed, 0, deliver]
        self._keys[key[0]] = self._keys.get(key[0], 0) + 1

    def _write(self, detail):
        try:
            return self.runlog.emit("strata-error", test=None, detail=detail)
        except Exception:  # the log itself is failing; the caller's next emit will say so
            return None

    def _deliver(self, record, failed):
        """Send a Strata line to every listener but `failed`. A failure here is never counted: a new kind is
        written once to the run log only, a known one is left as it is."""
        for listener in list(self.listeners):
            if listener is failed:
                continue
            try:
                listener(dict(record))
            except Exception as error:
                name = _name(listener)
                key = (name, type_name(error), _message(error))
                if key in self._errors or self._keys.get(name, 0) >= MAX_KEYS_PER_LISTENER:
                    continue
                if self._write("%s: %s: %s" % key) is not None:
                    self._add_key(key, listener, False)

    def _say_counts(self):
        for key, entry in list(self._errors.items()):
            failed, repeats, deliver = entry
            if repeats > 0:
                entry[1] = 0
                line = self._write("%s: %s: %s (%d more times)" % (key + (repeats,)))
                if line is not None and deliver:
                    self._deliver(line, failed)
        for name, entry in list(self._overflow.items()):
            failed, count = entry
            if count > 0:
                entry[1] = 0
                line = self._write("%s: %d more errors of other kinds" % (name, count))
                if line is not None:
                    self._deliver(line, failed)

    def close(self):
        self._say_counts()
        self.runlog.close()


class Hooks:
    """Fans each hook out to every part that has it, in part order.

    A hook no part has is missing (`getattr(hooks, name, None)` is None, a no-op for the engine). `boundary` lists
    are joined; any other hook gives the first answer that is not None. Every part always runs. Without `report` the
    first exception is raised after all parts ran. With `report(test_id, detail)`: `boundary` never raises, it
    answers with the healthy parts and reports each failure; any other hook reports every failure but the first and
    raises the first (the burst loop records it).
    """

    def __init__(self, *parts, report=None):
        self.parts = [part for part in parts if part is not None]
        self.report = report

    def __getattr__(self, name):
        if name.startswith("_") or not any(callable(getattr(part, name, None)) for part in self.parts):
            raise AttributeError(name)

        def call(*args, **kwargs):
            failures, answers = [], []
            for part in self.parts:
                function = getattr(part, name, None)
                if not callable(function):
                    continue
                try:
                    answers.append(function(*args, **kwargs))
                except Exception as error:
                    failures.append((part, error))
            if self.report is None:
                if failures:
                    raise failures[0][1]
            else:
                quiet = failures if name == "boundary" else failures[1:]
                for part, error in quiet:
                    try:
                        self.report(_test_id(args), "hook %s: %s: %s: %s" % (name, type(part).__name__,
                                                                            type_name(error), _message(error)))
                    except Exception:  # reporting must never cost the answer
                        pass
                if failures and name != "boundary":
                    raise failures[0][1]
            if name == "boundary":
                return [item for answer in answers for item in (answer or [])]
            return next((answer for answer in answers if answer is not None), None)

        return call
