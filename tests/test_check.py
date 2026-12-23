import unittest
from pathlib import Path
from types import SimpleNamespace

from strata import check, runner
from strata.errors import Refused

STACK = ["Process: com.example.app, PID: 9", "java.lang.IllegalStateException: bundle is null",
         "at com.example.app.ui.Bundles.show(Bundles.kt:142)", "at android.view.View.performClick(View.java:7506)"]
OUTCOME = SimpleNamespace(exit_code=1, run_id="run-1", folder=Path("strata-runs") / "one")


def crash(**changes):
    return dict({"id": "F-0001", "kind": "crash", "signature": "x|y", "frame": "com.example.app.ui.Bundles.show(Bundles.kt)", "stack": STACK,
                 "first": {"burst": 2, "after": "rotation 90"}, "history": {"state": "new"}, "replay": {"command": "strata replay F-0001"}}, **changes)


def results(findings=(), **changes):
    test = dict({"state": "passed", "reason": None, "coverage": {"seen": 9, "tapped": 7, "firstTime": 2, "complete": False},
                 "stressors": [{"name": "rotation", "effect": "applied", "detail": ""}, {"name": "process_death", "effect": "applied", "detail": ""}],
                 "bursts": [{"n": 1, "tapped": ["Help"]}, {"n": 2, "tapped": ["Offers", "Renew"], "stoppedBy": {"kind": "crash"}}]}, **changes)
    return {"tests": [test], "findings": list(findings), "restored": True}


def shown(data, *more):
    answer = check.answer(data, "Bundles", OUTCOME, 58.4, *more)
    return answer, "\n".join(check.lines(answer))


class AnswerTest(unittest.TestCase):
    def test_a_screen_that_is_fine_is_one_line(self):
        answer, text = shown(results())
        self.assertEqual((answer["verdict"], answer["seconds"], answer["exitCode"]), ("ok", 58, 1))
        self.assertEqual(text.splitlines()[0], "Bundles   ok   7 of 9 buttons, 2 for the first time   rotated, closed and reopened")
        self.assertIn("58 s. The phone is as it was.", text)

    def test_a_crash_says_what_where_after_which_button_and_how_to_see_it_again(self):
        answer, text = shown(results([crash()]))
        self.assertEqual(answer["verdict"], "broken")
        for part in ("Bundles   BROKEN", "  CRASH\n", "  IllegalStateException: bundle is null\n", "  com.example.app.ui.Bundles.show(Bundles.kt:142)\n",
                     'After tapping "Renew"', "See it again:  strata replay F-0001"):
            self.assertIn(part, text)
        self.assertNotIn("rotation 90", text)

    def test_a_crash_without_a_tap_names_the_stressor_before_it(self):
        _, text = shown(results([crash(first={"burst": 1, "after": "process death"})]))
        self.assertIn("After: process death", text)
        self.assertNotIn("After tapping", text)

    def test_a_crash_known_from_before_is_marked(self):
        self.assertIn("CRASH (seen before)", shown(results([crash(history={"state": "seen"})]))[1])

    def test_other_findings_do_not_make_the_screen_broken_and_come_after_a_crash(self):
        http = {"id": "F-0002", "kind": "http-error", "signature": "GET /v1/me 500", "frame": "GET /v1/me", "stack": ["GET /v1/me -> 500"], "first": {"burst": 1}}
        answer, text = shown(results([http]))
        self.assertEqual(answer["verdict"], "ok")
        self.assertIn("Also seen: http-error GET /v1/me 500", text)
        self.assertEqual([one["kind"] for one in shown(results([http, crash()]))[0]["findings"]], ["crash", "http-error"])

    def test_known_findings_are_named_last_and_count_for_nothing(self):
        mark = {"crash|x|y": {"note": "APP-12"}}
        answer, text = shown(results([crash()]), mark)
        self.assertEqual((answer["verdict"], answer["exitCode"], answer["findings"][0]["known"]), ("ok", 0, "APP-12"))
        self.assertIn("  Known: CRASH IllegalStateException: bundle is null (APP-12)", text)
        self.assertNotIn("See it again", text)
        other = crash(id="F-0002", signature="z|z")
        answer, text = shown(results([crash(), other]), mark)  # one that is not known still counts
        self.assertEqual((answer["verdict"], answer["exitCode"], [one["id"] for one in answer["findings"]]), ("broken", 1, ["F-0002", "F-0001"]))
        self.assertEqual(shown(results([crash()]), {"crash|x|y": {}})[0]["verdict"], "ok")  # marked without a note
        failed = SimpleNamespace(**dict(vars(OUTCOME), exit_code=4))
        self.assertEqual(check.answer(results([crash()]), "Bundles", failed, 1, mark)["exitCode"], 4)  # only a 1 becomes 0

    def test_without_the_source_the_answer_says_how_to_get_the_name(self):
        self.assertIn("add --repo", shown(results([crash()]))[1])
        self.assertNotIn("add --repo", shown(results([crash(frame="libc.so", stack=[])]))[1])

    def test_a_test_that_did_not_finish_says_why_and_is_never_ok(self):
        answer, text = shown(results(state="aborted", reason="logged out", coverage=None, stressors=[]))
        self.assertEqual((answer["verdict"], answer["reason"]), ("incomplete", "logged out"))
        self.assertIn("Bundles   NOT FINISHED   no button to tap   no time to be rotated or closed and reopened\n  logged out", text)

    def test_a_stressor_without_an_effect_says_so(self):
        stuck = [{"name": "rotation", "effect": "no-effect", "detail": "the app stayed at 0 degrees"}]
        self.assertIn("not rotated (the app stayed at 0 degrees), no time to be closed and reopened", shown(results(stressors=stuck))[1])

    def test_a_phone_that_was_not_put_back_is_said(self):
        self.assertIn("NOT put back: run `strata restore`", shown(dict(results(), restored=False))[1])

    def test_a_damaged_finding_does_not_stop_the_answer(self):
        self.assertIn("CRASH", shown(results([{"kind": "crash"}]))[1])

    def test_the_time_asked_for_holds_the_start_and_the_end_too(self):
        given = []
        real, runner.run = runner.run, lambda options, env: (given.append(options.max_minutes), runner.Outcome(2, None, None))[1]
        self.addCleanup(setattr, runner, "run", real)
        for minutes in (1.0, 5, 0.1):
            self.assertEqual(check.run(runner.Options(), "Home", minutes), (2, None, "nothing ran"))
        self.assertEqual([round(one * 60) for one in given], [45, 285, 15])
        for bad in (0, -1, float("nan")):
            with self.assertRaises(Refused):
                check.run(runner.Options(), "Home", bad)


if __name__ == "__main__":
    unittest.main()
