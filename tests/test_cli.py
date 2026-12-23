import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from strata.device import SERIAL_COMMAND
from strata import adb, cli, runfolder, runner
from strata.findings import replay_command
from strata.errors import NotRestored, Refused
from strata.journal import Journal
from strata.lock import DeviceLock
from tests.fakes import FakeDevice
from tests.test_history import finding as make_finding, results as make_results

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "profiles" / "sample"


def strata(*args):
    return subprocess.run([sys.executable, "-m", "strata", *args], cwd=ROOT, capture_output=True,
                          encoding="utf-8", timeout=30)


class CliTest(unittest.TestCase):
    def test_version_prints_name_and_version(self):
        done = subprocess.run([sys.executable, "-m", "strata", "--version"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout.strip(), r"^strata \d+\.\d+\.\d+$")

    def test_screens_lists_and_searches_the_catalogue(self):
        done = strata("screens", "usage", "--profile", str(SAMPLE))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("MyUsage", done.stdout)
        self.assertNotIn("PayBill", done.stdout)
        self.assertNotIn("Home", done.stdout)
        arabic = strata("screens", "استهلاك", "--profile", str(SAMPLE))
        self.assertEqual(arabic.returncode, 0, arabic.stderr)
        self.assertIn("MyUsage", arabic.stdout)
        everything = strata("screens", "--profile", str(SAMPLE))
        for name in ("MyUsage", "PayBill", "Home"):
            self.assertIn(name, everything.stdout)

    def test_screens_json_output(self):
        done = strata("screens", "pay", "--profile", str(SAMPLE), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout)
        self.assertEqual(data["schema"], "strata/1")
        self.assertEqual([s["id"] for s in data["screens"]], ["PayBill"])

    def test_screens_with_a_bad_or_missing_catalogue_exits_2(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        shutil.copy(SAMPLE / "profile.json", Path(tmp.name) / "profile.json")
        missing = strata("screens", "--profile", tmp.name)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("strata profile build", missing.stderr)
        self.assertNotIn("Traceback", missing.stderr)
        (Path(tmp.name) / "catalogue.json").write_text("[oops", encoding="utf-8")
        bad = strata("screens", "--profile", tmp.name)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("catalogue.json", bad.stderr)
        unknown = strata("screens", "--profile", "nosuchapp")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("nosuchapp", unknown.stderr)

    def test_screens_text_shows_the_expected_activity(self):
        done = strata("screens", "usage", "--profile", str(SAMPLE))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("com.example.shop.usage.UsageActivity", done.stdout)
        app = strata("screens", "launch", "--profile", str(SAMPLE))
        self.assertEqual(app.stdout.splitlines()[0], "app\tApp\tapp")

    def test_a_stream_that_cannot_be_reconfigured_does_not_stop_the_tool(self):
        class Stuck:
            encoding = "ascii"

            def reconfigure(self, **kwargs):
                raise ValueError("cannot change the encoding now")

        for error in (ValueError, OSError):
            with self.subTest(error=error.__name__):
                stuck = Stuck()
                stuck.reconfigure = lambda **kwargs: (_ for _ in ()).throw(error("no"))
                with mock.patch.object(sys, "stdout", stuck), mock.patch.object(sys, "stderr", stuck):
                    cli._utf8_output()
    def test_profile_build_writes_a_proposed_catalogue(self):
        from tests.test_build_profile import SOURCE_BLOCK
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "sample"
        shutil.copytree(SAMPLE, folder)
        data = json.loads((folder / "profile.json").read_text(encoding="utf-8"))
        data["source"] = SOURCE_BLOCK
        (folder / "profile.json").write_text(json.dumps(data), encoding="utf-8")
        reviewed = (folder / "catalogue.json").read_bytes()
        done = strata("profile", "build", "--profile", str(folder), "--repo", str(ROOT / "tests" / "fixtures" / "source"))
        self.assertEqual(done.returncode, 0, done.stderr)
        proposed = folder / "catalogue.proposed.json"
        self.assertIn(str(proposed), done.stdout)
        self.assertIn("5 screens", done.stdout)
        self.assertIn("2 endpoints", done.stdout)
        self.assertEqual([s["id"] for s in json.loads(proposed.read_text(encoding="utf-8"))["screens"]][:2],
                         ["app", "MyUsage"])
        self.assertEqual((folder / "catalogue.json").read_bytes(), reviewed)

    def test_profile_build_refusals_exit_2(self):
        done = strata("profile", "build", "--profile", str(SAMPLE), "--repo", str(ROOT / "tests" / "fixtures" / "source"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("source.registry_file", done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertFalse((SAMPLE / "catalogue.proposed.json").exists())
        missing = strata("profile", "build", "--profile", str(SAMPLE), "--repo", str(ROOT / "no-such-folder"))
        self.assertEqual(missing.returncode, 2)
        self.assertNotIn("Traceback", missing.stderr)


def call(*argv):
    """`cli.main` with its output captured: `(exit code, stdout, stderr)`."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


MINIMAL = {
    "doctor": [], "devices": [], "recipes": [], "run": [], "status": ["run-1"], "wait": ["run-1"],
    "stop": ["run-1"], "findings": ["run-1"], "replay": ["F-0001", "--run", "run-1"], "report": ["run-1"],
    "history": [], "restore": [], "schema": [], "ui": [],
}
FONT = ("settings get system font_scale", "settings put system font_scale 1.5", "settings put system font_scale {original}")


class CommandLineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.runs = self.tmp / "strata-runs"

    def patch(self, target, **kwargs):
        patcher = mock.patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def make_run(self, data=None, name="2026-12-10_09-00-00", root=None):
        folder = (root or self.runs) / name
        folder.mkdir(parents=True)
        (folder / "results.json").write_text(json.dumps(
            data if data is not None else make_results("run-20261210-090000", status="completed", exit_code=0)),
            encoding="utf-8")
        return folder

    # -- the commands exist and take --json -------------------------------------------------------

    def test_every_command_in_fr_c1_exists(self):
        for name, extra in MINIMAL.items():
            with self.subTest(command=name):
                args = cli.parser().parse_args([name, *extra])
                self.assertEqual(args.command, name)
        for name in ("screens", "profile"):
            self.assertIn(name, cli.parser().format_help())

    def test_every_command_takes_json(self):
        every = dict(MINIMAL, screens=[], profile=["build", "--repo", "x"])
        for name, extra in every.items():
            with self.subTest(command=name):
                args = cli.parser().parse_args([name, *extra, "--json"])
                self.assertIs(args.json, True)
                self.assertIs(cli.parser().parse_args([name, *extra]).json, False)

    # -- run ----------------------------------------------------------------------------------------

    def test_run_builds_options_from_flags_and_repeats_screen_and_recipe(self):
        run = self.patch("strata.runner.run", return_value=runner.Outcome(0, "run-1", None))
        code, out, err = call("run", "--profile", "p", "--device", "S1", "--package", "com.x", "--screen", "A",
                              "--screen", "B", "--recipe", "taps", "--recipe", "fast", "--events", "500",
                              "--seed", "7", "--max-minutes", "2.5", "--skip-refused", "--no-captures",
                              "--runs", "elsewhere")
        self.assertEqual(code, 0, err)
        options = run.call_args[0][0]
        self.assertEqual(options, runner.Options(
            profile="p", device="S1", package="com.x", screens=("A", "B"), recipes=("taps", "fast"), events=500,
            seed=7, max_minutes=2.5, skip_refused=True, no_captures=True, runs="elsewhere"))
        # the acknowledgement flags are only ever what the person typed
        self.assertIs(options.yes, False)
        self.assertIs(options.allow_production_backend, False)
        run.reset_mock()
        call("run", "--plan", "nightly", "--yes", "--allow-production-backend", "--json", "--dry-run")
        options = run.call_args[0][0]
        self.assertEqual((options.plan, options.yes, options.allow_production_backend, options.json, options.dry_run),
                         ("nightly", True, True, True, True))

    def test_run_json_with_an_aimed_recipe(self):
        """T-005 step 2b (D7): the `taps` recipe aims at elements and `run --recipe taps --json` needs no new flag."""
        from strata import recipes
        run = self.patch("strata.runner.run", return_value=runner.Outcome(0, "run-1", None))
        code, _, err = call("run", "--screen", "A", "--recipe", "taps", "--json")
        self.assertEqual(code, 0, err)
        options = run.call_args[0][0]
        self.assertEqual((options.recipes, options.json), (("taps",), True))
        self.assertEqual(recipes.load_recipe(options.recipes[0])["aim"], "elements")
        self.assertEqual(recipes.aim(recipes.load_recipe("fast")), "random")

    def test_allow_production_taps_reaches_the_runner(self):
        run = self.patch("strata.runner.run")
        call("run", "--allow-production-backend", "--allow-production-taps")
        self.assertIs(run.call_args[0][0].allow_production_taps, True)
        run.reset_mock()
        call("run")
        self.assertIs(run.call_args[0][0].allow_production_taps, False)
        replay = self.patch("strata.launch.replay", return_value=runner.Outcome(0, "run-2", None))
        call("replay", "t1", "--run", "x", "--allow-production-backend", "--allow-production-taps")
        self.assertIs(replay.call_args[0][0].allow_production_taps, True)
        call("replay", "t1", "--run", "x")
        self.assertIs(replay.call_args[0][0].allow_production_taps, False)

    def test_run_detach_and_the_hidden_from_request_go_to_launch(self):
        run = self.patch("strata.runner.run")
        detach = self.patch("strata.launch.detach", return_value=runner.Outcome(0, "run-1", None))
        child = self.patch("strata.launch.child", return_value=runner.Outcome(1, "run-1", None))
        code, _, err = call("run", "--screen", "A", "--recipe", "taps", "--detach")
        self.assertEqual((code, detach.call_count), (0, 1), err)
        self.assertIs(detach.call_args[0][0].detach, True)
        code, _, err = call("run", "--from-request", str(self.tmp / "folder"))
        self.assertEqual(code, 1, err)
        self.assertEqual(str(child.call_args[0][0]), str(self.tmp / "folder"))
        run.assert_not_called()
        helped = io.StringIO()
        with contextlib.redirect_stdout(helped), self.assertRaises(SystemExit):
            cli.main(["run", "--help"])
        self.assertNotIn("from-request", helped.getvalue())

    def test_run_exit_code_is_the_runs(self):
        run = self.patch("strata.runner.run")
        for exit_code in (0, 1, 3, 4):
            with self.subTest(exit_code=exit_code):
                run.return_value = runner.Outcome(exit_code, "run-1", None)
                self.assertEqual(call("run", "--screen", "A", "--recipe", "taps")[0], exit_code)

    def test_refusals_print_one_json_object_under_json(self):
        status = self.patch("strata.control.status", side_effect=Refused("There is no run 'x' in strata-runs."))
        code, out, err = call("status", "x", "--json")
        self.assertEqual((code, err), (2, ""))
        self.assertEqual(json.loads(out), {"error": "There is no run 'x' in strata-runs.", "exitCode": 2})
        status.side_effect = NotRestored("Changes are still on the device.")
        code, out, err = call("status", "x", "--json")
        self.assertEqual((code, err), (4, ""))
        self.assertEqual(json.loads(out), {"error": "Changes are still on the device.", "exitCode": 4})
        code, out, err = call("status", "x")
        self.assertEqual((code, out), (4, ""))
        self.assertEqual(err, "strata: Changes are still on the device.\n")
        run = self.patch("strata.runner.run", side_effect=Refused("Give a screen."))
        code, out, err = call("run", "--json")
        self.assertEqual((code, err), (2, ""))
        event = json.loads(out)  # `run` prints its refusal as one event line
        self.assertEqual((event["type"], event["status"], event["exitCode"], event["reason"]),
                         ("run-ended", "refused", 2, "Give a screen."))
        run.reset_mock()
        code, out, err = call("run", "--json", "--events", "many")  # a flag that is not a number
        self.assertEqual((code, err), (2, ""))
        self.assertEqual(json.loads(out)["status"], "refused")
        run.assert_not_called()
        code, out, err = call("status", "--json")  # a missing argument
        self.assertEqual((code, err), (2, ""))
        self.assertEqual(sorted(json.loads(out)), ["error", "exitCode"])

    def test_adb_errors_exit_2(self):
        find = self.patch("strata.adb.find_adb")
        self.patch("strata.prepare.start_server")
        devices = self.patch("strata.prepare.devices")
        cases = [(find, adb.AdbNotFound("adb was not found.")), (devices, adb.NoDevice("No device is ready.")),
                 (devices, adb.SeveralDevices("2 devices.")), (devices, adb.DeviceTimeout("adb gave no answer."))]
        for target, error in cases:
            with self.subTest(error=type(error).__name__):
                find.side_effect = devices.side_effect = None
                target.side_effect = error
                code, out, err = call("devices")
                self.assertEqual((code, out, err), (2, "", "strata: %s\n" % error))
                code, out, err = call("devices", "--json")
                self.assertEqual((code, err, json.loads(out)), (2, "", {"error": str(error), "exitCode": 2}))

    def test_a_ctrl_c_out_of_a_run_or_a_launch_exits_3(self):
        for target, argv in (("strata.runner.run", ["run", "--screen", "A", "--recipe", "taps"]),
                             ("strata.launch.detach", ["run", "--detach"]),
                             ("strata.launch.child", ["run", "--from-request", "folder"]),
                             ("strata.launch.replay", ["replay", "t1", "--run", "latest"])):
            with self.subTest(target=target):
                with mock.patch(target, side_effect=KeyboardInterrupt):
                    code, out, err = call(*argv)
                    self.assertEqual((code, out), (3, ""))
                    self.assertIn("strata: ", err)
                    self.assertIn("strata restore", err)
                    self.assertNotIn("Traceback", err)
                    if "--from-request" in argv:
                        continue  # the child takes no other flag, `--json` included
                    code, out, err = call(*argv, "--json")
                    event = json.loads(out)  # one event line, nothing else
                    self.assertEqual((code, err, event["type"], event["exitCode"]), (3, "", "run-ended", 3))

    # -- status, wait, stop -------------------------------------------------------------------------

    def test_status_and_wait_print_the_run_status(self):
        data = {"runId": "run-20261210-090000", "folder": "2026-12-10_09-00-00", "status": "completed", "reason": None,
                "exitCode": 1, "restored": True, "tests": {"found": 1, "passed": 2}, "findings": {"crash": 1},
                "current": None, "alive": False, "stopRequested": 0}
        status = self.patch("strata.control.status", return_value=dict(data))
        wait = self.patch("strata.control.wait", return_value=dict(data))
        code, out, err = call("status", "latest", "--runs", "r")
        self.assertEqual(code, 0, err)
        self.assertEqual(status.call_args[0][:2], ("r", "latest"))
        self.assertIn("run-20261210-090000", out)
        self.assertIn("completed", out)
        self.assertIn("crash", out)
        code, out, err = call("status", "latest", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["status"], "completed")
        self.assertEqual(json.loads(out)["exitCode"], 1)
        for exit_code, status_word in ((0, "completed"), (1, "completed"), (3, "interrupted"), (4, "completed")):
            with self.subTest(exit_code=exit_code):  # `wait` exits with the run's own exit code
                wait.return_value = dict(data, status=status_word, exitCode=exit_code)
                code, out, err = call("wait", "run-1", "--timeout", "30", "--json")
                self.assertEqual((code, err), (exit_code, ""))
                self.assertEqual(json.loads(out)["exitCode"], exit_code)
        self.assertEqual(wait.call_args[0][:3], ("strata-runs", "run-1", 30.0))

    def test_wait_timeout_exits_3_with_status_running(self):
        running = {"runId": "run-1", "status": "running", "reason": None, "exitCode": None, "restored": None,
                   "tests": {}, "findings": {}, "current": {"test": "t1", "burst": 2}, "alive": True,
                   "stopRequested": 0, "waited": "timeout"}
        wait = self.patch("strata.control.wait", return_value=running)
        code, out, err = call("wait", "run-1", "--timeout", "5", "--json")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual(json.loads(out)["status"], "running")
        self.assertEqual(json.loads(out)["waited"], "timeout")
        code, out, err = call("wait", "run-1", "--timeout", "5")
        self.assertEqual(code, 3)
        self.assertIn("running", out)
        self.assertIn("5", out + err)
        wait.side_effect = KeyboardInterrupt  # Ctrl-C ends the waiting, not the run
        code, out, err = call("wait", "run-1")
        self.assertEqual(code, 3)
        self.assertIn("keeps", err)

    def test_wait_refuses_a_nan_or_negative_timeout(self):
        wait = self.patch("strata.control.wait")
        for value in ("nan", "-1", "-0.5"):
            with self.subTest(timeout=value):
                code, out, err = call("wait", "run-1", "--timeout=" + value, "--json")
                self.assertEqual((code, err), (2, ""))
                self.assertIn("--timeout", json.loads(out)["error"])
        wait.assert_not_called()
        wait.return_value = {"status": "completed", "exitCode": 0}
        self.assertEqual(call("wait", "run-1", "--timeout", "0")[0], 0)  # one look, then give up

    def test_stop_prints_what_the_request_means(self):
        stop = self.patch("strata.control.stop", return_value={
            "runId": "run-1", "level": 1, "meaning": "finish the current step, put the device back, write the report"})
        code, out, err = call("stop", "run-1", "--runs", "r")
        self.assertEqual(code, 0, err)
        self.assertEqual(stop.call_args[0], ("r", "run-1"))
        self.assertIn("run-1", out)
        self.assertIn("finish the current step, put the device back, write the report", out)
        code, out, err = call("stop", "run-1", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["level"], 1)
        stop.side_effect = Refused("Run run-1 has already ended (completed).")
        code, out, err = call("stop", "run-1")
        self.assertEqual(code, 2)
        self.assertIn("already ended", err)

    # -- findings, replay, report, history ----------------------------------------------------------

    def test_findings_filter_by_kind_with_stack_evidence_and_replay(self):
        crash = make_finding("F-0001", "crash", "NPE at Foo.bar", test="t1")
        crash.update(stack=["java.lang.NullPointerException", "at Foo.bar(Foo.kt:12)"],
                     evidence={"capture": {"state": "kept", "file": "evidence/F-0001.png"},
                               "uiDump": {"state": "kept"}, "log": ["E boom"], "logOmitted": 0},
                     replay={"command": "strata replay F-0001 --run run-20261210-090000 --until-first",
                             "class": "same-input-env", "differs": [], "reproduced": {"times": 0, "of": 0}})
        anr = make_finding("F-0002", "anr", "ANR in Main", test="t1")
        anr["evidence"] = {"capture": {"state": "withheld", "reason": "screen is no-capture"}}
        escaping = make_finding("F-0003", "crash", "ISE at Bill", test="t2")
        escaping["evidence"] = {"capture": {"state": "kept", "file": "../../secret.png"}}
        folder = self.make_run(make_results("run-20261210-090000", findings=[crash, anr, escaping]))
        code, out, err = call("findings", "latest", "--kind", "crash", "--runs", str(self.runs), "--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual([f["id"] for f in data["findings"]], ["F-0001", "F-0003"])
        first = data["findings"][0]
        self.assertEqual(first["stack"], ["java.lang.NullPointerException", "at Foo.bar(Foo.kt:12)"])
        wanted = folder.resolve() / "tests" / "t1" / "evidence" / "F-0001.png"
        self.assertEqual(Path(first["evidence"]["capture"]["path"]), wanted)
        self.assertTrue(Path(first["evidence"]["capture"]["path"]).is_absolute())
        self.assertEqual(Path(first["evidence"]["uiDump"]["path"]),
                         folder.resolve() / "tests" / "t1" / "evidence" / "F-0001.ui.xml")
        self.assertTrue(first["replay"]["command"].startswith("strata replay F-0001 --run run-20261210-090000"))
        self.assertIn("--runs", first["replay"]["command"])  # the run is not in the default folder
        self.assertNotIn("path", data["findings"][1]["evidence"]["capture"])  # a file name that leaves the folder
        everything = json.loads(call("findings", "run-20261210-090000", "--runs", str(self.runs), "--json")[1])
        self.assertEqual([f["id"] for f in everything["findings"]], ["F-0001", "F-0002", "F-0003"])
        self.assertNotIn("path", everything["findings"][1]["evidence"]["capture"])  # withheld: nothing to point at
        code, out, err = call("findings", "latest", "--runs", str(self.runs))
        self.assertEqual(code, 0, err)
        self.assertIn("F-0001", out)
        self.assertIn(str(wanted), out)

    def test_replay_passes_target_run_and_until_first(self):
        replay = self.patch("strata.launch.replay", return_value=runner.Outcome(1, "run-2", None))
        code, _, err = call("replay", "F-0003", "--run", "run-1", "--until-first", "--device", "S1", "--package",
                            "com.x", "--yes", "--allow-production-backend", "--no-captures", "--detach",
                            "--runs", "r", "--json")
        self.assertEqual(code, 1, err)
        options = replay.call_args[0][0]
        self.assertEqual(options.replay, {"target": "F-0003", "run": "run-1", "untilFirst": True})
        self.assertEqual((options.device, options.package, options.yes, options.allow_production_backend,
                          options.no_captures, options.detach, options.runs, options.json),
                         ("S1", "com.x", True, True, True, True, "r", True))
        call("replay", "t2", "--run", "latest")
        options = replay.call_args[0][0]
        self.assertEqual(options.replay, {"target": "t2", "run": "latest", "untilFirst": False})
        self.assertEqual((options.yes, options.allow_production_backend, options.detach), (False, False, False))

    def test_report_rebuilds_and_shareable_writes_the_copy(self):
        folder = self.make_run(make_results("run-20261210-090000", findings=[make_finding()]))
        code, out, err = call("report", "latest", "--runs", str(self.runs))
        self.assertEqual(code, 0, err)
        self.assertEqual(Path(out.strip()), folder / "report.html")
        self.assertIn("run-20261210-090000", (folder / "report.html").read_text(encoding="utf-8"))
        self.assertFalse((folder / "report-shareable.html").exists())
        code, out, err = call("report", "run-20261210-090000", "--shareable", "--runs", str(self.runs), "--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(Path(data["file"]), folder / "report-shareable.html")
        self.assertIs(data["shareable"], True)
        self.assertTrue((folder / "report-shareable.html").exists())

    def test_history_lists_runs_and_finding_states(self):
        from strata import history
        found = make_finding()
        self.runs.mkdir()
        history.update(self.runs, make_results("run-20261201-100000", findings=[found], status="completed", exit_code=1))
        history.update(self.runs, make_results("run-20261202-100000"))
        code, out, err = call("history", "--runs", str(self.runs))
        self.assertEqual(code, 0, err)
        self.assertIn("run-20261201-100000", out)
        self.assertIn("run-20261202-100000", out)
        runs = json.loads(call("history", "--runs", str(self.runs), "--json")[1])["runs"]
        self.assertEqual([r["runId"] for r in runs], ["run-20261202-100000", "run-20261201-100000"])
        code, out, err = call("history", "--findings", "--runs", str(self.runs))
        self.assertEqual(code, 0, err)
        self.assertIn("crash", out)
        self.assertIn("uncovered", out)
        rows = json.loads(call("history", "--findings", "--runs", str(self.runs), "--json")[1])["findings"]
        self.assertEqual([(r["kind"], r["state"]) for r in rows], [("crash", "uncovered")])
        empty = json.loads(call("history", "--runs", str(self.tmp / "none"), "--json")[1])
        self.assertEqual(empty["runs"], [])

    # -- restore ------------------------------------------------------------------------------------

    def restore_setup(self):
        self.device = FakeDevice({"system font_scale": "1.0"})
        self.journal_folder, self.locks = self.tmp / "journal", self.tmp / "locks"
        self.patch("strata.adb.find_adb", return_value="adb")
        self.patch("strata.prepare.start_server")
        self.patch("strata.prepare.devices", return_value=[adb.DeviceEntry("phone-1", "device", "Pixel")])
        self.patch("strata.adb.Adb", return_value=self.device)
        self.patch("strata.journal.default_folder", return_value=self.journal_folder)
        self.patch("strata.prepare.LOCKS", new=self.locks)
        left = Journal(self.device, "phone-1", self.journal_folder)
        left.change("font", read=FONT[0], apply=FONT[1], restore=FONT[2])  # a run died after this change

    def test_restore_exits_4_when_something_stays(self):
        self.restore_setup()
        code, out, err = call("restore", "--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual((data["device"], data["putBack"], data["problems"]), ("phone-1", ["font"], []))
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertEqual(Journal(self.device, "phone-1", self.journal_folder).pending(), [])
        self.assertEqual(list(self.locks.glob("*.lock")), [])
        Journal(self.device, "phone-1", self.journal_folder).change("font", read=FONT[0], apply=FONT[1], restore=FONT[2])
        self.device.refuse.add("system font_scale")  # the device will not take the original back
        code, out, err = call("restore", "--json")
        self.assertEqual((code, err), (4, ""))
        data = json.loads(out)
        self.assertEqual([(p["key"], p["expected"], p["actual"]) for p in data["problems"]], [("font", "1.0", "1.5")])
        self.assertEqual([e.key for e in Journal(self.device, "phone-1", self.journal_folder).pending()], ["font"])
        self.assertEqual(list(self.locks.glob("*.lock")), [])  # the lock is let go whatever happened
        code, out, err = call("restore")
        self.assertEqual((code, err), (4, ""))
        self.assertIn("font", out)

    def test_restore_refuses_while_a_run_holds_the_device(self):
        self.restore_setup()
        holder = DeviceLock("phone-1", "run-20261210-090000", self.locks).acquire()  # this process: alive
        self.addCleanup(holder.release)
        before = list(self.device.log)
        code, out, err = call("restore")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("run-20261210-090000", err)
        self.assertEqual(self.device.log, before + [SERIAL_COMMAND])  # only which phone it is was asked; nothing changed
        self.assertEqual([e.key for e in Journal(self.device, "phone-1", self.journal_folder).pending()], ["font"])
        self.assertTrue((self.locks / "phone-1.lock").exists())  # the run's lock is not touched

    def test_restore_takes_the_lock_then_reloads_the_journal_before_restoring(self):
        self.restore_setup()
        seen = []
        lock_file = self.locks / "phone-1.lock"

        class Spy:
            def __init__(self, device, serial, folder=None):
                seen.append(("init", lock_file.exists()))

            def reload(self):
                seen.append(("reload", lock_file.exists()))

            def pending(self):
                return []

            def restore(self):
                seen.append(("restore", lock_file.exists()))
                return []

        self.patch("strata.prepare.Journal", new=Spy)
        self.assertEqual(call("restore")[0], 0)
        self.assertEqual([step for step, _ in seen if step != "init"], ["reload", "restore"])
        self.assertTrue(all(held for step, held in seen if step != "init"))
        self.assertFalse(lock_file.exists())

    # -- the rest -----------------------------------------------------------------------------------

    def test_schema_prints_the_schema(self):
        text = (ROOT / "docs" / "schema.md").read_text(encoding="utf-8")
        code, out, err = call("schema")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("# Strata data schema `strata/1`", out)
        self.assertEqual(out.strip(), text.strip())
        code, out, err = call("schema", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {"schema": "strata/1", "text": text})

    def test_doctor_exits_2_on_a_failure_and_json_lists_the_checks(self):
        ok = {"id": "adb", "state": "ok", "title": "adb found", "detail": "/sdk/adb", "fix": ""}
        bad = {"id": "app", "state": "failure", "title": "The app cannot be used", "detail": "not debuggable",
               "fix": "Install a debuggable build."}
        report = {"checks": [ok, bad], "device": None, "app": None, "backend": None, "pending": [], "ok": False}
        check = self.patch("strata.doctor.check", return_value=report)
        code, out, err = call("doctor", "--profile", "p", "--device", "S1", "--package", "com.x", "--launch", "--json")
        self.assertEqual((code, err), (2, ""))
        self.assertEqual(check.call_args[0][0], "p")
        self.assertEqual((check.call_args[1]["serial"], check.call_args[1]["package"], check.call_args[1]["launch"]),
                         ("S1", "com.x", True))
        data = json.loads(out)
        self.assertEqual([c["id"] for c in data["checks"]], ["adb", "app"])
        self.assertIs(data["ok"], False)
        code, out, err = call("doctor", "--profile", "p")
        self.assertEqual(code, 2)
        self.assertIn("The app cannot be used", out)
        self.assertIn("Install a debuggable build.", out)
        self.assertIs(check.call_args[1]["launch"], False)
        check.return_value = dict(report, checks=[ok], ok=True)
        self.assertEqual(call("doctor", "--profile", "p")[0], 0)

    def test_recipes_and_devices_list(self):
        code, out, err = call("recipes")
        self.assertEqual((code, err), (0, ""))
        for name in ("taps", "sweep", "chaos"):
            self.assertIn(name, out)
        names = [r["name"] for r in json.loads(call("recipes", "--json")[1])["recipes"]]
        self.assertIn("sweep", names)
        self.patch("strata.adb.find_adb", return_value="adb")
        self.patch("strata.prepare.start_server")
        self.patch("strata.prepare.devices", return_value=[
            adb.DeviceEntry("emulator-5554", "device", "sdk_gphone"), adb.DeviceEntry("R5CT", "unauthorized", None)])
        code, out, err = call("devices")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("emulator-5554", out)
        self.assertIn("unauthorized", out)
        listed = json.loads(call("devices", "--json")[1])["devices"]
        self.assertEqual([(d["serial"], d["state"], d["model"]) for d in listed],
                         [("emulator-5554", "device", "sdk_gphone"), ("R5CT", "unauthorized", None)])

    def test_ui_starts_the_web_server(self):
        web = types.SimpleNamespace(serve=mock.Mock())
        # both: `from strata import web` reads the package's attribute once any earlier test has imported the module
        with mock.patch.dict(sys.modules, {"strata.web": web}), mock.patch("strata.web", web, create=True):
            self.assertEqual(call("ui", "--port", "8123", "--no-browser", "--runs", "r", "--profile", "p")[0], 0)
            web.serve.assert_called_once_with("r", profile="p", port=8123, open_browser=False, json=False)
            web.serve.reset_mock()
            self.assertEqual(call("ui")[0], 0)
            web.serve.assert_called_once_with("strata-runs", profile=None, port=0, open_browser=True, json=False)
            web.serve.reset_mock()
            self.assertEqual(call("ui", "--json", "--no-browser")[0], 0)
            web.serve.assert_called_once_with("strata-runs", profile=None, port=0, open_browser=False, json=True)
            web.serve.side_effect = KeyboardInterrupt  # closing the page's server with Ctrl-C is not a failure
            self.assertEqual(call("ui")[0], 0)

    # -- round 2 ------------------------------------------------------------------------------------

    def test_an_abbreviated_flag_never_sets_an_acknowledgement(self):
        run = self.patch("strata.runner.run")
        detach = self.patch("strata.launch.detach")
        child = self.patch("strata.launch.child")
        replay = self.patch("strata.launch.replay")
        with self.assertRaises(Refused):
            cli.parser().parse_args(["run", "--a", "--y", "--from", "X"])
        for argv in (["run", "--a"], ["run", "--y"], ["run", "--allow"], ["run", "--allow-prod"], ["run", "--from", "X"],
                     ["replay", "t1", "--run", "x", "--a"], ["replay", "t1", "--run", "x", "--y"],
                     ["run", "--det"], ["run", "--dry"], ["run", "--allow-production-t"],
                     ["replay", "t1", "--run", "x", "--allow-production-t"]):
            with self.subTest(argv=argv):
                code, out, err = call(*argv)
                self.assertEqual(code, 2)
                self.assertIn("unrecognized", err)
        for mocked in (run, detach, child, replay):
            mocked.assert_not_called()

    def finding_run(self, found, root=None, run_id="run-20261210-090000"):
        root = root or self.runs
        self.make_run(make_results(run_id, findings=found), root=root)
        return root

    def replay_commands(self, root, *extra):
        data = json.loads(call("findings", "latest", "--runs", str(root), "--json", *extra)[1])
        return [f["replay"] for f in data["findings"]]

    def test_the_replay_command_is_rebuilt_from_checked_parts(self):
        good = make_finding("F-0001")
        good["replay"] = {"command": "echo injected", "class": "same-input-env"}
        hostile_id = make_finding("F-0002 $(id)")
        no_replay = make_finding("t1x")
        root = self.finding_run([good, hostile_id, no_replay])
        shown = self.replay_commands(root)
        self.assertEqual(shown[0]["command"], "strata replay F-0001 --run run-20261210-090000 --until-first --runs %s"
                         % __import__("shlex").quote(os.path.abspath(root)))
        self.assertEqual(shown[0]["class"], "same-input-env")  # the rest of the stored replay stays
        for bad in shown[1:]:
            self.assertIsNone(bad["command"])
            self.assertTrue(bad["commandNote"])
        text = call("findings", "latest", "--runs", str(root))[1]
        self.assertNotIn("injected", text)
        self.assertNotIn("$(id)\n    replay: strata", text)
        self.assertIn("replay: not shown", text)
        hostile_run = self.tmp / "other"
        self.finding_run([make_finding("F-0001")], root=hostile_run, run_id="run-1; touch pwned")
        shown = self.replay_commands(hostile_run)
        self.assertIsNone(shown[0]["command"])
        self.assertNotIn("pwned", json.dumps(shown[0]["commandNote"] or ""))

    def test_the_runs_folder_in_a_replay_command_is_quoted(self):
        import shlex
        for name in ("my runs", "it's here", "a;b"):
            with self.subTest(folder=name):
                root = self.finding_run([make_finding("F-0001")], root=self.tmp / name)
                command = self.replay_commands(root)[0]["command"]
                self.assertEqual(shlex.split(command)[-2:], ["--runs", os.path.abspath(root)])
        # the Windows rules, as the command line of cmd.exe reads them
        for folder in ("C:\\Program Files (x86)\\runs", "C:\\\u0645\u062c\u0644\u062f", "D:\\strata-runs_2"):
            self.assertEqual(replay_command("F-0001", "run-1", folder, os_name="nt")[0],
                             'strata replay F-0001 --run run-1 --until-first --runs "%s"' % folder)
        quiet, note = replay_command("F-0001", "run-1", "C:\\my runs", os_name="nt")
        self.assertEqual(quiet, 'strata replay F-0001 --run run-1 --until-first --runs "C:\\my runs"')
        for folder in ("C:\\a&b", "C:\\a^b", "C:\\100%", "C:\\a|b", "C:\\a<b", 'C:\\a"b', "C:\\a$b", "C:\\a`b",
                       "C:\\a!b", "C:\\$(id)", "C:\\a\u201cb", "C:\\a\u201db", "C:\\a\u201eb", "C:\\a;b", "C:\\a'b"):
            command, note = replay_command("F-0001", "run-1", folder, os_name="nt")
            self.assertIsNone(command, folder)
            self.assertIn(folder, note)  # the folder is given in the text instead

    def test_evidence_paths_stay_inside_the_test_folder(self):
        def found(number, test, name):
            item = make_finding("F-%04d" % number, test=test)
            item["evidence"] = {"capture": {"state": "kept", "file": name}}
            return item

        items = [found(1, "t1", "evidence/F-0001.png"), found(2, "C:", "evidence/F-0002.png"),
                 found(3, "t1", "/etc/x"), found(4, "t1", "C:\\x"), found(5, "t1", "evidence/../../x"),
                 found(6, "t1", "evidence\\..\\x"), found(7, "..", "evidence/F-0007.png"),
                 found(8, "t1/..", "evidence/F-0008.png"), found(9, "t1", "")]
        items[1]["first"]["test"] = "C:"
        root = self.finding_run(items)
        rows = json.loads(call("findings", "latest", "--runs", str(root), "--json")[1])["findings"]
        paths = [r["evidence"]["capture"].get("path") for r in rows]
        self.assertTrue(paths[0].endswith("F-0001.png"))
        self.assertEqual(paths[1:8], [None] * 7)
        self.assertTrue(paths[8].endswith("F-0009.png"))  # an empty name means the default file

    def test_a_symlinked_test_folder_gives_no_evidence_path(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        items = []
        for number, test in ((1, "t1"), (2, "t2")):
            item = make_finding("F-%04d" % number, test=test)
            item["evidence"] = {"capture": {"state": "kept", "file": "evidence/x.png"}}
            items.append(item)
        root = self.finding_run(items)
        folder = root / "2026-12-10_09-00-00"
        (folder / "tests" / "t1").mkdir(parents=True)
        os.symlink(str(outside), str(folder / "tests" / "t2"))
        shown = json.loads(call("findings", "latest", "--runs", str(root), "--json")[1])["findings"]
        self.assertTrue(shown[0]["evidence"]["capture"]["path"].endswith("x.png"))
        self.assertNotIn("path", shown[1]["evidence"]["capture"])  # tests/t2 leads out of the run
        os.rename(str(folder / "tests"), str(folder / "real-tests"))
        os.symlink(str(folder / "real-tests"), str(folder / "tests"))  # the tests folder itself is a link
        shown = json.loads(call("findings", "latest", "--runs", str(root), "--json")[1])["findings"]
        self.assertNotIn("path", shown[0]["evidence"]["capture"])

    def test_one_malformed_finding_does_not_hide_the_others(self):
        broken = {"id": "F-0001", "kind": "crash", "stack": "notalist", "evidence": "nope", "tests": "t1",
                  "first": "t1", "replay": ["x"]}
        worse = {"id": "F-0003", "kind": "crash", "stack": [1, None, "ok"], "evidence": {"capture": "x"}}
        good = make_finding("F-0002")
        good["stack"] = ["boom"]
        root = self.finding_run([broken, good, "not even a dict", worse])
        for extra in ((), ("--json",)):
            with self.subTest(extra=extra):
                code, out, err = call("findings", "latest", "--runs", str(root), *extra)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("F-0002", out)
                self.assertIn("F-0001", out)
        text = call("findings", "latest", "--runs", str(root))[1]
        self.assertNotIn("\n    n\n", text)  # no stack printed a letter at a time
        self.assertIn("boom", text)
        self.assertEqual([r["id"] for r in json.loads(call("findings", "latest", "--runs", str(root), "--json")[1])["findings"]],
                         ["F-0001", "F-0002", "F-0003"])

    def test_a_finding_that_cannot_be_read_or_printed_is_listed_without_its_parts(self):
        good = make_finding("F-0002")
        good["stack"] = ["boom"]
        nul = make_finding("F-0001", test="t1")
        nul["evidence"] = {"capture": {"state": "kept", "file": "evidence/a\x00.png"}}
        loop = make_finding("F-0003", test="t1")
        loop["evidence"] = {"capture": {"state": "kept", "file": "evidence/loop/x.png"}}
        deep = make_finding("F-0004", test="t1")
        deep["deep"] = "@@DEEP@@"
        nan = make_finding("F-0005", test="t1")
        nan["count"] = "@@NAN@@"
        root = self.finding_run([nul, good, loop, deep, nan])
        folder = root / "2026-12-10_09-00-00"
        (folder / "tests" / "t1" / "evidence").mkdir(parents=True)
        os.symlink("loop", str(folder / "tests" / "t1" / "evidence" / "loop"))  # a link that leads to itself
        written = (folder / "results.json").read_text(encoding="utf-8")
        written = written.replace('"@@DEEP@@"', "[" * 600 + "]" * 600).replace('"@@NAN@@"', "1e999")
        (folder / "results.json").write_text(written, encoding="utf-8")
        for extra in ((), ("--json",)):
            with self.subTest(extra=extra):
                code, out, err = call("findings", "latest", "--runs", str(root), *extra)
                self.assertEqual((code, err), (0, ""))
                for ident in ("F-0001", "F-0002", "F-0003", "F-0004", "F-0005"):
                    self.assertIn(ident, out)
        data = json.loads(call("findings", "latest", "--runs", str(root), "--json")[1])  # valid JSON: no NaN, no Infinity
        self.assertEqual([f["id"] for f in data["findings"]], ["F-0001", "F-0002", "F-0003", "F-0004", "F-0005"])
        self.assertEqual(data["findings"][1]["stack"], ["boom"])

    def test_text_lines_show_no_control_characters_from_a_log(self):
        nasty = make_finding("F-0001", kind="crash\x1b[2J", signature="sig\x07")
        nasty["frame"] = "Foo\x1b]0;title\x07.bar\x9b"
        nasty["stack"] = ["\x1b[31mboom\r", "ok\tfine"]
        root = self.finding_run([nasty])
        code, out, err = call("findings", "latest", "--runs", str(root))
        self.assertEqual((code, err), (0, ""))
        for bad in ("\x1b", "\x07", "\x9b", "\r"):
            self.assertNotIn(bad, out)
        self.assertIn("boom", out)
        self.assertIn("ok\tfine", out)  # a tab stays

    def test_a_run_id_of_dots_gives_no_replay_command(self):
        for run_id in ("..", "."):
            with self.subTest(run_id=run_id):
                self.assertIsNone(replay_command("F-0001", run_id)[0])

    def test_from_request_refuses_every_other_run_flag(self):
        child = self.patch("strata.launch.child", return_value=runner.Outcome(0, "run-1", None))
        run = self.patch("strata.runner.run")
        for extra in (["--dry-run"], ["--yes"], ["--runs", "z"], ["--screen", "A"], ["--detach"], ["--json"],
                      ["--events", "5"], ["--allow-production-backend"], ["--profile", "p"]):
            with self.subTest(extra=extra):
                code, out, err = call("run", "--from-request", "X", *extra)
                self.assertEqual(code, 2)
                self.assertIn("--from-request is for the detached child only", err + out)
        child.assert_not_called()
        run.assert_not_called()
        self.assertEqual(call("run", "--from-request", "X")[0], 0)
        child.assert_called_once()

    def test_restore_after_a_ctrl_c_exits_4_naming_what_stays(self):
        self.restore_setup()
        Journal(self.device, "phone-1", self.journal_folder).change(
            "wifi", read="settings get global wifi_on", apply="settings put global wifi_on 0",
            restore="settings put global wifi_on {original}")
        self.device.settings["global wifi_on"] = "1"

        def interrupt():
            raise KeyboardInterrupt

        self.device.on("settings put system font_scale 1.0", interrupt)  # wifi (last change) goes back first
        code, out, err = call("restore")
        self.assertEqual((code, out), (4, ""))
        self.assertIn("font", err)
        self.assertNotIn("wifi", err)
        self.assertEqual([e.key for e in Journal(self.device, "phone-1", self.journal_folder).pending()], ["font"])
        self.assertEqual(list(self.locks.glob("*.lock")), [])
        code, out, err = call("restore", "--json")
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(out)["exitCode"], 4)

    def test_restore_with_a_device_that_stops_answering_exits_4(self):
        self.restore_setup()

        def slow():
            raise adb.DeviceTimeout("adb gave no answer")

        self.device.on("settings put system font_scale 1.0", slow)
        code, out, err = call("restore")
        self.assertEqual((code, out), (4, ""))
        self.assertIn("font", err)
        self.assertIn("strata restore", err)
        self.assertEqual(list(self.locks.glob("*.lock")), [])

    def test_restore_takes_over_the_lock_of_a_run_that_is_gone(self):
        self.restore_setup()
        self.locks.mkdir()
        (self.locks / "phone-1.lock").write_text(json.dumps({"run_id": "run-20261210-090000", "pid": 999999}),
                                                 encoding="utf-8")
        self.patch("strata.lock.pid_alive", return_value=False)
        code, out, err = call("restore", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["putBack"], ["font"])
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertEqual(list(self.locks.glob("*.lock")), [])

    def test_no_command_prints_usage_on_stderr_and_exits_2(self):
        code, out, err = call()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("usage: strata", err)

    def test_a_hand_edited_exit_code_that_is_not_an_int_is_not_the_runs(self):
        wait = self.patch("strata.control.wait")
        for value in (True, False, "1", 1.0, None, 7):
            with self.subTest(exit_code=value):
                wait.return_value = {"status": "completed", "exitCode": value}
                self.assertEqual(call("wait", "run-1")[0], 3)

    def test_a_really_closed_pipe_is_quiet_and_keeps_the_exit_code(self):
        for argv in (["schema"], ["schema", "--json"], ["recipes"], ["devices", "--bogus"], ["--help"], ["--version"],
                     ["schema", "--help"]):
            with self.subTest(argv=argv):
                reader, writer = os.pipe()
                os.close(reader)  # nobody reads our output
                try:
                    done = subprocess.run([sys.executable, "-m", "strata", *argv], cwd=ROOT, stdout=writer,
                                          stderr=subprocess.PIPE, timeout=30)
                finally:
                    os.close(writer)
                self.assertEqual(done.returncode, 2 if argv[-1] == "--bogus" else 0, done.stderr)
                self.assertNotIn(b"BrokenPipe", done.stderr)
                self.assertNotIn(b"Traceback", done.stderr)

    def test_a_closed_standard_output_keeps_the_exit_code(self):
        if os.name == "nt":
            self.skipTest("a closed descriptor 1 is a POSIX case")
        for argv, code in ((["schema"], 0), (["recipes", "--json"], 0), (["devices", "--bogus"], 2)):
            with self.subTest(argv=argv):
                done = subprocess.run([sys.executable, "-m", "strata", *argv], cwd=ROOT, stderr=subprocess.PIPE,
                                      stdout=subprocess.DEVNULL, preexec_fn=lambda: os.close(1), timeout=30)
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertNotIn(b"Traceback", done.stderr)

    def test_output_never_stops_for_a_character_the_stream_cannot_write(self):
        class Stream:
            encoding = "utf-8"

            def __init__(self):
                self.calls = []

            def reconfigure(self, **kwargs):
                self.calls.append(kwargs)

        out, err = Stream(), Stream()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            cli._utf8_output()
        for stream in (out, err):
            self.assertEqual([c.get("errors") for c in stream.calls], ["replace"])  # also when it is UTF-8 already

    def test_a_lone_surrogate_in_a_finding_does_not_hide_the_others(self):
        sur = make_finding("F-0001", kind="crash\ud800")
        sur["stack"] = ["boom\ud800x"]
        sur["frame"] = "\ud800"
        sur["\udc00key"] = 1
        sur["evidence"] = {"log": ["\udfff"]}
        good = make_finding("F-0002")
        good["stack"] = ["fine"]
        root = self.finding_run([sur, good])
        self.patch("strata.cli._utf8_output")  # the stream below refuses what UTF-8 cannot hold, as a terminal may

        def strict(*argv):
            raw = io.BytesIO()
            out, err = io.TextIOWrapper(raw, encoding="utf-8", errors="strict"), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(list(argv))
            out.flush()
            return code, raw.getvalue().decode("utf-8"), err.getvalue()

        for extra in ((), ("--json",)):
            with self.subTest(extra=extra):
                code, out, err = strict("findings", "latest", "--runs", str(root), *extra)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("F-0001", out)
                self.assertIn("F-0002", out)
                self.assertIn("fine", out)
        data = json.loads(strict("findings", "latest", "--runs", str(root), "--json")[1])
        self.assertEqual([f["id"] for f in data["findings"]], ["F-0001", "F-0002"])

    def test_text_lines_show_no_direction_or_line_separator_characters(self):
        nasty = make_finding("F-0001", kind="crash\u202e", signature="s")
        nasty["frame"] = "Foo\u200f\u2066bar\u2069\u061c"
        nasty["stack"] = ["a\u2028b\u2029c", "zero\u200cwidth stays\u200e"]
        root = self.finding_run([nasty])
        code, out, err = call("findings", "latest", "--runs", str(root))
        self.assertEqual((code, err), (0, ""))
        for bad in ("\u202e", "\u200f", "\u2066", "\u2069", "\u061c", "\u2028", "\u2029", "\u200e"):
            self.assertNotIn(bad, out)
        self.assertIn("zero\u200cwidth", out)  # a joiner that Arabic spelling uses stays

    def test_the_report_path_is_shown_without_control_characters(self):
        root = self.tmp / "x\x1b[2Jy"
        folder = self.make_run(make_results("run-20261210-090000"), root=root)
        code, out, err = call("report", "latest", "--runs", str(root))
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("\x1b", out)
        self.assertTrue((folder / "report.html").exists())

    def test_close_stdout_lets_go_of_the_descriptor_it_opens(self):
        with mock.patch("os.open", return_value=99) as opened, mock.patch("os.dup2"), mock.patch("os.close") as closed, \
                mock.patch.object(sys, "stdout", types.SimpleNamespace(fileno=lambda: 1)):
            cli._close_stdout()
        opened.assert_called_once()
        closed.assert_called_once_with(99)

    def test_a_broken_pipe_that_is_not_our_output_is_an_error(self):
        self.patch("strata.control.status", side_effect=BrokenPipeError(32, "Broken pipe"))
        code, out, err = call("status", "run-1")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("strata: ", err)

    def test_restore_with_a_pipe_error_from_the_device_exits_4_naming_what_stays(self):
        self.restore_setup()

        def broken():
            raise BrokenPipeError(32, "Broken pipe")

        self.device.on("settings put system font_scale 1.0", broken)
        code, out, err = call("restore")
        self.assertEqual((code, out), (4, ""))
        self.assertIn("font", err)
        self.assertEqual(list(self.locks.glob("*.lock")), [])

    def test_output_that_cannot_be_written_exits_3_with_one_line(self):
        if os.name == "nt":
            self.skipTest("RLIMIT_FSIZE is a POSIX limit")
        import resource

        def no_file_may_grow():
            resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))

        for argv in (["recipes"], ["recipes", "--json"], ["schema"], ["schema", "--json"], ["--version"], ["--help"]):
            with self.subTest(argv=argv):
                target = self.tmp / "out.txt"
                with open(target, "wb") as sink:
                    done = subprocess.run([sys.executable, "-m", "strata", *argv], cwd=ROOT, stdout=sink,
                                          stderr=subprocess.PIPE, preexec_fn=no_file_may_grow, timeout=30)
                self.assertEqual(done.returncode, 3, done.stderr)
                self.assertNotIn(b"Exception ignored", done.stderr)
                self.assertEqual(len(done.stderr.decode("utf-8").strip().splitlines()), 1, done.stderr)
                self.assertIn("strata: the output could not be written: ", done.stderr.decode("utf-8"))

    def test_a_closed_error_stream_keeps_the_exit_code(self):
        class Closed:
            def write(self, text):
                raise BrokenPipeError(32, "Broken pipe")

            def flush(self):
                raise BrokenPipeError(32, "Broken pipe")

        for argv, code in ((["bogus"], 2), ([], 2), (["status", "x", "--runs", str(self.tmp / "none")], 2)):
            with self.subTest(argv=argv):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(Closed()):
                    self.assertEqual(cli.main(argv), code)
        if os.name != "nt":
            for argv in (["bogus"], []):
                with self.subTest(real=argv):
                    reader, writer = os.pipe()
                    os.close(reader)
                    try:
                        done = subprocess.run([sys.executable, "-m", "strata", *argv], cwd=ROOT, stderr=writer,
                                              stdout=subprocess.PIPE, timeout=30)
                    finally:
                        os.close(writer)
                    self.assertEqual(done.returncode, 2)
                    self.assertEqual(done.stdout, b"")

    def test_a_missing_error_stream_never_sends_the_error_line_to_stdout(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "stderr", None):
            self.assertEqual(cli.main(["bogus"]), 2)
            self.assertEqual(cli.main([]), 2)
        self.assertEqual(out.getvalue(), "")
        if os.name != "nt":
            done = subprocess.run([sys.executable, "-m", "strata", "bogus"], cwd=ROOT, stdout=subprocess.PIPE,
                                  preexec_fn=lambda: os.close(2), timeout=30)
            self.assertEqual((done.returncode, done.stdout), (2, b""))

    def test_a_finding_without_an_id_or_frame_shows_a_question_mark_not_none(self):
        root = self.finding_run([{"kind": "crash"}, {"id": None, "kind": None, "x": "\ud800"}])
        code, out, err = call("findings", "latest", "--runs", str(root))
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("None", out)
        self.assertIn("?\tcrash\t?", out)

    def test_an_nt_runs_folder_ending_in_a_backslash_gives_no_command(self):
        for folder in ("C:\\", "\\\\server\\share\\", "C:\\runs\\"):
            with self.subTest(folder=folder):
                command, note = replay_command("F-0001", "run-1", folder, os_name="nt")
                self.assertIsNone(command)
                self.assertIn(folder, note)

    def test_a_failed_write_keeps_the_exit_code_when_it_is_4_or_2(self):
        class FullDisk:
            encoding = "utf-8"

            def write(self, text):
                raise OSError(28, "No space left on device")

            def flush(self):
                raise OSError(28, "No space left on device")

        run = self.patch("strata.runner.run")
        wait = self.patch("strata.control.wait")
        cases = [(["run", "--screen", "A", "--recipe", "taps", "--json"], 4, 4), (["status", "x", "--json"], 2, 2),
                 (["run", "--screen", "A", "--recipe", "taps"], 3, 3), (["run", "--screen", "A", "--recipe", "taps"], 1, 3),
                 (["wait", "run-1", "--json"], 4, 4), (["wait", "run-1", "--json"], 1, 3), (["wait", "run-1", "--json"], 0, 3),
                 (["bogus", "--json"], None, 2)]
        for argv, code, wanted in cases:
            with self.subTest(argv=argv, code=code):
                run.return_value = runner.Outcome(code, "run-1", None)
                wait.return_value = {"status": "completed", "exitCode": code}
                self.patch("strata.control.status", side_effect=Refused("no such run"))
                err = io.StringIO()
                with contextlib.redirect_stdout(FullDisk()), contextlib.redirect_stderr(err):
                    self.assertEqual(cli.main(argv), wanted)
                self.assertEqual(err.getvalue(), "strata: the output could not be written: OSError\n")  # one line

    def test_a_refusal_under_a_file_size_limit_is_still_exit_2(self):
        if os.name == "nt":
            self.skipTest("RLIMIT_FSIZE is a POSIX limit")
        import resource

        def no_file_may_grow():
            resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))

        for argv in (["wait", "nope", "--json", "--runs", str(self.tmp / "none")], ["bogus", "--json"],
                     ["wait", "nope", "--runs", str(self.tmp / "none")]):
            with self.subTest(argv=argv):
                with open(self.tmp / "out.txt", "wb") as sink:
                    done = subprocess.run([sys.executable, "-m", "strata", *argv], cwd=ROOT, stdout=sink,
                                          stderr=subprocess.PIPE, preexec_fn=no_file_may_grow, timeout=30)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertNotIn(b"Exception ignored", done.stderr)

    def test_a_closed_standard_output_stream_is_like_a_closed_pipe(self):
        closed = io.StringIO()
        closed.close()
        err = io.StringIO()
        with mock.patch.object(sys, "stdout", closed), contextlib.redirect_stderr(err):
            cli._say("x")  # must not raise
        self.assertEqual(err.getvalue(), "")
        with mock.patch.object(sys, "stdout", closed), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["recipes"]), 0)
        self.assertNotIn("Traceback", err.getvalue())

    def test_the_null_stream_that_replaces_stdout_is_opened_once(self):
        seen = []
        for _ in range(2):
            with mock.patch.object(sys, "stdout", types.SimpleNamespace()):  # no file descriptor behind it
                cli._close_stdout()
                seen.append(sys.stdout)
        self.assertIs(seen[0], seen[1])

    def test_a_closed_pipe_is_quiet_and_a_plain_error_is_exit_3(self):
        class Closed:
            encoding = "utf-8"

            def write(self, text):
                raise BrokenPipeError(32, "Broken pipe")

            def flush(self):
                raise BrokenPipeError(32, "Broken pipe")

        self.patch("strata.control.status", return_value={"runId": "run-1", "status": "completed", "exitCode": 1,
                                                          "tests": {}, "findings": {}})
        err = io.StringIO()
        with contextlib.redirect_stdout(Closed()), contextlib.redirect_stderr(err):
            code = cli.main(["status", "run-1"])
        self.assertEqual((code, err.getvalue()), (0, ""))
        self.patch("strata.control.wait", return_value={"status": "completed", "exitCode": 1, "tests": {}, "findings": {}})
        with contextlib.redirect_stdout(Closed()), contextlib.redirect_stderr(err):
            code = cli.main(["wait", "run-1", "--json"])
        self.assertEqual((code, err.getvalue()), (1, ""))  # the command's own code
        self.patch("strata.control.status", side_effect=AttributeError("boom"))
        code, out, text = call("status", "run-1")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("AttributeError", text)
        self.assertNotIn("Traceback", text)


if __name__ == "__main__":
    unittest.main()
