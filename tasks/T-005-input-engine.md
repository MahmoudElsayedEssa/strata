# T-005 Input engine: check-act-check, then taps aimed at what is on screen
Status: ready | Owner: lead | Branch: `T-005` (from `main`, not made yet) | LastUpdated: 2026-12-19 | Next: the lead shows the Intent and the owner questions to the product owner; on a yes, step 1a

## Goal (1 line)
Strata's input never leaves the app under test (a check of the front app before every small step, Back only where it cannot leave the app), and its taps aim at the elements the UI tree shows, skipping Pay/Confirm/Buy/Subscribe.

## Intent
- Asked (the product owner's words, copied, not reworded):
  - "so we need some storing sync atomic operation, also Strata should know what it see on the screens and interact with it, like automation testing tools?"
  - "its tool for us as developer not testers, so it help and gives the development superpowers"
- Done looks like (what you get as a developer):
  - D1: A run on the one screen you are building keeps every touch and key inside your app: before each small step (at most 20 events) Strata reads which app is in front, and sends the step only when it is yours.
  - D2: Back is sent only when your app has another screen under the current one, so Back can never drop you on the home screen or in another app (the cause of the Xiaomi run's launcher screenshots).
  - D3: If something still takes your app away (a link, a share sheet), input stops before the next step and the burst says what came to the front, in `results.json` and in `--json` output.
  - D4: Taps aim at the buttons, fields and list rows the UI tree shows on screen, not at random pixels, so a short run on one screen actually presses its controls.
  - D5: Taps never go to an element whose text says Pay, Confirm, Buy or Subscribe (English or Arabic), nor to the screen's own blocked ids and texts from the profile.
  - D6: Every finding still has its exact replay command (`strata replay F-NNNN --run <id> --until-first`), and a replay re-sends the same steps.
  - D7: Everything works from the command line and for coding agents as today (`strata run --screen <id> --recipe taps --json`); no new flag is needed.
  - D8: After part (1) is merged and reviewed, a run on the emulator shows no launcher in the kept screenshots, no `input-escaped` on `accelerometer_rotation`, and a reopen only when Back left the tested screen inside the app (manual check M1). Only then, and with your yes, a run on the Xiaomi.
- Guesses (the owner's yes on the Intent settles them):
  - G1: A step is at most 20 input events and always ends after a Back. Picked: 20 (about 5 s of input at the default pace; the check costs about 1 s per step, so a burst takes about a quarter longer).
  - G2: When Back would not be safe (one screen in the app's task, or the depth could not be read) that Back is left out and counted in the burst (`backSkipped`), not replaced by another event. Picked: left out.
  - G3: In a `stay` test (one screen), Back still goes in (it closes dialogs and sheets); when it leaves the tested screen inside the app, the next step does not run and the screen is reopened, as today. Picked: yes.
  - G4: Aimed taps are a recipe setting `"aim": "elements"`; the built-in `taps` recipe gets it, the others keep random points. Picked: `taps` only.
  - G5: Before each step that holds a tap, one UI dump is read (journaled, following the capture policy); when it cannot be read or the screen is not captured, that step's taps are left out. Picked: left out (never a random tap instead).
  - G6: A replay of an aimed test re-reads the UI tree and leaves out a recorded tap that now lands on a Pay/Confirm element; the replay is then labelled `best-effort` and lists it. Picked: yes.
  - G7: Findings that name the tapped element (FR-F7) and the code behind it (FR-F8), and element coverage (FR-R11), come after this task; this task makes them possible. Picked: later.
- Confirmed by the product owner: 2026-12-19 (yes in chat; Q1 to Q3 still open, none blocks 1a and 1b)

## Owner questions (the lead asks; none blocks steps 1a and 1b)
- Q1 (R2-3) `CashRoutingFlutterActivity` opens by itself from MyUsage, and it is in `blocked_screens`, so every tap burst there is cut (t2 aborted). Options: (a) drop it from `blocked_screens`: MyUsage taps run; Pay buttons inside the Flutter screen are then kept off only by the skip list of part (2), and only if Flutter puts their texts in the UI tree (not known yet); (b) keep it blocked but block only its payment routes: a Flutter route is not an activity, so Strata cannot see it from outside; in practice (b) is (a) plus the skip list; (c) keep it as is: MyUsage cannot be tap-tested. The planner does not pick.
- Q2 Spec lines that change (docs/spec.md is your file): FR-I1 (a burst is sent in steps with a check before each), FR-I3 (Back only where it cannot leave the app), FR-E2 (a UI dump before each tap step of an aimed recipe), FR-I9 (part of the tap shield moves to P1 as the skip list). Yes to edit them after part (1) is reviewed?
- Q3 Taps on production (T-004): should `--allow-production-taps` require an aimed recipe from now on? Picked for now: no change.

## How R2-1, R2-2 and R2-3 relate to E3 (from docs/e2e-2026-12-19.md)
- E3 is the cause: `DispatchPress(KEYCODE_BACK)` in the mix (`strata/events.py::_lines`, weights in `recipes/*.json`, sweep 15) left the app; Monkey's `-p` guard does not stop Back, and leaving logs no `Displayed`/`moveTaskToFront`, so the E2 watcher (`strata/observe.py::_Watcher._judge`) cannot see it.
- R2-1: the rotation stressor has no undo (`strata/stress_display.py` `_stressor(..., undo None)`), so after it the guard's baseline is `accelerometer_rotation` 0 (`bursts.py::_apply` rebaselines). From then on the launcher was in front during bursts, and swipes there (Control Center) or the launcher itself set it to 1: an escape each burst. Expected to stop with step 1b; M1 checks it. If it does not stop, it gets its own look (a rotation undo), not in this task.
- R2-2: the boundary reopens when another package is in front (`strata/boundary.py::check`); with the launcher in front after every Back, that was every burst. After step 1b a reopen is left only when Back leaves the tested screen inside the app (G3).
- R2-3: not caused by E3; the owner decides (Q1).

## Design

### Options for part (1)
- A. Steps on the host (chosen). The burst's event list is written whole before the burst, as today (FR-I1), and split on the host into steps: a step ends after a Back, otherwise after 20 input events. Before each step one `dumpsys` read gives the app in front and how many activities its task holds; each step is one `monkey -f` run. Keeps ADR 0004 (Monkey injects), the file format and replay of old runs. Cost: about 1 s per step (Monkey start and the read). Testable with the existing fakes.
- B. Checks inside Monkey's list: a helper shell file on the device, called by `RunCmd(...)` before each step, kills Monkey when the app is not in front. Faster (no Monkey restart), but a second file in the journal, a kill that looks like a crash of Monkey, no way to leave out one Back, and nothing of it was tried on a device.
- C. Back only as the last event of a burst, or no Back at all. Cheapest, but input still runs blind for up to 100 events after any other way out (a tap on a link), and "no Back" drops the dialog and sheet testing the owner keeps (G3).
- Choice: A. It is the only one that reads the front before each small step, as agreed, and it changes no file format.

### Part (2)
- A new pure module `strata/elements.py` reads a `uiautomator dump` into elements (bounds, text, content-desc, resource-id, clickable) and returns tap targets: clickable, centre inside the input area (`events.Area`), and neither the element, its children nor its parents show a skip text or id. Skip texts: built in (English `pay, confirm, buy, subscribe, purchase, checkout`; Arabic `ادفع, دفع, تأكيد, أكد, اشتر, شراء, اشترك, اشتراك`; case-insensitive, contained anywhere; Arabic compared after folding `أ إ آ` to `ا` and dropping tashkeel), plus the catalogue entry's `blocked.texts` and `blocked.ids`. Matching too much is the safe side.
- With `"aim": "elements"`, each step is generated just before it is sent (kinds from the burst seed as today; each `tap`, `doubleTap`, `longPress` point is the centre of a target picked by the same rng), appended to the burst file, then sent. The burst file still splits back into the same steps (step 1a's rule), so replay reads it unchanged.

## Definition of Done
- [ ] Contract tests of steps 1a, 1b, 2a, 2b, 2c written first, failing for the right reason, then passing.
- [ ] Gate GREEN on `T-005` after each merge (`sh scripts/agent/gate.sh T-005`, no `--reuse`), each step reviewed by a fresh reviewer against this Intent.
- [ ] M1 done on an emulator after part (1) and reported in the Log; no run on a real phone before that (and then only with the owner's yes).
- [ ] `docs/schema.md` lists the new burst keys (`backSkipped`, `aim`) and the recipe key `aim`.
- [ ] Standard library only; no change to the app under test.

## Contract
Tests are `unittest`, run by the builder with `python3 -m unittest <module>.<Class>.<test>`; fakes from `tests/fakes.py`; device text in written fixtures under `tests/fixtures/device/written/screens/` (format copied from `tests/fixtures/device/xiaomi-25080RABDG-api37/rotation.txt` for API 37, and the `mResumedActivity:` / `* Hist #0:` form for API 26).

### Step 1a (part 1): steps and the task depth (pure functions)
- `tests/test_events.py::SplitStepsTest::test_a_step_ends_after_each_back` — a list `Tap, Back, Drag, Back` splits into `[Tap, Back]`, `[Drag, Back]`; every step starts with the Monkey header. (D2)
- `::test_a_step_holds_at_most_twenty_input_events` — 45 drags split 20/20/5; `RunCmd` marker lines and waits do not count and stay with the event after them. (D1, G1)
- `::test_the_steps_join_back_into_the_burst` — the steps' bodies joined equal the burst's body (no line lost or added), for a generated `sweep` burst and for an old recorded burst with Back in the middle. (D6)
- `::test_count_and_position_add_up_over_the_steps` — `count_events` and `position` of the steps add up to those of the whole list.
- `tests/test_screens.py::FrontTaskTest::test_api37_depth_counts_the_resumed_task_only` — two `Hist` records in the resumed task `t8609` and one launcher record in another task: `(com.etisalat, com.etisalat.SettingActivity, 2)`. (D2)
- `::test_api26_form_is_read` — `mResumedActivity:` and `* Hist #0:` lines: package, activity and depth 1.
- `::test_unreadable_answer_gives_none` — empty or unknown text: `(None, None, 0)`; the command is `screens.FRONT_TASK_COMMAND`. (fail closed: depth 0 means no Back)
- Pins: none (new functions only). `screens._front` and `FRONT_COMMAND` stay as they are.

### Step 1b (part 1): the check before each step in the burst loop
- `tests/test_bursts.py::StepLoopTest::test_the_front_is_read_before_every_step` — a 45-event burst with no Back: three Monkey runs, each after one `FRONT_TASK_COMMAND` read, nothing sent between a read and its run but the event list. (D1)
- `::test_a_back_with_one_screen_in_the_task_is_left_out` — depth 1 before a step ending in Back: the step is sent without its `DispatchPress(KEYCODE_BACK)`, `burst["backSkipped"] == 1`; the burst file on disk is unchanged. (D2, G2)
- `::test_a_back_with_two_screens_in_the_task_is_sent` — depth 2: the Back line is sent. (D2)
- `::test_another_app_in_front_stops_the_burst_before_the_next_step` — launcher in front before step 2: Monkey ran once, `burst["cut"]` starts with `input left the app:` and names `com.miui.home/...Launcher`, the `burst` event in the run log carries the same `cut`, the boundary check then reopens the screen. (D3)
- `::test_a_blocked_screen_in_front_stops_the_burst` and `::test_in_a_stay_test_another_screen_of_the_app_stops_the_burst` — no further step; the boundary reopens. (D3, G3)
- `::test_an_unreadable_front_sends_no_step` — the read times out: no Monkey run for that step, a note, the test goes on to the boundary (one failure never stops the plan).
- `::test_a_watcher_cut_between_steps_stops_the_burst` — the observer's cut is set during step 1: step 2 is not sent; `burst_cut` still returns the cut once.
- `::test_a_crash_in_a_step_ends_the_burst_with_stopped_by` — Monkey reports a crash in step 2: step 3 is not sent; `stoppedBy`, `injected` and `sent` count steps 1 and 2 only.
- `::test_three_bursts_that_left_before_any_input_abort_the_test` — `MAX_EMPTY_CUTS` holds for the new cut too.
- `tests/test_observe.py::WatcherTest::test_cut_seen_does_not_end_the_watcher` — `Observer.burst_cut_seen(test_id)` returns the cut text or None and leaves the watcher running; `burst_cut` afterwards behaves as today.
- `tests/test_replay.py::ReplayStepsTest::test_a_recorded_burst_is_sent_in_the_same_steps` — a recorded `b001.mks` with a Back in the middle is replayed in two steps with the front read before each, the file bytes unchanged. (D6)
- `tests/test_results.py` (existing `test_results_hold_every_schema_key`) passes with `backSkipped` listed in `docs/schema.md`.
- Pins to update before the first run (they assume one Monkey run per burst): in `tests/test_bursts.py` the assertions on `r.device.runs`, `r.device.scripts[i]` and `events.position(r.device.scripts[0], …)` (around lines 192, 210–211, 237, 355, 375, 450–469, 556, 876, 953, 1050–1052); the `Device` fake must answer `FRONT_TASK_COMMAND` (default: the app's main activity, depth 2). Where a test's meaning is "the burst's list", compare with the burst file or the joined steps; say each change in the Log. `tests/test_boundary.py` FRONT counts do not change (the boundary is not touched).

### Step 2a (part 2): elements and the skip list (pure)
- `tests/test_elements.py::ParseTest::test_reads_bounds_text_id_and_clickable` — from `tests/fixtures/device/written/screens/ui-dump-card-list.xml`.
- `::test_a_broken_dump_gives_no_elements` — truncated XML or an empty text: `[]`, no exception.
- `tests/test_elements.py::TargetsTest::test_only_clickable_elements_inside_the_area` — an element whose centre is outside `events.Area` is not a target. (D4)
- `::test_english_skip_texts_are_left_out` — a new written fixture `ui-dump-pay.xml` with buttons `Pay now`, `CONFIRM`, `Buy bundle`, `Subscribe`, `Details`: only `Details` is a target. (D5)
- `::test_arabic_skip_texts_are_left_out` — `ادفع الآن`, `تأكيد`, `إشترك` (with a hamza and tashkeel) are left out. (D5)
- `::test_a_skip_text_on_a_child_or_parent_leaves_the_element_out` — a clickable `LinearLayout` whose child `TextView` says `Pay`. (D5)
- `::test_profile_blocked_ids_and_texts_are_left_out` — the catalogue entry's `blocked.ids` (written as `id` or `pkg:id/id`) and `blocked.texts`. (D5)
- `::test_targets_are_in_a_fixed_order` — the same dump gives the same list (replay and seeds depend on it).
- Pins: none.

### Step 2b (part 2): aimed taps in the burst loop
- `tests/test_recipes.py::AimTest::test_aim_accepts_random_and_elements_only` — other values refused with the usual message; default `random`; `taps.json` has `"aim": "elements"`. (G4)
- `tests/test_events.py::AimedStepTest::test_tap_points_are_target_centres` — with a target list, every `Tap`, `PressAndHold` and both taps of a double tap are at a target's centre; the other kinds are as today. (D4)
- `::test_no_targets_leaves_the_taps_out` — an empty list: no tap line in the step. (G5)
- `::test_aimed_steps_join_into_a_burst_that_splits_the_same_way` — steps made one by one, joined, split again by step 1a's rule: the same steps. (D6)
- `tests/test_bursts.py::AimedBurstTest::test_one_dump_before_each_step_that_holds_a_tap` — dump commands only before steps with a tap, after the front read, never between a step's `put_script` and its Monkey run; each step is in the burst file before it is sent. (D4)
- `::test_a_screen_not_captured_gets_no_taps_and_no_dump` — `policy.may_take` false: no dump, taps left out, a note. (G5, FR-S12)
- `::test_a_failed_dump_leaves_the_taps_out_and_the_test_goes_on`.
- `::test_burst_records_aim_counts` — `burst["aim"] == {"dumps", "failed", "targets", "skipped"}` (skipped: elements left out by the skip list); absent for a random recipe.
- `tests/test_cli.py::…::test_run_json_with_an_aimed_recipe` (or the nearest existing run test with fakes) — `strata run --recipe taps --json` works with no new flag. (D7)
- Pins to update: tests that pin the built-in `taps` recipe's text or digest (search `taps` and `digest` in `tests/test_recipes.py`, `tests/test_history.py`, `tests/test_plan.py`); `docs/schema.md` recipe line and bursts line.

### Step 2c (part 2): replay keeps to the skip list
- `tests/test_replay.py::AimedReplayTest::test_a_recorded_tap_on_a_skip_element_is_left_out` — a fresh dump shows `Pay` where a recorded `Tap` lands: the tap is left out of the step sent, the file is unchanged, the replay class is `best-effort` and `differs` names it. (G6, D5)
- `::test_a_replay_with_no_skip_hit_stays_same_input` — nothing left out: the class is as today. (D6)
- `::test_a_random_recipe_replay_reads_no_dump`.

### Manual check M1 (after 1b is merged and reviewed; the lead, on an emulator, never a real phone)
- `strata run --screen <a deeplinked screen> --recipe sweep --json` and `--recipe taps`: the kept screenshots show the app, never the launcher; no `input-escaped` on `accelerometer_rotation` after the rotation stressor (R2-1); `reopens` only after a Back that left the tested screen (R2-2); time per burst against a run of today's `main` written in the Log (G1). A recorded `dumpsys activity activities` from the emulator replaces or joins the written fixtures. (D8)

## Constraints
- AGENTS.md: no change to the app under test; standard library only, tests included; one failure never stops the plan, the report is always written; every device change through the journal (the step lists and the UI dump file use `put_script` and `screens._read_dump` as today); captures follow FR-S12.
- Measuring must not change what it measures: the front read and the UI dump run only between steps, never while Monkey runs; RSS, frames and the guard stay at burst boundaries.
- ADR 0004 stays: Strata writes the list, Monkey's script runner injects it.
- No run on a real phone until part (1) is merged, reviewed and M1 is done; then only with the owner's yes for that run (and production rules of T-004 unchanged).
- docs/spec.md is the owner's file: the builder does not edit it (Q2).
- Safety steps (1b, 2b, 2c) get a hard review: they decide whether input stays in the app.

## Out of scope
- Scripted flows (Maestro, FR-SC9, P3). FR-F7 last tapped element, FR-F8 code context, FR-R11 coverage (G7).
- R2-4 and the 14 smaller issues in docs/e2e-2026-12-19.md; the review notes R4, R9 on the E2 fix.
- A rotation undo (only if M1 shows R2-1 is not gone).
- Changing `blocked_screens` in `profiles/myetisalat` (Q1).

## Current Step (ONE sentence)
The lead shows the Intent and Q1 to Q3 to the product owner and waits for the yes before step 1a starts.

## Plan (max 7)
- [ ] 1a) Part (1): `events.split_steps` and `screens.front_task` — files: `strata/events.py`, `strata/screens.py`, `tests/test_events.py`, `tests/test_screens.py`, new written fixtures `tests/fixtures/device/written/screens/front-task-api37.txt`, `front-task-api26.txt` (and a line each in that folder's README) — gate: `sh scripts/agent/gate.sh T-005` — migration: none — ready: after the owner's yes on the Intent.
- [ ] 1b) Part (1): the step loop in `_burst` (front read, Back rule, cuts), `burst_cut_seen` — files: `strata/bursts.py`, `strata/observe.py`, `strata/recorder.py` (the hook passes through), `strata/replay.py` only if the replay path does not already go through `_burst`, `docs/schema.md` (`backSkipped`, the new `cut` text), `tests/test_bursts.py`, `tests/test_observe.py`, `tests/test_replay.py` — gate: `sh scripts/agent/gate.sh T-005` — migration: none — ready: after 1a merged. Then M1 (lead, emulator).
- [ ] 2a) Part (2): `strata/elements.py` — files: `strata/elements.py`, `tests/test_elements.py`, `tests/fixtures/device/written/screens/ui-dump-pay.xml` (+ README line) — gate: `sh scripts/agent/gate.sh T-005` — migration: none — ready: after 1b merged (by the agreed order; it shares no file with 1b, so the lead may start it beside 1b).
- [ ] 2b) Part (2): `aim` recipe key, aimed steps, the dump before tap steps — files: `strata/recipes.py`, `strata/events.py`, `strata/bursts.py`, `recipes/taps.json`, `docs/schema.md`, `tests/test_recipes.py`, `tests/test_events.py`, `tests/test_bursts.py`, `tests/test_cli.py` — gate: `sh scripts/agent/gate.sh T-005` — migration: none — ready: after 1b and 2a merged.
- [ ] 2c) Part (2): replay keeps to the skip list — files: `strata/replay.py`, `strata/bursts.py`, `tests/test_replay.py` — gate: `sh scripts/agent/gate.sh T-005` — migration: none — ready: after 2b merged.

## Blockers
- 2026-12-19 `needs-person` — the Intent is not confirmed; Q1 (R2-3) only affects MyEtisalat's profile, not the build — product owner — since 2026-12-19

## Progress Log (append-only)
- 2026-12-19 Plan (planner (Opus)): task written from docs/e2e-2026-12-19.md and the owner's words; steps 1a, 1b (part 1), 2a, 2b, 2c (part 2).
- 2026-12-19 Step 1a (builder): added `events.split_steps`, `screens.front_task` + `FRONT_TASK_COMMAND`, written fixtures front-task-api37/api26 (+ README line), tests `SplitStepsTest`, `FrontTaskTest`; ran `python3 -m unittest tests.test_events tests.test_screens`: OK. Left: gate by the verifier, then step 1b.
- 2026-12-19 Step 1b (builder, branch T-005--s1b): `bursts._burst` now sends a burst in steps (`_steps`): `burst_started`, `_leave_blocked`, then per step `burst_cut_seen` hook, `screens.front_task` read, put_script of the step, Monkey run; no step when the front is unreadable (note + cut `front not readable: no input sent`, counts as an empty cut so no endless loop), another app (`input left the app: pkg/activity came to the front`), a blocked screen, or in a stay test another screen; a final Back with task depth under 2 is dropped from what is sent (`backSkipped`, burst file unchanged, the place still counts as sent). `burst_cut` is asked once per burst (at the end, or earlier when a run ended abnormally, so a hook that has only `burst_cut` still works). Added `events.ends_with_back`, `events.drop_last_back`, `Observer.burst_cut_seen`; docs/schema.md (`cut` texts, `backSkipped`). Recorder `Hooks` and `replay.py` needed no change (the hook passes through, replay runs through `_burst`). Note: `burst_started` now comes before the first put_script (it used to come after the whole list was written), so the watcher is up before the first front read. Tests added: `StepLoopTest` (10), `ReplayStepsTest`, `WatcherTest.test_cut_seen_does_not_end_the_watcher`, `test_the_schema_lists_the_step_loop_keys`. Pins changed in tests/test_bursts.py: the `Device` fake answers `FRONT_TASK_COMMAND` (from `FRONT` plus `depth` Hist records, default 2; `task_answers` queue for per-read answers; exceptions raised) and records steps (`scripts` is per step; new `burst_scripts` = steps joined per burst, `bursts_run`, `burst_runs`); `device.scripts`/`device.runs` pins that meant "the burst" now use `burst_scripts`/`bursts_run`; tests that keyed Monkey output on the run number now key on the burst (`bursts_run`) or per step (limit tests sleep once per burst; `test_a_reopen_that_works_resets_the_count` now models the front returning on every third open; `test_boundary_reopen_is_counted` asserts the first burst reopened and later ones did not, since a cut burst sends less and more bursts follow); `test_event_list_is_saved...` checks each step is part of the file on disk; `test_burst_started_comes_right_before_monkey...` now asserts `burst_started` is before the first heredoc and front read; `test_an_unreadable_front_before_a_burst...` ("no activity") expects the first burst to send no step. Ran `python3 -m unittest tests.test_bursts tests.test_observe tests.test_replay tests.test_results tests.test_events tests.test_screens tests.test_boundary tests.test_recorder tests.test_engine tests.test_runner tests.test_monkey tests.test_manifest tests.test_manifests tests.test_runlog tests.test_launch`: OK. Mutation check: with the front checks and the Back rule disabled, 7 StepLoopTest tests fail. Left: gate by the verifier, review, then M1 (lead, emulator). Open for review: a burst's `injected` omits left-out Backs; markers (`RunCmd`) before a left-out Back-only step are not sent.
- 2026-12-19 Step 1b review fixes (builder): R1 crash test pins the next burst's size exactly; R2 a left-out Back spends its place only when the step was not sent or ran through uncut, and `empty_cuts` counts `landed` (events begun) not the budget; R3 test for depth 0; R5/R7 schema (`events.sent`, the `input left the app` text also comes from the log watcher, new `login screen <activity> is in front`); R6 markers of a skipped Back-only step are carried into the next step sent (tested with a recorded file); R8 `_front_before_burst` docstring fixed, test renamed `..._is_a_note`; R9 the app's own login screen in front sends no step (tested with `stay: roam`, since the stay rule alone would also cut). Mutation check, each guard switched off, the matching test fails: depth rule (3 tests), login check, markers carry, empty-cut `landed` (with the old early `reached += skipped`), crash stop and exact `sent`, watcher `burst_cut_seen`, front read, `<2` threshold. R4 deferred to 2c, R10 left for M1. Ran test_bursts, test_observe, test_replay, test_results, test_events: OK.
- 2026-12-19 Step 2a (builder, branch T-005--s2a): added `strata/elements.py` (`parse`, `targets`, `fold`, `Element`, `SKIP_TEXTS`): clickable elements with the centre inside the area, zero-size ones left out, left out when the element, any child or any parent shows a skip text (text or content-desc, folded) or a blocked id (`id` or `pkg:id/id`, compared by the short id) or a blocked text from the profile (contained, folded); sorted top, left, document order. Broken or empty dump gives []. Fixtures: new `ui-dump-pay.xml` (+ README line); `ui-dump-card-list.xml` gained a `clickable` row and `clickable` attribute (other tests use it only for the marker id). Tests `tests/test_elements.py` (11): OK via `python3 -m unittest tests.test_elements`. Mutation check, each guard off once, a test fails: family (child/parent), clickable, area, alef folding, tashkeel dropping, built-in skip list, blocked ids, sort order, zero size, content-desc. Left: gate by the verifier; step 2b uses `elements.parse/targets`.
- 2026-12-19 Step 2a review fixes (builder): R1 targets whose centre lies inside any element (clickable or not) that shows a skip text/id are left out (test with the Bundle row and the Buy bar); R2 a target with no text or content-desc is left out when a sibling (or its children) shows one; R3 fold does NFKC, drops zero-width and direction marks, folds alef wasla; R4 skip list gains recharge, top up, topup, renew, activate, سداد, شحن, اشحن, تجديد, تفعيل; R5 edge test left and right of the area; R6 exact `["Details"]`; R7 tree walk is iterative (5000-deep dump tested); R8 README line. `python3 -m unittest tests.test_elements`: 16 OK. Mutation check (each guard off, a test fails): cover rule, sibling rule, NFKC, invisible marks, wasla, English and Arabic new words, area left and right.
- 2026-12-19 Step 2a delta fixes (builder): R1 cover set = marked nodes plus every clickable ancestor of one (test: row under a clickable bar with an empty text and a small `Buy now` child); R10 sibling rule looks only at non-clickable siblings and only for a target with no text in its whole subtree (tests: grid of three tiles loses only Recharge; clickable Pay beside an icon and a labelled container beside a Pay label stay); R11 fold turns `-` and `_` into a space (`Top-up`, `top_up`). `python3 -m unittest tests.test_elements`: 20 OK. Mutation check, each guard off: cover ancestors, non-clickable siblings only, subtree labelled, hyphen fold: each makes a test fail.

## Handoff (READ FIRST if resuming)
- Current Step: the owner's yes on the Intent and answers to Q1 to Q3.
- What's done: Intent, design choice (steps on the host), Contracts for all five steps.
- What's unfinished (exact): everything in the Plan.
- What was tried and failed: nothing yet. The E2 watcher alone cannot see Back leaving the app (no log line); do not try to fix E3 there.
- Next command: `sh scripts/agent/board.sh`
- 2026-12-19 Lead: step 1a merged into T-005 (fast-forward to c01e92e, gate GREEN; review round 1 bounced R1 double tap cut, round 2 delta merge-ready). Leftover for a cleanup step: R6 (should) tests/test_events.py `test_generated_double_taps_are_never_cut` never reaches a 19-event step; fix with an extra `Tap(9,9)` before the pair burst and assert a 19-step exists. The front command for 1b is `screens.FRONT_TASK_COMMAND`.
- 2026-12-19 Lead decisions (the owner handed them over in chat via the parent session: "u are the owner of the tool do decide"): G1 to G7 stand as written. Q1: keep CashRoutingFlutterActivity blocked until part 2 is merged and an emulator or phone run shows whether Flutter puts Pay texts in the UI tree; then drop it from blocked_screens (the skip list guards it); not done in this task. Q2: edit FR-I1, I3, E2, I9 in docs/spec.md after part 1 is reviewed. Q3: no change; production taps keep `--allow-production-taps` only.
- 2026-12-19 Lead: step 1b merged into T-005 (fast-forward to e2cd3a6, gate GREEN; round 1 bounced R1 to R9, delta review merge-ready). Part (1) is merged and reviewed. Leftovers for a cleanup step: R6-1a (test never reaches a 19-step), R11 unused `r_folder`, R12 comment on markers left at loop end, R13 schema line 52 duplicate phrase. R4 (replay class must show a different backSkipped/cut) goes into step 2c; R10 (no settle time before the front read) is watched in M1. Next: M1 on an emulator only; step 2a starts beside it.
