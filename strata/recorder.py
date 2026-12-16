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


class Recorder:
    """The run log plus listeners; it has the run log's `emit`, `test_folder`, `folder` and `close`."""

    def __init__(self, runlog, listeners=()):
        self.runlog = runlog
        self.listeners = list(listeners)

    @property
    def folder(self):
        return self.runlog.folder

    def add(self, listener):
        self.listeners.append(listener)

    def test_folder(self, test_id):
        return self.runlog.test_folder(test_id)

    def emit(self, type, **fields):
        """The run log first (its exceptions reach the caller); then each listener, in order.

        A listener's `Exception` costs one `strata-error` per listener, written straight to the run log so no
        listener sees it. `KeyboardInterrupt` passes.
        """
        record = self.runlog.emit(type, **fields)
        for listener in list(self.listeners):
            try:
                listener(record)
            except Exception as error:  # FR-K3: one listener failing never stops the others or the plan
                try:
                    self.runlog.emit("strata-error", test=None,
                                     detail="%s: %s: %s" % (_name(listener), type_name(error), error))
                except Exception:  # the log itself is failing; the caller's next emit will say so
                    pass
        return record

    def close(self):
        self.runlog.close()


class Hooks:
    """Fans each hook out to every part that has it, in part order.

    A hook no part has is missing (`getattr(hooks, name, None)` is None, a no-op for the engine). `boundary` lists
    are joined; any other hook gives the first answer that is not None. A part's exception is held, the other
    parts still run, then the first one is raised again (the burst loop records it).
    """

    def __init__(self, *parts):
        self.parts = [part for part in parts if part is not None]

    def __getattr__(self, name):
        if name.startswith("_") or not any(callable(getattr(part, name, None)) for part in self.parts):
            raise AttributeError(name)

        def call(*args, **kwargs):
            first_error, answers = None, []
            for part in self.parts:
                function = getattr(part, name, None)
                if not callable(function):
                    continue
                try:
                    answers.append(function(*args, **kwargs))
                except Exception as error:
                    if first_error is None:
                        first_error = error
            if first_error is not None:
                raise first_error
            if name == "boundary":
                return [item for answer in answers for item in (answer or [])]
            return next((answer for answer in answers if answer is not None), None)

        return call
