import re


class FakeStream:
    """Behaves like the real LineStream: lines are consumed once, leaving the loop early keeps it alive, stop() ends it.

    Built with no lines it is already done, so reason() answers before lines() is read.
    """

    def __init__(self, lines, reason=None):
        items = list(lines)
        self._rest = iter(items)
        self._done = not items
        self._stopped = False
        self._reason = reason

    def lines(self):
        for line in self._rest:
            if self._stopped:
                break
            yield line
        self._done = True

    def alive(self):
        return not self._done and not self._stopped

    def reason(self):
        return self._reason if self._done else None

    def stop(self):
        if not self._done:
            self._reason = None  # stopped by us, not ended by itself
        self._stopped = True


class FakeDevice:
    def __init__(self, settings=None, refuse=(), answers=None, binary=None, emu_answers=None, streams=None, reasons=None):
        self.settings = dict(settings or {})
        self.refuse = set(refuse)
        self.answers = dict(answers or {})
        self.binary = dict(binary or {})
        self.emu_answers = dict(emu_answers or {})
        self.streams = list(streams or [])
        self.reasons = list(reasons or [])
        self.log = []
        self.before = {}

    def on(self, command, action):
        self.before[command] = action

    def exec_out(self, command, timeout=30):
        self.log.append(f"exec-out {command}")
        return self.binary.get(command, b"")

    def emu(self, command, timeout=30):
        self.log.append(f"emu {command}")
        return self.emu_answers.get(command, "OK")

    def stream(self, command):
        self.log.append(f"stream {command}")
        return FakeStream(self.streams.pop(0) if self.streams else [], self.reasons.pop(0) if self.reasons else None)

    def shell(self, command, timeout=30):
        self.log.append(command)
        if command in self.before:
            self.before[command]()
        if command in self.answers:
            return self.answers[command]
        get = re.fullmatch(r"settings get (\w+) (\S+)", command)
        if get:
            return self.settings.get(f"{get.group(1)} {get.group(2)}", "null")
        put = re.fullmatch(r"settings put (\w+) (\S+) (\S+)", command)
        if put:
            key = f"{put.group(1)} {put.group(2)}"
            if key not in self.refuse:
                self.settings[key] = put.group(3)
            return ""
        return ""
