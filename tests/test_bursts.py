import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import re

from strata import bursts, cuts, elements, engine, events, measure, monkey, ready, redact, screens
from strata.adb import DeviceTimeout
from strata.aim import Aim
from strata.backend import Backend
from strata.captures import CapturePolicy
from strata.device import AppFacts, DeviceFacts
from strata.logline import CLOCK_COMMAND
from strata.flow import Flow
from strata.journal import STOP_MONKEY, Journal
from strata.observe import Observer
from strata.recorder import Hooks
from strata.runlog import RunLog
from tests.fakes import CAT_DUMP, DUMP, FakeDevice, steps

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written"
SCREENS = WRITTEN / "screens"
PACKAGE = "com.etisalat"
MAIN = "com.etisalat.view.MainActivity"
FILE = "/data/local/tmp/strata-burst.mks"
HEREDOC = f"cat > {FILE} <<'STRATA_EOF'\n"
MONKEY = f"monkey -p {PACKAGE} -f {FILE} --throttle 250 -v 1 2>&1"
FRONT_TASK = screens.FRONT_TASK_COMMAND
FRONT = "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity:'"
OPEN = f"am start -W -n {PACKAGE}/{MAIN} --activity-clear-task 2>&1"
FORCE_STOP = f"am force-stop {PACKAGE}"
LOCK = ready.LOCK_COMMAND
GUARD = ("cmd statusbar collapse; echo ---strata---; settings get global wifi_on; settings get global mobile_data; "
         "settings get global airplane_mode_on; settings get global bluetooth_on; "
         "settings get system accelerometer_rotation; settings get system screen_brightness; "
         "settings get global zen_mode")
RAISE = "settings put system screen_off_timeout 1800000"
PUT_BACK = "settings put system screen_off_timeout 60000"
PS = "ps -A -o PID,RSS,NAME"
CRASH = "// CRASH: com.etisalat (pid 9)\n// Short Msg: java.lang.IllegalStateException\nEvents injected: 7\n"


def read(name):
    return (SCREENS / name).read_text(encoding="utf-8")


def activity(package, name):
    return (f"  topResumedActivity=ActivityRecord{{1a2b3c4 u0 {package}/{name} t312}}\n"
            f"    ResumedActivity: ActivityRecord{{1a2b3c4 u0 {package}/{name} t312}}\n")


HOME = read("activities-home.txt")
MAIN_FRONT = read("activities-main.txt")
LAUNCHER = activity("com.miui.home", "com.miui.home.launcher.Launcher")
LOGIN = activity(PACKAGE, "com.etisalat.view.login.LoginActivity")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Device(FakeDevice):
    """A FakeDevice that keeps the event list sent to it and answers Monkey from that list."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.scripts = []
        self.runs = 0
        self.monkey_output = None  # (run number, script) -> Monkey's output
        self.monkey_timeouts = []  # the timeout each Monkey command was given
        self.on_script = None      # called with the text when the heredoc runs
        self.writes = True
        self.groups = []           # per Monkey run: how many boundary reads came before it (one value per burst)
        self.reads = 0
        self.depth = 2             # activities in the task, when FRONT_TASK_COMMAND is answered from FRONT
        self.task_answers = []     # answers to the next FRONT_TASK_COMMAND reads, one each; then the default

    def shell(self, command, timeout=30):
        if len(steps(command)) > 1:
            return super().shell(command, timeout)
        if command == FRONT_TASK and command not in self.answers:
            self.log.append(command)
            if command in self.before:
                self.before[command]()
            answer = self.task_answers.pop(0) if self.task_answers else self._task_answer()
            if isinstance(answer, Exception):
                raise answer
            return answer
        if command.startswith("dumpsys gfxinfo"):
            self.reads += 1
        if command.startswith(HEREDOC):
            text = command[len(HEREDOC):-len("STRATA_EOF")]
            self.scripts.append(text)
            if self.on_script:
                self.on_script(text)
        elif command == MONKEY:
            if not self.writes:  # the list was not written: `&&` never starts Monkey
                return ""
            self.runs += 1
            self.groups.append(self.reads)
            self.monkey_timeouts.append(timeout)
            script = self.scripts[-1]
            cost = sum(events._cost(line) for line in events._script_lines(script))
            output = self.monkey_output(self.runs, script) if self.monkey_output else None
            self.answers[MONKEY] = output if output is not None else f"Events injected: {cost}\n// Monkey finished\n"
        return super().shell(command, timeout)


def _burst_scripts(self):
    """The steps sent, joined back into one list per burst (a burst with no step sent has none)."""
    joined, last = [], None
    for text, group in zip(self.scripts, self.groups):
        if group != last:
            joined.append(events.HEADER)
            last = group
        joined[-1] += text.split("start data >>\n", 1)[-1]
    return joined


Device.burst_scripts = property(_burst_scripts)
def _burst_runs(self):
    """`(first, last)` log index of the Monkey runs of each burst that sent any step."""
    where = [i for i, line in enumerate(self.log) if line == MONKEY]
    found = {}
    for index, group in zip(where, self.groups):
        first, _ = found.get(group, (index, index))
        found[group] = (first, index)
    return [found[group] for group in sorted(found)]


Device.burst_runs = property(_burst_runs)
Device.bursts_run = property(lambda self: len(set(self.groups)))


def _task_answer(self):
    """The front answer plus `depth` history records of its task (the form of `front-task-api37.txt`)."""
    front = self.answers.get(FRONT, "")
    found = re.search(r"ActivityRecord\{\S+ u\d+ \S+/\S+ t\d+\}", front)
    hist = "".join(f"    * Hist  #{i}: {found.group(0)}\n" for i in range(self.depth)) if found else ""
    return front + hist


Device._task_answer = _task_answer


def main_entry(**extra):
    entry = {"id": "Main", "name": "Main", "open": {"kind": "activity", "activity": MAIN},
             "expectedActivity": MAIN, "confirm": "activity"}
    entry.update(extra)
    return entry


def stressor(apply=None, undo=None, display=False, kills=False, reopen=False):
    calls = []

    def run(session, values):
        calls.append(dict(values))
        if apply:
            apply(session, values)
        return {"name": "fake", "label": "fake thing", "values": dict(values), "effect": "applied",
                "detail": "it worked", "reopen": reopen, "killed": kills}

    table = {"pick": lambda rng, facts: {"n": rng.randrange(1000)}, "apply": run, "undo": undo, "display": display,
             "kills": kills}
    table["calls"] = calls
    return table


def as_cut(text):
    found = re.fullmatch(r"blocked screen (\S+) opened", text or "")
    return cuts.blocked(found[1], opened=True) if found else text


class Rig:
    def __init__(self, recipe=None, events_planned=250, stressors=None, hooks=None, profile=None, skipped=(), seed=7,
                 test_extra=None):
        tmp = tempfile.TemporaryDirectory()
        self._tmp = tmp
        self.tmp = Path(tmp.name)
        self.clock = Clock()
        self.device = Device(settings={"system screen_off_timeout": "60000"}, answers={
            FRONT: MAIN_FRONT, LOCK: read("window-unlocked.txt"), OPEN: read("am-start-ok.txt"),
            GUARD: (WRITTEN / "guard" / "guard-before.txt").read_text(encoding="utf-8"),
            PS: "  PID   RSS NAME\n 4321 150000 com.etisalat\n",
            events.AREA_COMMAND: "Physical size: 1080x2400\n---strata---\n"})
        self.journal = Journal(self.device, "S1", folder=self.tmp / "journal")
        self.runlog = RunLog(self.tmp / "strata-runs" / "run-1", self.clock)
        self.stop_value = 0
        for name in ("burst_cut", "burst_cut_seen"):  # a test names the observer's cut by its text
            if hasattr(hooks, name):
                setattr(hooks, name, lambda *args, told=getattr(hooks, name): as_cut(told(*args)))
        self.session = engine.Session(
            device=self.device, journal=self.journal,
            profile=profile if profile is not None else {"login_activities": ["com.etisalat.view.login.LoginActivity"]},
            app=AppFacts(PACKAGE, "1.0", 10, True, f"{PACKAGE}/{MAIN}"), facts=DeviceFacts(serial="S1", emulator=True),
            policy=CapturePolicy([], False), runlog=self.runlog, hooks=hooks, stressors=stressors or {},
            skipped=set(skipped), clock=self.clock, sleep=self.clock.sleep, stop=lambda: self.stop_value)
        base = {"name": "mix", "burst": 100, "mix": {"tap": 40, "scroll": 40, "back": 20}}
        base.update(recipe or {})
        self.test = {"id": "t1", "n": 1, "screen": main_entry(), "recipe": base, "seed": seed, "events": events_planned}
        self.test.update(test_extra or {})
        self.folder = self.runlog.folder / "tests" / "t1"

    def close(self):
        self.runlog.close()
        self._tmp.cleanup()

    def run(self):
        return bursts.run_test(self.session, self.test)

    def events(self, kind=None):
        text = (self.runlog.folder / "events.ndjson").read_text(encoding="utf-8")
        found = [json.loads(line) for line in text.splitlines()]
        return [e for e in found if kind is None or e["type"] == kind]

    def index(self, command, start=0):
        return self.device.log.index(command, start)

    def indexes(self, command):
        return [i for i, line in enumerate(self.device.log) if line == command]


def rig(testcase, **kwargs):
    made = Rig(**kwargs)
    testcase.addCleanup(made.close)
    return made


def boundary_commands(device):
    return [i for i, line in enumerate(device.log) if line.startswith(f"dumpsys gfxinfo {PACKAGE}; echo")]


class BurstTest(unittest.TestCase):
    def test_event_list_is_saved_in_the_test_folder_before_it_is_sent(self):
        r = rig(self, events_planned=100, recipe={"stay": "roam"})
        seen = []

        def check(text):
            saved = r.folder / "bursts" / "b001.mks"
            body = text.split("start data >>\n", 1)[1]  # a step: it is part of the whole list, which is on disk already
            seen.append(saved.exists() and body in saved.read_text(encoding="utf-8"))

        r.device.on_script = check
        result = r.run()
        self.assertEqual(seen, [True] * len(r.device.scripts))
        self.assertGreater(len(seen), 1)
        self.assertEqual(result["bursts"][0]["eventsFile"], "bursts/b001.mks")
        self.assertEqual((r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8"), r.device.burst_scripts[0])

    def test_bursts_spend_the_event_budget(self):
        r = rig(self, events_planned=250, recipe={"stay": "roam"})
        result = r.run()
        self.assertEqual([b["events"] for b in result["bursts"]], [100, 100, 50])
        self.assertEqual(result["events"], {"planned": 250, "sent": 250})
        self.assertEqual([events.count_events(text) for text in r.device.burst_scripts], [100, 100, 50])
        self.assertEqual((result["state"], result["reason"]), ("passed", None))
        self.assertEqual([b["injected"] for b in result["bursts"]],
                         [sum(events._cost(line) for line in events._script_lines(text)) for text in r.device.burst_scripts])

    def test_same_seed_gives_the_same_lists(self):
        first, second, other = (rig(self, seed=seed) for seed in (7, 7, 8))
        for made in (first, second, other):
            made.run()
        self.assertEqual(first.device.burst_scripts, second.device.burst_scripts)
        self.assertNotEqual(first.device.burst_scripts, other.device.burst_scripts)
        self.assertEqual(first.device.burst_scripts[1].count("\n") > 4, True)
        self.assertNotEqual(first.device.burst_scripts[0], first.device.burst_scripts[1])

    def test_no_tap_recipe_sends_only_scrolls_and_back(self):
        r = rig(self, recipe={"noTap": True, "mix": {"tap": 100, "pinch": 50, "scroll": 50, "back": 10}})
        result = r.run()
        self.assertEqual(result["recipe"]["noTap"], True)
        kinds = set()
        for path in sorted((r.folder / "bursts").glob("*.mks")):
            kinds |= {events._kind(line) for line in events._script_lines(path.read_text(encoding="utf-8"))}
        self.assertEqual(kinds - {"RunCmd"}, {"Drag", "DispatchPress"})

    def test_measurements_are_read_once_per_boundary_and_never_during_a_burst(self):
        r = rig(self, events_planned=300)
        r.run()
        monkeys, reads = r.indexes(MONKEY), boundary_commands(r.device)
        heredocs = [i for i, line in enumerate(r.device.log) if line.startswith(HEREDOC)]
        self.assertEqual(r.device.bursts_run, 3)
        self.assertEqual(len(monkeys), len(heredocs))  # a step is a list and a run
        runs = r.device.burst_runs
        for (_, before), after in zip(runs, [first for first, _ in runs[1:]] + [len(r.device.log)]):
            self.assertEqual(len([i for i in reads if before < i < after]), 1)
        for first, last in runs:
            self.assertEqual([i for i in reads if first < i < last], [])  # never between the steps of a burst
        for written, run in zip(heredocs, monkeys):
            self.assertEqual([i for i in reads if written < i < run], [])

    def test_the_end_pss_is_asked_at_the_last_boundary_only(self):
        r = rig(self, events_planned=300)
        r.run()
        reads = [r.device.log[i] for i in boundary_commands(r.device)]
        self.assertEqual(len(reads), 3)
        self.assertEqual(["dumpsys meminfo" in line for line in reads], [False, False, True])

    def test_monkeys_event_count_and_timeout_use_the_cost_of_the_list_not_its_lines(self):
        r = rig(self, events_planned=100)
        with mock.patch.object(monkey, "run", wraps=monkey.run) as spy:
            r.run()
        costs = [sum(events._cost(line) for line in events._script_lines(step)) for step in r.device.scripts]
        self.assertGreater(sum(costs), events.count_events(r.device.burst_scripts[0]))  # drags are many events for Monkey
        self.assertEqual([call.args[4] for call in spy.call_args_list], costs)  # each step is run with its own cost
        self.assertEqual(r.device.monkey_timeouts, [monkey.TIMEOUT_BASE_S + cost * (250 + 100) / 1000 for cost in costs])

    def test_meter_starts_with_the_apps_pids(self):
        r = rig(self, events_planned=100)
        r.run()
        self.assertIn(measure.start_command(PACKAGE, [4321]), r.device.log)
        self.assertLess(r.index(PS), r.index(measure.start_command(PACKAGE, [4321])))
        self.assertIn(f"/proc/4321/stat", r.device.log[r.index(measure.boundary_command(PACKAGE, [4321], pss=True))])


class StressorTest(unittest.TestCase):
    def recipe(self):
        return {"stressors": {"fake": 1.0}}

    def test_stressor_runs_after_monkey_exits_and_is_recorded_with_its_effect(self):
        marks = []
        table = stressor(apply=lambda session, values: marks.append(len(r.device.log)))
        r = rig(self, events_planned=300, recipe=self.recipe(), stressors={"fake": table})
        result = r.run()
        runs = r.device.burst_runs
        self.assertEqual(len(marks), 2)  # after bursts 1 and 2, never before burst 1 or after the last
        self.assertLess(runs[0][1], marks[0])
        self.assertLess(marks[0], runs[1][0])
        self.assertLess(runs[1][1], marks[1])
        self.assertLess(marks[1], runs[2][0])
        first = result["stressors"][0]
        self.assertEqual((first["order"], first["burst"], first["name"], first["effect"]), (1, 1, "fake", "applied"))
        self.assertEqual(result["stressors"][1]["order"], 2)
        self.assertEqual(result["bursts"][0]["stressor"]["effect"], "applied")
        self.assertIsNone(result["bursts"][2]["stressor"])
        self.assertGreaterEqual(r.device.log.count(GUARD), 4)  # a baseline again after each stressor

    def test_measurements_are_read_before_a_stressor_that_kills_the_process(self):
        table = stressor(apply=lambda session, values: r.device.shell("KILL THE APP"), kills=True)
        r = rig(self, events_planned=200, recipe=self.recipe(), stressors={"fake": table})
        r.run()
        self.assertLess(boundary_commands(r.device)[0], r.index("KILL THE APP"))
        self.assertLess(r.index("KILL THE APP"), r.device.burst_runs[1][0])

    def test_a_process_that_came_up_is_read_at_the_next_boundary_after_a_killing_stressor_or_a_reopen(self):
        both = f"  PID   RSS NAME\n 4321 150000 {PACKAGE}\n 5555 90000 {PACKAGE}:push\n"
        for name, table in (("kills", stressor(kills=True)), ("reopens", stressor(reopen=True))):
            with self.subTest(name):
                table["apply"] = (lambda inner: lambda session, values: (r.device.answers.update({PS: both}),
                                                                         inner(session, values))[1])(table["apply"])
                r = rig(self, events_planned=200, recipe=self.recipe(), stressors={"fake": table})
                r.run()
                reads = [r.device.log[i] for i in boundary_commands(r.device)]
                self.assertIn("/proc/4321/stat", reads[0])
                self.assertNotIn("5555", reads[0])
                self.assertEqual(reads[1], measure.boundary_command(PACKAGE, [4321, 5555], pss=True))

    def test_a_recipe_that_applies_each_stressor_once_says_which_ones_had_no_room(self):
        def applied():
            return [name for name in "abc" if table[name]["calls"]]

        table = {name: stressor() for name in "abc"}
        recipe = {"stressorOrder": "each", "stressors": {"a": 1, "b": 1, "c": 1}}
        result = rig(self, events_planned=200, recipe=recipe, stressors=table).run()  # 2 bursts: one stressor between them
        self.assertEqual(applied(), ["a"])
        self.assertIn("2 bursts have room for 1 of the 3 stressors of this recipe. Not applied: b, c. More events make room.",
                      result["notes"])
        full = rig(self, events_planned=400, recipe=recipe, stressors=table).run()
        self.assertEqual(applied(), ["a", "b", "c"])
        self.assertFalse([note for note in full.get("notes") or [] if "room" in note])

    def test_stressor_the_device_cannot_do_is_never_applied(self):
        table = stressor()
        r = rig(self, events_planned=300, recipe=self.recipe(), stressors={"fake": table}, skipped=["fake"])
        result = r.run()
        self.assertEqual(table["calls"], [])
        self.assertEqual(result["stressors"], [])

    def test_a_display_stressor_makes_the_safe_area_be_read_again(self):
        r = rig(self, events_planned=200, recipe=self.recipe(), stressors={"fake": stressor(display=True)})
        r.run()
        self.assertEqual(r.device.log.count(events.AREA_COMMAND), 2)
        other = rig(self, events_planned=200, recipe=self.recipe(), stressors={"fake": stressor()})
        other.run()
        self.assertEqual(other.device.log.count(events.AREA_COMMAND), 1)

    def test_an_undo_is_followed_by_a_new_guard_baseline_and_its_note_is_logged(self):
        undone = []

        def undo(session, values):
            undone.append(len(r.device.log))
            return "svc wifi enable failed"

        r = rig(self, events_planned=200, recipe=self.recipe(), stressors={"fake": stressor(undo=undo)})
        result = r.run()
        self.assertEqual(len(undone), 1)  # after burst 2's boundary; none is left after the last burst's stressor
        self.assertGreater(undone[0], r.indexes(MONKEY)[1])
        self.assertIn(GUARD, r.device.log[undone[0]:])
        notes = [e for e in r.events("stressor") if e["detail"].startswith("undo:")]
        self.assertEqual([e["detail"] for e in notes], ["undo: svc wifi enable failed"])
        self.assertIn("undo: svc wifi enable failed", result["stressors"][0]["detail"])

    def test_a_stressor_that_wants_the_app_back_reopens_it(self):
        r = rig(self, events_planned=200, recipe=self.recipe(), stressors={"fake": stressor(reopen=True)})
        result = r.run()
        self.assertEqual(result["reopens"], 1)
        self.assertEqual(r.device.log.count(OPEN), 2)  # the start and the reopen


class RecoveryTest(unittest.TestCase):
    def crash_once(self, run, script):
        return CRASH if run == 1 else None

    def test_crash_reported_by_monkey_recovers_and_spends_the_rest_of_the_budget(self):
        r = rig(self, events_planned=300)
        ready.hold_settings(r.journal)  # what the engine does before the first test
        r.device.monkey_output = self.crash_once
        result = r.run()
        stop = r.index(FORCE_STOP)
        self.assertLess(r.indexes(MONKEY)[0], stop)
        later = r.device.log[stop:]
        self.assertLess(later.index(STOP_MONKEY), later.index(PUT_BACK))  # restore stops Monkey, then puts back
        self.assertLess(later.index(PUT_BACK), later.index(RAISE))        # the screen timeout is raised again
        self.assertLess(later.index(RAISE), later.index(OPEN))            # then the screen is opened again
        self.assertIn(GUARD, later[later.index(PUT_BACK):later.index(OPEN)])  # the guard's baseline is read again after the restore
        self.assertEqual(result["reopens"], 1)
        self.assertEqual(result["events"]["sent"], 300)
        self.assertEqual(result["state"], "found")
        self.assertEqual(result["bursts"][0]["stoppedBy"]["process"], PACKAGE)
        self.assertTrue(result["bursts"][0]["recovery"])
        self.assertEqual([(x["burst"], "IllegalState" in x["detail"]) for x in result["recoveries"]], [(1, True)])
        self.assertEqual(len(r.events("recovery")), 1)
        self.assertEqual(result["bursts"][0]["injected"], 7)
        reached = events.position(r.device.burst_scripts[0], 7)  # Monkey stopped early: only what it began counts as sent
        self.assertTrue(0 < reached < 100)
        self.assertEqual([b["events"] for b in result["bursts"]], [100, 100, 100, 100 - reached])

    def test_a_detector_finding_of_a_crash_starts_the_same_recovery(self):
        hooks = types.SimpleNamespace(boundary=lambda test_id, n: [{"kind": "native-crash", "signature": "sig"}] if n == 1 else [])
        r = rig(self, events_planned=200, hooks=hooks)
        result = r.run()
        self.assertIn(FORCE_STOP, r.device.log)
        self.assertEqual(len(result["recoveries"]), 1)
        self.assertEqual(result["state"], "found")
        self.assertEqual(result["findings"][0]["kind"], "native-crash")
        self.assertEqual(result["bursts"][0]["findings"], result["findings"])

    def test_a_backend_change_from_the_hook_ends_the_input(self):
        hooks = types.SimpleNamespace(boundary=lambda test_id, n: [{"kind": "backend", "class": "production", "host": "api.example.com"}])
        r = rig(self, events_planned=300, hooks=hooks)
        result = r.run()
        self.assertEqual((result["state"], result["reason"], result["signal"]),
                         ("aborted", "backend changed: api.example.com", "backend"))
        self.assertEqual(r.device.bursts_run, 1)
        self.assertEqual(result["findings"], [])

    def test_three_failed_reopens_abort_the_test(self):
        r = rig(self, events_planned=1000, recipe={"stay": "stay"})
        r.device.monkey_output = lambda run, script: r.device.answers.update({FRONT: HOME})
        result = r.run()
        self.assertEqual(result["state"], "aborted")
        self.assertIn("did not reopen 3 times in a row", result["reason"])
        self.assertEqual((result["reopens"], len(result["bursts"])), (3, 3))

    def test_a_reopen_that_works_resets_the_count(self):
        r = rig(self, events_planned=800, recipe={"stay": "stay"})

        opens = []

        def back_every_third_open():  # two reopens in a row fail (the front stays away), the third works
            opens.append(1)
            if len(opens) % 3 == 1:
                r.device.answers[FRONT] = MAIN_FRONT

        r.device.on(OPEN, back_every_third_open)
        r.device.monkey_output = lambda run, script: r.device.answers.update({FRONT: HOME})  # every step leaves
        result = r.run()
        self.assertEqual(result["state"], "passed")
        self.assertEqual(result["events"]["sent"], 800)
        self.assertGreaterEqual(result["reopens"], 4)

    def test_a_device_timeout_during_a_reopen_counts_as_a_failed_reopen(self):
        r = rig(self, events_planned=1000, recipe={"stay": "stay"})
        opened = []

        def output(run, script):
            r.device.answers[FRONT] = HOME
            opened.append(run)
            if run == 1:  # from now on the open command times out
                def hang():
                    raise DeviceTimeout("slow")
                r.device.on(OPEN, hang)

        r.device.monkey_output = lambda run, script: output(run, script)
        result = r.run()
        self.assertEqual(result["state"], "aborted")  # not "error": a timeout is the device's, and it counted as a failed reopen
        self.assertIn("3 times in a row", result["reason"])
        self.assertEqual(result["reopens"], 3)

    def test_more_than_ten_recoveries_abort_the_test(self):
        r = rig(self, events_planned=5000)
        r.device.monkey_output = lambda run, script: CRASH
        result = r.run()
        self.assertEqual((result["state"], len(result["recoveries"]), len(result["bursts"])), ("aborted", 10, 11))
        self.assertIn("10 recoveries", result["reason"])
        self.assertEqual(r.device.log.count(FORCE_STOP), 11)  # the 11th crash leaves no dialog behind either
        self.assertEqual(r.device.log.count(OPEN), 11)        # but the screen is not opened again
        self.assertEqual(len(r.events("recovery")), 10)

    def test_a_device_timeout_outside_a_reopen_is_a_strata_error_of_this_test(self):
        for name, command in (("force-stop", FORCE_STOP), ("the window size", events.AREA_COMMAND)):
            with self.subTest(name):
                r = rig(self, events_planned=300)
                r.device.monkey_output = lambda run, script: CRASH if run == 1 else None
                r.device.on(command, lambda: (_ for _ in ()).throw(DeviceTimeout("slow")))
                result = r.run()
                self.assertEqual(result["state"], "error")
                self.assertIn("The device did not answer", result["reason"])
                self.assertEqual([e["test"] for e in r.events("strata-error")], ["t1"])
                self.assertIn("slow", r.events("strata-error")[0]["detail"])
                self.assertEqual(r.events("test-ended")[0]["state"], "error")


class ErrorTest(unittest.TestCase):
    def test_monkey_error_is_a_strata_error_not_a_finding(self):
        r = rig(self, events_planned=300)
        r.device.monkey_output = lambda run, script: "garbage"
        result = r.run()
        self.assertEqual(result["state"], "error")
        self.assertTrue(result["reason"].startswith("Strata error: Monkey printed something unexpected"))
        self.assertEqual(result["findings"], [])
        self.assertEqual(r.device.bursts_run, 1)
        errors = r.events("strata-error")
        self.assertEqual([e["test"] for e in errors], ["t1"])
        self.assertIn("unexpected", errors[0]["detail"])

    def test_a_monkey_that_aborted_without_a_crash_ends_the_test_as_error_after_one_burst(self):
        r = rig(self, events_planned=1000)  # no time limit: it would loop for ever
        r.device.monkey_output = lambda run, script: "** Monkey aborted due to error.\nEvents injected: 1\n"
        result = r.run()
        self.assertEqual((result["state"], len(result["bursts"]), r.device.bursts_run), ("error", 1, 1))
        self.assertTrue(result["reason"].startswith("Strata error: "))
        self.assertIn("aborted due to error", result["reason"])  # the tail of Monkey's output (FR-K3)
        self.assertEqual(len(r.events("strata-error")), 1)

    def test_a_burst_that_got_nowhere_ends_the_test_as_error(self):
        r = rig(self, events_planned=1000)
        r.device.monkey_output = lambda run, script: "Events injected: 1\n// Monkey finished\n"
        result = r.run()
        self.assertEqual(events.position(r.device.burst_scripts[0], 1), 0)  # the first event is not begun after one injected
        self.assertEqual((result["state"], len(result["bursts"]), r.device.bursts_run), ("error", 1, 1))
        self.assertIn("no progress", result["reason"])

    def test_an_event_list_that_is_not_written_ends_the_test_as_error(self):
        r = rig(self, events_planned=300)
        r.device.writes = False
        result = r.run()
        self.assertEqual(result["state"], "error")
        self.assertIn("is the storage of the device full?", result["reason"])
        self.assertEqual(r.device.bursts_run, 0)
        self.assertNotIn(MONKEY, r.device.log)
        self.assertEqual(result["events"]["sent"], 0)

    def test_an_exception_inside_strata_ends_only_this_test_as_error(self):
        r = rig(self, events_planned=100)
        with mock.patch.object(events, "make_burst", side_effect=RuntimeError("boom")):
            result = r.run()
        self.assertEqual((result["state"], result["reason"]), ("error", "Strata error: RuntimeError: boom"))
        self.assertEqual([e["type"] for e in r.events()][-1], "test-ended")
        self.assertEqual(r.events("test-ended")[0]["state"], "error")

    def test_a_failing_hook_costs_the_hook_not_the_test(self):
        def broken(*args):
            raise ValueError("detector failed")

        r = rig(self, events_planned=100, hooks=types.SimpleNamespace(boundary=broken, test_ended=broken))
        result = r.run()
        self.assertEqual(result["state"], "passed")
        self.assertEqual(len(r.events("strata-error")), 2)
        self.assertIn("hook boundary: ValueError: detector failed", result["notes"])  # a report shows a blind detector
        self.assertIn("hook test_ended: ValueError: detector failed", result["notes"])
        self.assertEqual(result["notes"].count("hook boundary: ValueError: detector failed"), 1)  # not once a burst

    def test_screen_that_does_not_open_ends_aborted_with_its_reason(self):
        r = rig(self, events_planned=100)
        r.device.answers[OPEN] = read("am-start-error.txt")
        result = r.run()
        self.assertEqual(result["state"], "aborted")
        self.assertEqual(result["screen"]["confirmed"], "not-opened")
        self.assertIn("The app could not start it", result["reason"])
        self.assertEqual(r.device.bursts_run, 0)
        self.assertIsNone(result["metrics"])
        self.assertEqual(r.events("test-ended")[0]["state"], "aborted")

    def test_a_screen_that_never_comes_to_the_front_ends_aborted(self):
        r = rig(self, events_planned=100)
        r.device.answers[FRONT] = HOME
        result = r.run()
        self.assertEqual(result["state"], "aborted")
        self.assertIn(f"Expected {MAIN} in front", result["reason"])

    def test_login_screen_at_start_ends_the_test_at_once(self):
        r = rig(self, events_planned=100)
        r.device.answers[FRONT] = LOGIN
        result = r.run()
        self.assertEqual((result["state"], result["reason"], result["signal"]), ("aborted", "logged out", "logged-out"))
        self.assertEqual(r.device.bursts_run, 0)


class BoundaryTest(unittest.TestCase):
    def test_boundary_reopen_is_counted(self):
        r = rig(self, events_planned=200, recipe={"stay": "stay"})

        def leave(run, script):
            if r.device.bursts_run == 1:  # the first burst: its first step leaves, the front read stops the next one
                r.device.answers[FRONT] = HOME
                r.device.on(OPEN, lambda: r.device.answers.update({FRONT: MAIN_FRONT}))

        r.device.monkey_output = lambda run, script: leave(run, script)
        result = r.run()
        self.assertEqual((result["state"], result["reopens"]), ("passed", 1))
        reopened = [b["reopened"] for b in result["bursts"]]
        self.assertEqual((reopened[0], any(reopened[1:])), (True, False))  # the cut burst sent less, so more bursts follow
        reads = [r.device.log[i] for i in boundary_commands(r.device)]
        self.assertGreater(len(reads), 2)
        self.assertEqual(["dumpsys meminfo" in line for line in reads], [False] * (len(reads) - 1) + [True])

    def test_a_lock_or_a_logged_out_screen_at_a_boundary_ends_input(self):
        for name, front, reason, signal in (("locked", LAUNCHER, "screen locked", "locked"),
                                            ("logged out", LOGIN, "logged out", "logged-out")):
            with self.subTest(name):
                r = rig(self, events_planned=300)

                def gone(run, script, r=r, front=front, name=name):
                    r.device.answers[FRONT] = front
                    if name == "locked":
                        r.device.answers[LOCK] = read("window-locked.txt")

                r.device.monkey_output = lambda run, script: gone(run, script)
                result = r.run()
                self.assertEqual((result["state"], result["reason"], result["signal"]), ("aborted", reason, signal))
                self.assertEqual(r.device.bursts_run, 1)

    def test_an_escaped_setting_is_a_finding_of_its_burst(self):
        r = rig(self, events_planned=200)

        def wifi_off(run, script):
            if run == 1:
                r.device.answers[GUARD] = (WRITTEN / "guard" / "guard-wifi-off.txt").read_text(encoding="utf-8")
                r.device.on("svc wifi enable", lambda: r.device.answers.update(
                    {GUARD: (WRITTEN / "guard" / "guard-before.txt").read_text(encoding="utf-8")}))

        r.device.monkey_output = lambda run, script: wifi_off(run, script)
        result = r.run()
        self.assertEqual(result["bursts"][0]["escaped"][0]["setting"], "global wifi_on")
        self.assertEqual(result["bursts"][1]["escaped"], [])
        self.assertEqual((result["state"], result["findings"][0]["kind"]), ("found", "input-escaped"))


class LimitTest(unittest.TestCase):
    def test_test_time_limit_ends_the_test(self):
        table = stressor()
        r = rig(self, events_planned=1000, test_extra={"maxSeconds": 50}, recipe={"stressors": {"fake": 1.0}},
                stressors={"fake": table})
        timed = set()  # 30 s per burst, not per step

        def slow(run, script):
            if r.device.bursts_run not in timed:
                timed.add(r.device.bursts_run)
                r.clock.sleep(30)

        r.device.monkey_output = slow
        result = r.run()
        self.assertEqual(len(result["bursts"]), 2)
        self.assertEqual([s["burst"] for s in result["stressors"]], [1])  # none after the burst that met the limit
        self.assertEqual(len(table["calls"]), 1)
        self.assertEqual(result["state"], "passed")
        self.assertEqual(result["reason"], "time limit reached")
        self.assertEqual(result["events"], {"planned": 1000, "sent": 102})  # the burst that met the limit ends after its step
        reads = [r.device.log[i] for i in boundary_commands(r.device)]
        self.assertEqual(["dumpsys meminfo" in line for line in reads], [False, True])  # the burst that met the limit

    def test_a_test_that_covers_its_screen_taps_scrolls_and_ends(self):
        recipe = {"aim": "elements", "coverage": True, "tapsPerStep": 1, "burst": 2, "mix": {"tap": 1}}
        r = rig(self, events_planned=40, recipe=recipe)
        r.device.answers[CAT_DUMP] = ('<hierarchy><node bounds="[0,0][1080,1920]"><node text="A" clickable="true" bounds="[100,500][900,600]"/>'
                                      '<node text="B" clickable="true" bounds="[100,700][900,800]"/></node></hierarchy>')
        result = r.run()
        self.assertEqual((result["state"], result["reason"]), ("passed", "every button was tapped"))
        self.assertEqual(result["coverage"], {"seen": 2, "tapped": 2, "firstTime": 2, "complete": True})
        self.assertEqual([b.get("tapped") for b in result["bursts"]], [["A", "B"], ["A"]])
        sent = [line for text in r.device.scripts for line in text.splitlines() if line.startswith(("Tap", "Drag"))]
        self.assertEqual([line.split("(")[0] for line in sent], ["Tap", "Tap", "Drag", "Tap"])
        again = rig(self, events_planned=40, recipe=recipe).run()  # its screen cannot be read
        self.assertEqual((again["state"], again["coverage"]["seen"]), ("aborted", 0))
        self.assertNotIn("coverage", rig(self, events_planned=40, recipe={"mix": {"tap": 1}}).run())

    def test_the_recipes_own_limit_counts_when_the_engine_gave_none(self):
        r = rig(self, events_planned=1000, recipe={"maxMinutes": 1})
        timed = set()  # 40 s per burst, not per step

        def slow(run, script):
            if r.device.bursts_run not in timed:
                timed.add(r.device.bursts_run)
                r.clock.sleep(40)

        r.device.monkey_output = slow
        self.assertEqual(len(r.run()["bursts"]), 2)

    def test_stop_request_finishes_the_burst_and_signals_stopped(self):
        table = stressor()
        r = rig(self, events_planned=1000, recipe={"stressors": {"fake": 1.0}}, stressors={"fake": table})
        r.device.monkey_output = lambda run, script: setattr(r, "stop_value", 1)
        result = r.run()
        self.assertEqual((table["calls"], result["stressors"]), ([], []))  # no stressor after a stop request
        self.assertEqual(len(result["bursts"]), 1)
        self.assertEqual(result["bursts"][0]["injected"] > 0, True)
        self.assertEqual((result["state"], result["reason"], result["signal"]), ("aborted", "stopped on request", "stopped"))
        self.assertEqual(len(r.events("burst")), 1)


class ReplayTest(unittest.TestCase):
    def first_run(self, test):
        table = stressor()
        made = rig(self, events_planned=300, recipe={"stressors": {"fake": 1.0}}, stressors={"fake": table})
        made.run_result = made.run()
        return made, table

    def replay_of(self, made, folder_name="t1"):
        result = made.run_result
        return {"folder": str(made.folder),
                "bursts": [{"n": b["n"], "eventsFile": b["eventsFile"]} for b in result["bursts"]],
                "stressors": [{"burst": s["burst"], "name": s["name"], "values": s["values"]} for s in result["stressors"]]}

    def test_replay_resends_the_saved_lists_and_stressors_unchanged(self):
        first, table = self.first_run(None)
        replay = self.replay_of(first)
        again_table = stressor()
        second = rig(self, events_planned=300, recipe={"stressors": {"fake": 0.0}}, seed=99, stressors={"fake": again_table},
                     test_extra={"replay": replay})
        with mock.patch.object(events, "make_burst", side_effect=AssertionError("nothing is generated")):
            result = second.run()
        self.assertEqual(second.device.burst_scripts, first.device.burst_scripts)
        self.assertEqual(again_table["calls"], table["calls"])  # the recorded values, not drawn again
        self.assertEqual([s["values"] for s in result["stressors"]], [s["values"] for s in first.run_result["stressors"]])
        self.assertEqual(result["events"]["sent"], 300)
        self.assertEqual([b["eventsFile"] for b in result["bursts"]], ["bursts/b001.mks", "bursts/b002.mks", "bursts/b003.mks"])
        self.assertEqual((second.folder / "bursts" / "b002.mks").read_bytes(), (first.folder / "bursts" / "b002.mks").read_bytes())
        self.assertEqual(second.device.log.count(events.AREA_COMMAND), 0)
        reads = [second.device.log[i] for i in boundary_commands(second.device)]
        self.assertEqual(["dumpsys meminfo" in line for line in reads], [False, False, True])

    def test_until_first_stops_after_the_first_burst_with_a_finding(self):
        first, table = self.first_run(None)
        replay = self.replay_of(first)
        replay["untilFirst"] = True
        second = rig(self, events_planned=300, test_extra={"replay": replay},
                     hooks=types.SimpleNamespace(boundary=lambda test_id, n: [{"kind": "leak"}] if n == 2 else []),
                     stressors={"fake": stressor()})
        result = second.run()
        self.assertEqual(len(result["bursts"]), 2)
        self.assertEqual(result["state"], "found")
        self.assertEqual(result["events"]["sent"], 200)
        self.assertEqual(len(result["stressors"]), 1)  # the one after burst 1; none after the burst that found it

    def test_a_replay_without_a_recorded_seed_does_not_invent_one(self):
        first, table = self.first_run(None)
        replay = self.replay_of(first)
        second = rig(self, events_planned=300, test_extra={"replay": replay}, stressors={"fake": stressor()})
        result = second.run()
        self.assertEqual([b["seed"] for b in result["bursts"]], [None, None, None])
        self.assertEqual([e["seed"] for e in second.events("burst")], [None, None, None])
        replay["bursts"][0]["seed"] = 1234
        third = rig(self, events_planned=300, test_extra={"replay": replay}, stressors={"fake": stressor()})
        self.assertEqual(third.run()["bursts"][0]["seed"], 1234)

    def test_a_recorded_stressor_this_device_cannot_do_is_not_applied(self):
        first, table = self.first_run(None)
        second = rig(self, events_planned=300, test_extra={"replay": self.replay_of(first)}, stressors={})
        result = second.run()
        self.assertEqual([s["effect"] for s in result["stressors"]], ["no-effect", "no-effect"])


class EventsTest(unittest.TestCase):
    def test_burst_and_stressor_events_hold_seed_file_injected_and_values(self):
        table = stressor()
        r = rig(self, events_planned=200, recipe={"stressors": {"fake": 1.0}}, stressors={"fake": table})
        result = r.run()
        self.assertEqual(r.events("test-started")[0]["test"], "t1")
        burst_events = r.events("burst")
        self.assertEqual([e["burst"] for e in burst_events], [1, 2])
        for event, burst in zip(burst_events, result["bursts"]):
            self.assertEqual((event["seed"], event["eventsFile"], event["injected"], event["events"]),
                             (events.burst_seed(7, event["burst"]), burst["eventsFile"], burst["injected"], 100))
            self.assertEqual(event["seed"], burst["seed"])
        (stress,) = r.events("stressor")
        self.assertEqual((stress["burst"], stress["name"], stress["label"], stress["effect"]), (1, "fake", "fake thing", "applied"))
        self.assertEqual(stress["values"], table["calls"][0])
        self.assertEqual(stress["values"], result["stressors"][0]["values"])
        kinds = [e["type"] for e in r.events()]
        self.assertEqual(kinds, ["test-started", "burst", "stressor", "burst", "test-ended"])
        self.assertEqual(r.events("test-ended")[0]["state"], "passed")

    def test_the_hooks_are_called_and_the_result_is_complete(self):
        calls = []
        hooks = types.SimpleNamespace(test_started=lambda test, folder: calls.append(("started", test["id"], Path(folder).name)),
                                      test_ended=lambda result: calls.append(("ended", result["state"])))
        r = rig(self, events_planned=100, hooks=hooks)
        result = r.run()
        self.assertEqual(calls, [("started", "t1", "t1"), ("ended", "passed")])
        for key in ("id", "n", "screen", "recipe", "seed", "events", "state", "reason", "findingIds", "findings", "metrics",
                    "bursts", "stressors", "recoveries", "reopens", "signal", "flow"):
            self.assertIn(key, result)
        self.assertEqual(result["screen"], {"id": "Main", "confirmed": "confirmed"})
        self.assertIsNotNone(result["metrics"])
        self.assertEqual(result["metrics"]["launchMs"], [812])
        self.assertIn("edge zones not readable; fixed margins used", result["notes"])


class NewHooksTest(unittest.TestCase):
    def recording(self, **extra):
        calls = []

        def note(name):
            return lambda *args: calls.append((name,) + tuple(args))

        names = ("test_started", "opened", "burst_started", "measured", "boundary", "test_ended")
        parts = {name: note(name) for name in names}
        parts.update(extra)
        return calls, types.SimpleNamespace(**parts)

    def test_new_hooks_are_called_in_order_around_each_burst(self):
        calls, hooks = self.recording()
        r = rig(self, events_planned=200, hooks=hooks)
        sep = measure.SEPARATOR
        r.device.answers[measure.boundary_command(PACKAGE, [4321])] = f"\n{sep}\n\n{sep}\n  PID   RSS NAME\n 4321 150000 {PACKAGE}\n"
        r.run()
        self.assertEqual([c[0] for c in calls], ["test_started", "opened", "burst_started", "measured", "boundary",
                                                 "burst_started", "measured", "boundary", "test_ended"])
        self.assertEqual([c[1:] for c in calls if c[0] == "burst_started"], [("t1", 1), ("t1", 2)])
        self.assertEqual([c[1:] for c in calls if c[0] == "measured"], [("t1", 1, [4321]), ("t1", 2, [4321])])
        self.assertEqual([c[1:] for c in calls if c[0] == "boundary"], [("t1", 1), ("t1", 2)])
        opened = [c for c in calls if c[0] == "opened"][0]
        self.assertEqual((opened[1], opened[2].state, opened[2].activity), ("t1", "confirmed", MAIN))

    def test_burst_started_comes_right_before_monkey_and_measured_right_after_the_reading(self):
        r = rig(self, events_planned=100)
        seen = {}
        r.session.hooks = types.SimpleNamespace(
            burst_started=lambda test_id, n: seen.update(started=len(r.device.log)),
            measured=lambda test_id, n, pids: seen.update(measured=len(r.device.log)),
            boundary=lambda test_id, n: seen.update(boundary=len(r.device.log)))
        r.run()
        heredoc = [i for i, line in enumerate(r.device.log) if line.startswith(HEREDOC)][0]
        self.assertLessEqual(seen["started"], r.index(MONKEY))
        self.assertLessEqual(seen["started"], heredoc)  # the watcher is up before the first step is put on the device
        self.assertLessEqual(seen["started"], r.index(FRONT_TASK))  # and before the front is read for it
        self.assertEqual(len(boundary_commands(r.device)), 1)
        self.assertLess(boundary_commands(r.device)[0], seen["measured"])
        self.assertEqual(seen["measured"], seen["boundary"])  # `measured` is the last thing before `boundary`

    def test_opened_is_called_again_for_a_reopen_after_a_recovery(self):
        calls, hooks = self.recording(boundary=lambda test_id, n: [{"kind": "crash", "signature": "s"}] if n == 1 else [])
        r = rig(self, events_planned=200, hooks=hooks)
        r.run()
        self.assertEqual([c[0] for c in calls].count("opened"), 2)
        order = [c[0] for c in calls]
        self.assertLess(order.index("measured"), order.index("opened", 2))  # the reopen follows burst 1

    def test_hooks_without_the_new_names_behave_as_before(self):
        hooks = types.SimpleNamespace(test_started=lambda test, folder: None, test_ended=lambda result: None,
                                      boundary=lambda test_id, n: [])
        r = rig(self, events_planned=200, hooks=hooks)
        result = r.run()
        self.assertEqual((result["state"], result["events"]["sent"], len(result["bursts"])), ("passed", 200, 2))
        self.assertEqual([e["type"] for e in r.events()], ["test-started", "burst", "burst", "test-ended"])

    def test_a_burst_started_answer_with_an_abort_ends_the_test_before_monkey_runs(self):
        for signal in (None, "backend"):
            with self.subTest(signal=signal):
                calls, hooks = self.recording(burst_started=lambda test_id, n: {"abort": "log not readable", "signal": signal})
                r = rig(self, events_planned=200, hooks=hooks)
                result = r.run()
                self.assertEqual((result["state"], result["reason"], result["signal"]), ("aborted", "log not readable", signal))
                self.assertFalse([c for c in r.device.log if c.startswith("monkey ")])
                self.assertEqual([c[0] for c in calls], ["test_started", "opened", "test_ended"])
                self.assertEqual(result["events"]["sent"], 0)

    def test_a_hook_that_raises_costs_that_hook_only(self):
        def broken(*args):
            raise RuntimeError("no")

        r = rig(self, events_planned=100, hooks=types.SimpleNamespace(opened=broken, measured=broken))
        result = r.run()
        self.assertEqual((result["state"], result["events"]["sent"]), ("passed", 100))
        self.assertTrue(any("hook measured" in note for note in result["notes"]))

    def test_a_burst_started_that_raises_sends_no_input(self):
        """The watcher failed: nobody can say the backend is safe (fail closed), the note says which hook broke."""
        def broken(*args):
            raise RuntimeError("no")

        r = rig(self, events_planned=100, hooks=types.SimpleNamespace(burst_started=broken))
        result = r.run()
        self.assertEqual((result["state"], result["reason"], result["signal"], result["events"]["sent"]),
                         ("aborted", "hook failed: the backend cannot be watched", None, 0))
        self.assertFalse([c for c in r.device.log if c.startswith("monkey ")])
        self.assertTrue(any("hook burst_started" in note for note in result["notes"]))

    def test_notes_a_hook_adds_to_the_result_are_kept(self):
        hooks = types.SimpleNamespace(test_ended=lambda result: result.setdefault("notes", []).append("from the observer"))
        r = rig(self, events_planned=100, hooks=hooks)
        result = r.run()
        self.assertIn("from the observer", result["notes"])
        self.assertIn("edge zones not readable; fixed margins used", result["notes"])


class FakeFeed:
    def lines(self):
        return iter(())

    def alive(self):
        return False

    def reason(self):
        return "the feed ended"

    def stop(self):
        pass


class Part:
    """A hook part of the run that is not the observer (the manifest writer has no `burst_started`; this one can have it)."""

    def __init__(self, burst_started=None):
        self.calls = []
        if burst_started is not None:
            self.burst_started = burst_started

    def test_started(self, test, folder):
        self.calls.append("test_started")

    def opened(self, test_id, opened):
        self.calls.append("opened")

    def test_ended(self, result):
        self.calls.append("test_ended")


PIN_ACTIVITY = "com.etisalat.view.pin.PinActivity"
BACK = "input keyevent KEYCODE_BACK"
PIN_FRONT = activity(PACKAGE, PIN_ACTIVITY)


class LeaveBlockedTest(unittest.TestCase):
    """7n-1 round 4 (FR-S9, FR-K2, NFR-3): a blocked screen in front is left before Monkey, not tapped."""

    def profile(self, blocked=(PIN_ACTIVITY,)):
        return {"login_activities": ["com.etisalat.view.login.LoginActivity"], "blocked_screens": list(blocked)}

    def started_hooks(self, calls):
        return types.SimpleNamespace(burst_started=lambda test_id, n: calls.append((n, len(calls))) or None)

    def test_a_blocked_screen_left_in_front_by_a_stressor_is_left_before_the_next_burst(self):
        started, marks = [], []
        hooks = types.SimpleNamespace(burst_started=lambda test_id, n: started.append((n, len(r.device.log))))  # Back comes after

        def apply(session, values):
            marks.append(len(r.device.log))
            r.device.answers[FRONT] = PIN_FRONT

        table = stressor(apply=apply)
        r = rig(self, events_planned=200, recipe={"stressors": {"fake": 1.0}}, stressors={"fake": table},
                profile=self.profile(), hooks=hooks)
        r.device.on(BACK, lambda: r.device.answers.update({FRONT: MAIN_FRONT}))
        result = r.run()
        self.assertEqual((result["state"], len(result["bursts"])), ("passed", 2))
        back = r.index(BACK)
        self.assertGreater(back, marks[0])  # after the stressor
        self.assertLess(back, r.device.burst_runs[1][0])  # before the second burst's first Monkey
        self.assertGreater(back, started[1][1])  # and after the hook `burst_started` of burst 2: the watcher is up first
        self.assertEqual(r.indexes(BACK), [back])
        self.assertTrue(any("blocked screen %s was in front before a burst: Back" % PIN_ACTIVITY in n
                            for n in result["notes"]))

    def test_a_blocked_screen_that_back_and_a_reopen_cannot_leave_ends_the_test_before_monkey(self):
        started, cuts = [], []
        hooks = types.SimpleNamespace(burst_started=lambda test_id, n: started.append(n),
                                      burst_cut=lambda test_id, n: cuts.append(n))
        r = rig(self, events_planned=200, recipe={"stressors": {"fake": 1.0}},
                stressors={"fake": stressor(apply=lambda session, values: r.device.answers.update({FRONT: PIN_FRONT}))},
                profile=self.profile(), hooks=hooks)
        result = r.run()
        self.assertEqual(result["state"], "aborted")
        self.assertEqual(result["reason"], "blocked screen %s in front before a burst, after Back and a reopen" % PIN_ACTIVITY)
        self.assertEqual((r.device.bursts_run, started, cuts), (1, [1, 2], [1]))  # burst 2 started, Monkey did not run for it
        self.assertEqual(r.events("strata-error"), [])

    def test_no_front_read_before_a_burst_without_blocked_screens(self):
        base = rig(self, events_planned=200)
        base_result = base.run()
        for blocked in ([], None):
            with self.subTest(blocked=blocked):
                profile = {"login_activities": ["com.etisalat.view.login.LoginActivity"]}
                if blocked is not None:
                    profile["blocked_screens"] = blocked
                r = rig(self, events_planned=200, profile=profile)
                r.run()
                self.assertEqual(len(r.indexes(FRONT)), len(base.indexes(FRONT)))
        listed = rig(self, events_planned=200, profile=self.profile(["com.etisalat.NeverInFront"]))
        result = listed.run()
        self.assertEqual(len(listed.indexes(FRONT)) - len(base.indexes(FRONT)), len(result["bursts"]))
        self.assertEqual(len(result["bursts"]), len(base_result["bursts"]))


class FrontBeforeBurstTest(unittest.TestCase):
    """7n-1 round 5 (FR-S9, NFR-3): the front is read after `burst_started`; an unreadable one is a note, not a stop."""

    def profile(self, blocked=(PIN_ACTIVITY,)):
        return {"login_activities": ["com.etisalat.view.login.LoginActivity"], "blocked_screens": list(blocked)}

    def one_shot_front(self, r, state, value):
        """The first FRONT read after `state["armed"]` is set answers `value` (an Exception is raised); later ones are normal."""
        def act():
            if state["armed"]:
                state["armed"], state["restore"] = False, True
                if isinstance(value, Exception):
                    raise value
                r.device.answers[FRONT] = value
            elif state["restore"]:
                state["restore"] = False
                r.device.answers[FRONT] = MAIN_FRONT
        r.device.on(FRONT, act)

    def test_a_burst_start_abort_sends_no_back_and_reads_no_front(self):
        marks = []

        def abort(test_id, n):
            marks.append(len(r.device.log))
            r.device.answers[FRONT] = PIN_FRONT
            return {"abort": "log not readable: the backend cannot be watched", "signal": None}

        r = rig(self, events_planned=100, profile=LeaveBlockedTest.profile(self), hooks=types.SimpleNamespace(burst_started=abort))
        result = r.run()
        self.assertEqual(result["state"], "aborted")
        after = r.device.log[marks[0]:]
        self.assertEqual([c for c in after if c in (FRONT, BACK) or c.startswith("am start")], [])
        self.assertEqual(r.device.bursts_run, 0)

    def test_the_front_is_read_after_burst_started(self):
        marks = []
        hooks = types.SimpleNamespace(burst_started=lambda test_id, n: marks.append(len(r.device.log)))
        r = rig(self, events_planned=100, profile=self.profile(["com.etisalat.NeverInFront"]), hooks=hooks)
        r.run()
        heredoc = [i for i, line in enumerate(r.device.log) if line.startswith(HEREDOC)][0]
        between = [i for i in r.indexes(FRONT) if heredoc < i < marks[0]]
        self.assertEqual(between, [])
        self.assertTrue([i for i in r.indexes(FRONT) if marks[0] <= i < r.index(MONKEY)])

    def test_an_unreadable_front_before_a_burst_is_a_note(self):
        cases = (("timeout", DeviceTimeout("slow"), "The front activity before a burst could not be read (slow)."),
                 ("no activity", "nothing here", "The front activity before a burst could not be read (no activity in the answer)."))
        for name, value, note in cases:  # (the fake keeps the bad answer until the next read of the front: that burst's step is not sent)
            with self.subTest(name):
                state = {"armed": False, "restore": False}
                hooks = types.SimpleNamespace(burst_started=lambda test_id, n: state.update(armed=n == 1))
                r = rig(self, events_planned=200, profile=self.profile(), hooks=hooks)
                self.one_shot_front(r, state, value)
                result = r.run()
                self.assertEqual(result["state"], "passed")
                self.assertEqual(result["notes"].count(note), 1)
                self.assertEqual(r.indexes(BACK), [])
                self.assertEqual(r.device.bursts_run, len(result["bursts"]) - (name == "no activity"))

    def test_a_listed_class_of_another_package_in_front_is_not_left(self):
        state = {"armed": False, "restore": False}
        hooks = types.SimpleNamespace(burst_started=lambda test_id, n: state.update(armed=n == 1))
        r = rig(self, events_planned=200, profile=self.profile(), hooks=hooks)
        self.one_shot_front(r, state, activity("other.pkg", PIN_ACTIVITY))
        result = r.run()
        self.assertEqual(r.indexes(BACK), [])
        self.assertFalse(any("before a burst" in n for n in result.get("notes", [])))
        self.assertEqual(result["state"], "passed")


class CutBurstTest(unittest.TestCase):
    """7n-1 (FR-S9, FR-K2, FR-K3): the observer stopped Monkey itself, because a blocked screen opened."""

    CUT = "blocked screen com.etisalat.view.pin.PinActivity opened"
    ABORTED = "** Monkey aborted due to error.\nEvents injected: 1\n"

    def hooks(self, cut, calls=None):
        calls = [] if calls is None else calls
        return types.SimpleNamespace(
            burst_cut=lambda test_id, n: calls.append(("burst_cut", test_id, n)) or cut(n),
            boundary=lambda test_id, n: calls.append(("boundary", test_id, n)) or [])

    def test_a_burst_cut_by_strata_is_not_a_strata_error(self):
        calls = []
        r = rig(self, events_planned=200, hooks=self.hooks(lambda n: self.CUT if n == 1 else None, calls))
        r.device.monkey_output = lambda run, script: self.ABORTED if run == 1 else None
        result = r.run()
        self.assertEqual((result["state"], result["reason"]), ("passed", None))
        self.assertEqual(r.events("strata-error"), [])
        self.assertEqual(result["bursts"][0]["cut"], self.CUT)
        self.assertNotIn("cutError", result["bursts"][0])  # what stopping Monkey leaves behind is expected
        self.assertNotIn("cut", result["bursts"][1])
        self.assertEqual([e.get("cut") for e in r.events("burst")][:2], [self.CUT, None])
        self.assertEqual(calls[:2], [("burst_cut", "t1", 1), ("boundary", "t1", 1)])  # the boundary ran

    def test_what_ends_a_test_is_redacted_like_everything_else_that_is_written(self):
        from strata.monkey import MonkeyResult
        r = rig(self, events_planned=100, profile={"redact_patterns": ["TICKET-[0-9]+"]})
        words = "token=Zq7xK9aBqW4d for 01012345678 of TICKET-12345\n// Monkey finished"
        with mock.patch.object(monkey, "run", return_value=MonkeyResult(4, False, None, None, None, words)):
            result = r.run()
        self.assertEqual(result["state"], "error")
        written = json.dumps([result, r.events("strata-error")])
        self.assertIn("Monkey finished", written)
        for secret in ("Zq7xK9aBqW4d", "01012345678", "TICKET-12345"):
            self.assertNotIn(secret, written)

    def test_the_expected_results_of_a_stop_leave_no_cut_error(self):
        for name, output in (("killed: no summary", "garbage"), ("did not finish", self.ABORTED)):
            with self.subTest(name):
                r = rig(self, events_planned=100, hooks=self.hooks(lambda n: self.CUT if n == 1 else None))
                r.device.monkey_output = lambda run, script, output=output: output if run == 1 else None
                result = r.run()
                self.assertEqual(result["bursts"][0]["cut"], self.CUT)
                self.assertNotIn("cutError", result["bursts"][0])
                self.assertEqual(r.events("strata-error"), [])

    def test_a_real_error_of_a_cut_burst_is_kept_redacted_and_short(self):
        from strata.monkey import MonkeyResult
        for name, error, expected in (
                ("not written", "the event list was not written to the device", "the event list was not written to the device"),
                ("secret", "adb said Authorization: Bearer abc.def.ghi", "abc.def.ghi"),
                ("long", "x" * 500, None),
                ("injected none", "Monkey injected no events although 100 were listed", None),
                ("profile pattern", "shell said TICKET-12345 failed", "TICKET-12345"),
                ("printed with a semicolon", "Monkey printed something unexpected: a; b", None)):
            with self.subTest(name):
                profile = {"login_activities": ["com.etisalat.view.login.LoginActivity"]}
                if name == "profile pattern":
                    self.assertIn("TICKET-12345", redact.redact(error))  # the built-in rules alone leave it
                    profile["redact_patterns"] = ["TICKET-[0-9]+"]
                r = rig(self, events_planned=100, profile=profile,
                        hooks=self.hooks(lambda n: self.CUT if n == 1 else None))
                fake = MonkeyResult(1, True, None, None, error, "")
                with mock.patch.object(monkey, "run", return_value=fake):
                    result = r.run()
                if name == "printed with a semicolon":
                    self.assertNotIn("cutError", result["bursts"][0])
                    continue
                kept = result["bursts"][0]["cutError"]
                self.assertLessEqual(len(kept), 200)
                if name == "not written":
                    self.assertEqual(kept, expected)
                elif name == "secret":
                    self.assertNotIn(expected, kept)
                    self.assertIn("adb said", kept)
                elif name == "long":
                    self.assertEqual(len(kept), 200)
                elif name == "injected none":
                    self.assertTrue(kept.startswith("Monkey injected no events"))
                elif name == "profile pattern":
                    self.assertNotIn(expected, kept)
                    self.assertIn("shell said", kept)

    def test_a_cut_burst_goes_on_to_measure_and_check_the_boundary(self):
        r = rig(self, events_planned=100, hooks=self.hooks(lambda n: self.CUT))
        r.device.monkey_output = lambda run, script: "Events injected: 1\n// Monkey finished\n"
        result = r.run()  # no "made no progress" error: Strata cut it
        self.assertEqual(r.events("strata-error"), [])
        self.assertEqual(result["bursts"][0]["cut"], self.CUT)
        self.assertEqual(len(boundary_commands(r.device)), len(result["bursts"]))

    def test_three_empty_cut_bursts_end_the_test(self):
        r = rig(self, events_planned=1000, hooks=self.hooks(lambda n: self.CUT))
        r.device.monkey_output = lambda run, script: "Events injected: 1\n// Monkey finished\n"
        result = r.run()
        self.assertEqual(events.position(r.device.burst_scripts[0], 1), 0)
        self.assertEqual((result["state"], result["reason"]), ("aborted", self.CUT + " 3 times before any input landed"))
        self.assertEqual((len(result["bursts"]), r.device.bursts_run, result["events"]["sent"]), (3, 3, 0))
        self.assertEqual(r.events("strata-error"), [])

    def test_a_cut_burst_that_landed_input_resets_the_count(self):
        def cut(n):
            return self.CUT if n <= 5 else None

        def output(run, script):
            return "Events injected: 1\n// Monkey finished\n" if r.device.bursts_run in (1, 2, 4, 5) else None

        r = rig(self, events_planned=1000, hooks=self.hooks(cut))
        r.device.monkey_output = output
        result = r.run()
        self.assertEqual(result["state"], "passed")  # empty cuts 1, 2, then input landed, then 1, 2, then no cut
        self.assertEqual(r.events("strata-error"), [])

    def test_without_burst_cut_nothing_changes(self):
        for name, hooks in (("no hook", None), ("answers None", self.hooks(lambda n: None)), ("answers empty", self.hooks(lambda n: ""))):
            with self.subTest(name):
                r = rig(self, events_planned=1000, hooks=hooks)
                r.device.monkey_output = lambda run, script: self.ABORTED
                result = r.run()
                self.assertEqual((result["state"], len(result["bursts"])), ("error", 1))
                self.assertNotIn("cut", result["bursts"][0])
                self.assertEqual(len(r.events("strata-error")), 1)

    def test_a_broken_burst_cut_hook_is_a_note_and_the_burst_is_judged_as_before(self):
        def broken(test_id, n):
            raise RuntimeError("watcher gone")

        r = rig(self, events_planned=1000, hooks=types.SimpleNamespace(burst_cut=broken))
        r.device.monkey_output = lambda run, script: self.ABORTED
        result = r.run()
        self.assertEqual(result["state"], "error")
        self.assertTrue(any("burst_cut" in e["detail"] for e in r.events("strata-error")))


def task(package, name, depth=2, number=312):
    """What FRONT_TASK_COMMAND answers: the resumed activity and `depth` records of its task."""
    record = f"ActivityRecord{{1a2b3c4 u0 {package}/{name} t{number}}}"
    return (f"  topResumedActivity={record}\n" + "".join(f"    * Hist  #{i}: {record}\n" for i in range(depth))
            + f"    ResumedActivity: {record}\n")


MAIN_TASK = task(PACKAGE, MAIN)
LAUNCHER_TASK = task("com.miui.home", "com.miui.home.launcher.Launcher", 1, 1)
PIN_TASK = task(PACKAGE, PIN_ACTIVITY)
HOME_TASK = task(PACKAGE, "com.etisalat.view.home.HomeActivity")
STEP_RECIPE = {"burst": 45, "mix": {"tap": 100}}   # 45 taps: three steps of 20, 20 and 5
BACKS_RECIPE = {"burst": 20, "mix": {"tap": 50, "back": 50}}


class StepLoopTest(unittest.TestCase):
    """T-005 step 1b: a burst goes out in steps, the front and the task depth are read before each, input stops when
    it is not the app's own screen, and Back goes in only where it cannot leave the app."""

    CUT = "blocked screen com.etisalat.view.pin.PinActivity opened"

    def test_the_front_is_read_before_every_step(self):
        r = rig(self, recipe=STEP_RECIPE, events_planned=45)
        r.run()
        log = r.device.log
        self.assertEqual(r.device.runs, 3)
        for run in r.indexes(MONKEY):
            read = max(i for i, line in enumerate(log[:run]) if line == FRONT_TASK)
            between = [line for line in log[read + 1:run] if not line.startswith(HEREDOC)]
            self.assertEqual(between, [])  # nothing but the event list between the read and the run
            self.assertTrue(any(line.startswith(HEREDOC) for line in log[read + 1:run]))
        self.assertEqual([events.count_events(text) for text in r.device.scripts], [20, 20, 5])
        self.assertEqual(log.count(FRONT_TASK), 3)

    def test_a_back_with_one_screen_in_the_task_is_left_out(self):
        r = rig(self, recipe=BACKS_RECIPE, events_planned=20)
        r.device.depth = 1
        result = r.run()
        written = (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")
        backs = events._script_lines(written).count(events.BACK_LINE)
        self.assertGreater(backs, 0)
        sent = [line for text in r.device.scripts for line in events._script_lines(text)]
        self.assertNotIn(events.BACK_LINE, sent)
        self.assertEqual(result["bursts"][0]["backSkipped"], backs)
        events_only = lambda lines: [line for line in lines if events._kind(line) != "RunCmd"]  # a marker may go with a left-out Back
        self.assertEqual(events_only(sent), [line for line in events_only(events._script_lines(written)) if line != events.BACK_LINE])
        self.assertEqual(result["bursts"][0]["eventsFile"], "bursts/b001.mks")
        self.assertEqual((result["state"], result["events"]["sent"]), ("passed", 20))  # a left-out Back still spends its place

    def test_a_back_with_two_screens_in_the_task_is_sent(self):
        r = rig(self, recipe={**BACKS_RECIPE, "stay": "roam"}, events_planned=20)
        r.device.depth = 2
        result = r.run()
        written = (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")
        sent = [line for text in r.device.scripts for line in events._script_lines(text)]
        self.assertEqual(sent, events._script_lines(written))
        self.assertGreater(sent.count(events.BACK_LINE), 0)
        self.assertNotIn("backSkipped", result["bursts"][0])

    def test_another_app_in_front_stops_the_burst_before_the_next_step(self):
        r = rig(self, recipe=STEP_RECIPE, events_planned=45)
        r.device.task_answers = [MAIN_TASK, LAUNCHER_TASK]
        r.device.on(OPEN, lambda: r.device.answers.update({FRONT: MAIN_FRONT}))
        r.device.monkey_output = lambda run, script: r.device.answers.update({FRONT: LAUNCHER}) if run == 1 else None
        result = r.run()
        first = result["bursts"][0]
        self.assertEqual(r.device.groups.count(r.device.groups[0]), 1)  # Monkey ran once for the first burst
        self.assertTrue(first["cut"].startswith("input left the app:"), first["cut"])
        self.assertIn("com.miui.home/com.miui.home.launcher.Launcher", first["cut"])
        self.assertEqual(r.events("burst")[0]["cut"], first["cut"])
        self.assertTrue(first["reopened"])  # the boundary check reopens the screen
        self.assertEqual(first["injected"], sum(events._cost(line) for line in events._script_lines(r.device.scripts[0])))

    def test_a_blocked_screen_in_front_stops_the_burst(self):
        profile = {"login_activities": ["com.etisalat.view.login.LoginActivity"], "blocked_screens": [PIN_ACTIVITY]}
        r = rig(self, recipe=STEP_RECIPE, events_planned=45, profile=profile)
        r.device.task_answers = [MAIN_TASK, PIN_TASK]
        r.device.on(BACK, lambda: r.device.answers.update({FRONT: MAIN_FRONT}))
        r.device.monkey_output = lambda run, script: r.device.answers.update({FRONT: PIN_FRONT}) if run == 1 else None
        result = r.run()
        self.assertEqual(r.device.groups.count(r.device.groups[0]), 1)
        self.assertIn(PIN_ACTIVITY, result["bursts"][0]["cut"])
        self.assertEqual(r.events("burst")[0]["cut"], result["bursts"][0]["cut"])
        self.assertTrue(r.indexes(BACK))  # the boundary leaves the blocked screen

    def test_in_a_stay_test_another_screen_of_the_app_stops_the_burst(self):
        r = rig(self, recipe={**STEP_RECIPE, "stay": "stay"}, events_planned=45)
        r.device.task_answers = [MAIN_TASK, HOME_TASK]
        r.device.on(OPEN, lambda: r.device.answers.update({FRONT: MAIN_FRONT}))
        r.device.monkey_output = lambda run, script: r.device.answers.update({FRONT: HOME}) if run == 1 else None
        result = r.run()
        self.assertEqual(r.device.groups.count(r.device.groups[0]), 1)
        self.assertIn("com.etisalat.view.home.HomeActivity", result["bursts"][0]["cut"])
        self.assertTrue(result["bursts"][0]["reopened"])

    def test_an_unreadable_front_sends_no_step(self):
        r = rig(self, recipe=STEP_RECIPE, events_planned=45)
        r.device.task_answers = [MAIN_TASK, DeviceTimeout("slow")]
        result = r.run()
        self.assertEqual(r.device.groups.count(r.device.groups[0]), 1)  # no Monkey run for the step with no front
        self.assertTrue(any("front activity before a step could not be read (slow)" in n for n in result["notes"]))
        self.assertEqual(result["state"], "passed")  # one failure never stops the plan
        self.assertEqual(len(boundary_commands(r.device)), len(result["bursts"]))  # the boundary check ran

    def test_an_unreadable_answer_in_the_first_step_is_a_cut_not_a_loop(self):
        r = rig(self, recipe=STEP_RECIPE, events_planned=45)
        r.device.answers[FRONT_TASK] = "nothing here"
        result = r.run()
        self.assertEqual(r.device.runs, 0)
        self.assertEqual(result["state"], "aborted")  # three bursts with no input end the test, not an endless loop
        self.assertEqual(len(result["bursts"]), 3)

    def test_a_watcher_cut_between_steps_stops_the_burst(self):
        calls = []
        state = {"cut": None}
        hooks = types.SimpleNamespace(
            burst_cut_seen=lambda test_id: calls.append("seen") or state["cut"],
            burst_cut=lambda test_id, n: calls.append(("burst_cut", n)) or (self.CUT if n == 1 else None),
            boundary=lambda test_id, n: [])
        r = rig(self, recipe=STEP_RECIPE, events_planned=45, hooks=hooks)
        r.device.monkey_output = lambda run, script: state.update(cut=self.CUT if run == 1 else None)
        result = r.run()
        self.assertEqual(r.device.groups.count(r.device.groups[0]), 1)  # step 2 was not sent
        self.assertEqual(result["bursts"][0]["cut"], self.CUT)
        self.assertEqual(calls.count(("burst_cut", 1)), 1)  # `burst_cut` asked once for burst 1

    def test_a_crash_in_a_step_ends_the_burst_with_stopped_by(self):
        r = rig(self, recipe=STEP_RECIPE, events_planned=45)
        r.device.monkey_output = lambda run, script: CRASH if run == 2 else None
        result = r.run()
        first = result["bursts"][0]
        self.assertEqual(r.device.groups.count(r.device.groups[0]), 2)  # step 3 was not sent
        self.assertEqual(first["stoppedBy"]["kind"], "crash")
        first_step, second_step = r.device.scripts[:2]
        cost = sum(events._cost(line) for line in events._script_lines(first_step))
        self.assertEqual(first["injected"], cost + 7)
        reached = events.count_events(first_step) + events.position(second_step, 7)
        self.assertEqual(result["bursts"][1]["events"], 45 - reached)  # the next burst holds exactly the rest
        self.assertEqual(r.events("burst")[0]["injected"], first["injected"])

    def test_a_depth_of_zero_leaves_the_back_out(self):
        r = rig(self, recipe=BACKS_RECIPE, events_planned=20)
        r.device.answers[FRONT_TASK] = MAIN_TASK.replace("    * Hist", "    * Xist")  # a readable front, no record of its task
        result = r.run()
        sent = [line for text in r.device.scripts for line in events._script_lines(text)]
        self.assertNotIn(events.BACK_LINE, sent)
        self.assertGreater(result["bursts"][0]["backSkipped"], 0)

    def test_a_skipped_back_does_not_hide_a_cut_step_from_the_empty_cut_count(self):
        # Backs are left out (depth 1) and the watcher cuts every burst before a single event landed: three empty cuts
        hooks = types.SimpleNamespace(burst_cut=lambda test_id, n: self.CUT, boundary=lambda test_id, n: [])
        r = rig(self, recipe={"burst": 20, "mix": {"tap": 50, "back": 50}}, events_planned=1000, hooks=hooks)
        r.device.depth = 1
        r.device.monkey_output = lambda run, script: "Events injected: 1\n// Monkey finished\n"
        result = r.run()
        self.assertEqual((result["state"], len(result["bursts"])), ("aborted", 3))
        self.assertIn("3 times before any input landed", result["reason"])

    def test_markers_of_a_skipped_back_only_step_go_with_the_next_step(self):
        folder = r_folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "bursts").mkdir()
        marker = "RunCmd(log -t STRATA t1b1e2)"
        text = events.HEADER + f"Tap(1,1)\n{events.BACK_LINE}\n{marker}\n{events.BACK_LINE}\nTap(2,2)\n"
        (Path(folder.name) / "bursts" / "b001.mks").write_text(text, encoding="utf-8")
        replay = {"folder": folder.name, "bursts": [{"n": 1, "seed": None, "eventsFile": "bursts/b001.mks"}], "stressors": []}
        r = rig(self, events_planned=3, test_extra={"replay": replay})
        r.device.depth = 1
        r.run()
        self.assertEqual(r.device.scripts, [events.HEADER + "Tap(1,1)\n", events.HEADER + f"{marker}\nTap(2,2)\n"])

    def test_the_app_own_login_screen_in_front_stops_the_burst(self):
        r = rig(self, recipe={**STEP_RECIPE, "stay": "roam"}, events_planned=45)  # roam: only the login check can stop it
        r.device.task_answers = [MAIN_TASK, task(PACKAGE, "com.etisalat.view.login.LoginActivity")]
        result = r.run()
        self.assertEqual(r.device.groups.count(r.device.groups[0]), 1)
        self.assertIn("login", result["bursts"][0]["cut"])

    def test_three_bursts_that_left_before_any_input_abort_the_test(self):
        r = rig(self, recipe=STEP_RECIPE, events_planned=1000)
        r.device.answers[FRONT_TASK] = LAUNCHER_TASK
        result = r.run()
        self.assertEqual((result["state"], len(result["bursts"]), r.device.runs), ("aborted", 3, 0))
        self.assertIn("3 times before any input landed", result["reason"])
        self.assertTrue(result["reason"].startswith("input left the app:"))


class StayBackTest(unittest.TestCase):
    """T-005 step 1c (G8, D9): in a `stay` test Back goes in only when the task holds more screens than when the
    tested screen was opened; a roam test keeps the two-screen rule."""

    def sent(self, r):
        return [line for text in r.device.scripts for line in events._script_lines(text)]

    def test_a_back_at_the_opened_depth_is_left_out(self):
        r = rig(self, recipe=BACKS_RECIPE, events_planned=20)
        r.device.depth = 2
        result = r.run()
        written = (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")
        backs = events._script_lines(written).count(events.BACK_LINE)
        self.assertGreater(backs, 0)
        self.assertNotIn(events.BACK_LINE, self.sent(r))
        first = result["bursts"][0]
        self.assertEqual(first["backSkipped"], backs)
        self.assertNotIn("cut", first)
        self.assertEqual(result["reopens"], 0)
        self.assertEqual(result["events"]["sent"], 20)

    def test_a_back_above_the_opened_depth_is_sent(self):
        r = rig(self, recipe=BACKS_RECIPE, events_planned=20)
        r.device.task_answers = [MAIN_TASK]  # the first read (depth 2) is the record
        r.device.depth = 3
        result = r.run()
        self.assertIn(events.BACK_LINE, self.sent(r))
        self.assertGreater(len(r.device.scripts), 1)
        self.assertNotIn("cut", result["bursts"][0])

    def test_the_opened_depth_is_read_again_after_each_open(self):
        r = rig(self, recipe={"burst": 45, "mix": {"tap": 50, "back": 50}}, events_planned=135)
        r.device.task_answers = [MAIN_TASK, LAUNCHER_TASK]  # burst 1 opens at depth 2, then another app comes to the front
        r.device.depth = 3                                  # every read after that says 3
        r.device.on(OPEN, lambda: r.device.answers.update({FRONT: MAIN_FRONT}))
        r.device.monkey_output = lambda run, script: r.device.answers.update({FRONT: LAUNCHER}) if run == 1 else None
        result = r.run()
        self.assertTrue(result["bursts"][0]["reopened"])
        later = r.device.burst_scripts[1:]
        self.assertTrue(later)
        for text in later:
            self.assertNotIn(events.BACK_LINE, events._script_lines(text))  # the record is 3 now, not 2
        self.assertTrue(any(b.get("backSkipped") for b in result["bursts"][1:]))

    def test_the_first_step_after_an_open_never_sends_its_back(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "bursts").mkdir()
        text = events.HEADER + f"Tap(1,1)\n{events.BACK_LINE}\nTap(2,2)\n"
        (Path(folder.name) / "bursts" / "b001.mks").write_text(text, encoding="utf-8")
        replay = {"folder": folder.name, "bursts": [{"n": 1, "seed": None, "eventsFile": "bursts/b001.mks"}], "stressors": []}
        r = rig(self, events_planned=3, test_extra={"replay": replay})
        r.device.depth = 3  # the first read is the record, so the Back is at the opened depth
        result = r.run()
        self.assertEqual(r.device.scripts, [events.HEADER + "Tap(1,1)\n", events.HEADER + "Tap(2,2)\n"])
        self.assertEqual(result["bursts"][0]["backSkipped"], 1)

    def test_a_depth_that_reads_zero_never_permits_back(self):
        r = rig(self, recipe=BACKS_RECIPE, events_planned=20)
        r.device.task_answers = [task(PACKAGE, MAIN, 0)]  # the record is 0 (no Hist lines)
        r.device.depth = 1                                # every later read is 1: above 0, but only one screen
        result = r.run()
        self.assertNotIn(events.BACK_LINE, self.sent(r))
        self.assertGreater(result["bursts"][0]["backSkipped"], 0)

    def test_the_record_holds_across_bursts_with_no_reopen(self):
        r = rig(self, recipe=BACKS_RECIPE, events_planned=40)
        r.device.task_answers = [MAIN_TASK]  # burst 1 reads depth 2: the record
        r.device.depth = 3                   # burst 2 reads depth 3
        result = r.run()
        self.assertEqual(result["reopens"], 0)
        self.assertGreater(len(result["bursts"]), 1)
        self.assertNotIn(events.BACK_LINE, events._script_lines(r.device.scripts[0]))
        self.assertIn(events.BACK_LINE, events._script_lines("".join(r.device.scripts[1:])))

    def test_the_record_is_the_passing_read_when_the_first_read_is_cut(self):
        r = rig(self, recipe=BACKS_RECIPE, events_planned=40)
        r.device.task_answers = [task("com.miui.home", "com.miui.home.launcher.Launcher", 5, 1), MAIN_TASK]
        r.device.depth = 3
        result = r.run()
        self.assertTrue(result["bursts"][0]["cut"].startswith("input left the app:"))
        self.assertIn(events.BACK_LINE, self.sent(r))  # the record is 2 (the passing read), not the cut read's 5

    def test_a_roam_test_keeps_the_two_screen_rule(self):
        r = rig(self, recipe={**BACKS_RECIPE, "stay": "roam"}, events_planned=20)
        r.device.depth = 2
        result = r.run()
        written = (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")
        self.assertEqual(self.sent(r), events._script_lines(written))
        self.assertIn(events.BACK_LINE, self.sent(r))
        self.assertNotIn("backSkipped", result["bursts"][0])


class RealHooksTest(unittest.TestCase):
    """The observer inside the recorder's `Hooks`, driven by `bursts.run_test`: a test that cannot be watched sends no input."""

    def made(self, test, clock="12-16 10:00:00.500000000", other=None, observer_first=True):
        r = rig(test, events_planned=200)
        r.device.answers[CLOCK_COMMAND] = clock
        r.device.stream = lambda command: FakeFeed()
        observer = Observer(r.device, {"hosts": {"production": ["prod.example.com"]}},
                            AppFacts(PACKAGE, "1.0", 10, True, f"{PACKAGE}/{MAIN}"), CapturePolicy([], False), r.runlog,
                            Backend("test", {"production": [], "test": [], "neutral": [], "unlisted": []}, [], ""),
                            "run-20261216-100000", open_log=lambda *args, **options: types.SimpleNamespace(failed=None, gaps=[], stop=lambda: None), clock=r.clock, sleep=r.clock.sleep)
        manifest = Part()
        parts = [observer, manifest] if other is None else [observer, other] if observer_first else [other, observer]
        reports = []
        r.session.hooks = Hooks(*parts, report=lambda test_id, detail: reports.append(detail))
        return r, observer, reports

    def no_input(self, r, result, reason, signal):
        self.assertEqual((result["state"], result["reason"], result["signal"]), ("aborted", reason, signal))
        self.assertFalse([c for c in r.device.log if c.startswith("monkey ")])
        self.assertEqual(result["events"]["sent"], 0)

    def test_a_log_that_cannot_be_read_sends_no_input(self):
        r, observer, _ = self.made(self, clock="")
        self.no_input(r, r.run(), "log not readable: the backend cannot be watched", None)

    def test_a_pending_stop_sends_no_input(self):
        r, observer, _ = self.made(self)
        observer._stop = {"kind": "backend", "class": "production", "host": "prod.example.com"}
        self.no_input(r, r.run(), "backend changed: prod.example.com", "backend")

    def test_another_part_that_answers_or_raises_never_overrules_the_abort(self):
        def raises(test_id, n):
            raise RuntimeError("second part broke")

        failed = "hook failed: the backend cannot be watched"
        stop = {"kind": "backend", "class": "production", "host": "prod.example.com"}
        for name, other, first, reason, signal in (
                ("answers, after the observer", Part(lambda test_id, n: {"seen": True}), True,
                 "backend changed: prod.example.com", "backend"),
                ("raises, after the observer", Part(raises), True, failed, None),
                ("raises, before the observer", Part(raises), False, failed, None)):
            with self.subTest(name=name):
                r, observer, _ = self.made(self, other=other, observer_first=first)
                observer._stop = dict(stop)
                self.no_input(r, r.run(), reason, signal)


class EngineTest(unittest.TestCase):
    def test_the_engine_runs_this_module_by_default_and_restores_afterwards(self):
        r = rig(self, events_planned=200, recipe={"stressors": {"fake": 1.0}}, stressors={"fake": stressor()})
        run = engine.run_plan(r.session, [r.test], "test")
        self.assertEqual((run["status"], run["exitCode"], run["restored"]), ("completed", 0, True))
        self.assertEqual([t["state"] for t in run["tests"]], ["passed"])
        self.assertEqual(r.events()[-1]["type"], "run-ended")
        self.assertEqual(r.device.log.count(FORCE_STOP), 0)
        self.assertEqual(r.journal.pending(), [])


AIMED = {"aim": "elements", "burst": 40, "mix": {"tap": 50, "doubleTap": 10, "longPress": 10, "scroll": 30}, "stay": "roam"}


def point(line):
    x, y = line[line.index("(") + 1:line.index(")")].split(",")[:2]
    return int(x), int(y)


def unmarked(script):
    """An event list as it is sent: the marks that end a step stay in the file."""
    return script.replace(events.STEP_MARK + "\n", "")


class AimedBurstTest(unittest.TestCase):
    """T-005 step 2b (D4, G5, FR-S12): `"aim": "elements"` sends taps to the elements of one UI dump read before each
    step that holds a tap, after the front read and never between a step's `put_script` and its Monkey run."""

    def rig(self, xml="ui-dump-card-list.xml", **kwargs):
        r = rig(self, **{"recipe": AIMED, "events_planned": 40, **kwargs})
        if xml is not None:
            r.device.answers[CAT_DUMP] = read(xml)
        return r

    def taps(self, r):
        return [line for text in r.device.scripts for line in events._script_lines(text) if line.startswith(("Tap(", "PressAndHold("))]

    def test_one_dump_before_each_step_that_holds_a_tap(self):
        r = self.rig()
        seen = []
        r.device.on_script = lambda text: seen.append(unmarked(
            (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")).endswith(text.split("start data >>\n", 1)[1]))
        result = r.run()
        log = r.device.log
        steps = r.device.scripts
        self.assertGreaterEqual(len(steps), 2)
        self.assertEqual(seen, [True] * len(steps))  # each step is the end of the file on disk when it is sent
        holding = [s for s in steps if any(l.startswith(("Tap(", "PressAndHold(")) for l in events._script_lines(s))]
        self.assertEqual(log.count(DUMP), len(holding))
        self.assertEqual(log.count(CAT_DUMP), len(holding))
        runs = [i for i, line in enumerate(log) if line == MONKEY]
        self.assertEqual(len(runs), len(steps))
        heredocs = [i for i, line in enumerate(log) if line.startswith(HEREDOC)]
        for put, run in zip(heredocs, runs):
            between = log[put + 1:run]
            self.assertFalse([c for c in between if c == DUMP or c == CAT_DUMP], between)  # never between put_script and Monkey
        for number, put in enumerate(heredocs):
            before = log[(heredocs[number - 1] if number else 0):put]
            if steps[number] in holding:
                self.assertIn(DUMP, before)
                at = before.index(DUMP)
                self.assertLess(max(i for i, c in enumerate(before) if c == FRONT_TASK and i < at), at)  # after the front read
                self.assertIn(FRONT_TASK, before[at:])  # and the front is read again after the dump
            else:
                self.assertNotIn(DUMP, before)
        self.assertTrue(self.taps(r))
        for line in self.taps(r):
            self.assertEqual(point(line), (540, 360), line)  # the one clickable row of the dump
        self.assertEqual(result["bursts"][0]["aim"]["dumps"], len(holding))
        self.assertEqual(result["events"]["sent"], 40)

    def test_a_recipe_without_taps_reads_no_dump(self):
        r = self.rig(recipe={**AIMED, "mix": {"scroll": 80, "back": 20}})
        result = r.run()
        self.assertEqual(r.device.log.count(DUMP), 0)
        self.assertEqual(result["bursts"][0]["aim"], {"dumps": 0, "failed": 0, "targets": 0, "skipped": 0, "leftOut": 0,
                                                         "outside": 0, "inner": 0, "learned": 0})

    def test_a_screen_not_captured_gets_no_taps_and_no_dump(self):
        r = self.rig()
        r.session.policy = CapturePolicy([], True)
        result = r.run()
        self.assertEqual(r.device.log.count(DUMP), 0)
        self.assertEqual(r.device.log.count(CAT_DUMP), 0)
        self.assertEqual(self.taps(r), [])
        self.assertTrue(r.device.scripts)  # the other events still go
        self.assertTrue(any("not captured" in note for note in result["notes"]), result["notes"])
        self.assertEqual(result["bursts"][0]["aim"]["dumps"], 0)
        self.assertGreater(result["bursts"][0]["aim"]["leftOut"], 0)  # the taps left out are counted
        self.assertEqual(result["events"]["sent"], 40 - result["bursts"][0]["aim"]["leftOut"])  # what was not sent is not said to be
        self.assertNoTapSent(result)

    def assertNoTapSent(self, result):
        """A test of taps that tapped nothing proves nothing: it did not pass, and history must not count it as cover."""
        self.assertEqual(result["state"], "aborted")
        self.assertTrue(result["reason"].startswith("No tap was sent"), result["reason"])

    def test_a_screen_listed_as_no_capture_gets_no_dump(self):
        r = self.rig()
        r.session.policy = CapturePolicy([MAIN], False)
        r.run()
        self.assertEqual(r.device.log.count(DUMP), 0)
        self.assertEqual(self.taps(r), [])

    def test_a_catalogue_no_capture_entry_gets_no_dump(self):
        r = self.rig()
        r.test["screen"] = main_entry(noCapture=True)
        r.run()
        self.assertEqual(r.device.log.count(DUMP), 0)
        self.assertEqual(self.taps(r), [])

    def test_a_failed_dump_leaves_the_taps_out_and_the_test_goes_on(self):
        for label, prepare in (("empty", lambda r: r.device.answers.update({CAT_DUMP: ""})),
                               ("broken", lambda r: r.device.answers.update({CAT_DUMP: "<hierarchy><node"})),
                               ("timeout", lambda r: r.device.on(CAT_DUMP, lambda: (_ for _ in ()).throw(DeviceTimeout("uiautomator"))))):
            with self.subTest(label):
                r = self.rig()
                prepare(r)
                result = r.run()
                self.assertNoTapSent(result)
                self.assertEqual(self.taps(r), [])
                self.assertTrue(r.device.scripts)  # the other events still went
                aim = result["bursts"][0]["aim"]
                self.assertGreater(aim["failed"], 0)
                self.assertEqual(aim["targets"], 0)
                self.assertTrue(any("UI tree" in note for note in result["notes"]), result["notes"])
                self.assertEqual(result["events"]["sent"], 40 - aim["leftOut"])

    def test_burst_records_aim_counts(self):
        r = self.rig(xml="ui-dump-pay.xml")
        result = r.run()
        aim = result["bursts"][0]["aim"]
        self.assertGreater(aim["dumps"], 0)
        self.assertEqual(aim["failed"], 0)
        self.assertEqual(aim["targets"], aim["dumps"])      # only `Details` is a target on this screen
        self.assertEqual(aim["skipped"], 8 * aim["dumps"])  # nine clickable elements are in the area; eight show a skip text
        self.assertTrue(self.taps(r))
        for line in self.taps(r):
            self.assertEqual(point(line), (540, 820), line)

    def test_a_random_recipe_has_no_aim_key_and_reads_no_dump(self):
        r = self.rig(recipe={**AIMED, "aim": "random"})
        result = r.run()
        self.assertNotIn("aim", result["bursts"][0])
        self.assertEqual(r.device.log.count(DUMP), 0)
        r = self.rig(recipe={key: value for key, value in AIMED.items() if key != "aim"})
        self.assertNotIn("aim", r.run()["bursts"][0])

    def test_the_catalogue_entry_blocked_texts_are_left_out(self):
        r = self.rig(xml="ui-dump-pay.xml")
        r.test["screen"] = main_entry(blocked={"ids": [], "texts": ["details"]})
        result = r.run()
        self.assertEqual(self.taps(r), [])
        self.assertEqual(result["bursts"][0]["aim"]["targets"], 0)

    def test_the_catalogue_entry_blocked_ids_alone_leave_the_tap_out(self):
        r = self.rig(xml="ui-dump-pay.xml")
        r.test["screen"] = main_entry(blocked={"ids": ["btn_details"], "texts": []})
        result = r.run()
        self.assertEqual(self.taps(r), [])
        self.assertEqual(result["bursts"][0]["aim"]["targets"], 0)

    def test_an_aimed_test_says_its_jank_and_cpu_include_the_dump_cost(self):
        result = self.rig().run()
        self.assertTrue(any("include the dump cost" in note for note in result["notes"]), result["notes"])
        self.assertEqual(sum("include the dump cost" in note for note in result["notes"]), 1)
        random = self.rig(recipe={**AIMED, "aim": "random"}).run()
        self.assertFalse(any("dump cost" in note for note in random.get("notes", [])))

    def moves_at_the_dump(self, front, **kwargs):
        r = self.rig(**kwargs)
        home = r.device.answers[FRONT]
        # the screen changes while each tree is read: the front after the dump is never the one read before it
        r.device.on(CAT_DUMP, lambda: r.device.answers.update({FRONT: front if r.device.answers[FRONT] == home else home}))
        return r

    def test_another_activity_of_the_app_after_the_dump_leaves_only_the_taps_out(self):
        r = self.moves_at_the_dump(activity(PACKAGE, PIN_ACTIVITY))
        result = r.run()
        self.assertEqual(self.taps(r), [])
        self.assertTrue(r.device.scripts)  # the burst goes on with the other events
        burst = result["bursts"][0]
        self.assertNotIn("cut", burst)
        self.assertGreater(burst["aim"]["failed"], 0)
        self.assertGreater(burst["aim"]["leftOut"], 0)
        self.assertEqual(burst["aim"]["targets"], 0)
        self.assertTrue(any("screen changed while a UI tree was read;" in note for note in result["notes"]), result["notes"])

    def test_another_app_or_a_blocked_screen_after_the_dump_cuts_the_burst(self):
        for label, front, blocked, cut in (
                ("another app", activity("com.other.app", "com.other.app.Main"), (), "input left the app: com.other.app/com.other.app.Main came to the front"),
                ("blocked screen", activity(PACKAGE, PIN_ACTIVITY), (PIN_ACTIVITY,), f"blocked screen {PIN_ACTIVITY} is in front")):
            with self.subTest(label):
                r = self.moves_at_the_dump(front)
                r.session.profile["blocked_screens"] = list(blocked)
                result = r.run()
                burst = result["bursts"][0]
                self.assertEqual(burst["cut"], cut)
                self.assertEqual(self.taps(r), [])
                self.assertFalse([c for c in r.device.log if "input tap" in c])
                self.assertEqual(burst["aim"]["leftOut"], 0)
                self.assertGreater(burst["aim"]["failed"], 0)
                written = (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")
                self.assertEqual(events.split_steps(written), r.device.scripts)  # nothing unsent on disk
                self.assertIn("While a UI tree was read, another app or a screen that is not tapped came to the front; the burst was cut.",
                              result["notes"])

    def test_a_cut_after_a_dump_does_not_cut_the_next_burst(self):
        r = self.rig(events_planned=80)
        home = r.device.answers[FRONT]
        reads = []

        def once():  # the second read of the front (after the first tree) shows another app; every later one the app again
            reads.append(1)
            r.device.answers[FRONT] = activity("com.other.app", "com.other.app.Main") if len(reads) == 2 else home

        r.device.on(FRONT_TASK, once)
        result = r.run()
        self.assertIn("cut", result["bursts"][0])
        self.assertNotIn("cut", result["bursts"][1])
        self.assertTrue(self.taps(r))

    def test_a_front_that_cannot_be_read_after_the_dump_cuts_the_burst(self):
        r = self.rig()
        r.device.on(CAT_DUMP, lambda: r.device.task_answers.append(DeviceTimeout("front")))
        result = r.run()
        self.assertEqual(self.taps(r), [])
        burst = result["bursts"][0]
        self.assertEqual((burst["cut"], burst["aim"]["failed"], burst["aim"]["targets"]), (bursts.FRONT_UNREADABLE, 1, 0))
        self.assertTrue(any("could not be read after" in note for note in result["notes"]), result["notes"])

    def test_nothing_follows_a_look_that_failed_into_another_screen(self):
        """A dump that fails takes the longest: what came to the front meanwhile gets no input either."""
        login = task(PACKAGE, "com.etisalat.view.login.LoginActivity", 3)
        recorded = "".join(l + "\n" for l in ("Drag(1,2,3,4,12)", "Tap(5,6)", "Drag(1,2,3,4,12)"))
        for name, answer in (("no tree", ""), ("a tree", read("ui-dump-card-list.xml"))):
            for shown, cut in ((login, "login screen com.etisalat.view.login.LoginActivity is in front"), (DeviceTimeout("front"), bursts.FRONT_UNREADABLE)):
                with self.subTest(name, cut=cut):
                    r = self.rig(events_planned=3, profile={"login_activities": ["com.etisalat.view.login.LoginActivity"]})
                    r.folder.mkdir(parents=True, exist_ok=True)
                    (r.folder / "old.mks").write_text(events.HEADER + recorded, encoding="utf-8")
                    r.test["replay"] = {"bursts": [{"n": 1, "seed": 5, "eventsFile": str(r.folder / "old.mks")}], "folder": str(r.folder)}
                    r.device.answers[CAT_DUMP] = answer
                    r.device.on(DUMP, lambda shown=shown, r=r: r.device.task_answers.append(shown))
                    self.assertEqual(r.run()["bursts"][0]["cut"], cut)
                    self.assertEqual(r.device.scripts, [])

    def test_the_observer_is_asked_again_after_the_dump(self):
        cut = "blocked screen com.etisalat.view.pin.PinActivity opened"
        log = []
        hooks = types.SimpleNamespace(
            burst_cut_seen=lambda test_id: (cut if log.count(DUMP) else None),
            burst_cut=lambda test_id, n: None,
            boundary=lambda test_id, n: [])
        r = rig(self, recipe=AIMED, events_planned=40, hooks=hooks)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.on(DUMP, lambda: log.append(DUMP))
        result = r.run()
        self.assertEqual(result["bursts"][0]["cut"], cut)
        self.assertEqual(self.taps(r), [])  # the step that held the tap was not sent
        self.assertEqual(result["bursts"][0]["aim"]["leftOut"], 0)
        written = (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")
        self.assertEqual(events.split_steps(written), r.device.scripts)  # the cut step is not on disk

    def test_a_back_after_a_dump_that_moved_the_front_uses_the_newer_depth(self):
        """B1: the depth read after the dump is the one that counts; the screen under the tested one is gone."""
        back = {"aim": "elements", "burst": 40, "mix": {"tap": 50, "back": 50}, "stay": "roam"}
        r = self.rig(recipe=back)
        r.device.on(CAT_DUMP, lambda: setattr(r.device, "depth", 1))  # the task has one screen left once the tree is read
        result = r.run()
        burst = result["bursts"][0]
        self.assertGreater(burst["backSkipped"], 0)
        self.assertFalse([line for text in r.device.scripts for line in events._script_lines(text) if "KEYCODE_BACK" in line])

    def test_a_back_goes_when_the_depth_after_the_dump_still_allows_it(self):
        back = {"aim": "elements", "burst": 40, "mix": {"tap": 50, "back": 50}, "stay": "roam"}
        r = self.rig(recipe=back)
        result = r.run()
        self.assertNotIn("backSkipped", result["bursts"][0])
        self.assertTrue([line for text in r.device.scripts for line in events._script_lines(text) if "KEYCODE_BACK" in line])

    def test_a_front_unreadable_after_the_dump_sends_no_back(self):
        back = {"aim": "elements", "burst": 40, "mix": {"tap": 50, "back": 50}, "stay": "roam"}
        r = self.rig(recipe=back)
        r.device.on(CAT_DUMP, lambda: r.device.task_answers.append(DeviceTimeout("front")))
        burst = r.run()["bursts"][0]
        self.assertEqual(burst["cut"], bursts.FRONT_UNREADABLE)
        self.assertEqual(sum(burst["steps"]), len([s for s in r.device.scripts if events.ends_with_back(s)]))  # the Backs before that look

    def test_the_burst_file_holds_the_whole_burst_and_splits_into_the_steps_sent(self):
        r = self.rig()
        r.run()
        written = (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")
        self.assertEqual([unmarked(step) for step in events.split_steps(written)], r.device.scripts)


MI = "com.etisalat.view.internet.MobileInternetActivity"
MI_TASK = task(PACKAGE, MI, 3)   # one above the depth the screen was opened at (2)
CUT_PIN = "blocked screen com.etisalat.view.pin.PinActivity opened"


class FlowRecordTest(unittest.TestCase):
    """T-006 step 4a (D07, D08, D09): the screens reached, per test, from the front reads."""

    def run_steps(self, answers, recipe=None, **kwargs):
        r = rig(self, recipe={**STEP_RECIPE, **(recipe or {})}, events_planned=kwargs.pop("events_planned", 45), **kwargs)
        r.device.task_answers = list(answers)
        return r, r.run()

    def test_each_step_counts_on_the_screen_in_front(self):
        r, result = self.run_steps([MAIN_TASK, MAIN_TASK, HOME_TASK], recipe={"stay": "roam"})
        burst = result["bursts"][0]
        self.assertEqual(burst["stepsOn"], ["MainActivity", "MainActivity", "HomeActivity"])
        self.assertEqual(len(burst["stepsOn"]), len(burst["steps"]))
        screens_ = {s["activity"]: s for s in result["flow"]["screens"]}
        self.assertEqual((screens_["MainActivity"]["steps"], screens_["MainActivity"]["events"]), (2, 40))
        self.assertEqual((screens_["HomeActivity"]["steps"], screens_["HomeActivity"]["events"]), (1, 5))

    def test_a_stay_cut_to_another_screen_is_a_move(self):
        r = rig(self, recipe={**AIMED, "stay": "stay"}, events_planned=40)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK]  # front, front again after the dump, then the next step
        result = r.run()
        moves = result["flow"]["moves"]
        self.assertEqual(len(moves), 1, moves)
        move = moves[0]
        self.assertEqual((move["from"], move["to"], move["level"], move["outcome"], move["by"]),
                         ("MainActivity", "MobileInternetActivity", 1, "cut", "tap"))
        self.assertEqual(move["via"], ["بطاقة 1"])
        self.assertEqual(result["flow"]["maxLevel"], 1)
        self.assertIn(MI, result["bursts"][0]["cut"])

    def test_a_blocked_screen_opened_cut_from_the_log_is_a_move(self):
        hooks = types.SimpleNamespace(burst_cut=lambda test_id, n: CUT_PIN if n == 1 else None,
                                      boundary=lambda test_id, n: [])
        r = rig(self, events_planned=200, hooks=hooks)
        r.device.monkey_output = lambda run, script: "** Monkey aborted due to error.\nEvents injected: 1\n" if run == 1 else None
        result = r.run()
        moves = result["flow"]["moves"]
        self.assertEqual([(m["from"], m["to"], m["outcome"], m["count"]) for m in moves],
                         [("MainActivity", "PinActivity", "blocked", 1)])

    def test_other_app_and_login_moves_carry_their_outcome(self):
        login = task(PACKAGE, "com.etisalat.view.login.LoginActivity")
        for name, answer, outcome in (("other app", LAUNCHER_TASK, "other-app"), ("login", login, "login")):
            with self.subTest(name):
                r, result = self.run_steps([MAIN_TASK, answer], recipe={"stay": "roam"})
                moves = result["flow"]["moves"]
                self.assertEqual([(m["from"], m["outcome"]) for m in moves], [("MainActivity", outcome)])

    def test_a_reopen_is_not_a_move(self):
        r = rig(self, recipe={**STEP_RECIPE, "stay": "stay"}, events_planned=90)
        r.device.task_answers = [MAIN_TASK, HOME_TASK]
        r.device.on(OPEN, lambda: r.device.answers.update({FRONT: MAIN_FRONT}))
        r.device.monkey_output = lambda run, script: r.device.answers.update({FRONT: HOME}) if run == 1 else None
        result = r.run()
        self.assertTrue(result["bursts"][0]["reopened"])
        self.assertGreater(len(result["bursts"]), 1)
        moves = result["flow"]["moves"]
        self.assertEqual([(m["from"], m["to"], m["outcome"]) for m in moves], [("MainActivity", "HomeActivity", "cut")])

    def test_a_roam_test_records_roam_moves(self):
        r, result = self.run_steps([MAIN_TASK, HOME_TASK, MAIN_TASK], recipe={"stay": "roam"})
        moves = result["flow"]["moves"]
        self.assertEqual([(m["from"], m["to"], m["outcome"], m["by"]) for m in moves],
                         [("MainActivity", "HomeActivity", "roam", "tap"), ("HomeActivity", "MainActivity", "roam", "tap")])

    def test_labels_are_redacted_and_short(self):
        profile = {"login_activities": ["com.etisalat.view.login.LoginActivity"], "redact_patterns": ["TICKET-[0-9]+"]}
        r = rig(self, recipe={**AIMED, "stay": "stay"}, events_planned=40, profile=profile)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml").replace("بطاقة 1", "TICKET-12345 " + "x" * 60)
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK]
        result = r.run()
        via = result["flow"]["moves"][0]["via"]
        self.assertEqual(len(via), 1)
        self.assertNotIn("12345", via[0])
        self.assertTrue(via[0].startswith("<redacted>"), via[0])
        self.assertLessEqual(len(via[0]), 40)

    def test_each_move_is_a_screen_event(self):
        r, result = self.run_steps([MAIN_TASK, HOME_TASK, MAIN_TASK], recipe={"stay": "roam"})
        found = r.events("screen")
        self.assertEqual(len(found), 2)
        self.assertEqual({k: found[0][k] for k in ("test", "burst", "from", "to", "outcome", "by", "via")},
                         {"test": "t1", "burst": 1, "from": "MainActivity", "to": "HomeActivity", "outcome": "roam",
                          "by": "tap", "via": []})
        self.assertIn("level", found[0])

    def test_a_number_crossing_the_cut_leaks_no_digits(self):
        profile = {"login_activities": ["com.etisalat.view.login.LoginActivity"], "redact_patterns": ["[0-9]{8,}"]}
        r = rig(self, recipe={**AIMED, "stay": "stay"}, events_planned=40, profile=profile)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml").replace(
            "بطاقة 1", "Mobile number linked to account: 01012345678")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK]
        via = r.run()["flow"]["moves"][0]["via"]
        self.assertNotRegex(via[0], r"[0-9]{3}")

    def test_a_number_crossing_the_cut_is_redacted_without_profile_patterns(self):
        r = rig(self, recipe={**AIMED, "stay": "stay"}, events_planned=40)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml").replace(
            "بطاقة 1", "Mobile number linked to account: 01012345678")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK]
        via = r.run()["flow"]["moves"][0]["via"]
        self.assertTrue(via)
        self.assertNotRegex(via[0], r"[0-9]{3}")

    def test_a_stay_test_without_an_expected_activity_calls_a_move_roam(self):
        entry = main_entry()
        del entry["expectedActivity"]
        r = rig(self, recipe={**STEP_RECIPE, "stay": "stay"}, events_planned=45, test_extra={"screen": entry})
        r.device.task_answers = [MAIN_TASK, HOME_TASK, MAIN_TASK]
        moves = r.run()["flow"]["moves"]
        self.assertTrue(moves)
        self.assertNotIn("followed", [m["outcome"] for m in moves])
        self.assertEqual(moves[0]["outcome"], "roam")

    def test_the_tested_screen_carries_its_id(self):
        r, result = self.run_steps([MAIN_TASK, HOME_TASK, MAIN_TASK], recipe={"stay": "roam"})
        screens_ = {s["activity"]: s for s in result["flow"]["screens"]}
        self.assertEqual(screens_["MainActivity"]["screen"], "Main")
        self.assertIsNone(screens_["HomeActivity"]["screen"])

    def test_a_move_found_by_the_read_after_the_dump_has_no_by(self):
        r = rig(self, recipe={**AIMED, "stay": "roam"}, events_planned=40)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MAIN_TASK, HOME_TASK]
        r.device.on(CAT_DUMP, lambda: None)
        result = r.run()
        by = {(m["from"], m["to"]): m["by"] for m in result["flow"]["moves"]}
        self.assertEqual(by.get(("MainActivity", "HomeActivity")), "none")
        move = [m for m in result["flow"]["moves"] if m["to"] == "HomeActivity"][0]
        self.assertEqual(move["via"], [])
        event = [e for e in r.events("screen") if e["to"] == "HomeActivity"][0]
        self.assertEqual((event["by"], event["via"]), ("none", []))

    def test_a_blank_flow_when_nothing_was_read(self):
        r = rig(self, events_planned=100)
        result = r.run()
        self.assertEqual(set(result["flow"]), {"screens", "moves", "maxLevel"})


PAY_TASK = task(PACKAGE, "com.etisalat.view.pay.PayBillActivity", 3)
DEEP_TASK = task(PACKAGE, MI, 5)             # three above the depth the screen was opened at (2)
BACKS = lambda r: r.device.log.count(BACK)   # Backs sent, the boundary's included
FOLLOW_RECIPE = {"aim": "elements", "burst": 2, "mix": {"tap": 100}, "tapsPerStep": 1, "stay": "stay",
                 "follow": {"depth": 2, "stepsPerScreen": 5}}


class LearnedCutTest(unittest.TestCase):
    """T-006 step F4 (M2 finding): a tapped element that took the front off the tested screen is not aimed at again in this test."""

    def rig(self, answers, recipe=None):
        r = rig(self, recipe={**AIMED, "stay": "stay", **(recipe or {})}, events_planned=80)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = list(answers)
        return r

    def taps(self, r):
        return [line for text in r.device.scripts for line in events._script_lines(text) if line.startswith(("Tap(", "PressAndHold("))]

    def test_a_tap_that_cut_the_burst_is_not_aimed_again_in_the_test(self):
        r = self.rig([MAIN_TASK, MAIN_TASK, MI_TASK])  # burst 1: the one row opens another screen; then the default (Main)
        result = r.run()
        first, second = result["bursts"][0], result["bursts"][1]
        self.assertIn(MI, first["cut"])
        self.assertNotIn("cut", second)
        self.assertEqual(second["aim"]["targets"], 0)
        self.assertGreater(second["aim"]["learned"], 0)
        sent_in_first = first["steps"]
        taps_in_second = [t for t in r.device.scripts[len(sent_in_first):]
                          for line in events._script_lines(t) if line.startswith(("Tap(", "PressAndHold("))]
        self.assertEqual(taps_in_second, [])

    def test_the_learned_label_is_forgotten_with_the_next_test(self):
        first = self.rig([MAIN_TASK, MAIN_TASK, MI_TASK])
        first.run()
        again = self.rig([])  # a new test of the same run: nothing is remembered
        result = again.run()
        self.assertTrue(self.taps(again))
        self.assertEqual(result["bursts"][0]["aim"]["learned"], 0)

    def test_a_cut_without_a_tap_learns_nothing(self):
        recipe = {"mix": {"back": 100}}  # no tap: the screen change cannot be blamed on an element
        r = self.rig([MAIN_TASK, MAIN_TASK, MI_TASK], recipe=recipe)
        result = r.run()
        self.assertTrue(all(b["aim"]["learned"] == 0 for b in result["bursts"]))


class FollowTest(unittest.TestCase):
    """T-006 step 4b (D01 to D06): a screen opened above the tested one is followed, left by Back, and fails closed."""

    def follow(self, answers, events_planned=2, recipe=None, xml="ui-dump-card-list.xml", **kwargs):
        r = rig(self, recipe={**FOLLOW_RECIPE, **(recipe or {})}, events_planned=events_planned, **kwargs)
        r.device.answers[CAT_DUMP] = read(xml)
        r.device.task_answers = list(answers)
        return r, r.run()

    def test_a_screen_opened_above_the_tested_one_is_followed(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK])
        burst = result["bursts"][0]
        self.assertNotIn("cut", burst)
        self.assertEqual(r.device.runs, 2)
        self.assertEqual(burst["stepsOn"], ["MainActivity", "MobileInternetActivity"])
        self.assertEqual(burst["follow"]["steps"], 1)
        moves = [(m["to"], m["outcome"]) for m in result["flow"]["moves"]]
        self.assertEqual(moves[0], ("MobileInternetActivity", "followed"))

    def test_a_followed_screen_is_left_by_back_after_its_steps(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MI_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK],
                                events_planned=4, recipe={"burst": 4, "follow": {"depth": 2, "stepsPerScreen": 2}})
        burst = result["bursts"][0]
        self.assertEqual(burst["stepsOn"], ["MainActivity", "MobileInternetActivity", "MobileInternetActivity", "MainActivity"])
        self.assertEqual(burst["follow"], {"steps": 2, "backs": 1, "left": {"budget": 1}})
        self.assertEqual(BACKS(r), 1)
        back = r.index(BACK)
        self.assertEqual(r.device.log[back + 1], FRONT_TASK)  # the front is read again before anything else
        self.assertNotIn("cut", burst)

    def test_a_screen_deeper_than_the_depth_is_left_at_once(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, DEEP_TASK, MAIN_TASK, MAIN_TASK])
        burst = result["bursts"][0]
        self.assertEqual(burst["follow"]["left"], {"depth": 1})
        self.assertEqual(burst["stepsOn"], ["MainActivity", "MainActivity"])
        self.assertEqual((r.device.runs, BACKS(r)), (2, 1))

    def test_a_money_named_screen_is_left_without_a_dump(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, PAY_TASK, MAIN_TASK, MAIN_TASK])
        self.assertEqual(result["bursts"][0]["follow"]["left"], {"money": 1})
        self.assertEqual(r.device.log.count(DUMP), 2)  # the two steps on the tested screen, none on PayBillActivity
        self.assertEqual(result["bursts"][0]["stepsOn"], ["MainActivity", "MainActivity"])

    def test_a_no_capture_screen_is_left_without_a_dump(self):
        for name, setup in (("policy", lambda r: setattr(r.session, "policy", CapturePolicy([MI], False))),
                            ("catalogue", lambda r: setattr(r.session, "catalogue", [
                                {"id": "MI", "expectedActivity": MI, "noCapture": True}]))):
            with self.subTest(name):
                r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
                r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
                setup(r)
                r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MAIN_TASK, MAIN_TASK]
                burst = r.run()["bursts"][0]
                self.assertEqual(burst["follow"]["left"], {"noCapture": 1})
                self.assertEqual(r.device.log.count(DUMP), 2)

    def test_a_followed_screen_with_a_skip_word_on_a_plain_label_is_left_too(self):  # D05: what the button says may be anything
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
        page = ('<hierarchy><node bounds="[0,0][1080,2400]"><node text="%s" clickable="false" bounds="[0,200][1000,300]" />'
                '<node text="Place it" clickable="true" bounds="[0,900][1000,1100]" /></node></hierarchy>')
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK]
        looks = []

        def look():
            looks.append(1)
            r.device.answers[CAT_DUMP] = page % "Recharge your line" if len(looks) == 2 else read("ui-dump-card-list.xml")
        r.device.on(DUMP, look)
        burst = r.run()["bursts"][0]
        self.assertEqual(burst["follow"]["left"], {"money": 1})
        self.assertEqual(burst["stepsOn"], ["MainActivity", "MainActivity"])

    def test_a_followed_screen_showing_a_skip_word_is_left_at_once(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK], xml="ui-dump-pay.xml")
        burst = result["bursts"][0]
        self.assertEqual(burst["follow"]["left"], {"money": 1})
        self.assertEqual(burst["stepsOn"], ["MainActivity", "MainActivity"])  # no step was sent on the followed screen
        self.assertEqual(BACKS(r), 1)
        self.assertEqual(burst["aim"]["dumps"], 3)  # the dump of the followed screen counts

    def test_the_tested_screen_with_a_skip_word_is_still_tapped(self):
        r, result = self.follow([], xml="ui-dump-pay.xml")
        burst = result["bursts"][0]
        self.assertEqual(r.device.runs, 2)
        self.assertEqual(burst["follow"]["left"], {})
        self.assertEqual(burst["aim"]["targets"] > 0, True)
        self.assertTrue([t for t in r.device.scripts if "Tap(" in t])

    def test_no_back_when_the_depth_is_unreadable_or_not_recorded(self):
        today = f"input left the tested screen: {MI} is in front"
        unreadable = task(PACKAGE, MI, 0)
        for name, answers in (("not recorded", [MI_TASK]), ("unreadable", [MAIN_TASK, MAIN_TASK, unreadable])):
            with self.subTest(name):
                r, result = self.follow(answers)
                burst = result["bursts"][0]
                self.assertEqual(burst["cut"], today)
                self.assertEqual(burst["follow"]["backs"], 0)
                self.assertEqual(burst["stepsOn"].count("MobileInternetActivity"), 0)

    def test_a_screen_under_the_tested_one_is_cut_and_reopened_as_today(self):
        under = task(PACKAGE, "com.etisalat.view.home.HomeActivity", 1)
        same_depth = task(PACKAGE, "com.etisalat.view.home.HomeActivity", 2)   # the tested screen was replaced
        for name, answer in (("under", under), ("replaced", same_depth)):
            with self.subTest(name):
                r, result = self.follow([MAIN_TASK, MAIN_TASK, answer])
                burst = result["bursts"][0]
                self.assertTrue(burst["cut"].startswith("input left the tested screen"), burst)
                self.assertEqual(burst["follow"]["backs"], 0)
                self.assertEqual(burst["stepsOn"], ["MainActivity"])

    def test_blocked_login_and_other_app_still_cut_with_follow_on(self):
        login = task(PACKAGE, "com.etisalat.view.login.LoginActivity", 3)
        profile = {"login_activities": ["com.etisalat.view.login.LoginActivity"], "blocked_screens": [PIN_ACTIVITY]}
        pin = task(PACKAGE, PIN_ACTIVITY, 3)
        for name, answer, text in (("blocked", pin, "blocked screen"), ("login", login, "login screen"),
                                   ("other app", LAUNCHER_TASK, "input left the app")):
            with self.subTest(name):
                r, result = self.follow([MAIN_TASK, MAIN_TASK, answer], profile=profile)
                burst = result["bursts"][0]
                self.assertTrue(burst["cut"].startswith(text), burst)
                self.assertEqual(burst["follow"]["backs"], 0)

    def test_leaving_is_bounded(self):
        r = rig(self, recipe={**FOLLOW_RECIPE, "burst": 4, "follow": {"depth": 2, "stepsPerScreen": 1}}, events_planned=4)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.on(OPEN, lambda: r.device.answers.update({FRONT: MAIN_FRONT}))
        r.device.on(DUMP, lambda: r.device.answers.update({FRONT: activity(PACKAGE, MI)}))  # Back does not leave it
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK] + [MI_TASK] * 6
        result = r.run()
        burst = result["bursts"][0]
        self.assertEqual(burst["follow"]["backs"], 3)  # depth + 1
        self.assertEqual(burst["cut"], f"follow could not leave {MI}")
        self.assertTrue(burst["reopened"])

    def test_a_burst_ending_on_a_followed_screen_goes_back_before_the_boundary(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MI_TASK, MAIN_TASK])
        burst = result["bursts"][0]
        self.assertEqual(burst["follow"]["left"], {"end": 1})
        self.assertEqual((burst["follow"]["backs"], BACKS(r)), (1, 1))
        self.assertFalse(burst["reopened"])
        self.assertNotIn("cut", burst)
        boundary = boundary_commands(r.device)
        self.assertGreater(boundary[0], r.index(BACK))

    def test_a_followed_screen_uses_its_catalogue_blocked_texts(self):
        entry = {"id": "MI", "expectedActivity": MI, "blocked": {"texts": ["بطاقة 1"]}}
        for name, catalogue, left in (("blocked", [entry], {"money": 1}), ("no entry", [], {})):
            with self.subTest(name):
                r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
                r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
                r.session.catalogue = catalogue
                r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK]
                burst = r.run()["bursts"][0]
                self.assertEqual(burst["follow"]["left"].get("money"), left.get("money"))
                self.assertEqual("MobileInternetActivity" in burst["stepsOn"], not left)  # the blocked label keeps every tap off the screen

    def test_followed_steps_spend_the_test_budget(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MI_TASK, MI_TASK, MI_TASK, MI_TASK], events_planned=4,
                                recipe={"burst": 4})
        self.assertEqual(result["events"]["sent"], result["events"]["planned"])
        self.assertGreater(result["bursts"][0]["follow"]["steps"], 0)

    def test_an_observer_cut_during_a_followed_step_stops_the_burst(self):
        holder = {}
        hooks = types.SimpleNamespace(burst_cut_seen=lambda test_id: CUT_PIN if holder["r"].device.runs >= 2 else None)
        r = rig(self, recipe={**FOLLOW_RECIPE, "burst": 4}, events_planned=4, hooks=hooks)
        holder["r"] = r
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK]
        burst = r.run()["bursts"][0]
        self.assertEqual(burst["cut"], CUT_PIN)
        self.assertEqual(r.device.runs, 2)

    def test_follow_off_keeps_todays_cut(self):
        recipe = {k: v for k, v in FOLLOW_RECIPE.items() if k != "follow"}
        r = rig(self, recipe=recipe, events_planned=2)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK]
        burst = r.run()["bursts"][0]
        self.assertEqual(burst["cut"], f"input left the tested screen: {MI} is in front")
        self.assertNotIn("follow", burst)
        self.assertEqual(burst["stepsOn"], ["MainActivity"])

    def test_no_back_when_the_read_after_the_dump_fails(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, DeviceTimeout("slow")], xml="ui-dump-card-list.xml")
        burst = result["bursts"][0]
        self.assertEqual(BACKS(r), 0)
        self.assertEqual(burst["stepsOn"], ["MainActivity"])

    def test_no_back_when_the_read_after_the_dump_shows_the_tested_screen(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MAIN_TASK, MAIN_TASK, MAIN_TASK], xml="ui-dump-pay.xml")
        self.assertEqual(BACKS(r), 0)
        self.assertNotIn("MobileInternetActivity", result["bursts"][0]["stepsOn"])

    def test_a_left_screen_writes_nothing_of_its_step(self):
        recipe = {"mix": {"tap": 40, "scroll": 60}, "burst": 6, "tapsPerStep": 1}
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK] + [MAIN_TASK] * 20, events_planned=6, recipe=recipe,
                                xml="ui-dump-pay.xml")
        burst = result["bursts"][0]
        self.assertEqual(burst["follow"]["left"].get("money"), 1)
        written = (r.folder / "bursts" / "b001.mks").read_text(encoding="utf-8")
        self.assertEqual(len(events.split_steps(written)), len(burst["steps"]))
        sent = [line for text in r.device.scripts for line in events._script_lines(text)]
        self.assertEqual([line for line in events._script_lines(written) if line != events.STEP_MARK], sent)
        self.assertNotIn(events.STEP_MARK, sent)  # the mark is for a replay of the file; on the device it would cost a pause

    def test_a_second_visit_gets_its_steps_again(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK],
                                events_planned=4, recipe={"burst": 4, "follow": {"depth": 2, "stepsPerScreen": 1}})
        burst = result["bursts"][0]
        self.assertEqual(burst["stepsOn"].count("MobileInternetActivity"), 2)
        self.assertEqual(burst["follow"]["left"].get("budget"), 1)

    def test_a_screen_left_without_a_tap_is_a_left_move(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, DEEP_TASK, MAIN_TASK, MAIN_TASK])
        self.assertIn(("MobileInternetActivity", "left"), [(m["to"], m["outcome"]) for m in result["flow"]["moves"]])

    def test_a_roam_test_does_not_follow(self):
        r = rig(self, recipe={**FOLLOW_RECIPE, "stay": "roam"}, events_planned=2)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK]
        burst = r.run()["bursts"][0]
        self.assertNotIn("follow", burst)
        self.assertEqual(BACKS(r), 0)


BIG_CARD = "ui-dump-big-card.xml"


class AimCountsTest(unittest.TestCase):
    """T-006 step 4c (D11, D12): `skipped` counts what the skip list withheld, not the inner points offered."""

    def aimed(self, xml):
        r = rig(self, recipe=AIMED, events_planned=40)
        r.device.answers[CAT_DUMP] = read(xml)
        return r, r.run()["bursts"][0]["aim"]

    def test_aim_counts_outside_and_inner(self):
        r, aim = self.aimed("ui-dump-pay.xml")
        self.assertEqual((aim["outside"], aim["inner"]), (aim["dumps"], 0))  # one clickable `Offside` per dump
        self.assertEqual(aim["skipped"], 8 * aim["dumps"])
        r, aim = self.aimed(BIG_CARD)
        self.assertEqual(aim["inner"], 4 * aim["dumps"])
        self.assertGreater(aim["targets"], aim["inner"] - 1)

    def test_skipped_does_not_go_wrong_with_inner_points(self):
        items = elements.parse(read(BIG_CARD))
        r, aim = self.aimed(BIG_CARD)
        area = events.Area(20, 100, 1060, 2300)
        self.assertEqual(aim["skipped"], elements.withheld_count(items, area) * aim["dumps"])
        self.assertGreaterEqual(aim["skipped"], 0)
        self.assertEqual(aim["targets"], len(elements.targets(items, area)) * aim["dumps"])


class TreeKeptTest(unittest.TestCase):
    """T-006 step 4c (D12): the first tree of each screen is kept, redacted, owner-only."""

    def follow(self, answers, xml="ui-dump-card-list.xml", **kwargs):
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=3, **kwargs)
        r.device.answers[CAT_DUMP] = read(xml)
        r.device.task_answers = list(answers)
        return r, r.run()

    def test_the_first_tree_of_each_screen_is_kept_redacted(self):
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MI_TASK, MI_TASK],
                                profile={"login_activities": [], "redact_patterns": ["بطاقة 1"]})
        main = r.folder / "screens" / "MainActivity.ui.xml"
        other = r.folder / "screens" / "MobileInternetActivity.ui.xml"
        self.assertTrue(main.is_file() and other.is_file(), list((r.folder).rglob("*")))
        self.assertGreaterEqual(r.device.log.count(DUMP), 3)
        self.assertEqual(len(list((r.folder / "screens").iterdir())), 2)  # the first tree only
        text = main.read_text(encoding="utf-8")
        self.assertNotIn("بطاقة 1", text)
        kept, dumped = elements.parse(text), elements.parse(read("ui-dump-card-list.xml"))
        self.assertEqual(len(kept), len(dumped))  # still a tree that can be read
        self.assertIn("<redacted>", [item.text for item in kept])
        if os.name == "posix":
            self.assertEqual(main.stat().st_mode & 0o777, 0o600)
        trees = {s["activity"]: s["tree"] for s in result["flow"]["screens"]}
        self.assertEqual(trees, {"MainActivity": "screens/MainActivity.ui.xml",
                                 "MobileInternetActivity": "screens/MobileInternetActivity.ui.xml"})
        self.assertFalse(trees["MainActivity"].startswith("tests"))  # relative to tests/<tN>/

    def test_no_tree_with_captures_off_or_on_a_screen_not_captured(self):
        for name, policy in (("off", CapturePolicy([], True)), ("listed", CapturePolicy([MAIN], False))):
            with self.subTest(name):
                r = rig(self, recipe=AIMED, events_planned=20)
                r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
                r.session.policy = policy
                result = r.run()
                self.assertFalse((r.folder / "screens").exists())
                self.assertTrue(all(s["tree"] is None for s in result["flow"]["screens"]))


class FollowLeftoversTest(unittest.TestCase):
    """T-006 step 4c: leftovers of 4b (R9 to R13)."""

    def follow(self, answers, xml="ui-dump-card-list.xml", events_planned=2, **kwargs):
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=events_planned, **kwargs)
        good, count = read("ui-dump-card-list.xml"), []
        if xml == "":  # the first dump (the tested screen) reads, the later ones fail
            r.device.on(DUMP, lambda: count.append(1) or r.device.answers.update({CAT_DUMP: good if len(count) == 1 else ""}))
        else:
            r.device.answers[CAT_DUMP] = read(xml)
        r.device.task_answers = list(answers)
        return r, r.run()

    def test_a_failed_dump_on_a_followed_screen_leaves_it(self):  # R9
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK], xml="")
        burst = result["bursts"][0]
        self.assertNotIn("front not readable", burst.get("cut", ""))
        self.assertEqual(burst["follow"]["left"], {"money": 1})
        self.assertEqual(BACKS(r), 1)
        self.assertNotIn("MobileInternetActivity", burst["stepsOn"])

    def test_a_followed_screen_that_cannot_be_read_after_a_failed_dump_is_cut(self):  # R9
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, DeviceTimeout("slow")], xml="")
        self.assertEqual(BACKS(r), 0)
        self.assertEqual(result["bursts"][0]["cut"], "front not readable: no input sent")

    def test_a_screen_that_keeps_changing_after_the_dump_is_cut(self):  # R10
        r = rig(self, recipe={**FOLLOW_RECIPE, "burst": 4}, events_planned=4)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK] * 2 + [MI_TASK, MAIN_TASK] * 20
        result = r.run()
        burst = result["bursts"][0]
        self.assertTrue(burst["cut"].startswith("front kept changing while MobileInternetActivity"), burst)
        self.assertEqual(burst["aim"]["dumps"], 1 + 3 + 1)  # one on the tested screen, then depth + 1 in a row and the one that cuts
        self.assertEqual(BACKS(r), 0)

    def test_the_real_leave_reason_is_recorded_when_the_screen_stops_being_captured(self):  # R11
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK]
        real = r.session.policy.may_take
        calls = {"n": 0}

        def may_take(activity, screen_id):
            if activity == MI:
                calls["n"] += 1
                return calls["n"] <= 2  # allowed before the dump (verdict and tree), withheld after it
            return real(activity, screen_id)
        r.session.policy.may_take = may_take
        result = r.run()
        burst = result["bursts"][0]
        self.assertEqual(burst["follow"]["left"], {"noCapture": 1})
        self.assertEqual({s["activity"]: s["tree"] for s in result["flow"]["screens"]}["MobileInternetActivity"], None)  # 4c R3
        self.assertFalse((r.folder / "screens" / "MobileInternetActivity.ui.xml").exists())

    def test_the_read_after_the_dump_asks_with_the_followed_screens_entry(self):  # R12 (R5)
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.session.catalogue = [{"id": "MI", "expectedActivity": MI}]
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK]
        asked = []
        real = r.session.policy.may_take
        r.session.policy.may_take = lambda activity, screen_id: asked.append((activity, screen_id)) or real(activity, screen_id)
        r.run()
        self.assertEqual([a for a in asked if a[0] == MI], [(MI, "MI")] * len([a for a in asked if a[0] == MI]))
        self.assertGreaterEqual(len([a for a in asked if a[0] == MI]), 2)  # the verdict, the tree and the read after it

    def test_the_end_back_checks_the_observer_first(self):  # R12 (R6)
        holder = {}
        cut = "blocked screen com.etisalat.view.pin.PinActivity opened"

        def seen(test_id):
            device = holder["r"].device
            return cut if device.runs >= 1 and device.log[-1] == FRONT_TASK and device.task_answers == [] else None
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=1, hooks=types.SimpleNamespace(burst_cut_seen=seen))
        holder["r"] = r
        r.device.answers[CAT_DUMP] = read("ui-dump-card-list.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK]
        burst = r.run()["bursts"][0]
        self.assertEqual(burst.get("cut"), cut)
        self.assertEqual(BACKS(r), 0)

    def test_a_lower_screen_left_at_the_end_is_recorded_left(self):  # R13
        r, result = self.follow([MAIN_TASK, MAIN_TASK, MI_TASK, MAIN_TASK], events_planned=1)
        self.assertEqual(result["bursts"][0]["follow"]["left"], {"end": 1})
        self.assertIn(("MobileInternetActivity", "left"),[(m["to"], m["outcome"]) for m in result["flow"]["moves"]])


class TreeNameTest(unittest.TestCase):
    """T-006 step CL (4c R1, R2): tree file names are safe, unique ignoring case, and never overwrite."""

    def runner(self):
        r = rig(self)
        r.folder.mkdir(parents=True)
        return r, Aim(r.device, r.session.policy, r.session.profile, r.folder, Flow(), lambda note: None)

    def test_hostile_activity_names_make_safe_distinct_files(self):
        r, test = self.runner()
        for activity in ("a.b.CON", "a.b.Main", "a.c.main", "a.d.MAIN", "a.b.Nul", "a.b.Evil/../..", "a.b.Bad Name\\x", "a.b."):
            test.keep(activity, "<hierarchy/>")
        names = [value for value in test.trees.values()]
        self.assertEqual(len(names), 8)
        self.assertEqual(len({n.lower() for n in names}), 8)  # unique ignoring case
        for name in names:
            self.assertRegex(name, r"^screens/[A-Za-z0-9_$-]+\.ui\.xml$")
            self.assertNotIn(name.split("/")[1].split(".")[0].upper(), ("CON", "NUL", "PRN", "AUX"))
        self.assertEqual(sorted(p.name for p in (r.folder / "screens").iterdir()), sorted(n.split("/")[1] for n in names))

    def test_an_existing_file_is_never_overwritten(self):
        r, test = self.runner()
        (r.folder / "screens").mkdir()
        (r.folder / "screens" / "Main.ui.xml").write_text("keep", encoding="utf-8")  # same case, on any file system
        test.keep("a.b.Main", "<hierarchy/>")
        self.assertEqual((r.folder / "screens" / "Main.ui.xml").read_text(encoding="utf-8"), "keep")
        self.assertEqual(test.trees["a.b.Main"], "screens/Main-2.ui.xml")

    def test_a_file_differing_only_in_case_is_not_reused(self):  # R9
        r, test = self.runner()
        (r.folder / "screens").mkdir()
        (r.folder / "screens" / "main.ui.xml").write_text("keep", encoding="utf-8")
        test.keep("a.b.Main", "<hierarchy/>")
        self.assertEqual(test.trees["a.b.Main"], "screens/Main-2.ui.xml")

    def test_built_in_redaction_works_with_no_profile_patterns(self):
        r, test = self.runner()
        test.keep("a.b.Main", '<node text="call 0501234567" />')
        text = (r.folder / "screens" / "Main.ui.xml").read_text(encoding="utf-8")
        self.assertNotIn("0501234567", text)
        self.assertIn("&lt;redacted&gt;", text)


class CleanupLeftoversTest(unittest.TestCase):
    """T-006 step CL (4b R4, R6, R7)."""

    def test_a_followed_screen_the_dump_leaves_is_recorded_left(self):  # R1
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
        r.device.answers[CAT_DUMP] = read("ui-dump-pay.xml")  # holds skip words
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK]
        moves = [(m["from"], m["to"], m["outcome"], m["count"]) for m in r.run()["flow"]["moves"]]
        self.assertIn(("MainActivity", "MobileInternetActivity", "left", 1), moves)
        self.assertNotIn("followed", [m[2] for m in moves if m[1] == "MobileInternetActivity"])

    def test_a_skip_word_after_a_step_on_the_followed_screen_leaves_the_move_followed(self):  # R8a
        r = rig(self, recipe={**FOLLOW_RECIPE, "burst": 3}, events_planned=3)
        good, pay, count = read("ui-dump-card-list.xml"), read("ui-dump-pay.xml"), []
        r.device.on(DUMP, lambda: count.append(1) or r.device.answers.update({CAT_DUMP: good if len(count) < 3 else pay}))
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK, MAIN_TASK]
        result = r.run()
        outcomes = [m["outcome"] for m in result["flow"]["moves"] if m["to"] == "MobileInternetActivity"]
        self.assertEqual(result["bursts"][0]["follow"]["left"], {"money": 1})
        self.assertEqual(outcomes, ["followed"])

    def test_a_reopen_forgets_the_move_into_a_followed_screen(self):  # R8b
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
        test = bursts._Test(r.session, r.test)
        test.followed_move = ("a.A", "a.B")
        test._open()
        self.assertIsNone(test.followed_move)

    def test_a_return_to_the_tested_screen_stays_tested(self):  # R1
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
        r.device.answers[CAT_DUMP] = read("ui-dump-pay.xml")
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MI_TASK, MAIN_TASK, MAIN_TASK]
        moves = [(m["from"], m["to"], m["outcome"]) for m in r.run()["flow"]["moves"]]
        self.assertIn(("MobileInternetActivity", "MainActivity", "tested"), moves)

    def test_another_package_with_the_same_class_after_the_dump_sends_no_back(self):  # 4b R5
        r = rig(self, recipe=FOLLOW_RECIPE, events_planned=2)
        good, count = read("ui-dump-card-list.xml"), []
        r.device.on(DUMP, lambda: count.append(1) or r.device.answers.update({CAT_DUMP: good if len(count) == 1 else ""}))
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, task("com.other", MI, 3)] + [MAIN_TASK] * 10
        burst = r.run()["bursts"][0]
        self.assertEqual(BACKS(r), 0)
        self.assertEqual(burst["follow"]["left"], {})

    def test_conin_and_conout_are_reserved_names(self):  # R6
        r = rig(self)
        r.folder.mkdir(parents=True)
        test = Aim(r.device, r.session.policy, r.session.profile, r.folder, Flow(), lambda note: None)
        for activity in ("a.b.CONIN$", "a.b.CONOUT$"):
            test.keep(activity, "<hierarchy/>")
        for name in test.trees.values():
            self.assertNotIn(name.split("/")[1].split(".")[0].upper(), ("CONIN$", "CONOUT$"))

    def test_the_changed_count_starts_again_after_a_leaving_back(self):  # R6
        r = rig(self, recipe={**FOLLOW_RECIPE, "burst": 4}, events_planned=4)
        good, count = read("ui-dump-card-list.xml"), []
        r.device.on(DUMP, lambda: count.append(1) or r.device.answers.update({CAT_DUMP: good if len(count) == 1 else ""}))
        r.device.task_answers = [MAIN_TASK, MAIN_TASK, MI_TASK, MAIN_TASK, MI_TASK, MAIN_TASK, MI_TASK, MI_TASK,
                                 MI_TASK, MAIN_TASK, MI_TASK, MAIN_TASK] + [MAIN_TASK] * 20
        burst = r.run()["bursts"][0]
        self.assertNotIn("front kept changing", burst.get("cut", ""))

    def test_inner_points_are_counted_from_the_targets_found(self):  # R7
        r = rig(self, recipe=AIMED, events_planned=10)
        r.device.answers[CAT_DUMP] = read(BIG_CARD)
        aim = r.run()["bursts"][0]["aim"]
        self.assertEqual(aim["inner"], 4 * aim["dumps"])


if __name__ == "__main__":
    unittest.main()
