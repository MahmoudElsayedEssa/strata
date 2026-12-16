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


def _test_id(args):
    first = args[0] if args else None
    if isinstance(first, str):
        return first
    if isinstance(first, dict):
        return first.get("id")
    return None


class Recorder:
    """The run log plus listeners; it has the run log's `emit`, `test_folder`, `folder` and `close`.

    Each listener gets its own shallow copy of the record, so one that changes it changes nothing for the others,
    the caller or the file. The record `emit` returns is the run log's own.
    """

    def __init__(self, runlog, listeners=()):
        self.runlog = runlog
        self.listeners = list(listeners)
        self._errors = {}  # (listener name, error type, message) -> [listener, repeats not yet said]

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
        the run log, also sent to every listener but the one that failed. The same error again is only counted and
        said once before `run-ended` and at `close`. A listener failing on such a line is logged, never sent on, so
        there is no nesting. `KeyboardInterrupt` passes.
        """
        if type == "run-ended":
            self._say_counts()
        record = self.runlog.emit(type, **fields)
        failures = []
        for listener in list(self.listeners):
            try:
                listener(dict(record))
            except Exception as error:  # FR-K3: one listener failing never stops the others or the plan
                failures.append((listener, error))
        for listener, error in failures:
            self._report(listener, error)
        return record

    def _report(self, failed, error, deliver=True):
        name = _name(failed)
        key = (name, type_name(error), str(error))
        if key in self._errors:
            self._errors[key][1] += 1
            return
        self._errors[key] = [failed, 0]
        self._write_error("%s: %s: %s" % key, failed, deliver)

    def _write_error(self, detail, failed, deliver):
        try:
            record = self.runlog.emit("strata-error", test=None, detail=detail)
        except Exception:  # the log itself is failing; the caller's next emit will say so
            return
        if not deliver:
            return
        for listener in list(self.listeners):
            if listener is failed:
                continue
            try:
                listener(dict(record))
            except Exception as error:
                self._report(listener, error, deliver=False)

    def _say_counts(self):
        for key, entry in list(self._errors.items()):
            failed, repeats = entry
            if repeats > 0:
                entry[1] = 0
                self._write_error("%s: %s: %s (%d more times)" % (key + (repeats,)), failed, True)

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
                                                                            type_name(error), error))
                    except Exception:  # reporting must never cost the answer
                        pass
                if failures and name != "boundary":
                    raise failures[0][1]
            if name == "boundary":
                return [item for answer in answers for item in (answer or [])]
            return next((answer for answer in answers if answer is not None), None)

        return call
