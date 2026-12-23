import re
import threading

from strata import journal
from strata.journal import CLEAN_UP, DUMP_FILE, SCRIPT_FILE, STOP_MONKEY
from strata.screens import DUMP_COMMAND

DUMP = f"uiautomator dump {DUMP_FILE}"
CAT_DUMP = f"cat {DUMP_FILE}"
REMOVE_FILES = f"rm -f {SCRIPT_FILE} {DUMP_FILE}"
_SEND = re.compile(r"(cat > \S+ <<'STRATA_EOF') && (monkey [^;]*); rm -f \S+\n(.*STRATA_EOF)", re.S)


def steps(command):
    """The steps of a command Strata sends as one line; the answer is the last step's."""
    if command == DUMP_COMMAND:
        return [DUMP, CAT_DUMP]
    if command == CLEAN_UP:
        return [STOP_MONKEY, REMOVE_FILES]
    sent = _SEND.fullmatch(command)
    return [f"{sent[1]}\n{sent[3]}", sent[2]] if sent else [command]


_quiet = threading.Event()


def inline(target):
    """`spawn` for a log reader in a test: back as soon as the reader has taken every line there is (or has ended)."""
    _quiet.clear()
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    while thread.is_alive() and not _quiet.wait(0.002):
        pass


class FakeStream:
    """Behaves like the real LineStream over `logcat`: after its lines it is quiet and stays open until `stop()`. One that is
    made with a `reason` died: its lines end, and the reason is known then."""

    def __init__(self, lines, reason=None):
        self._rest = iter(list(lines))
        self._reason = reason
        self._ended = False
        self._stopped = threading.Event()

    def lines(self):
        for line in self._rest:
            if self._stopped.is_set():
                return
            yield line
        if self._reason is None:
            _quiet.set()
            self._stopped.wait(30)
        else:
            self._ended = True

    def alive(self):
        return not self._ended and not self._stopped.is_set()

    def reason(self):
        return self._reason if self._ended else None

    def stop(self):
        self._stopped.set()


journal.LATE_STEP_S = 0  # a value of this device is there at once or never: nothing to wait for


class FakeDevice:
    """Answers by command. A command of several steps is run and logged step by step, so a test can look at, answer or
    break one step."""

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

    def close(self):
        pass

    def emu(self, command, timeout=30):
        self.log.append(f"emu {command}")
        return self.emu_answers.get(command, "OK")

    def stream(self, command):
        self.log.append(f"stream {command}")
        return FakeStream(self.streams.pop(0) if self.streams else [], self.reasons.pop(0) if self.reasons else None)

    def shell(self, command, timeout=30):
        parts = steps(command)
        if len(parts) > 1:
            return [self.shell(part, timeout) for part in parts][-1]
        self.log.append(command)
        if command in self.before:
            self.before[command]()
        if command in self.answers:
            return self.answers[command]
        get = re.fullmatch(r"settings get (\w+) (\S+)", command)
        if get:
            return self.settings.get(f"{get.group(1)} {get.group(2)}", "null")
        gone = re.fullmatch(r"settings delete (\w+) (\S+)", command)
        if gone:
            self.settings.pop(f"{gone.group(1)} {gone.group(2)}", None)
            return ""
        put = re.fullmatch(r"settings put (\w+) (\S+) (\S+)", command)
        if put:
            key = f"{put.group(1)} {put.group(2)}"
            if key not in self.refuse:
                self.settings[key] = put.group(3)
            return ""
        return ""
