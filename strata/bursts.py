"""One test, burst by burst (FR-I1, I2, I4, I5, K1 to K6, ST0, ST1, F3, F6, M).

`run_test(session, test)` opens the screen, then per burst: saves the event list, sends it through Monkey in steps
(`events.split_steps`; before each step the front and the task depth are read, and no step goes out when the front is
not the app's own screen, a Back is left out when the task holds fewer than two screens), reads the measurements once, looks at what Monkey and the detectors found, checks the boundary, undoes the last stressor
and applies the next one. Nothing is read from the device while Monkey runs. A device problem or a failure inside
Strata ends only this test, in exactly one state (FR-K6); the plan goes on (the engine's job).
"""
from pathlib import Path

import os
import re

from strata import elements, events, flow, measure, monkey, ready, recipes, redact, screens
from strata.adb import DeviceTimeout
from strata.boundary import BACK_COMMAND, Boundary, _listed
from strata.captures import make_private_folder
from strata.engine import blank_result
from strata.guard import Guard
from strata.observe import BACKEND_CHANGED

MAX_FAILED_REOPENS = 3  # in a row (FR-K2)
MAX_RECOVERIES = 10     # the 11th crash ends the test (FR-K2)
MAX_EMPTY_CUTS = 3      # bursts in a row that Strata cut before any input landed (FR-K2)
RECOVERY_KINDS = ("crash", "native-crash", "anr", "process-death")
DEFAULT_EVENTS = 1000
DEFAULT_BURST = 100
DEFAULT_THROTTLE_MS = 250
EXPECTED_AFTER_CUT = "Monkey printed something unexpected"  # what a Monkey that was killed prints (monkey.py makes it alone)
HOOK_FAILED = "hook failed: the backend cannot be watched"  # `burst_started` raised: send no input
TESTED_CUT = "input left the tested screen"  # the cut of a stay test; with `follow` it may be a screen to follow (D02)
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {f"COM{n}" for n in range(1, 10)} | {f"LPT{n}" for n in range(1, 10)}
BACK_SETTLE = 0.3  # seconds after a leaving Back, before the front is read again
BLOCKED_OPENED = re.compile(r"^blocked screen (\S+) opened$")  # the log watcher's cut text


def _whole(value, default, low=1):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value) or value < low:
        return default
    return int(value)


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return value


def _tap_point(line):
    """`(x, y)` of a recorded Tap or PressAndHold line, else None. A line of those kinds that is malformed gives (-1, -1):
    it is looked at as a tap and left out, never sent unchecked."""
    if events._kind(line) not in ("Tap", "PressAndHold"):
        return None
    try:
        x, y = line[line.index("(") + 1:line.index(")")].split(",")[:2]
        return int(x), int(y)
    except ValueError:
        return -1, -1


def _tap_lines(step):
    return [line for line in events._script_lines(step) if _tap_point(line)]


def run_test(session, test):
    """Run one test and return its result (the Shared names shape). `KeyboardInterrupt` is the engine's to handle."""
    return _Test(session, test).run()


AIM_COST_NOTE = "Aimed taps read a UI dump before each step: the jank and CPU figures of this test include the dump cost, so they are not comparable with a test of random taps."


class _Test:
    def __init__(self, session, test):
        self.session, self.test = session, test
        self.device, self.journal = session.device, session.journal
        self.id = test["id"]
        self.recipe = test.get("recipe") or {}
        self.entry = test.get("screen") or {}
        self.package = session.app.package
        self.replay = test.get("replay") or None
        self.result = blank_result(test, "passed", None, confirmed="not-opened")
        self.started = session.clock()
        self.limit = _seconds(test.get("maxSeconds"))
        if self.limit is None and _seconds(self.recipe.get("maxMinutes")):
            self.limit = self.recipe["maxMinutes"] * 60
        self.planned = _whole(test.get("events"), _whole(self.recipe.get("events"), DEFAULT_EVENTS, 0), 0)
        self.burst_size = _whole(self.recipe.get("burst"), DEFAULT_BURST)
        throttle = self.recipe.get("throttleMs")
        self.throttle = throttle if isinstance(throttle, int) and not isinstance(throttle, bool) and throttle >= 0 else DEFAULT_THROTTLE_MS
        self.folder = self.meter = self.boundary = self.area = None
        self.pids = []
        self.sent = 0
        self._replay_left = 0
        self.ended = False          # an end state (aborted or error) was set
        self.crashed = False        # Monkey reported a crash or an ANR
        self.failed_reopens = 0
        self.open_depth = None      # task depth at the first front read after an open; None until then
        self.empty_cuts = 0         # cut bursts in a row that landed no input
        self.last_failure = ""
        self.undo = None            # (stressor table entry, its result record) of the last stressor that has an undo
        self.notes = []
        self.aimed = None           # the burst being made step by step (`"aim": "elements"`), else None
        self.replay_aims = bool(self.replay) and recipes.aim(self.recipe) == "elements"  # a replay of an aimed test reads the tree too
        self.dump_cut = None        # the cut text when the front moved to another app or a screen not tapped while a tree was read
        self.depth_after = None     # the task depth read after the dump of this step, else None (G8: the newer read counts)
        self.flow = flow.Flow()     # the screens reached in this test (D07)
        self.last_screen = None     # the activity of the last front read; None after an open (a reopen is no move)
        self.last_by, self.last_via = "none", []   # how the last step sent moved the screen: tap|back|other|none, labels tapped
        self.step_via = []          # labels of the targets the step being built taps
        self.burst_n = 0
        self.follow = None          # (depth, stepsPerScreen) when this stay test follows the screens its taps open (D01, D03)
        self.visit = ["", 0]        # the followed screen of this visit (full class name) and the steps sent on it
        self.on_followed = False    # the step being built goes to a followed screen, not the tested one
        self.follow_entry = {}      # the catalogue entry of that screen (D06), else {}
        self.after_front = None     # the front read after the dump of this step, else None
        self.followed_move = None   # (from, to) of the last move into a followed screen
        self.leaving = False        # the front read being fed to the flow is a followed screen that is left without a tap
        self.leave_reason = None    # why the dump of a followed screen sends no step (D05), else None
        self.moved_reason = None    # the leave reason the read after the dump found (the screen is no longer captured), else None
        self.learned = set()        # labels of tapped elements that took the front off the tested screen: not aimed at again in this test (F4)
        self.trees = {}             # full class name -> the kept first tree of that screen, relative to the test folder (D12)

    # -- the test -------------------------------------------------------------------------------

    def run(self):
        try:
            self.folder = self.session.runlog.test_folder(self.id)
            self._hook("test_started", self.test, self.folder)
            self._emit("test-started", test=self.id, screen=self.entry.get("id"), recipe=self.recipe.get("name"),
                       bursts=self._planned_bursts())
            if self._start():
                self._bursts()
        except DeviceTimeout as error:  # FR-K3: a command that timed out is a Strata error on this test
            self._fail(f"The device did not answer: {error}")
        except Exception as error:  # FR-K3: a failure inside Strata ends this test only
            self._fail(f"{type(error).__name__}: {error}")
        self._finish()
        return self.result

    def _planned_bursts(self):
        if self.replay:
            return len(self.replay.get("bursts") or [])
        return -(-self.planned // self.burst_size)

    def _start(self):
        opened, why = self._open()
        if opened is None:
            return self._end("aborted", why)
        self.result["screen"]["confirmed"] = opened.state
        if ready.on_login_screen(opened.activity, self.session.profile):
            return self._end("aborted", "logged out", "logged-out")
        if opened.state == "not-opened":
            return self._end("aborted", opened.reason)
        self.meter = measure.Meter(self.device, self.package)
        self.pids = self._app_pids()
        self.meter.start_test(self.pids)  # resets the launch times, so the launch is recorded after it
        self.meter.record_launch_ms(opened.launch_ms)
        guard = Guard(self.device, sleep=self.session.sleep)
        guard.baseline()
        mode = self.recipe.get("stay")
        if mode not in ("stay", "roam"):
            mode = "roam" if (self.entry.get("open") or {}).get("kind", "app") == "app" else "stay"
        self.boundary = Boundary(self.device, self.journal, self.session.profile, self.package, self.session.policy,
                                 self.entry, mode == "stay", guard)
        if not self.replay:
            self._read_area()
        if mode == "stay" and not self.replay and recipes.aim(self.recipe) == "elements":
            self.follow = recipes.follow(self.recipe)  # D01: a roam test, a recipe without `follow` and a replay do not follow
        return True

    def _open(self):
        s = self.session
        self.open_depth = None  # the first front read after each open (start, reopen, recovery) records it (G8)
        self.last_screen = self.followed_move = None  # a reopen is not a move
        try:
            opened = screens.open_screen(self.device, self.entry, self.package, s.profile, s.app, self.journal,
                                         s.policy, s.clock, s.sleep)
        except DeviceTimeout as error:
            return None, f"The device did not answer while opening the screen: {error}"
        self._hook("opened", self.id, opened)  # start, reopen and recovery alike
        return opened, ""

    def _read_area(self):
        self.area, note = events.read_area(self.device, self.session.facts)
        if note and note not in self.notes:
            self.notes.append(note)

    def _app_pids(self):
        try:
            return measure.app_pids(self.device, self.package)
        except Exception:
            return []

    # -- the burst loop -------------------------------------------------------------------------

    def _bursts(self):
        session = self.session
        recorded = list(self.replay.get("bursts") or []) if self.replay else []
        index = 0
        n = 0
        while not self.ended:
            if self.replay:
                if index >= len(recorded):
                    break
                entry = recorded[index]
                n = _whole(entry.get("n"), index + 1)
                index += 1
                self._replay_left = len(recorded) - index
            else:
                if self.sent >= self.planned:
                    break
                n, entry = n + 1, None
            if self._halt():
                break
            burst = self._burst(n, entry)
            extra = {"cut": burst["cut"]} if "cut" in burst else {}
            self._emit("burst", test=self.id, burst=n, events=burst["events"], rssMb=burst["rssMb"], seed=burst["seed"],
                       eventsFile=burst["eventsFile"], injected=burst["injected"], **extra)
            if self.ended:
                break
            if self.replay and self.replay.get("untilFirst") and (burst["findings"] or burst["stoppedBy"]):
                self.result["reason"] = "replay stopped at the first finding"
                break
            if (index < len(recorded)) if self.replay else (self.sent < self.planned):
                if self._halt():  # a stop request or the time limit comes before the next stressor, not after it
                    break
                self._stress(n)

    def _halt(self):
        """True when the test must not go on: the time limit is met (the test ends as run) or a stop was asked."""
        if self.limit is not None and self.session.clock() - self.started >= self.limit:
            self.result["reason"] = "time limit reached"
            return True
        if self.session.stop():
            self._end("aborted", "stopped on request", "stopped")
            return True
        return False

    def _burst(self, n, entry):
        """Steps 1 to 6 of one burst; sets `ended` when the test cannot go on."""
        script, seed, count = self._script(n, entry)
        self.burst_n = n
        relative = f"bursts/b{n:03d}.mks"
        burst = {"n": n, "seed": seed, "events": count, "eventsFile": relative, "injected": 0, "stoppedBy": None,
                 "rssMb": None, "stressor": None, "findings": [], "recovery": False, "reopened": False,
                 "back": False, "escaped": [], "steps": [], "stepsOn": []}
        self.result["bursts"].append(burst)
        if self.follow and self.aimed is not None:
            burst["follow"] = {"steps": 0, "backs": 0, "left": {}}
        if self.aimed is not None or self.replay_aims:
            burst["aim"] = {"dumps": 0, "failed": 0, "targets": 0, "skipped": 0, "leftOut": 0, "outside": 0, "inner": 0, "learned": 0}
        (self.folder / relative).write_bytes(script.encode("utf-8"))  # on disk before it is sent (FR-I1); an aimed burst grows step by step
        answer = self._hook("burst_started", self.id, n)
        if isinstance(answer, dict) and answer.get("abort"):  # the observer cannot watch this test: no input is sent
            self._end("aborted", str(answer["abort"]), answer.get("signal"))
            return burst
        self._leave_blocked()  # after `burst_started`: the watcher is judging before the front is read, and Back is input
        if self.ended:
            return burst
        sent = self._steps(n, script, burst)
        if sent is None:  # the test ended inside the steps (a failure of Monkey or of the device)
            return burst
        reached, landed, run, cut, stopped_by = sent
        if cut:
            burst["cut"] = cut
            self.last_screen = self.followed_move = None  # the boundary leaves the cut screen (Back or reopen): that return is no move
        burst["stoppedBy"] = stopped_by
        self.crashed = self.crashed or stopped_by is not None
        self.empty_cuts = self.empty_cuts + 1 if cut and landed == 0 else 0
        self.sent += reached
        self.pids = self._measure(reached, burst)
        self._hook("measured", self.id, n, list(self.pids))
        triggers = self._hooks(n, burst, run)
        if self.ended:
            return burst
        if triggers and not self._recover(n, burst, "; ".join(triggers)):
            return burst
        if self.ended:
            return burst
        if self.empty_cuts >= MAX_EMPTY_CUTS:  # Back from the blocked screen did not help: no endless loop
            self._end("aborted", f"{cut} {MAX_EMPTY_CUTS} times before any input landed")
            return burst
        self._check(n, burst)
        if not self.ended:
            self._undo_last()
        return burst

    def _steps(self, n, script, burst):
        """Send the burst step by step: the front is read before each step, never while Monkey runs.

        Returns `(events spent, events begun, last run, cut text or None, stoppedBy)`, or None when the test ended here. Fail closed:
        a front that cannot be read, another app, a blocked screen or (in a stay test) another screen sends no step.
        """
        reached, landed, cut, stopped_by, last, closed = 0, 0, None, None, None, False
        carry = []  # markers of a step that sent nothing: they go with the next step that is sent
        aimed = self.aimed
        steps = iter(events.split_steps(script)) if aimed is None else None
        pending, backs = None, 0  # an aimed plan kept while a followed screen is left; leaving Backs in a row (D04)
        changed = 0  # dumps in a row whose screen was not the one in front when the step began (bounded like the Backs)
        while True:
            plan = None
            if aimed is None:
                step = next(steps, None)
                if step is None:
                    break
            else:
                plan, pending = pending or aimed.plan(), None
                if not plan:
                    break
            seen = self._hook("burst_cut_seen", self.id)  # the observer stopped Monkey itself: no further step
            if isinstance(seen, str) and seen:
                cut = seen
                self._cut_move(cut)
                break
            front = self._front_task()
            cut = self._why_not(front)
            verdict = self._follow_verdict(front, cut) if aimed is not None else None
            self.on_followed = verdict is not None
            if not verdict:
                self.visit = ["", 0]  # the tested screen, a cut or a reopen ends the visit
            self.leaving = bool(verdict and verdict[0] == "leave")
            self._front_seen(front, None if verdict else cut)
            if cut and not verdict and cut.startswith(TESTED_CUT) and self.last_by == "tap":
                self.learned.update(self.last_via)  # F4: what this tap opened is above the tested screen; never aimed at again here
            if verdict and verdict[0] == "leave":
                backs, cut = self._leave_followed(front, verdict[1], burst, backs)
                if cut:
                    break
                pending = plan
                continue
            if cut and not verdict:
                break
            cut = None  # a followed screen to tap is no cut
            self.dump_cut = self.depth_after = self.leave_reason = self.after_front = self.moved_reason = None
            if self.open_depth is None:
                self.open_depth = front[2]  # the read that passed `_why_not` is the record; no extra device call
            left = 0
            self.step_via = []
            if plan is not None:  # the dump comes after the front read and before this step is put on the device (D4)
                step, left, cut = self._aim(aimed, plan, front, burst)
                if cut:  # nothing of this step is sent or written
                    break
                if self.leave_reason:  # the dump shows a skip word or cannot be read: no step is sent here (D05)
                    after = self.after_front
                    if after is None and self.depth_after is None:  # the dump failed before any read: read the front once now
                        after = self.after_front = self._front_task()
                        self.depth_after = after[2] if after and after[0] else 0
                    if after is None:
                        cut = "front not readable: no input sent"
                        break
                    if after[:2] != front[:2] or not self._back_allowed(after[2]) \
                            or (flow.level(after[2], self.open_depth) or 0) < 1:
                        changed += 1
                        if changed > self.follow[0] + 1:
                            cut = f"front kept changing while {flow.simple(front[1])} was read: no input sent"
                            break
                        pending = plan  # the screen is not the one dumped: the next front read decides, no Back now
                        continue
                    if backs == 0 and self.visit[1] == 0 and self.followed_move \
                            and flow.full(self.followed_move[1]) == flow.full(front[1]):
                        self.flow.relabel(self.followed_move, "followed", "left")  # the dump decided: the way in was a left screen
                        self.followed_move = None
                    backs, cut = self._leave_followed(front, self.leave_reason, burst, backs)
                    if cut:
                        break
                    changed = 0  # a Back was sent: the next changes count from zero
                    pending = plan
                    continue
            elif self.replay_aims and _tap_lines(step):  # a recorded tap is looked at against a fresh tree; the file stays as it is
                step, left, cut = self._aim_replay(step, front, burst)
                if cut:
                    break
            depth = front[2] if self.depth_after is None else self.depth_after  # the newer read, when the dump moved the front
            sent, skipped = step, left
            if events.ends_with_back(step) and not self._back_allowed(depth):  # Back could leave the app; the file on disk is unchanged
                sent, skipped = events.drop_last_back(step), skipped + 1
                burst["backSkipped"] = burst.get("backSkipped", 0) + 1
            if carry:
                sent = events.HEADER + "".join(f"{line}\n" for line in carry + events._script_lines(sent))
                carry = []
            count = events.count_events(sent)
            burst["steps"].append(count)  # what each step was given (0: only a left-out Back); a replay is compared with it (D6)
            burst["stepsOn"].append(flow.simple(front[1]))  # parallel to `steps`: the screen each step was sent on
            if count == 0:
                carry = events._script_lines(sent)
                reached += skipped  # a left-out Back still spends its place, so the budget moves on
                continue
            self.flow.sent(front[1], count)
            self._sent_by(sent)
            backs = changed = 0
            if self.on_followed:
                self.visit[1] += 1
                burst["follow"]["steps"] += 1
            change = monkey.put_script(self.device, self.journal, sent)
            cost = sum(events._cost(line) for line in events._script_lines(sent))  # Monkey's event count: drags are many
            run = monkey.run(self.device, self.package, self.throttle, max(cost, count), script=change)
            last = run
            burst["injected"] += run.injected
            seen = self._hook("burst_cut_seen", self.id)
            cut = seen if isinstance(seen, str) and seen else None
            if cut:
                self._cut_move(cut)
            begun = events.position(sent, run.injected)
            if not cut and not closed and (run.error or not run.finished or begun == 0):  # a stopped Monkey ends like a failed one
                final, closed = self._hook("burst_cut", self.id, n), True  # ask the observer for good (it ends the watcher)
                cut = final if isinstance(final, str) and final else None
                if cut:
                    self._cut_move(cut)
            stopped_by = ({**run.crash, "kind": "crash"} if run.crash else {**run.anr, "kind": "anr"} if run.anr else None)
            if cut and run.error and not str(run.error).startswith(EXPECTED_AFTER_CUT):  # anything else is not lost
                burst["cutError"] = redact.redact(str(run.error), self.session.profile.get("redact_patterns") or ())[:200]
            if run.error and not cut:
                return self._steps_failed(n, run.error, closed)
            if not run.finished and stopped_by is None and not cut:  # Monkey quit by itself with no crash and no ANR (FR-K3)
                return self._steps_failed(n, f"Monkey did not finish: {run.tail}", closed)
            if count > 0 and begun == 0 and stopped_by is None and not cut:  # the loop would send the same events for ever
                return self._steps_failed(n, f"Monkey made no progress: {run.injected} events injected, none of the {count} listed begun", closed)
            reached += begun
            landed += begun
            if stopped_by is None and not cut:
                reached += skipped  # only when the step ran through: a cut step with nothing landed moves nothing
            if stopped_by is not None or cut:
                break
        if not cut and stopped_by is None and burst.get("follow") is not None:
            cut = self._leave_at_end(burst)  # D04: the boundary measures on the tested screen, not on a followed one
        final = None
        if not closed:
            final = self._hook("burst_cut", self.id, n)  # ends the watcher; the observer's own cut wins
            final = final if isinstance(final, str) and final else None
            if final:
                self._cut_move(final)
        return reached, landed, last or monkey.MonkeyResult(0, True, None, None, None, ""), final or cut, stopped_by

    def _aim(self, aimed, plan, front, burst):
        """The next aimed step `(text, taps left out, cut)`: one UI dump when the step holds a tap, then the step is
        appended to the burst file (on disk before it is sent, FR-I1). A cut (the observer, or a front that moved
        while the dump was read) gives no step: nothing is built, counted or written."""
        targets = self._targets(front, burst["aim"]) if events.holds_tap(plan) or self.on_followed else None  # a followed screen is always looked at
        cut = self._cut_after_dump()
        if cut:
            return None, 0, cut
        if self.leave_reason:  # nothing of this step is built, counted or written
            return None, 0, None
        step, left = aimed.build(plan, targets)
        self.step_via = self._via(step, targets)
        burst["aim"]["leftOut"] += left
        (self.folder / burst["eventsFile"]).write_bytes(aimed.text.encode("utf-8"))
        return step, left, None

    def _cut_after_dump(self):
        """The cut text after a look at the screen, or None: the front moved to another app or a screen that is not
        tapped, or the observer stopped Monkey while the tree was read."""
        if self.dump_cut:
            return self.dump_cut
        seen = self._hook("burst_cut_seen", self.id)
        return seen if isinstance(seen, str) and seen else None

    def _aim_replay(self, step, front, burst):
        """`(step, taps left out, cut)` for a recorded step that holds taps: one fresh tree, then each recorded Tap or
        PressAndHold that lands on the skip list (or that cannot be checked: no tree) is left out of what is sent (G6, D5).
        The recorded file is not touched. A cut gives nothing to send."""
        counts = burst["aim"]
        items = self._tree(front, counts)
        cut = self._cut_after_dump()
        if cut:
            return step, 0, cut
        blocked = self.entry.get("blocked") or {}
        texts, ids = blocked.get("texts") or (), blocked.get("ids") or ()
        kept, left = [], 0
        for line in events._script_lines(step):
            point = _tap_point(line)
            if point and (not items or point == (-1, -1) or elements.lands_on_skip(items, point[0], point[1], texts, ids)):
                left += 1
                continue
            kept.append(line)
        counts["leftOut"] += left
        return events.HEADER + "".join(f"{line}\n" for line in kept), left, None

    def _tree(self, front, counts):
        """The elements of one journaled dump of the screen in front, or `[]` (a note, once) when the screen is not
        captured (FR-S12), the tree cannot be read or the screen moved while it was read: taps are then left out, never
        aimed at random points (G5)."""
        activity = front[1]
        entry = self.follow_entry if self.on_followed else self.entry
        if entry.get("noCapture") or not self.session.policy.may_take(activity, entry.get("id")):
            return self._aim_note(f"Taps on {activity} were left out: its screen is not captured, so no UI tree was read to aim them.")
        counts["dumps"] += 1
        self._note(AIM_COST_NOTE)
        try:
            text = screens._read_dump(self.device, self.journal)
            items = elements.parse(text)
        except Exception as error:  # a dump that fails costs the taps of this step, not the test
            items, problem = [], f"{type(error).__name__}: {error}"
        else:
            problem = "no elements in the answer"
        if items:
            moved = self._moved(front)  # the front is read again, as `screens.check_marker` does: the dump must belong to this screen
            if moved:
                counts["failed"] += 1
                return self._aim_note(moved)
            self._keep_tree(activity, text)
        if not items:
            counts["failed"] += 1
            return self._aim_note(f"The UI tree could not be read before a step ({problem}); its taps were left out.")
        return items

    def _keep_tree(self, activity, text):
        """D12: the first tree of each screen in this test, redacted, owner-only, named `screens/<SimpleName>.ui.xml`
        (relative to the test folder). Best effort: a file that cannot be written is no failure."""
        key = flow.full(activity)
        if not key or key in self.trees or self.folder is None:
            return
        base = re.sub(r"[^A-Za-z0-9_$-]", "_", flow.simple(key)) or "screen"
        if base.split(".")[0].upper() in WINDOWS_RESERVED:
            base = f"{base}_"  # CON, NUL, COM1 ... cannot be file names on Windows
        taken = {value.lower() for value in self.trees.values()}  # file systems may ignore case
        try:
            make_private_folder(str(self.folder / "screens"))
            taken |= {f"screens/{name}".lower() for name in os.listdir(str(self.folder / "screens"))}
            patterns = tuple(self.session.profile.get("redact_patterns") or ())
            data = redact.redact(text or "", patterns).encode("utf-8")
            number = 1
            while True:
                name = base if number == 1 else f"{base}-{number}"
                relative = f"screens/{name}.ui.xml"
                number += 1
                if relative.lower() in taken:
                    continue
                try:
                    descriptor = os.open(str(self.folder / relative),
                                         os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
                except FileExistsError:
                    continue  # never overwrite or follow what is already there
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(data)
                break
        except Exception:
            return
        self.trees[key] = relative
        self.flow.tree(activity, relative)

    def _targets(self, front, counts):
        """The elements a tap may go to on the screen in front, from one journaled dump; `[]` when there is no tree."""
        items = self._tree(front, counts)
        if not items:
            if self.on_followed:
                self.leave_reason = self.moved_reason or "money"  # a followed screen that cannot be read is not tapped (fail closed)
            return []
        activity = front[1]
        texts, ids = self._blocked()
        if self.on_followed and (elements.withheld_count(items, self.area, texts, ids) > 0):
            self.leave_reason = "money"  # D05: a skip word or blocked id on a followed screen: no tap is sent there
            return []
        found = elements.targets(items, self.area, texts, ids)
        if self.learned:
            patterns = tuple(self.session.profile.get("redact_patterns") or ())
            kept = [item for item in found if flow.label(item, patterns) not in self.learned]
            counts["learned"] = counts.get("learned", 0) + len(found) - len(kept)
            found = kept
        counts["targets"] += len(found)
        counts["skipped"] += elements.withheld_count(items, self.area, texts, ids)  # inner points are copies, not clickable in the dump
        counts["outside"] += elements.outside_count(items, self.area)
        counts["inner"] += sum(1 for item in found if item.inner)
        if not found:
            return self._aim_note(f"No element on {activity} may be tapped (none, or all on the skip list); its taps were left out.")
        return found

    def _moved(self, front):
        """A fixed note when the dump may not be used and only the taps are left out, else "" when it still belongs to
        the screen checked before the step. A front that is another app or that `_why_not` cuts sets `self.dump_cut`
        (the burst stops, as after the check before a step)."""
        try:
            now = screens.front_task(self.device)  # the same read as the check before a step
        except DeviceTimeout:
            now = None
        self.after_front = now if now and now[0] else None
        self.depth_after = now[2] if now and now[0] else 0  # an unreadable depth sends no Back (fail closed)
        if not now or not now[0]:
            return "The front could not be read after a UI tree was read; the taps of that step were left out."
        cut = self._why_not(now)
        if cut and self.on_followed and cut.startswith(TESTED_CUT) and now[:2] == front[:2] \
                and (flow.level(now[2], self.open_depth) or 0) >= 1:
            cut = None  # the followed screen is still the one in front
        self._front_seen(now, cut, "none")  # found by the read after the dump: no step is known to have caused it
        if cut:
            self.dump_cut = cut
            return "While a UI tree was read, another app or a screen that is not tapped came to the front; the burst was cut."
        if now[:2] != front[:2]:
            return "The screen changed while a UI tree was read; the taps of that step were left out."
        entry = self.follow_entry if self.on_followed else self.entry
        if not self.session.policy.may_take(now[1], entry.get("id")):  # defence in depth: the same screen cannot start to be withheld
            self.moved_reason = "noCapture"
            return "The screen in front is not captured after a UI tree was read; the taps of that step were left out."
        return ""

    # -- following (D01 to D06) -----------------------------------------------------------------

    def _blocked(self):
        """Blocked texts and ids for the taps of this step: the tested entry's, plus the followed screen's own (D06)."""
        texts, ids = [], []
        for entry in (self.entry, self.follow_entry if self.on_followed else {}):
            blocked = entry.get("blocked") or {}
            texts += list(blocked.get("texts") or ())
            ids += list(blocked.get("ids") or ())
        return texts, ids

    def _follow_verdict(self, front, cut):
        """`("tap", None)`, `("leave", reason)` or None (keep the cut). Only the cut `input left the tested screen` of a test
        that follows can be followed, and only a screen above the tested one that Back may leave (fail closed: an unreadable
        depth, no recorded `open_depth` or a Back that is not allowed keep today's cut)."""
        self.follow_entry = {}
        if not self.follow or not cut or not cut.startswith(TESTED_CUT) or not front or not front[1]:
            return None
        level = flow.level(front[2], self.open_depth)
        if level is None or level < 1 or not self._back_allowed(front[2]):
            return None
        key = flow.full(front[1])
        if self.visit[0] != key:
            self.visit = [key, 0]  # a new visit
        depth, per_screen = self.follow
        self.follow_entry = flow.entry_for(self.session.catalogue, front[1]) or {}
        if level > depth:
            return "leave", "depth"
        if self.visit[1] >= per_screen:
            return "leave", "budget"
        if self.follow_entry.get("noCapture") or not self.session.policy.may_take(front[1], self.follow_entry.get("id")):
            return "leave", "noCapture"
        if flow.money_name(front[1]):
            return "leave", "money"
        return "tap", None

    def _leave_followed(self, front, reason, burst, backs):
        """Send Back from a followed screen: `(Backs in a row, cut or None)`. At most `depth + 1` in a row (D04); the
        reason is counted once per leave. The caller reads the front again before anything else."""
        activity = front[1]
        if backs >= self.follow[0] + 1:
            return backs, f"follow could not leave {activity}"
        if backs == 0:
            left = burst["follow"]["left"]
            left[reason] = left.get(reason, 0) + 1
            self.flow.left(activity, reason)
        try:
            self.device.shell(BACK_COMMAND)
        except DeviceTimeout:
            return backs, f"follow could not leave {activity}"
        self.last_by, self.last_via = "back", []
        burst["follow"]["backs"] += 1
        self.session.sleep(BACK_SETTLE)
        return backs + 1, None

    def _leave_at_end(self, burst):
        """The end of a burst: a followed screen in front is left by Back so the boundary measures on the tested one (D04).
        Returns a cut text when it could not be left, else None."""
        backs = 0
        self.on_followed = False
        while True:
            front = self._front_task()
            if front is None:
                return None
            cut = self._why_not(front)
            verdict = self._follow_verdict(front, cut)
            self.leaving = bool(verdict)
            self._front_seen(front, None if verdict else cut)
            if not verdict:
                return None  # the tested screen, or a cut the boundary handles as it always did
            seen = self._hook("burst_cut_seen", self.id)
            if isinstance(seen, str) and seen:
                return seen
            backs, cut = self._leave_followed(front, "end", burst, backs)
            if cut:
                return cut

    # -- the flow (D07, D08) --------------------------------------------------------------------

    def _outcome(self, activity, cut):
        if cut:
            if cut.startswith("input left the app"):
                return "other-app"
            if cut.startswith("login screen"):
                return "login"
            if cut.startswith("blocked screen"):
                return "blocked"
            return "cut"
        if self.boundary is not None and not self.boundary.stay:
            return "roam"
        if self.leaving:
            return "left"
        if self._is_tested(activity):
            return "tested"
        if not self.entry.get("expectedActivity"):
            return "roam"  # a stay test that names no screen: 4b decides what following is
        return "followed"

    def _is_tested(self, activity):
        return bool(self.entry.get("expectedActivity")) and self.boundary is not None and self.boundary._expected(activity)

    def _front_seen(self, front, cut, by=None):
        """Feed the flow from a front read: a change of activity since the last read is a move."""
        if not front or not front[1]:
            return
        package, activity, depth = front
        level = flow.level(depth, self.open_depth if self.open_depth is not None else (None if cut else depth))
        if self.last_screen is not None and flow.full(self.last_screen) != flow.full(activity):
            self._move(self.last_screen, activity, level, self._outcome(activity, cut), by)
        if package == self.package:
            self.flow.seen(activity, level, self.entry.get("id") if self._is_tested(activity) else None)
        self.last_screen = activity

    def _cut_move(self, cut):
        """A cut `blocked screen <activity> opened` (the log watcher) is a move to that activity."""
        found = BLOCKED_OPENED.match(cut or "")
        if found and self.last_screen is not None and flow.full(self.last_screen) != flow.full(found.group(1)):
            self._move(self.last_screen, found.group(1), None, "blocked")
            self.last_screen = found.group(1)

    def _move(self, frm, to, level, outcome, by=None):
        by = by or self.last_by
        via = self.last_via if by == self.last_by else []
        self.flow.move(frm, to, level, outcome, by, via)
        if outcome == "followed":
            self.followed_move = (frm, to)
        self._emit("screen", test=self.id, burst=self.burst_n, **{"from": flow.simple(frm)}, to=flow.simple(to),
                   level=level, outcome=outcome, by=by, via=list(via))

    def _sent_by(self, sent):
        """How the step just sent can move the screen, and the labels it tapped (aimed steps only)."""
        lines = events._script_lines(sent)
        if events.ends_with_back(sent):
            self.last_by, self.last_via = "back", []
        elif any(_tap_point(line) for line in lines):
            self.last_by, self.last_via = "tap", list(self.step_via)
        else:
            self.last_by, self.last_via = "other", []

    def _via(self, step, targets):
        """Labels of the targets whose centres the step taps: redacted, at most 40 characters, at most 5."""
        patterns = tuple(self.session.profile.get("redact_patterns") or ())
        by_centre = {element.centre: element for element in targets or ()}
        found = []
        for line in events._script_lines(step):
            point = _tap_point(line)
            if point in by_centre:
                text = flow.label(by_centre[point], patterns)
                if text not in found and len(found) < flow.VIA_MAX:
                    found.append(text)
        return found

    def _note(self, note):
        if note not in self.notes:
            self.notes.append(note)

    def _aim_note(self, note):
        self._note(note)
        return []

    def _back_allowed(self, depth):
        """G2, G8: a roam test sends Back with two screens or more in the task; a stay test only above the depth the
        screen was opened at and with two screens or more (fail closed: no record, or an unreadable depth, no Back)."""
        if self.boundary is not None and self.boundary.stay:
            return self.open_depth is not None and depth >= 2 and depth > self.open_depth  # a read of 0 (no Hist lines) never permits Back
        return depth >= 2

    def _steps_failed(self, n, detail, closed):
        if not closed:
            self._hook("burst_cut", self.id, n)  # the watcher ends with the burst, as it does after a run that ended it
        self._fail(detail)
        return None

    def _front_task(self):
        """`(package, activity, depth)` in front, or None (a note, once) when it could not be read."""
        try:
            found = screens.front_task(self.device)
            problem = None if found[0] else "no activity in the answer"
        except DeviceTimeout as error:
            found, problem = None, str(error)
        if problem is None:
            return found
        note = f"The front activity before a step could not be read ({problem}); no input was sent for it."
        if note not in self.notes:
            self.notes.append(note)
        return None

    def _why_not(self, front):
        """The cut text when the step must not be sent, or None."""
        if front is None:
            return "front not readable: no input sent"
        package, activity, _ = front
        if package != self.package:
            return f"input left the app: {package}/{activity} came to the front"
        if ready.on_login_screen(activity, self.session.profile):
            return f"login screen {activity} is in front"
        if _listed(self.session.profile.get("blocked_screens"), activity):
            return f"blocked screen {activity} is in front"
        if self.boundary is not None and self.boundary.stay and self.entry.get("expectedActivity") \
                and not self.boundary._expected(activity):
            return f"input left the tested screen: {activity} is in front"
        return None

    def _front_before_burst(self):
        """`(package, activity)` in front, or None (a note, once) when it could not be read: the blocked-screen
        check before the burst is then skipped (the step loop reads the front again before each step and sends nothing
        when it cannot be read)."""
        try:
            found = screens._front(self.device)
            problem = None if found[0] else "no activity in the answer"
        except DeviceTimeout as error:
            found, problem = None, str(error)
        if problem is None:
            return found
        note = f"The front activity before a burst could not be read ({problem})."
        if note not in self.notes:
            self.notes.append(note)
        return None

    def _leave_blocked(self):
        """FR-S9: a blocked screen in front when Monkey is about to start is left first (Back, then a reopen), or the
        test ends before Monkey runs. One read of the front at a burst boundary, only with `blocked_screens`; no loop.
        It runs after `burst_started`, so an abort of that hook sends no Back and reads no front."""
        blocked = self.session.profile.get("blocked_screens")
        if not blocked or self.boundary is None:
            return
        found = self._front_before_burst()
        if found is None or found[0] != self.package or not _listed(blocked, found[1]):
            return
        front = found[1]
        result = {"reopen": False, "back": False, "notes": []}
        self.boundary._leave(result)
        for note in result["notes"] + [f"blocked screen {front} was in front before a burst: Back"]:
            if note not in self.notes:
                self.notes.append(note)
        if not result["reopen"]:
            return
        self._reopen()
        if self.ended:
            return
        found = self._front_before_burst()
        if found is not None and found[0] == self.package and _listed(blocked, found[1]):
            self._end("aborted", f"blocked screen {found[1]} in front before a burst, after Back and a reopen")

    def _script(self, n, entry):
        """`(text, seed, number of events)` of burst `n`: generated, or the recorded file's bytes unchanged.
        An aimed burst starts as the header alone and `self.aimed` makes the rest (a replay always reads the file)."""
        self.aimed = None
        if entry is not None:
            base = Path(self.replay.get("folder") or self.folder)
            path = Path(entry["eventsFile"])
            path = path if path.is_absolute() else base / path
            text = path.read_bytes().decode("utf-8")
            seed = entry["seed"] if isinstance(entry.get("seed"), int) and not isinstance(entry.get("seed"), bool) else None
            return text, seed, events.count_events(text)
        seed = events.burst_seed(self.test["seed"], n)
        count = min(self.burst_size, self.planned - self.sent)
        if recipes.aim(self.recipe) == "elements":  # made step by step, each after its own look at the screen
            self.aimed = events.AimedBurst(seed, self.recipe, self.area, count, f"{self.id}b{n}")
            return events.HEADER, seed, count
        return events.make_burst(seed, self.recipe, self.area, count, f"{self.id}b{n}"), seed, count

    def _last_burst(self):
        """True at the boundary after the last planned burst: the one place the end PSS is read (once, NFR-3)."""
        if self.limit is not None and self.session.clock() - self.started >= self.limit:
            return True  # the time limit ends the test after this boundary (`_halt`)
        if self.replay:
            return self._replay_left <= 0
        return self.sent >= self.planned

    def _measure(self, reached, burst):
        """The one reading of this boundary, before anything that could kill the process; the pids for the next one."""
        burst["rssMb"] = self.meter.boundary(self.pids, reached, pss=self._last_burst())["rssMb"]
        return self.meter.pids

    def _hooks(self, n, burst, run):
        """What Monkey and the detectors found: findings, a backend change, and the reasons to recover (FR-K1)."""
        triggers = []
        if run.crash:
            triggers.append(f"Monkey: crash of {run.crash['process']}: {run.crash['shortMsg']}")
        if run.anr:
            triggers.append(f"Monkey: ANR in {run.anr['process']}: {run.anr['reason']}")
        backend = None
        for found in self._hook("boundary", self.id, n) or []:
            if not isinstance(found, dict):
                continue
            kind = found.get("kind")
            if kind == "backend":
                backend = backend or found
                continue
            burst["findings"].append(found)
            self.result["findings"].append(found)
            if kind in RECOVERY_KINDS:
                triggers.append(f"{kind} found in the log")
        if backend is not None:
            self._end("aborted", f"{BACKEND_CHANGED}: {backend.get('host') or 'unknown host'}", "backend")
        return triggers

    # -- recovery and reopen --------------------------------------------------------------------

    def _recover(self, n, burst, detail):
        """FR-K1: force-stop, put the device back, reopen the screen. False when the test cannot go on."""
        if len(self.result["recoveries"]) >= MAX_RECOVERIES:
            self.device.shell(f"am force-stop {self.package}")  # no dialog of the last crash is left on the screen
            return self._end("aborted", f"The app failed again after {MAX_RECOVERIES} recoveries ({detail}); the test ends.")
        self.device.shell(f"am force-stop {self.package}")
        try:
            problems = self.journal.restore()
        except Exception as error:
            problems = [f"restore failed: {type(error).__name__}: {error}"]
        if problems:
            detail += "; not put back: " + ", ".join(getattr(p, "key", str(p)) for p in problems)
        self.undo = None  # the restore turned the radios back on
        self.result["recoveries"].append({"burst": n, "detail": detail})
        burst["recovery"] = True
        self._emit("recovery", test=self.id, burst=n, detail=detail)
        ready.keep_screen_on(self.journal)
        self.boundary.rebaseline()  # the restore moved settings the guard had in its baseline
        if not self.replay:
            self._read_area()
        self._reopen()
        return not self.ended

    def _reopen(self):
        """Open the screen again; True when it opened. Three failures in a row end the test (FR-K2)."""
        self.result["reopens"] += 1
        opened, why = self._open()
        if opened is not None:
            self.meter.record_launch_ms(opened.launch_ms)
            if ready.on_login_screen(opened.activity, self.session.profile):
                return self._end("aborted", "logged out", "logged-out")
            why = opened.reason
        self._more_pids()
        if opened is not None and opened.state != "not-opened":
            self.failed_reopens = 0
            return True
        self.failed_reopens += 1
        self.last_failure = why
        if self.failed_reopens >= MAX_FAILED_REOPENS:
            self._end("aborted", f"The screen did not reopen {MAX_FAILED_REOPENS} times in a row: {why}")
        return False

    def _more_pids(self):
        """A process came up: the next boundary reads it too (and still the old ones, so a loss is noted)."""
        self.pids = sorted(set(self.pids) | set(self._app_pids()))

    # -- the boundary ---------------------------------------------------------------------------

    def _check(self, n, burst):
        check = self.boundary.check(n)
        burst["back"] = check["back"]
        if check["back"]:
            self.last_by, self.last_via = "back", []
        burst["escaped"] = list(check["escapes"])
        for escape in check["escapes"]:
            finding = {"kind": "input-escaped", "burst": n, **escape}
            burst["findings"].append(finding)
            self.result["findings"].append(finding)
        for note in check["notes"]:
            if note not in self.notes:
                self.notes.append(note)
        if check["signal"] == "locked":
            self._end("aborted", "screen locked", "locked")
        elif check["signal"] == "logged-out":
            self._end("aborted", "logged out", "logged-out")
        elif check["reopen"]:
            burst["reopened"] = True
            self._reopen()
        else:
            self.failed_reopens = 0  # the screen was right at this boundary: the row of failures is broken

    # -- stressors ------------------------------------------------------------------------------

    def _undo_last(self):
        """(6) Take back the last stressor that has an undo; the guard is told, or it would put it back as an escape."""
        if self.undo is None:
            return
        table, record = self.undo
        self.undo = None
        try:
            note = table["undo"](self.session, record["values"])
        except Exception as error:
            note = f"undo failed: {type(error).__name__}: {error}"
        self.boundary.rebaseline()
        if note:
            record["detail"] = f"{record['detail']}; undo: {note}" if record["detail"] else f"undo: {note}"
            self._emit("stressor", test=self.id, burst=record["burst"], name=record["name"], label=record["label"],
                       effect=record["effect"], detail=f"undo: {note}", values=record["values"])

    def _next_stressor(self, n):
        """`(name, values)` to apply after burst `n`, or None."""
        s = self.session
        available = [name for name in s.stressors if name not in s.skipped]
        name = events.stressor_for(self.test["seed"], n + 1, self.recipe, available)
        if name is None:
            return None
        return name, s.stressors[name]["pick"](events.values_rng(self.test["seed"], n + 1), s.facts)

    def _stress(self, n):
        if self.replay:
            chosen = [(item.get("name"), item.get("values")) for item in self.replay.get("stressors") or []
                      if _whole(item.get("burst"), None, 0) == n]
        else:
            found = self._next_stressor(n)
            chosen = [found] if found else []
        for name, values in chosen:
            if self.ended:
                break
            self._apply(n, name, dict(values or {}))

    def _apply(self, n, name, values):
        s = self.session
        table = s.stressors.get(name)
        if table is None or name in s.skipped:
            result = {"name": name, "label": str(name), "values": values, "effect": "no-effect",
                      "detail": "this stressor is not available on this device", "reopen": False, "killed": False}
            table = None
        else:
            try:
                result = table["apply"](s, values)
            except Exception as error:  # apply never raises for a device problem; this is the last wall (FR-K3)
                result = {"name": name, "label": str(name), "values": values, "effect": "failed",
                          "detail": f"{type(error).__name__}: {error}", "reopen": False, "killed": False}
        record = {"order": len(self.result["stressors"]) + 1, "burst": n, **result}
        self.result["stressors"].append(record)
        self.last_by, self.last_via = "other", []
        self.result["bursts"][-1]["stressor"] = {key: result.get(key) for key in ("name", "label", "effect", "detail", "values")}
        self._emit("stressor", test=self.id, burst=n, name=result["name"], label=result["label"], effect=result["effect"],
                   detail=result["detail"], values=result["values"])
        if table is not None and table.get("undo"):
            self.undo = (table, record)
        self.boundary.rebaseline()
        if table is not None and table.get("display") and not self.replay:
            self._read_area()
        if result.get("killed"):
            self._more_pids()
        if result.get("reopen"):
            self._reopen()

    # -- ending ---------------------------------------------------------------------------------

    def _end(self, state, reason, signal=None):
        """Set the end state once; the first one wins. Returns False so callers can `return self._end(...)`."""
        if not self.ended:
            self.ended = True
            self.result["state"], self.result["reason"], self.result["signal"] = state, reason, signal
        return False

    def _fail(self, detail):
        """A failure inside Strata or Monkey: the test ends as `error`, and the log says why (FR-K3)."""
        self._emit("strata-error", test=self.id, detail=detail)
        self._end("error", f"Strata error: {detail}")

    def _finish(self):
        result = self.result
        result["flow"] = self.flow.to_dict()
        result["events"]["sent"] = self.sent
        if self.meter is not None:
            try:
                result["metrics"] = self.meter.summary()
            except Exception as error:
                self._emit("strata-error", test=self.id, detail=f"metrics: {type(error).__name__}: {error}")
        if self.notes:
            result["notes"] = list(self.notes)
        if not self.ended and (result["findings"] or self.crashed):
            result["state"] = "found"
        self._hook("test_ended", result)
        if self.notes:  # also a note that the hook itself caused; a note the hook added to the result stays
            result["notes"] = self.notes + [n for n in result.get("notes", []) if n not in self.notes]
        self._emit("test-ended", test=self.id, state=result["state"], reason=result["reason"])

    # -- plumbing -------------------------------------------------------------------------------

    def _emit(self, kind, **fields):
        try:
            self.session.runlog.emit(kind, **fields)
        except Exception:  # a log that cannot be written never stops a test; the engine notes it at its own writes
            pass

    def _hook(self, name, *args):
        function = getattr(getattr(self.session, "hooks", None), name, None)
        if function is None:
            return None
        try:
            return function(*args)
        except Exception as error:  # a detector or evidence failure costs that part, never the test
            detail = f"hook {name}: {type(error).__name__}: {error}"
            self._emit("strata-error", test=self.id, detail=detail)
            if detail not in self.notes:  # the report shows a detector that was blind
                self.notes.append(detail)
                if "notes" in self.result:
                    self.result["notes"] = list(self.notes)
            if name == "burst_started":  # the watcher failed, perhaps with a stop it already knew: send no input
                return {"abort": HOOK_FAILED, "signal": None}
            return None
