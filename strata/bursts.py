"""One test, burst by burst (FR-I1, I2, I4, I5, K1 to K6, ST0, ST1, F3, F6, M).

`run_test(session, test)` opens the screen, then per burst: sends the event list through Monkey in steps, reads the
measurements once, looks at what Monkey and the detectors found, checks the boundary, undoes the last stressor and applies
the next one. Nothing is read from the device while Monkey runs. A device problem or a failure inside Strata ends only this
test, in exactly one state (FR-K6); the plan goes on (the engine's job).

A step (`_ready`, then `_send`) is at most 20 events. Before each one the screen in front is read: input goes to the tested
screen, or with a recipe that follows to a screen its taps opened, and nowhere else. A `Cut` ends the burst. `strata.aim`
says which elements may be tapped, `strata.flow` records which screens were reached.
"""
from pathlib import Path

from strata import activities, aim, coverage, cuts, events, flow, measure, monkey, ready, recipes, redact, screens
from strata.adb import DeviceError
from strata.boundary import BACK_COMMAND, Boundary
from strata.cuts import Cut
from strata.detectors import SEVERE
from strata.engine import HOOKS, blank_result, settle
from strata.errors import home_as_tilde
from strata.guard import Guard
from strata.observe import BACKEND_CHANGED

MAX_FAILED_REOPENS = 3  # in a row (FR-K2)
MAX_RECOVERIES = 10     # the 11th crash ends the test (FR-K2)
MAX_EMPTY_CUTS = 3      # bursts in a row that Strata cut before any input landed (FR-K2)
HOOK_FAILED = "hook failed: the backend cannot be watched"  # `burst_started` raised: send no input
FRONT_UNREADABLE = "front not readable: no input sent"
BACK_SETTLE = 0.3  # seconds after a leaving Back, before the front is read again


def _whole(value, default, low=1):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value) or value < low:
        return default
    return int(value)


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return value


def run_test(session, test):
    """Run one test and return its result (`engine.blank_result`). `KeyboardInterrupt` is the engine's to handle."""
    return _Test(session, test).run()


class _Step:
    """One step on its way to the device: the screen it was made for, and what a look at that screen changed."""

    def __init__(self, front, entry):
        self.front = front      # (package, activity, depth) read before the step
        self.entry = entry      # the catalogue entry of that screen
        self.followed = False   # it is a screen the taps opened, not the tested one
        self.leave = None       # why a followed screen gets no tap
        self.after = None       # the front read again after the UI tree; (None, None, 0) when that could not be read
        self.text, self.left_out = None, 0  # what is sent, and the places left out of it
        self.pick = None        # the button that `coverage` chose

    @property
    def depth(self):
        """The task depth read last; an unreadable one is 0, which permits no Back."""
        return (self.after or self.front)[2]


class _Sent:
    """What the steps of one burst did."""

    def __init__(self):
        self.spent = 0          # places of the burst used up: what was sent, and what was left out on purpose
        self.taps_out = 0       # of those, the taps that could not be aimed: they were not sent and are not said to be
        self.begun = 0          # events Monkey really began
        self.last = None        # the last `MonkeyResult`
        self.cut = None
        self.stopped_by = None  # the crash or ANR that ended it
        self.closed = False     # the observer's watch of this burst was ended
        self.carry = []         # markers of a step that sent nothing: they go with the next one


class _Test:
    def __init__(self, session, test):
        self.session, self.test = session, test
        self.device, self.journal, self.profile = session.device, session.journal, session.profile or {}
        self.id = test["id"]
        self.recipe = {**recipes.DEFAULTS, **(test.get("recipe") or {})}
        self.entry = test.get("screen") or {}
        self.package = session.app.package
        self.replay = test.get("replay") or None
        self.result = blank_result(test, "passed", None, confirmed="not-opened")
        self.started = session.clock()
        self.limit = _seconds(test.get("maxSeconds"))
        if self.limit is None and _seconds(self.recipe.get("maxMinutes")):
            self.limit = self.recipe["maxMinutes"] * 60
        self.planned = _whole(test.get("events"), _whole(self.recipe["events"], recipes.DEFAULTS["events"], 0), 0)
        self.burst_size = _whole(self.recipe["burst"], recipes.DEFAULTS["burst"])
        self.throttle = _whole(self.recipe["throttleMs"], recipes.DEFAULTS["throttleMs"], 0)
        self.folder = self.meter = self.boundary = self.aim = None
        self.notes = []
        self.pids = []
        self.spent = 0              # of the planned events: sent, or left out on purpose
        self.taps = {"sent": 0, "leftOut": 0}  # of an aimed test
        self._replay_left = 0
        self.ended = False          # an end state (aborted or error) was set
        self.crashed = False        # Monkey reported a crash or an ANR
        self.failed_reopens = 0
        self.empty_cuts = 0         # cut bursts in a row that landed no input
        self.undo = None            # (stressor table entry, its result record) of the last stressor that has an undo
        self.burst_n = 0
        self.aimed = None           # the burst being made step by step (`"aim": "elements"`), else None
        self.replay_aims = bool(self.replay) and aim.is_aimed(self.recipe)  # a replay of an aimed test reads the tree too
        # Where the input is
        self.open_depth = None      # task depth at the first front read after an open; None until then
        self.flow = flow.Flow()     # the screens reached in this test (D07)
        self.last_screen = None     # the activity of the last front read; None after an open (a reopen is no move)
        self.last_by, self.last_via = "none", []   # how the last step sent moved the screen: tap|back|other|none, labels tapped
        self.step_via = []          # labels of the targets the step being built taps
        self.follow = None          # (depth, stepsPerScreen) when this stay test follows the screens its taps open (D01, D03)
        self.visit = ["", 0]        # the followed screen of this visit (full class name) and the steps sent on it
        self.followed_move = None   # (from, to) of the last move into a followed screen
        self.backs = 0              # leaving Backs in a row (D04)
        self.opened_on = None       # the activity in front when the screen had opened
        self.coverage = None        # the `Coverage` of a test that taps each button once, else None
        self.unsteady = 0           # looks in a row whose screen was not the one in front when the step began

    # -- the test -------------------------------------------------------------------------------

    def run(self):
        try:
            self.folder = self.session.runlog.test_folder(self.id)
            self._hook("test_started", self.test, self.folder)
            self._emit("test-started", test=self.id, screen=self.entry.get("id"), recipe=self.recipe.get("name"),
                       bursts=self._planned_bursts())
            if self._start():
                self._say_what_has_no_room()
                self._bursts()
        except DeviceError as error:  # FR-K3: a command that timed out is a Strata error on this test
            self._fail(f"The device did not answer: {error}")
        except Exception as error:  # FR-K3: a failure inside Strata ends this test only
            self._fail(f"{type(error).__name__}: {error}")
        self._finish()
        return self.result

    def _say_what_has_no_room(self):
        """A recipe that applies each stressor once needs one burst more than it has stressors."""
        if self.replay:
            return
        turns = events.each_in_turn(self.recipe, self._available())
        left = turns[max(self._planned_bursts() - 1, 0):]
        if left:
            self._note(f"{self._planned_bursts()} bursts have room for {len(turns) - len(left)} of the {len(turns)} stressors of this "
                       f"recipe. Not applied: {', '.join(left)}. More events make room.")

    def _available(self):
        return [name for name in self.session.stressors if name not in self.session.skipped]

    def _planned_bursts(self):
        if self.replay:
            return len(self.replay.get("bursts") or [])
        return -(-self.planned // self.burst_size)

    def _start(self):
        opened, why = self._open()
        if opened is None:
            return self._end("aborted", why)
        self.result["screen"]["confirmed"], self.opened_on = opened.state, opened.activity
        if ready.on_login_screen(opened.activity, self.profile):
            return self._end("aborted", "logged out", "logged-out")
        if opened.state == "not-opened":
            return self._end("aborted", opened.reason)
        self.meter = measure.Meter(self.device, self.package, hot_c=self.profile.get("hot_battery_c") or measure.HOT_BATTERY_C)
        self.pids = self._app_pids()
        self.meter.start_test(self.pids)  # resets the launch times, so the launch is recorded after it
        self.meter.record_launch_ms(opened.launch_ms)
        guard = Guard(self.device, sleep=self.session.sleep)
        guard.baseline()
        mode = self.recipe.get("stay")
        if mode not in ("stay", "roam"):
            mode = "roam" if (self.entry.get("open") or {}).get("kind", "app") == "app" else "stay"
        self.boundary = Boundary(self.device, self.profile, self.package, self.session.policy,
                                 self.entry, mode == "stay", guard)
        self.aim = aim.Aim(self.device, self.session.policy, self.profile, self.folder, self.flow, self._note)
        if not self.replay or self.replay_aims:
            self._read_area()
        if self.recipe.get("coverage") and not self.replay:
            self.coverage = coverage.Coverage(self.session.runlog.folder.parent, self.package, self.profile.get("redact_patterns"))
        if mode == "stay" and not self.replay and aim.is_aimed(self.recipe):
            self.follow = recipes.follow(self.recipe)  # D01: a roam test, a recipe without `follow` and a replay do not follow
        return True

    def _open(self):
        s = self.session
        self.open_depth = None  # the first front read after each open (start, reopen, recovery) records it (G8)
        self.last_screen = self.followed_move = None  # a reopen is not a move
        s.back = screens.back_command(self.entry, self.package, s.profile, s.app)
        try:
            opened = screens.open_screen(self.device, self.entry, self.package, s.profile, s.app, s.policy,
                                         s.clock, s.sleep)
        except DeviceError as error:
            return None, f"The device did not answer while opening the screen: {error}"
        self._hook("opened", self.id, opened)  # start, reopen and recovery alike
        return opened, ""

    def _read_area(self):
        self.aim.area, note = events.read_area(self.device, self.session.facts)
        if note:
            self._note(note)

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
                if self.spent >= self.planned:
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
            if (index < len(recorded)) if self.replay else (self.spent < self.planned):
                if self._covered(n) or self._halt():  # a stop request or the time limit comes before the next stressor, not after it
                    break
                self._stress(n)

    def _covered(self, n):
        """True when every button had its tap and every stressor its turn, with taps after it: more would say little more."""
        if self.coverage is None or not self.coverage.complete(self._tested()) or n <= len(events.each_in_turn(self.recipe, self._available())):
            return False
        self.result["reason"] = "every button was tapped"
        return True

    def _tested(self):
        """The activity of the tested screen."""
        return activities.full(self.entry.get("expectedActivity"), self.package) or self.opened_on

    def _late(self):
        return self.limit is not None and self.session.clock() - self.started >= self.limit

    def _halt(self):
        """True when the test must not go on: the time limit is met (the test ends as run) or a stop was asked."""
        if self._late():
            self.result["reason"] = "time limit reached"
            return True
        if self.session.stop():
            self._end("aborted", "stopped on request", "stopped")
            return True
        return False

    def _burst(self, n, entry):
        """One burst up to its boundary; sets `ended` when the test cannot go on."""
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
            burst["aim"] = aim.new_counts()
        (self.folder / relative).write_bytes(script.encode("utf-8"))  # on disk before it is sent (FR-I1); an aimed burst grows step by step
        answer = self._hook("burst_started", self.id, n)
        if isinstance(answer, dict) and answer.get("abort"):  # the observer cannot watch this test: no input is sent
            self._end("aborted", str(answer["abort"]), answer.get("signal"))
            return burst
        self._leave_blocked()  # after `burst_started`: the log is judged before the front is read, and Back is input
        if self.ended:
            return burst
        sent = self._steps(n, script, burst)
        if sent is None:  # the test ended inside the steps (a failure of Monkey or of the device)
            return burst
        if sent.cut:
            burst["cut"] = sent.cut.text
            self.last_screen = self.followed_move = None  # the boundary leaves the cut screen (Back or reopen): that return is no move
        burst["stoppedBy"] = sent.stopped_by
        self.crashed = self.crashed or sent.stopped_by is not None
        self.empty_cuts = self.empty_cuts + 1 if sent.cut and sent.begun == 0 else 0
        self.spent += sent.spent
        self.result["events"]["sent"] += sent.spent - sent.taps_out
        self.pids = self._measure(sent.begun, burst)
        self._hook("measured", self.id, n, list(self.pids))
        triggers = self._findings(n, burst, sent.last)
        if self.ended:
            return burst
        if triggers and not self._recover(n, burst, "; ".join(triggers)):
            return burst
        if self.ended:
            return burst
        if self.empty_cuts >= MAX_EMPTY_CUTS:  # Back from the blocked screen did not help: no endless loop
            self._end("aborted", f"{sent.cut.text} {MAX_EMPTY_CUTS} times before any input landed")
            return burst
        self._check(n, burst)
        if not self.ended:
            self._undo_last()
        return burst

    # -- the steps of a burst -------------------------------------------------------------------

    def _steps(self, n, script, burst):
        """Send the burst step by step; what it did, or None when the test ended here."""
        sent, recorded = _Sent(), None if self.aimed else iter(events.split_steps(script))
        plan, self.backs, self.unsteady = None, 0, 0
        while sent.cut is None and sent.stopped_by is None and not (sent.last and self._late()):
            plan = plan or (self.aimed.plan() if self.aimed else next(recorded, None))
            if not plan:
                break
            step = self._ready(plan, burst)
            if isinstance(step, Cut):
                sent.cut = step
            elif step is not None:  # None: not on this screen; look again at what is in front, the plan stays
                plan = None
                if not self._send(step, sent, burst, n):
                    return None
        if sent.cut is None and sent.stopped_by is None and burst.get("follow") is not None:
            sent.cut = self._leave_at_end(burst)  # D04: the boundary measures on the tested screen, not on a followed one
        sent.cut = self._close_watch(sent, n) or sent.cut  # the observer's own cut wins
        return sent

    def _close_watch(self, sent, n):
        """End the observer's watch of this burst, once; its cut or None."""
        if sent.closed:
            return None
        sent.closed = True
        return self._observed(self._hook("burst_cut", self.id, n))

    def _observed(self, cut):
        """A cut the observer made: a blocked screen that opened is a move to it, which no front read has seen."""
        if cut and cut.kind == cuts.BLOCKED and self.last_screen is not None \
                and activities.full(self.last_screen) != activities.full(cut.activity):
            self._move(self.last_screen, cut.activity, None, "blocked")
            self.last_screen = cut.activity
        return cut

    def _ready(self, plan, burst):
        """The step to send now, the `Cut` that ends the burst, or None: the screen in front gets no step, look again."""
        cut = self._observed(self._hook("burst_cut_seen", self.id))
        if cut:
            return cut
        step = _Step(self._front_task(), self.entry)
        cut = self._why_not(step.front)
        if self.aimed is not None:
            self._follow(step, cut)
        if not step.followed:
            self.visit = ["", 0]  # the tested screen, a cut or a reopen ends the visit
        self._front_seen(step.front, None if step.followed else cut, leaving=step.leave is not None)
        if cut and not step.followed:
            if cut.kind == cuts.LEFT_SCREEN and self.last_by == "tap":
                self.aim.learned.update(self.last_via)  # F4: what this tap opened is above the tested screen; not aimed at again here
            return cut
        if step.leave:
            return self._leave(step, burst)
        if self.open_depth is None:
            self.open_depth = step.front[2]  # the read that passed `_why_not` is the record; no extra device call
        if self.aimed is not None:
            return self._aim(plan, step, burst)
        step.text = plan
        if self.replay_aims and aim.has_taps(plan):  # a recorded tap is looked at against a fresh tree; the file stays as it is
            items = self._look(step, burst)
            cut = self._cut_after_look(step)
            if cut:
                return cut
            step.text, step.left_out = self.aim.recorded(plan, items, step.front[1], [step.entry])
            burst["aim"]["leftOut"] += step.left_out
        return step

    def _aim(self, plan, step, burst):
        """The aimed step for the screen in front, as `_ready` answers. It is appended to the burst's file before it is sent
        (FR-I1); a step that is not sent is not built, counted or written."""
        targets = None
        self.step_via = []
        if events.holds_tap(plan) or step.followed:  # a followed screen is always looked at
            items = self._look(step, burst)
            entries = [self.entry] + ([step.entry] if step.followed else [])
            if step.followed and step.leave is None and (not items or self.aim.asks_for_money(items, entries)):
                step.leave = "money"  # D05: a skip word on a followed screen, or one that cannot be read: no tap there
            cut = self._cut_after_look(step)
            if cut:
                return cut
            if step.leave:
                return self._leave_after_look(step, burst)
            targets = self.aim.targets(items, step.front[1], entries, burst["aim"]) if items else []
        instead = None
        if self.coverage is not None and targets is not None and items:
            step.pick = self.coverage.choose(step.front[1], items, targets)
            if step.pick:
                targets = [step.pick.element]
            else:
                instead = events.scroll_on(self.aim.area, self.coverage.down(step.front[1]))
        step.text, step.left_out = self.aimed.build(plan, targets, instead)
        self.step_via = self.aim.labels(step.text, targets)
        burst["aim"]["leftOut"] += step.left_out
        self.taps["leftOut"] += step.left_out
        (self.folder / burst["eventsFile"]).write_bytes(self.aimed.text.encode("utf-8"))
        return step

    def _look(self, step, burst):
        """The elements of the screen the step is for, `[]` when they are not to be used. The front is read again after the
        dump, which takes a second or more, and longest when it fails: the tree must belong to the screen that was checked
        (`step.after`), and what is left of the step may go only where the front is known."""
        activity, counts = step.front[1], burst["aim"]
        seen = self.aim.look(activity, step.entry, counts)
        if seen is None:
            return []
        items, text = seen
        step.after = self._front_after_look()
        cut = self._why_not(step.after) if step.after[0] else None
        same = step.after[:2] == step.front[:2]
        if cut and step.followed and cut.kind == cuts.LEFT_SCREEN and same and self._level(step.after) >= 1:
            cut = None  # the followed screen is still the one in front
        if step.after[0]:
            self._front_seen(step.after, cut, "none")  # no step is known to have caused it
        if not step.after[0]:
            problem = "The front could not be read after a UI tree was read; the burst was cut."
        elif cut:
            problem = "While a UI tree was read, another app or a screen that is not tapped came to the front; the burst was cut."
        elif not same:
            problem = "The screen changed while a UI tree was read; the taps of that step were left out."
        elif not items:
            return []  # the look itself said why
        elif not self.aim.may_look(activity, step.entry):  # defence in depth: the same screen cannot start to be withheld
            problem, step.leave = "The screen in front is not captured after a UI tree was read; the taps of that step were left out.", "noCapture"
        else:
            self.aim.keep(activity, text)
            return items
        counts["failed"] += 1
        self._note(problem)
        return []

    def _front_after_look(self):
        try:
            return screens.front_task(self.device)
        except DeviceError:
            return None, None, 0

    def _cut_after_look(self, step):
        """The cut a look at the screen found: another app or a screen that gets no input came up, nobody can say what is in
        front, or the observer's."""
        if step.after is not None:
            cut = self._why_not(step.after if step.after[0] else None)
            if cut and not (step.followed and cut.kind == cuts.LEFT_SCREEN and step.after[:2] == step.front[:2] and self._level(step.after) >= 1):
                return cut
        return self._hook("burst_cut_seen", self.id) or None

    def _send(self, step, sent, burst, n):
        """Run one step with Monkey. False when the test ended here."""
        text, left_out = step.text, step.left_out
        if events.ends_with_back(text) and not self._back_allowed(step.depth):  # Back could leave the app; the file is unchanged
            text, left_out = events.drop_last_back(text), left_out + 1
            burst["backSkipped"] = burst.get("backSkipped", 0) + 1
        lines = sent.carry + [line for line in events._script_lines(text) if line != events.STEP_MARK]
        text, sent.carry = events.as_script(lines), []
        count = events.count_events(text)
        burst["steps"].append(count)  # what each step was given (0: only a left-out Back); a replay is compared with it (D6)
        burst["stepsOn"].append(activities.simple(step.front[1]))  # parallel to `steps`: the screen each step was sent on
        if count == 0:
            sent.carry, sent.spent = lines, sent.spent + left_out  # what is left out spends its place, so the budget moves on
            sent.taps_out += step.left_out
            return True
        self.flow.sent(step.front[1], count)
        self._sent_by(text)
        self.backs = self.unsteady = 0
        if step.followed:
            self.visit[1] += 1
            burst["follow"]["steps"] += 1
        cost = sum(events._cost(line) for line in lines)  # Monkey's event count: drags are many
        run = sent.last = monkey.run(self.device, self.package, self.throttle, text, max(cost, count))
        burst["injected"] += run.injected
        begun = events.position(text, run.injected)
        cut = self._observed(self._hook("burst_cut_seen", self.id))
        if not cut and (run.error or not run.finished or begun == 0):
            cut = self._close_watch(sent, n)  # a Monkey that was stopped ends like one that failed: ask for good
        sent.stopped_by = {**run.crash, "kind": "crash"} if run.crash else {**run.anr, "kind": "anr"} if run.anr else None
        if cut and run.error and not run.error.startswith(monkey.UNEXPECTED):  # anything else is not lost
            burst["cutError"] = redact.redact(run.error, self.profile.get("redact_patterns") or ())[:200]
        if not cut:
            problem = run.error
            if problem is None and sent.stopped_by is None and not run.finished:  # Monkey quit by itself (FR-K3)
                problem = f"Monkey did not finish: {run.tail}"
            elif problem is None and sent.stopped_by is None and begun == 0:  # the loop would send the same events for ever
                problem = f"Monkey made no progress: {run.injected} events injected, none of the {count} listed begun"
            if problem is not None:
                self._close_watch(sent, n)
                self._fail(problem)
                return False
        if step.pick and begun:
            self.coverage.tapped(step.front[1], step.pick)
            burst.setdefault("tapped", []).append(step.pick.label)
        sent.cut = cut
        sent.begun += begun
        sent.spent += begun
        if not cut and sent.stopped_by is None:  # only when the step ran through: a cut step with nothing landed moves nothing
            sent.spent += left_out
            sent.taps_out += step.left_out
        self.taps["sent"] += sum(1 for line in lines if aim.tap_point(line)) if self.aimed is not None else 0
        return True

    # -- following (D01 to D06) -----------------------------------------------------------------

    def _level(self, front):
        """Task depth above the depth at open; -1 when either is unknown (fail closed)."""
        level = flow.level(front[2], self.open_depth)
        return -1 if level is None else level

    def _follow(self, step, cut):
        """Whether the screen in front is one to follow (`step.followed`) and why it gets no tap (`step.leave`). Only a screen
        above the tested one that Back may leave; an unreadable depth or a Back that is not allowed keeps the cut."""
        if not self.follow or not cut or cut.kind != cuts.LEFT_SCREEN or not step.front[1]:
            return
        level = self._level(step.front)
        if level < 1 or not self._back_allowed(step.front[2]):
            return
        activity, (depth, per_screen) = step.front[1], self.follow
        if self.visit[0] != activities.full(activity):
            self.visit = [activities.full(activity), 0]  # a new visit
        step.followed, step.entry = True, flow.entry_for(self.session.catalogue, activity) or {}
        if level > depth:
            step.leave = "depth"
        elif self.visit[1] >= per_screen:
            step.leave = "budget"
        elif not self.aim.may_look(activity, step.entry):
            step.leave = "noCapture"
        elif flow.money_name(activity):
            step.leave = "money"

    def _leave(self, step, burst):
        """Send Back from a followed screen, at most one time more than such screens may be deep (D04); the reason counts
        once per leave. None: read the front again before anything else."""
        activity = step.front[1]
        stuck = Cut(cuts.STUCK, f"follow could not leave {activity}", activity)
        if self.backs > self.follow[0]:
            return stuck
        if self.backs == 0:
            left = burst["follow"]["left"]
            left[step.leave] = left.get(step.leave, 0) + 1
            self.flow.left(activity, step.leave)
        try:
            self.device.shell(BACK_COMMAND)
        except DeviceError:
            return stuck
        self.last_by, self.last_via = "back", []
        burst["follow"]["backs"] += 1
        self.backs += 1
        self.session.sleep(BACK_SETTLE)
        return None

    def _leave_after_look(self, step, burst):
        """The look decided that a followed screen gets no tap: leave it, if it is still the one in front."""
        activity = step.front[1]
        if step.after is None:  # the look ended before the front was read again: read it once now
            front = self._front_task()
            if front is None:
                return Cut(cuts.UNREADABLE, FRONT_UNREADABLE)
            step.after = front
        elif not step.after[0]:
            return Cut(cuts.UNREADABLE, FRONT_UNREADABLE)
        if step.after[:2] != step.front[:2] or not self._back_allowed(step.after[2]) or self._level(step.after) < 1:
            self.unsteady += 1
            if self.unsteady > self.follow[0] + 1:
                return Cut(cuts.STUCK, f"front kept changing while {activities.simple(activity)} was read: no input sent", activity)
            return None  # the screen is not the one that was looked at: the next front read decides, no Back now
        if self.backs == 0 and self.visit[1] == 0 and self.followed_move and activities.full(self.followed_move[1]) == activities.full(activity):
            self.flow.relabel(self.followed_move, "followed", "left")  # the way in was a left screen
            self.followed_move = None
        cut = self._leave(step, burst)
        if cut is None:
            self.unsteady = 0
        return cut

    def _leave_at_end(self, burst):
        """The end of a burst: a followed screen in front is left by Back, so that the boundary measures on the tested one
        (D04). A cut when it could not be left, else None."""
        self.backs = 0
        while True:
            step = _Step(self._front_task(), self.entry)
            if step.front is None:
                return None
            cut = self._why_not(step.front)
            self._follow(step, cut)
            self._front_seen(step.front, None if step.followed else cut, leaving=step.followed)
            if not step.followed:
                return None  # the tested screen, or a cut the boundary handles as it always did
            seen = self._hook("burst_cut_seen", self.id)
            if seen:
                return seen
            step.leave = "end"
            cut = self._leave(step, burst)
            if cut:
                return cut

    # -- the flow (D07, D08) --------------------------------------------------------------------

    def _outcome(self, activity, cut, leaving):
        if cut:
            return {cuts.LEFT_APP: "other-app", cuts.LOGIN: "login", cuts.BLOCKED: "blocked"}.get(cut.kind, "cut")
        if self.boundary is not None and not self.boundary.stay:
            return "roam"
        if leaving:
            return "left"
        if self._is_tested(activity):
            return "tested"
        return "followed" if self.entry.get("expectedActivity") else "roam"  # a stay test that names no screen has none to follow from

    def _is_tested(self, activity):
        return bool(self.entry.get("expectedActivity")) and self.boundary is not None and self.boundary._expected(activity)

    def _front_seen(self, front, cut, by=None, leaving=False):
        """Feed the flow from a front read: a change of activity since the last read is a move."""
        if not front or not front[1]:
            return
        package, activity, depth = front
        level = flow.level(depth, self.open_depth if self.open_depth is not None else (None if cut else depth))
        if self.last_screen is not None and activities.full(self.last_screen) != activities.full(activity):
            self._move(self.last_screen, activity, level, self._outcome(activity, cut, leaving), by)
        if package == self.package:
            self.flow.seen(activity, level, self.entry.get("id") if self._is_tested(activity) else None)
        self.last_screen = activity

    def _move(self, frm, to, level, outcome, by=None):
        by = by or self.last_by
        via = self.last_via if by == self.last_by else []
        self.flow.move(frm, to, level, outcome, by, via)
        if outcome == "followed":
            self.followed_move = (frm, to)
        self._emit("screen", test=self.id, burst=self.burst_n, **{"from": activities.simple(frm)}, to=activities.simple(to),
                   level=level, outcome=outcome, by=by, via=list(via))

    def _sent_by(self, sent):
        """How the step just sent can move the screen, and the labels it tapped (aimed steps only)."""
        lines = events._script_lines(sent)
        if events.ends_with_back(sent):
            self.last_by, self.last_via = "back", []
        elif any(aim.tap_point(line) for line in lines):
            self.last_by, self.last_via = "tap", list(self.step_via)
        else:
            self.last_by, self.last_via = "other", []

    def _note(self, note):
        if note not in self.notes:
            self.notes.append(note)

    def _back_allowed(self, depth):
        """G2, G8: a roam test sends Back with two screens or more in the task; a stay test only above the depth the
        screen was opened at and with two screens or more (fail closed: no record, or an unreadable depth, no Back)."""
        if self.boundary is not None and self.boundary.stay:
            return self.open_depth is not None and depth >= 2 and depth > self.open_depth  # a read of 0 (no Hist lines) never permits Back
        return depth >= 2

    def _front_task(self):
        """`(package, activity, depth)` in front, or None (a note, once) when it could not be read."""
        try:
            found = screens.front_task(self.device)
            problem = None if found[0] else "no activity in the answer"
        except DeviceError as error:
            found, problem = None, str(error)
        if problem is None:
            return found
        self._note(f"The front activity before a step could not be read ({problem}); no input was sent for it.")
        return None

    def _why_not(self, front):
        """The cut when no step may be sent to the screen in front, or None."""
        if front is None:
            return Cut(cuts.UNREADABLE, FRONT_UNREADABLE)
        package, activity, _ = front
        if package != self.package:
            return cuts.left_app(package, activity)
        if ready.on_login_screen(activity, self.profile):
            return cuts.login(activity)
        if activities.listed(self.profile.get("blocked_screens"), activity):
            return cuts.blocked(activity)
        if self.boundary is not None and self.boundary.stay and self.entry.get("expectedActivity") \
                and not self.boundary._expected(activity):
            return cuts.left_screen(activity)
        return None

    def _front_before_burst(self):
        """`(package, activity)` in front, or None (a note, once) when it could not be read: the blocked-screen
        check before the burst is then skipped (the step loop reads the front again before each step and sends nothing
        when it cannot be read)."""
        try:
            found = screens._front(self.device)
            problem = None if found[0] else "no activity in the answer"
        except DeviceError as error:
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
        blocked = self.profile.get("blocked_screens")
        if not blocked or self.boundary is None:
            return
        found = self._front_before_burst()
        if found is None or found[0] != self.package or not activities.listed(blocked, found[1]):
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
        if found is not None and found[0] == self.package and activities.listed(blocked, found[1]):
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
        count = min(self.burst_size, self.planned - self.spent)
        if aim.is_aimed(self.recipe):  # made step by step, each after its own look at the screen
            self.aimed = events.AimedBurst(seed, self.recipe, self.aim.area, count, f"{self.id}b{n}")
            return events.HEADER, seed, count
        return events.make_burst(seed, self.recipe, self.aim.area, count, f"{self.id}b{n}"), seed, count

    def _last_burst(self):
        """True at the boundary after the last planned burst: the one place the end PSS is read (once, NFR-3)."""
        if self.limit is not None and self.session.clock() - self.started >= self.limit:
            return True  # the time limit ends the test after this boundary (`_halt`)
        if self.replay:
            return self._replay_left <= 0
        return self.spent >= self.planned

    def _measure(self, reached, burst):
        """The one reading of this boundary, before anything that could kill the process; the pids for the next one."""
        burst["rssMb"] = self.meter.boundary(self.pids, reached, pss=self._last_burst())["rssMb"]
        return self.meter.pids

    def _findings(self, n, burst, run):
        """What Monkey and the detectors found: findings, a backend change, and the reasons to recover (FR-K1)."""
        triggers = []
        if run is not None and run.crash:
            triggers.append(f"Monkey: crash of {run.crash['process']}: {run.crash['shortMsg']}")
        if run is not None and run.anr:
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
            if kind in SEVERE:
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
        ready.hold_settings(self.journal)
        self.boundary.rebaseline()  # the restore moved settings the guard had in its baseline
        if not self.replay or self.replay_aims:
            self._read_area()
        self._reopen()
        return not self.ended

    def _reopen(self):
        """Open the screen again; True when it opened. Three failures in a row end the test (FR-K2)."""
        self.result["reopens"] += 1
        opened, why = self._open()
        if opened is not None:
            self.meter.record_launch_ms(opened.launch_ms)
            if ready.on_login_screen(opened.activity, self.profile):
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
        name = events.stressor_for(self.test["seed"], n + 1, self.recipe, self._available())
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
                   detail=result["detail"], values=result["values"], **({"killed": True} if result.get("killed") else {}))
        if table is not None and table.get("undo"):
            self.undo = (table, record)
        self.boundary.rebaseline()
        if table is not None and table.get("display") and (not self.replay or self.replay_aims):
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
        detail = redact.redact(home_as_tilde(detail), self.profile.get("redact_patterns") or ())
        self._emit("strata-error", test=self.id, detail=detail)
        self._end("error", f"Strata error: {detail}")

    def _finish(self):
        result = self.result
        result["flow"] = self.flow.to_dict()
        if self.meter is not None:
            try:
                result["metrics"] = self.meter.summary()
            except Exception as error:
                self._emit("strata-error", test=self.id, detail=f"metrics: {type(error).__name__}: {error}")
        if self.notes:
            result["notes"] = list(self.notes)
        if self.coverage is not None:
            result["coverage"] = self.coverage.summary(self._tested())
            try:
                self.coverage.save()
            except Exception as error:  # the next run then taps the same buttons first: no reason to lose this one
                self._note(f"What was tapped could not be remembered: {type(error).__name__}.")
                result["notes"] = list(self.notes)
        if any(self.taps.values()):
            result["events"]["taps"] = dict(self.taps)
        if not self.ended and self.crashed:
            result["state"] = "found"
        self._hook("test_ended", result)
        settle(result)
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
        if name not in HOOKS:
            raise AttributeError(name)  # a misspelt hook would never be answered, and nobody would notice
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
