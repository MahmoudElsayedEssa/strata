"""The plan engine: runs a list of tests one after the other and keeps going (FR-K2 to K7).

It does not run input itself: `run_test(session, test)` (`strata.bursts.run_test`) does one test, burst
by burst. The engine takes care of everything around it: the backend rules, the screen lock, the
screen timeout, putting the device back after each test, a device that goes away or restarts, a stop
request, the plan's time limit, the run status and the exit code. A test the engine never reached still
gets a result and a `test-ended` event; the run log always ends with `run-ended`. The device is put back
first; then `Session.before_run_ended` (the observer's end of the run, the leak wait included) is called once,
and only then the exit code is decided and `run-ended` written, so the stream, `results.json` and the process
give one answer.
"""
import dataclasses
import time
import types
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from strata import ready, recipes, rules
from strata.errors import NotRestored, Refused, said
from strata.stressors import STRESSORS

BOOT_ID = "cat /proc/sys/kernel/random/boot_id"
WAIT_DEVICE_S = 60
POLL_S = 2.0
LOCK_WAIT_S = 60

# What the burst loop tells the parts of a run (`Session.hooks`), and what they may answer. A part has the ones it needs.
HOOKS = (
    "test_started",    # (test, folder)
    "opened",          # (test id, screens.Opened): at the start, after a reopen and after a recovery
    "burst_started",   # (test id, n) -> {"abort": reason, "signal": ...}: send no input, end the test
    "burst_cut_seen",  # (test id) -> cuts.Cut: asked before and after each step
    "burst_cut",       # (test id, n) -> cuts.Cut: the last step was sent
    "measured",        # (test id, n, process ids)
    "boundary",        # (test id, n) -> [{"kind", ...}]: the findings of the burst, a backend that changed
    "test_ended",      # (result): may be completed; `settle` decides its state
)

NOT_RUN_STOPPED = "not run: stopped"
NOT_RUN_TIME = "not run: time limit"
NOT_RUN_LOCKED = "not run: screen locked"
NOT_RUN_LOST = "not run: device lost"
NOT_RUN_FAILED = "not run: Strata failed"


def _never_stop() -> int:
    return 0


def _always_connected() -> bool:
    return True


@dataclass
class Session:
    """What a run shares: the device and journal, the facts, the run log, and the clock it runs by.

    `hooks` None means no hooks (an empty namespace: a missing hook is a no-op); `stressors` None means
    the whole table (`strata.stressors`); `stop()` is 0 (go on), 1 (finish the burst) or 2 (at once);
    `connected()` says whether adb still sees the device. `before_run_ended`, when set, is called once, after
    the device was put back and before `run-ended`; it answers `{"reason": str or None, "findings": [finding
    dicts with "id" and "tests"]}` or None.
    """
    device: Any
    journal: Any
    profile: Any
    app: Any
    facts: Any
    policy: Any
    runlog: Any
    hooks: Any = None
    stressors: Optional[dict] = None
    skipped: set = field(default_factory=set)
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    stop: Callable[[], int] = _never_stop
    connected: Callable[[], bool] = _always_connected
    before_run_ended: Optional[Callable[[], Optional[dict]]] = None
    catalogue: list = field(default_factory=list)  # the profile's screens, for the flow (`flow.entry_for`)
    back: Optional[str] = None  # the command that brings the app back as it was left; the test that runs sets it

    def __post_init__(self):
        if self.hooks is None:
            self.hooks = types.SimpleNamespace()
        if self.stressors is None:
            self.stressors = STRESSORS


def outcome(results, restored, stopped, interrupted):
    """(status, exit code) of a run: FR-R9 status, FR-R8 order 4, 3, 1, 0.

    The refusal (exit code 2) never gets here: `run_plan` raises `Refused` before anything runs.
    """
    status = "interrupted" if interrupted else "stopped" if stopped else "completed"
    states = {r["state"] for r in results}
    if not restored:
        code = 4
    elif status != "completed" or states & {"aborted", "error", "notrun"}:
        code = 3
    elif "found" in states:
        code = 1
    else:
        code = 0
    return status, code


def late_findings(results, findings):
    """A finding that came after its test ended belongs to that test (FR-R8): returns the results that became `found`.

    Each finding (a dict with a `str` id and a list `tests`) is added to the `findingIds` of its tests in `results`,
    and a `passed` test becomes `found`; a worse state stays. Anything else in `findings` is skipped. It never
    sets an exit code: `outcome()` does."""
    by_id = {result.get("id"): result for result in results
             if isinstance(result, dict) and isinstance(result.get("findingIds"), list)}
    changed = set()
    for finding in findings:
        if not isinstance(finding, dict) or not isinstance(finding.get("id"), str) \
                or not isinstance(finding.get("tests"), list):
            continue
        for test_id in finding["tests"]:
            result = by_id.get(test_id) if isinstance(test_id, str) else None
            if result is None:
                continue
            if finding["id"] not in result["findingIds"]:
                result["findingIds"].append(finding["id"])
            if result.get("state") == "passed":
                result["state"] = "found"
                changed.add(id(result))
    return [result for result in results if id(result) in changed]


def _end_of_run_detail(error):
    """The strata-error detail for a failure at the end of the run; no trailing colon when the message is empty."""
    message = said(error)
    return "end of run: %s: %s" % (type(error).__name__, message) if message else "end of run: " + type(error).__name__


def blank_result(test, state, reason, confirmed="not-opened"):
    """A result in the shape 5g returns, for a test that did not run or did not finish.

    `confirmed` is the screen check: "not-opened" for a test never started, None when the engine replaced
    the result of a test that had begun (it does not know what the screen showed).
    """
    recipe = test.get("recipe") or {}
    return {
        "id": test["id"], "n": test.get("n"),
        "screen": {"id": (test.get("screen") or {}).get("id"), "confirmed": confirmed},
        "recipe": {"name": recipe.get("name"), "noTap": recipe.get("noTap") is True},
        "seed": test.get("seed"), "events": {"planned": test.get("events"), "sent": 0},
        "state": state, "reason": reason, "findingIds": [], "findings": [], "metrics": None, "bursts": [],
        "stressors": [], "recoveries": [], "reopens": 0, "signal": None,
        "flow": {"screens": [], "moves": [], "maxLevel": 0},
    }


def settle(result):
    """The state of a test that ran to its end, from what it shows (FR-K6). One that was ended keeps its state.

    What was found decides. With nothing found, a test of taps that could not send a single one shows nothing: it did not
    pass, and the history must not count it as a run that covers an earlier finding."""
    if result["state"] != "passed":
        return
    taps = result["events"].get("taps") or {}
    if result["findings"] or result["findingIds"]:
        result["state"] = "found"
    elif taps.get("leftOut") and not taps.get("sent"):
        result.update(state="aborted", reason="No tap was sent: the UI tree could not be read, or nothing on the screen may "
                                              "be tapped (see the notes).")


def _items(tests):
    """The shape `rules.allowed` takes."""
    return [dict(recipes.rule_item(t["recipe"]), test=t) for t in tests]


def run_plan(session, tests, backend_class, acknowledged=False, skip_refused=False, max_minutes=None, run_id="run", run_test=None,
             taps=False, backend_reason=""):
    """Run the plan; always restore the device and end the log. `Refused` comes before any device call."""
    if run_test is None:
        from strata.bursts import run_test
    if not tests:
        raise Refused("The plan has no tests; give a screen and a recipe, a plan file or a replay with tests.")
    ids = [t["id"] for t in tests]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        raise Refused("Two tests in the plan have the same id (%s); every test needs its own." % ", ".join(map(str, repeated)))
    to_run, refused = rules.allowed(_items(tests), backend_class, acknowledged, skip_refused, taps=taps, profile=session.profile,
                                    why=backend_reason)
    try:
        ready.refuse_if_locked(session.device)
    except Refused:
        raise
    except (Exception, KeyboardInterrupt) as error:  # nothing has been sent yet: a refusal, exit code 2
        raise Refused("Reading the lock state failed (%s: %s); nothing was started." % (type(error).__name__, error))
    return _Run(session, tests, [item["test"] for item in to_run], [(item["test"], why) for item, why in refused],
                max_minutes, run_id, run_test,
                acknowledged, taps).go()


class _Run:
    def __init__(self, session, tests, pending, refused, max_minutes, run_id, run_test,
                 acknowledged=False, taps=False):
        self.acknowledged, self.taps = acknowledged, taps
        self.session, self.tests, self.pending, self.refused = session, tests, pending, refused
        self.max_minutes, self.run_id, self.run_test = max_minutes, run_id, run_test
        self.results = {}
        self.stopped = self.interrupted = self.at_once = False
        self.reason = None
        self.rest_reason = None
        self.last_test = None
        self.boot_id = ""
        self.problems = []  # restore problems after single tests, each with its test id
        self.log_problem = None
        self.restore_raised = False
        self.closing = self.quiet = False  # closing: `_finish` runs; quiet: the log is given up (a stop at once)
        self.began = session.clock()

    def go(self):
        session = self.session
        try:
            self._emit("run-started", runId=self.run_id, tests=len(self.tests))
            for test, why in self.refused:  # their result is final: it comes before anything touches the device
                self._not_run(test, why)
            self.boot_id = self._read_boot() or ""
            ready.hold_settings(session.journal)
            self._loop()
        except KeyboardInterrupt:  # a second stop request: the summary is still returned
            self.at_once = self.stopped = True
            self.reason = self.reason or "stopped at once"
            self.rest_reason = NOT_RUN_STOPPED
        except Exception as error:
            self.interrupted = True
            self.reason = self.reason or f"Strata failed: {type(error).__name__}: {error}"
            self.rest_reason = NOT_RUN_FAILED
        finally:
            summary = self._finish()
        return summary

    # -- the loop -------------------------------------------------------------------------------

    def _loop(self):
        session = self.session
        while self.pending:
            test = self.pending[0]
            if session.stop():
                return self._end_rest(NOT_RUN_STOPPED, "stopped on request", stopped=True)
            if self._time_left() is not None and self._time_left() <= 0:
                return self._end_rest(NOT_RUN_TIME, "plan time limit reached", stopped=True)
            state = self._unlocked(test)
            if state == "stopped":
                return self._end_rest(NOT_RUN_STOPPED, "stopped on request", stopped=True)
            if state == "locked":
                return self._end_rest(NOT_RUN_LOCKED, "The screen stayed locked for %d seconds." % LOCK_WAIT_S, interrupted=True)
            left = self._time_left()
            if left is not None and left <= 0:
                return self._end_rest(NOT_RUN_TIME, "plan time limit reached", stopped=True)
            self.pending.pop(0)
            result = self._run_one(test, left)
            if not self._after(test, result):
                return

    def _time_left(self):
        if self.max_minutes is None:
            return None
        return self.max_minutes * 60 - (self.session.clock() - self.began)

    def _unlocked(self, test):
        """`unlocked`, `locked` (still locked after LOCK_WAIT_S) or `stopped` (a stop request came while waiting)."""
        session = self.session
        started = session.clock()
        while True:
            try:
                locked = ready.screen_locked(session.device)
            except Exception as error:  # the device trouble shows in the test and in the check after it
                self._strata_error(test["id"], f"Reading the lock state failed: {type(error).__name__}: {error}")
                return "unlocked"
            if not locked:
                return "unlocked"
            if session.stop():
                return "stopped"
            left = LOCK_WAIT_S - (session.clock() - started)
            if left <= 0:
                return "locked"
            session.sleep(min(ready.UNLOCK_INTERVAL_S, left))

    def _run_one(self, test, left):
        session = self.session
        self.last_test = test["id"]
        seconds = (test.get("recipe") or {}).get("maxMinutes")
        seconds = seconds * 60 if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) else None
        if left is not None:
            seconds = left if seconds is None else min(seconds, left)
        given = dict(test)
        if seconds is not None:
            given["maxSeconds"] = seconds
        try:
            result = self.run_test(session, given)
        except KeyboardInterrupt:
            self.at_once = self.stopped = True
            self.reason = self.reason or "stopped at once"
            self._keep_problems(test["id"], self._restore())  # stops Monkey first; a stop here is ended by _finish
            result = self._stopped_at_once(test)
        except Exception as error:
            detail = f"{type(error).__name__}: {error}"
            result = blank_result(test, "error", f"Strata error: {detail}", confirmed=None)
            self.results[test["id"]] = result  # before any emit: a log that fails cannot lose it
            self._strata_error(test["id"], detail)
            self._emit("test-ended", test=test["id"], state=result["state"], reason=result["reason"])
        self.results[test["id"]] = result
        return result

    def _stopped_at_once(self, test):
        result = blank_result(test, "aborted", "stopped at once", confirmed=None)
        result["signal"] = "stopped"
        self.results[test["id"]] = result
        self._emit("test-ended", test=test["id"], state=result["state"], reason=result["reason"])
        return result

    def _after(self, test, result):
        """Check the device, put it back, act on the test's signal. False ends the loop."""
        session = self.session
        if self.at_once:  # the test was put back already and the final restore comes: nothing more on the device
            return self._end_rest(NOT_RUN_STOPPED, self.reason, stopped=True)
        state = self._device_state(lambda: self._override(test, result, "device disconnected"))
        if state == "stopped":  # a stop request during the wait; the final restore puts the device back
            return self._end_rest(NOT_RUN_STOPPED, "stopped on request", stopped=True)
        if state == "lost":
            self._override(test, result, "device disconnected")
            return self._end_rest(NOT_RUN_LOST, "The device did not come back within %d seconds." % WAIT_DEVICE_S,
                                  interrupted=True)
        if state == "disconnected":
            self._override(test, result, "device disconnected")
        elif state == "restarted":
            self._override(test, result, "device restarted")
        self._keep_problems(test["id"], self._restore())
        signal = result.get("signal")
        if self.stopped:
            return self._end_rest(NOT_RUN_STOPPED, self.reason, stopped=True)
        if signal == "stopped":
            return self._end_rest(NOT_RUN_STOPPED, "stopped on request", stopped=True)
        if signal == "logged-out" and self.pending:
            try:
                answer, why = ready.after_logout(session.device, session.profile, session.app, session.facts.emulator)
            except Exception as error:
                answer, why = "interrupted", f"Loading the snapshot failed: {type(error).__name__}: {error}"
            if answer != "continue":
                return self._end_rest(why, why, interrupted=True)
            self.boot_id = self._read_boot() or ""  # a snapshot has its own boot id; it is not a restart of the run
        elif signal == "backend":
            self._production_rest()
        if self.pending:
            self._guarded(lambda: ready.hold_settings(session.journal), test["id"])
        return True

    def _override(self, test, result, reason):
        """The device went away during this test, so it is aborted, whatever the test said before."""
        if result.get("state") == "aborted" and result.get("reason") and result.get("signal"):
            return  # it stopped for its own reason first (logged out, locked, backend, stopped)
        if result.get("state") == "aborted" and result.get("reason") == reason:
            return  # already marked, and already in the log
        result["state"], result["reason"] = "aborted", reason
        self._emit("test-ended", test=test["id"], state="aborted", reason=reason)

    # -- the device -----------------------------------------------------------------------------

    def _read_boot(self):
        """The boot id, or None when it cannot be read (the device is busy or the answer is empty)."""
        try:
            return (self.session.device.shell(BOOT_ID) or "").strip() or None
        except Exception:
            return None

    def _boot_changed(self, boot):
        """True when `boot` is not the id this run knew; the id is then the new one. An unknown id is learned."""
        known, self.boot_id = self.boot_id, boot
        return bool(known) and known != boot

    def _connected(self):
        try:
            return bool(self.session.connected())
        except Exception:
            return False

    def _device_state(self, on_disconnect=None):
        """`ok`, `disconnected` (back with the same boot id), `restarted`, `lost` (not back in time) or `stopped`.

        `on_disconnect` is called once before the wait, so a stop during the wait leaves an honest state.

        A restart that ended inside the test never shows as a disconnect, so the boot id is read once after
        every test (a test boundary, not polling): FR-K7.
        """
        if self._connected():
            boot = self._read_boot()
            return "restarted" if boot and self._boot_changed(boot) else "ok"
        session = self.session
        if on_disconnect is not None:
            on_disconnect()
        started = session.clock()
        while True:
            left = WAIT_DEVICE_S - (session.clock() - started)
            if left <= 0:
                return "lost"
            if session.stop():
                return "stopped"
            session.sleep(min(POLL_S, left))
            if self._connected():
                back = self._read_boot()
                if back is None:
                    continue
                return "restarted" if self._boot_changed(back) else "disconnected"

    def _restore(self):
        """Put every journal entry back (Monkey is stopped first); a failure is a problem, never a crash."""
        self.restore_raised = False
        try:
            return [dataclasses.asdict(p) for p in self.session.journal.restore()]
        except NotRestored as error:
            self.restore_raised = True
            return [{"key": "journal", "expected": "restored", "actual": f"restore failed: {type(error).__name__}: {error}"}]
        except Refused as error:  # the device was put back; only the journal file was not saved (FR-S5)
            return [{"key": "journal", "expected": "saved",
                     "actual": f"journal file not saved: {type(error).__name__}: {error}"}]
        except Exception as error:
            self.restore_raised = True
            return [{"key": "journal", "expected": "restored", "actual": f"restore failed: {type(error).__name__}: {error}"}]

    def _keep_problems(self, test_id, problems):
        """A restore after one test that left something behind: kept with the test, and written to the log."""
        for problem in problems:
            self.problems.append({**problem, "test": test_id})
            self._strata_error(test_id, "Putting the device back left %s at %r, not %r." % (
                problem["key"], problem["actual"], problem["expected"]))

    def _production_rest(self):
        """A production host was seen: what is left follows the production rules (FR-S2, FR-S3)."""
        items = _items(self.pending)
        both = self.acknowledged is True and self.taps is True  # taps go on only when the run had both flags (FR-S3)
        try:
            try:
                keep, dropped = rules.allowed(items, "production", True, True, taps=both, profile=self.session.profile)
            except Refused:
                if not both:
                    raise
                keep, dropped = rules.allowed(items, "production", True, True)  # the profile is not ready
        except Refused:  # nothing with taps may go on, and no no-tap test is left
            keep, dropped = [], [(item, rules.NOT_ALLOWED) for item in items]
        self.pending = [item["test"] for item in keep]
        for item, why in dropped:
            self._not_run(item["test"], why)
        if dropped and not keep:  # nothing left that may run on this backend: FR-R9
            self.interrupted = True
            self.reason = self.reason or "The backend is production and no test without taps is left."

    # -- ending ---------------------------------------------------------------------------------

    def _end_rest(self, rest_reason, run_reason, stopped=False, interrupted=False):
        self.stopped = self.stopped or stopped
        self.interrupted = self.interrupted or interrupted
        self.reason = self.reason or run_reason
        for test in self.pending:
            self._not_run(test, rest_reason)
        self.pending = []
        return False

    def _emit(self, kind, **fields):
        """Write one event; a log that cannot be written (full disk) is noted once and never stops the run."""
        if self.quiet:
            return
        try:
            self.session.runlog.emit(kind, **fields)
        except KeyboardInterrupt:
            if not self.closing:
                raise
            self.quiet = True  # a stop at once while closing: no more log lines, the summary is still returned
            if self.log_problem is None:
                self.log_problem = {"key": "run log", "expected": "written",
                                    "actual": "stopped at once while closing; run-ended not written"}
        except Exception as error:
            if self.log_problem is None:
                self.log_problem = {"key": "run log", "expected": "written", "actual": f"{type(error).__name__}: {error}"}

    def _not_run(self, test, reason):
        self.results[test["id"]] = blank_result(test, "notrun", reason)
        self._emit("test-ended", test=test["id"], state="notrun", reason=reason)

    def _strata_error(self, test_id, detail):
        self._emit("strata-error", test=test_id, detail=detail)

    def _guarded(self, action, test_id):
        try:
            action()
        except Exception as error:
            self._strata_error(test_id, f"{type(error).__name__}: {error}")

    def _before_run_ended(self):
        """Call the session's hook once; its reason (when the run has none) and late findings join the run."""
        hook = self.session.before_run_ended
        if hook is None:
            return
        try:
            answer = hook()
        except (Exception, KeyboardInterrupt) as error:
            self._strata_error(None, _end_of_run_detail(error))
            return
        if not isinstance(answer, dict):
            return
        try:
            reason = answer.get("reason")
            if isinstance(reason, str) and reason and self.reason is None:
                self.reason = reason
            findings = answer.get("findings")
            if isinstance(findings, list):
                for result in late_findings(list(self.results.values()), findings):
                    self._emit("test-ended", test=result["id"], state="found", reason=result.get("reason"))
        except (Exception, KeyboardInterrupt) as error:
            self._strata_error(None, _end_of_run_detail(error))

    def _finish(self):
        """Put the device back first, then call `before_run_ended`, then write what is left; nothing here may raise.

        The order is the contract: restore, the hook (the leak wait), the late findings, `outcome()`, `run-ended`."""
        session = self.session
        self.closing = True
        try:
            getattr(session.stop, "hold", lambda: None)()  # no signal interrupts what puts the device back
            final = self._restore()
            try:
                restored = not self.restore_raised and not session.journal.pending()
            except Exception:
                restored = False
        except KeyboardInterrupt:  # a stop at once while putting back: the journal keeps its entries (FR-S5)
            restored = False
            final = [{"key": "journal", "expected": "restored", "actual": "restore stopped at once"}]
        for test in self.tests:
            if test["id"] in self.results:
                continue
            if test["id"] != self.last_test:
                self._not_run(test, self.rest_reason or NOT_RUN_FAILED)
            elif self.at_once:  # the test running when the stop came; its own handler did not finish
                self._stopped_at_once(test)
            else:
                reason = "Strata error: " + (self.reason or "Strata failed")
                self.results[test["id"]] = blank_result(test, "error", reason, confirmed=None)
                self._emit("test-ended", test=test["id"], state="error", reason=reason)
        self.pending = []
        self._before_run_ended()  # the observer's end of the run: after the device is back, before `run-ended`
        results = [self.results[t["id"]] for t in self.tests if t["id"] in self.results]
        status, code = outcome(results, restored, self.stopped, self.interrupted)
        self._emit("run-ended", status=status, exitCode=code, reason=self.reason)
        problems = self.problems + final + ([self.log_problem] if self.log_problem else [])
        return {"runId": self.run_id, "status": status, "reason": self.reason, "exitCode": code,
                "restored": restored, "tests": results, "problems": problems}
