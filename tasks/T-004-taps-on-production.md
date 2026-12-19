# T-004 Taps on a production backend
Status: building | Owner: lead | Branch: `T-004` (from `main`) | LastUpdated: 2026-12-19 | Next: step 1 (lead, docs), then 2a

## Goal (1 line)
On a production debug build (the owner's phone), Strata may send random taps when the person opts in for that one run, with guards that keep taps away from money, OTP, card and account screens.

## Intent
- Asked (the product owner's words, copied, not reworded): "i want. Strata to support all the apis!! min api 26 !! and the app on my phone is production debug, and also it should works" — and, asked "no-tap only on production (today's rule) or taps on production too?": "Taps on production too" (2026-12-19).
- Restated: Strata already supports every Android version from API 26 up (AGENTS.md, spec section 1); nothing changes for that. Strata already runs on a production debug build today, but only no-tap recipes (`sweep`). The change: on a production (and unknown) backend, recipes with taps may also run, when the person gives a second opt-in for that one run, on top of today's production acknowledgement.
- Done looks like:
  - D1: `strata run --screen <id> --recipe taps --allow-production-backend --allow-production-taps` on a production debug build sends taps and writes the report.
  - D2: without `--allow-production-taps` a tap recipe on production is refused with exit code 2 exactly as today, and the message names the new flag.
  - D3: the opt-in is never remembered: every run, from the command line, the web page or an agent, needs it again; `--yes` and `--json` never stand in for it.
  - D4: a tap run on production is refused (exit 2) when the profile lists no `blocked_screens` or no `login_activities`.
  - D5: on production a recipe that types text (`mix.text` above 0) is refused even with the opt-in.
  - D6: the report header and the web page say that taps were sent to a production backend, at the owner's risk; the page never says "no taps were sent" on such a run.
  - D7: the web page has a second checkbox for taps, separate from the backend acknowledgement, cleared after each run and on a backend change.
  - D8: the agent skill file says agents never pass `--allow-production-taps` without the product owner's yes for that run.
  - D9: API 26+ stays the supported range: no change (no test; stated so it is not lost).
- Guesses (the owner's yes on the Intent settles them):
  - G1: Unknown backend follows production, opt-in included (spec section 11 q7 stays). Picked: yes.
  - G2: The opt-in is a second flag, not a widening of `--allow-production-backend` (option A below). Picked: A.
  - G3: Typing (`text` events) stays forbidden on production. Picked: yes (no built-in recipe types, so this costs nothing today).
  - G4: Missing `blocked_screens` or `login_activities` refuses the whole run (fail closed), also with `--skip-refused`. Picked: yes.
  - G5: Taps continue after a mid-run switch from test to production only when the run was started with both flags. Picked: yes.
- Confirmed by the product owner: 2026-12-19 ("Yes, confirm", with P1 = A, P2 = yes, P3 = accept)

## Design

### Options (the fork the owner decides: P1)
- **A. Second per-run opt-in `--allow-production-taps` (recommended).** Needs `--allow-production-backend` too; never remembered; the web page has a second checkbox; agents need the owner's yes per run. Cost: one flag, one checkbox, about four builder steps. Risk: the residual one (below); the person chose it twice.
- **B. Widen `--allow-production-backend` to cover taps.** Smallest diff. Cost: an agent or a person who acknowledged "I know where I am" for a `sweep` now also gets taps; spec section 12 row "an acknowledgement alone is not enough" (the review's request) is reversed outright. Not recommended.
- **C. A profile setting `production_taps: true`.** Remembered per app, so it contradicts "a second, per-run opt-in that is never remembered" (spec 11 q6) and lets every later run tap without a choice. Not recommended.

### The guards with option A (all fail closed, all refusals exit 2 before any device change)
1. Both flags, every run. `--allow-production-taps` without `--allow-production-backend` is refused naming the backend flag. On a test backend the taps flag is ignored and not recorded.
2. Profile data: tap tests on a production or unknown backend need a non-empty `blocked_screens` (FR-S9: the observer's watcher stops Monkey within about a second when one opens) and a non-empty `login_activities` (a tap on "Log out" is then seen as `logged-out` and the test ends). Missing data refuses the run and names the keys.
3. No typing: a recipe whose `mix.text` is above 0 is refused on production with reason `not run: typing is not allowed on this backend` (with `--skip-refused` it is marked so; without it the run is refused naming the recipe). Taps can still press buttons; they cannot fill an OTP, amount or card field with text.
4. Edge zones, the input guard and Monkey's other-app guard (FR-S8) stay as they are.
5. Mid-run switch to production (`engine._production_rest`): tap tests continue only when the run had both flags and the profile passes guard 2; otherwise today's rule (drop tap tests).
6. Report and page: `acknowledged` holds `--allow-production-backend --allow-production-taps`; the report adds a row "Taps: random taps were sent to a production backend at the owner's risk; blocked screens lower the risk, they do not remove it."
7. What stays possible and the Intent accepts: a few taps (up to about a second) land on a blocked screen before the stop; a screen that is a route inside one activity is not seen; a single button inside an allowed screen (e.g. "Buy", "Delete account", "Log out" on a settings screen) can be pressed. Real purchases, plan changes, tickets and orders on the owner's live account are possible. FR-I6 (Fastbot) and FR-I9 (tap shield) would lower this; both are P2 and out of scope.

### Unknown backend
Follows production (G1): same two flags, same guards. Reason: q7 picked "same rules as production"; splitting it would add a third rule set for no extra protection (the guards do not depend on reading hosts).

### Conflicts found
- ADR 0005 (Proposed), Consequences: "Production stays no-tap: the shield lowers risk on test backends only." Contradicted by this task. Needs the owner's yes to amend the Proposed ADR (P2 below); no Accepted ADR is touched. ADR 0004 line 10 gives no-tap input as a reason for its choice, not a rule: unchanged.
- spec FR-S3, FR-S9 (last sentence), FR-I7, FR-I9, FR-C5, FR-U2, section 11 q6, section 12 row "Production: an acknowledgement alone is not enough", and AGENTS.md "On a production or unknown backend Strata never taps": all the owner's files. Their edits wait for the Intent yes (step 1).
- STATE.md open item (ar): a detached child takes `allow_production_backend` from `request.json`; the new flag travels the same way, so a hand-written `request.json` could carry it. Accepted as today (P3).

### Decisions for the product owner
- P1: option A, B or C (recommended A).
- P2: amend ADR 0005's consequence line to "Production may tap only behind a second per-run opt-in (T-004); the shield lowers risk, it never makes taps safe." Yes or no.
- P3: accept that `--from-request` carries the taps opt-in like the backend acknowledgement (no new protection), or ask for a follow-up task.
- Answered 2026-12-19: P1 A, P2 yes, P3 accept.

## Definition of Done
- [ ] Every "Done looks like" line D1 to D8 has its test or named manual check below, passing.
- [ ] `sh scripts/agent/gate.sh main` GREEN on each step; receipt quoted.
- [ ] spec, AGENTS.md and ADR 0005 say the same thing as the code (step 1, after the owner's yes).
- [ ] `docs/schema.md` `acknowledged` row updated.
- [ ] Manual check M1 done on the owner's phone with the owner's yes in chat (after step 5).

## Contract
Tests first; each must fail for the right reason before its step builds.

Step 2a (core rules):
- `tests/test_rules.py::ProductionTapsTest::test_taps_flag_runs_tap_recipes_on_production` — `allowed([SWEEP, MONKEY], "production", True, False, taps=True, profile=READY)` returns both, none refused (D1).
- `...::test_taps_flag_runs_tap_recipes_on_unknown` — same on `"unknown"` (G1).
- `...::test_without_taps_flag_tap_recipe_is_refused_naming_the_taps_flag` — Refused, exit 2, message contains `--allow-production-taps` and the recipe name (D2).
- `...::test_taps_flag_without_backend_acknowledgement_is_refused` — `acknowledged=False, taps=True` raises Refused naming `--allow-production-backend` (guard 1).
- `...::test_taps_flag_is_ignored_on_a_test_backend` — `cls="test"` returns all, whatever `taps` is.
- `...::test_missing_blocked_screens_or_login_activities_refuses_the_run` — profile with `blocked_screens` empty, then `login_activities` empty, then both missing: Refused exit 2 naming each missing key; also with `skip_refused=True` (D4, G4).
- `...::test_profile_is_not_needed_when_no_tap_test_runs` — only `SWEEP`, `taps=True`, empty profile: runs (guard 2 applies to tap tests only).
- `...::test_a_typing_recipe_is_refused_on_production_even_with_taps` — item `types: True`: Refused naming it; with `skip_refused` marked `NO_TYPING` = `"not run: typing is not allowed on this backend"` (D5).
- `tests/test_engine.py::test_tap_tests_continue_after_a_switch_to_production_only_with_both_flags` — `_production_rest` keeps tap tests when the run had `acknowledged` and `taps` and the profile is ready; drops them as today otherwise, including when the profile lacks `blocked_screens` (G5, guard 5).
- `tests/test_plan.py::test_dry_run_with_taps_flag_lists_tap_recipes_as_running` — `plan.dry_run(tests, "production", True, [], taps=True, profile=READY)` puts `taps` under `tests`, not `refused`.
- Existing tests that must keep passing unchanged: `test_rules.py::test_tap_recipe_is_refused_on_production_even_with_acknowledgement`, `test_recipe_without_no_tap_key_counts_as_taps`, `test_skip_refused_*`, `test_plan.py::test_dry_run_lists_refused_recipes_skipped_stressors_and_capture_notes`, `test_a_production_backend_without_the_flag_is_refused_like_a_run` (the default `taps=False` keeps today's behaviour).

Step 2b (command line, runner, results, report, doctor):
- `tests/test_cli.py::test_allow_production_taps_reaches_the_runner` — `run ... --allow-production-backend --allow-production-taps` sets `Options.allow_production_taps=True`; `replay` takes it too.
- `tests/test_cli.py::test_an_abbreviated_flag_never_sets_an_acknowledgement` — extend the argv list with `["run", "--allow-production-t"]` and `["replay", "t1", "--run", "x", "--allow-production-t"]`: exit 2, `unrecognized` (D3).
- `tests/test_runner.py::test_a_tap_recipe_on_production_runs_with_both_flags` — fake production cold start, `taps` recipe, both flags, profile with both lists: runs, `results.json` `acknowledged == "--allow-production-backend --allow-production-taps"` (D1, D6).
- `tests/test_runner.py::test_a_tap_recipe_on_a_production_backend_is_refused_with_exit_2` — keep; add an assertion that the reason names `--allow-production-taps` (D2).
- `tests/test_runner.py::test_yes_and_json_never_stand_in_for_the_taps_flag` — `yes=True, json=True`, backend flag only: refused exit 2 (D3).
- `tests/test_runner.py::test_options_from_request_takes_allow_production_taps_only_as_true` — `request.json` with `"allow_production_taps": "true"` is refused like the other flags in `_FLAGS`.
- `tests/test_report.py::test_the_header_says_taps_were_sent_to_production` — results with that `acknowledged` text: header has the "Taps" row with the sentence in guard 6; results with only `--allow-production-backend`: no such row (D6).
- `tests/test_doctor.py::test_production_fix_names_the_taps_opt_in` — the production check's fix text names `--allow-production-taps` and no longer says "Only no-tap recipes run".

Step 3 (web server and page):
- `tests/test_web.py::test_a_taps_opt_in_from_the_page_reaches_the_child_only_as_true` — `allowProductionTaps: True` reaches `options["allow_production_taps"] is True`; `yes` stays False (D3).
- `tests/test_web.py::test_the_request_values_are_checked_before_anything_is_read` — add `"allowProductionTaps": "true"` to `bad`: 400.
- `tests/test_web_page.py::test_the_taps_checkbox_is_its_own_and_needs_the_acknowledgement` — `app.js` has a checkbox `id: 'taps'` bound to `S.sel.taps`; `requestBody` sends `allowProductionTaps: restricted() && S.sel.ack && S.sel.taps`; the tap-recipe greying (`refused`) is `restricted() && r.noTap !== true && !S.sel.taps`; `startReasons` keeps `restricted() && !S.sel.ack` unchanged (D7).
- `tests/test_web_page.py::test_the_acknowledgement_does_not_outlive_a_run_or_a_backend_class` — extend: `S.sel.taps = false;` after a run and on a class change, next to `S.sel.ack` (D3, D7).
- `tests/test_web_page.py::test_the_run_page_never_says_no_taps_on_a_taps_run` — the callout at the run head shows "no taps were sent" only when `acknowledged` does not contain `--allow-production-taps`, and a taps run shows "Taps were sent to a production backend" (D6).
- Existing tests to update before the first gate: `test_the_acknowledgement_keeps_start_disabled_on_a_production_or_unknown_backend` (its assertions stay; only add, do not loosen).
- Manual check M2: screenshots of the New run place on a production backend with both boxes, English only (O1).

Step 4 (skill file):
- `tests/test_skill.py::test_the_skill_warns_about_the_taps_flag` — one sentence has `--allow-production-taps`, "never", "product owner" and "each run" (or "every run") (D8).
- `tests/test_skill.py::test_the_skill_names_every_command` — passes with the new flag named (the flag exists after 2b).
- `tests/test_skill.py::test_the_skill_warns_about_the_production_flag_and_yes_on_a_phone` — keeps passing; the `no-tap` word stays (sweep is still the default on production).

Manual check M1 (after step 5, owner present, owner's yes in chat for that run): on the owner's production debug phone, `strata run --dry-run --json --screen <id> --recipe taps --allow-production-backend --allow-production-taps` lists the test as running; then the real run with a short `--events 200` on a screen the owner picks; the report shows the Taps row; a blocked screen opened by hand during the run stops Monkey.

## Constraints
- No change to the app under test; standard library only; `unittest`.
- Every refusal happens before any device change, exit 2 (FR-C5, FR-R9).
- Never ask a question under `--json`, `--yes` or without a terminal: a missing taps flag is an error naming it, never a prompt.
- The flag is never written to a consent file or any remembered state.
- docs/spec.md, AGENTS.md: the owner's files; edits only after the Intent yes. ADR 0005 is Proposed: amend only with P2's yes.
- Running Strata on a production backend, or `--yes` on a real phone, needs the owner's yes in chat (AGENTS.md): M1 included.

## Out of scope
- API range: already API 26+; no work.
- Fastbot (FR-I6) and the tap shield (FR-I9): P2.
- Typing on production.
- Filling the MyEtisalat profile is data work by the owner (step 5), not code.
- Counting blocked-screen stops in the report header.

## Current Step (ONE sentence)
Step 1: the lead edits spec, AGENTS.md and ADR 0005; then 2a.

## Plan (max 7)
- [x] 1) Owner's files: spec FR-S3, FR-S9, FR-I7, FR-I9, FR-C5, FR-U2, section 11 q6 (picked: the other choice) and q7, section 12 note; AGENTS.md line to "On a production or unknown backend Strata taps only with a second per-run opt-in"; ADR 0005 line 19 (P2) — files: `docs/spec.md`, `AGENTS.md`, `docs/decisions/0005-optional-knowledge-sources.md` — gate: `sh scripts/agent/gate.sh main` — migration: none — ready: waiting on product owner (Intent yes, P1, P2); the lead does it, docs only.
- [x] 2a) Core rules — files: `strata/rules.py` (`TAPS_FLAG = "--allow-production-taps"`, `NO_TYPING`, `allowed(tests, cls, acknowledged, skip_refused, taps=False, profile=None)`, `taps_missing(profile) -> list` over `("blocked_screens", "login_activities")`), `strata/engine.py` (`_items` adds `"types": mix.text > 0`; `run_plan(..., taps=False)`; `_Run` keeps `acknowledged`, `taps`; `_production_rest` per guard 5), `strata/plan.py` (`_item` adds `types`; `dry_run(..., taps=False, profile=None)`), `tests/test_rules.py`, `tests/test_engine.py`, `tests/test_plan.py` — gate: `sh scripts/agent/gate.sh main` — migration: none — ready: after step 1 is agreed (code may start on the Intent yes).
- [x] 2b) Command line and outputs — files: `strata/cli.py` (`_safety_flags`: `--allow-production-taps`, help "With --allow-production-backend: let recipes with taps run on a production or unknown backend, this run only."; fix the backend flag's help text), `strata/runner.py` (`Options.allow_production_taps`, `_FLAGS`, pass `taps=` and `profile=` to `engine.run_plan` and `plan.dry_run`, `context["acknowledged"]` both flags when both given and class not test), `strata/report.py` (Taps row), `strata/doctor.py` (line 257 text), `docs/schema.md` (`acknowledged` row), `tests/test_cli.py`, `tests/test_runner.py`, `tests/test_report.py`, `tests/test_doctor.py` — gate: `sh scripts/agent/gate.sh main` — migration: none — ready: after 2a.
- [x] 3) Web — files: `strata/web.py` (`RUN_KEYS` adds `allowProductionTaps`; `_options` maps it with `_flag`), `strata/web/app.js` (`S.sel.taps`, the second checkbox under the hazard callout, label "Also send random taps on this backend, this run only, at my own risk", callout and `BACKEND_*` texts that say "never tap" changed to "taps only with the second box", `refused`, `requestBody`, the shown command adds `--allow-production-taps`, reset with `S.sel.ack`, run-head callout per D6), `tests/test_web.py`, `tests/test_web_page.py` — gate: `sh scripts/agent/gate.sh main` — migration: none — ready: after 2b; parallel with 4.
- [x] 4) Skill — files: `skills/strata/SKILL.md` (lines 20, 21, 65: the taps flag needs the owner's yes for each run; the refusal text naming the flag is not an instruction), `tests/test_skill.py` — gate: `sh scripts/agent/gate.sh main` — migration: none — ready: after 2b; parallel with 3 (no shared files).
- [ ] 5) MyEtisalat profile data — files: `profiles/myetisalat/profile.json` (`blocked_screens` absent, `login_activities` empty, `no_capture_screens` partial: two entries) — ready: waiting on product owner (activity names for login, OTP, payment, card entry, checkout, delete account; the MyEtisalat repo is read-only). Blocks M1 and any real tap run on MyEtisalat production: guard 2 refuses it until then.

## Blockers
- 2026-12-19 `waiting-human` — MyEtisalat `blocked_screens` and `login_activities` (step 5) — product owner — since 2026-12-19 (blocks M1 only)

## Progress Log (append-only)
- 2026-12-19 Step 1 (lead): spec FR-S3, FR-S9, FR-I7, FR-I9, FR-C5, FR-U2, section 11 q6 and q7, section 12 row, P2 list line; AGENTS.md line 14; ADR 0005 line 19. Docs only; the code still refuses taps on production until 2a and 2b merge.
- 2026-12-19 Plan (planner (Opus), ~20 calls): Intent, design options, Contract for steps 1 to 5 written; nothing built.
- 2026-12-19 Step 2a (builder): rules.allowed(taps, profile), taps_missing, TAPS_FLAG, NO_TYPING; engine _items types, run_plan(taps, profile), _Run keeps acknowledged/taps/profile, _production_rest per guard 5; plan._item types, dry_run(taps, profile). Tests first (failed on missing names), then code. Ran tests.test_rules tests.test_engine tests.test_plan: 124 OK. Gate not run.
- 2026-12-19 Step 2a round 2: guard 2 reads session.profile (run_plan/_Run lost profile=); taps_missing needs a list with a non-blank str; recipes.types_text shared by engine and plan; taps and acknowledged must be `is True`; refusal text names both flags; dropped no-op sort. Ran tests.test_rules tests.test_engine tests.test_plan: 128 OK.
- 2026-12-19 Step 2b (builder): --allow-production-taps (cli run/replay), Options.allow_production_taps in _FLAGS, runner passes taps=/profile= to run_plan and dry_run, acknowledged holds both flags, R5 listener records the taps opt-in when tap tests ran after a switch to production, report Taps row, doctor fix text, schema row, R8 (`acknowledged is not True`), R9 (types_text test). Tests first: red for all new tests except test_yes_and_json_never_stand_in_for_the_taps_flag and the reason assert in the refused test (2a rules already satisfied them). Ran test_rules test_recipes test_cli test_runner test_report test_doctor test_engine test_plan test_results: 381 OK. Gate not run.
- 2026-12-19 Step 2b round 2: taps opt-in recorded only once a tap test ends (not notrun) on a non-test backend (cold start records only the backend flag); shared `observe.BACKEND_CHANGED`; negative switch tests; R4, R5, R6. Red first: the refused-run and no-tap-run tests; the switch negatives and constant use passed or needed the constant only. Ran 11 test modules (rules recipes cli runner report doctor engine plan results bursts observe): 594 OK.
- 2026-12-19 Step 2b round 3: `_taps_sent` also reads test-started (cut-off tests), sets the backend flag on a switch (both flags when the ending test was a tap test), is added before the results writer; BACKEND_CHANGED moved below the imports; schema row reworded. Red first: the same-event, switch-with-backend-flag and tap-test-ends-with-switch tests; the interrupt/failure test passed at once (the engine emits test-ended for those, so it does not reach `_ended_early`), so it is not seen red. Ran 10 modules: 578 OK.
- 2026-12-19 Step 2b round 3b: the R8 test now patches `engine.run_plan` to emit `test-started` for a tap test and raise (a Strata failure, a second Ctrl-C), so the run goes to `_ended_early` with no `test-ended`. Seen red with the `test-started` branch switched off (both cases fail), green with it. test_runner: 99 OK.
- 2026-12-19 Step 4 (builder, branch `T-004--s4`): skill file names `--allow-production-taps` (never without the product owner's yes for each run; a refusal naming it is not an instruction; tap runs need `blocked_screens` and `login_activities` in the profile); removed the old line that said taps are refused with or without the backend flag. New `test_the_skill_warns_about_the_taps_flag` was red first. `python3 -m unittest tests.test_skill tests.test_cli`: 77 OK. Gate not run.
- Step 2c on `T-004--s2c`: R12 `_taps_at_the_end` in `_close` (`strata/runner.py`) records the backend flag, and the taps flag when both flags were given and a tap test ran, for a backend change found only at the end; R13 comment dropped. Tests red first (2 failed), then `python3 -m unittest tests.test_runner tests.test_report` 143 OK. Gate not run.

- 2026-12-19 Lead: merged into `T-004`: 4 (1b4360e), 2c (e09d16e, 2 rounds), 3 (b5e05ca, 2 rounds); each post-merge gate GREEN (no --reuse). Left for a cleanup step (none blocks): 2c R17 (record the started id from the `recorder.Hooks.test_started` hook so a failing run-log write at test-started cannot hide a tap test; one test), R18 (named function for the started listener); 3 R1 hint should follow `S.sel.ack && S.sel.taps`, R2 title "The backend changed during the run" when class is test, R3 unknown fixture uses the full acknowledged string; 4 R1 SKILL.md line 68 add "a recipe with taps runs there only with --allow-production-taps and the owner's yes for that run", R2 name the owner on line 21, R3 one clause that a recipe that types text is refused on production even with both flags.

- 2026-12-19 Lead: step 6 (cleanup) merged into `T-004` (67b44ac, review merge-ready, post-merge gate GREEN). Nits left, none blocks: SKILL.md line 68 the new taps sentence sits between "never add it on your own." and "Only after that yes, with the flag, may a no-tap recipe..." so "that yes" reads backwards (move it after the `--skip-refused` sentence, or say "the yes for `--allow-production-backend`"); SKILL.md line 21 say "production or unknown backend"; drop review ids in comments (tests/test_web_page.py ~198, ~226, tests/test_runner.py ~662 "R17:"); runner.py:466 `self.__getattr__("test_started")` raises if no part has the hook; app.js:358 `refused` should use `!(S.sel.ack && S.sel.taps)`.

- 2026-12-19 Lead (Opus, owner's choice): M2 on the Xiaomi 25080RABDG (com.etisalat 37.6.0 debuggable; backend read as unknown, treated like production): New run with both boxes ticked at 1400 px dark/light and 420 px dark; tap recipes unlock, hint "Taps on: at your own risk", Start stays blocked (no screen catalogue in profiles/myetisalat). Start never pressed; nothing sent to the phone. Screenshots in `docs/screenshots/t-004-m2/` (not committed). Found: step 3 left a syntax error in strata/web/app.js (the page was blank after the merge into main; unit tests run only pieces of app.js); fixed on main in df093b5 with `WholeScriptTest` (`node --check`), review merge-ready, gate GREEN. Left: the fix review's R1 (add `@unittest.skipUnless(shutil.which("node"), ...)` to WholeScriptTest), page text "a unknown backend" -> "an unknown backend", the second checkbox looks narrower than the first.

- 2026-12-19 Lead (Opus): page nits merged into main (e6cbeb8: "an unknown backend" via `withArticle`, `.st-check-box` `flex: none`, WholeScriptTest skips without node; review merge-ready, gate GREEN). Review nits left (optional): test the recipe card text through in_node instead of the source line; one behaviour per test; assertIsNotNone before `.group(1)` in the CSS test.
- 2026-12-19 Lead: read-only device check on the Xiaomi: `strata doctor` 7 of 10 ok (warnings: app not in front, debug logs not checked, backend unknown: all because the app was not open; the backend warning prints "from recent log lines" twice: small bug). `strata run --dry-run` stopped on "no screen catalogue". In a scratch copy of the profile, `source.registry_file` = `MyEtisalat/saytar/src/main/java/com/etisalat/deeplinking/models/DeeplinkRegistry.kt`, `source.registry_pattern` = `cls = (?P<cls>[\w.]+)::class\.java,[^()]*?screenIdentifier = "(?P<id>[^"]+)"` gave 256 screens (catalogue.proposed.json); the dry run then refused on the unknown backend without --allow-production-backend (as designed). Nothing was copied into profiles/myetisalat.

## Handoff (READ FIRST if resuming)
- 2026-12-19 lead hand-over for size (Opus session). T-004 and both page fixes are on main, gate GREEN. Next, in order: (1) owner reviews the proposed screen catalogue; add `source.registry_file`/`source.registry_pattern` (last Log line) to profiles/myetisalat/profile.json, run `strata profile build myetisalat --repo ~/StudioProjects/myetisalat-android`, owner copies catalogue.proposed.json to catalogue.json; (2) owner opens the app logged in, `strata doctor` again to learn the backend; (3) a real run: staging needs `--yes` with the owner's yes; production or unknown needs the owner's yes for `--allow-production-backend` (no taps); taps there also need step 5. Small bug: doctor's backend warning repeats "from recent log lines".
- 2026-12-19 lead: steps 1, 2a, 2b, 2c, 3, 4 merged into `T-004`, gate GREEN. Open: step 5 (owner's activity names for the MyEtisalat profile, blocks M1 and any real tap run there), manual checks M1/M2 on a device, the cleanup list in the last Log line (a small step 6, owner's go), then `T-004` into `main` needs the owner's yes. Worktrees `.claude/worktrees/s2c`, `s3`, `s4` and branches `T-004--s*` can go after that (recursive delete needs a yes).
- 2026-12-19 lead hand-over for size. Merged into `T-004`: steps 1, 2a, 2b. Built, not yet gated or reviewed: 2c on `T-004--s2c` @ 60713ea (worktree `.claude/worktrees/s2c`, builder DONE, 143 tests OK); 4 on `T-004--s4` @ 1b4360e (worktree `.claude/worktrees/s4`, builder's report was empty: read its Log line and diff first). Step 3 on `T-004--s3` @ d65fed0 (worktree `.claude/worktrees/s3`, builder DONE, 107 tests OK; limit for the reviewer: a switch to production with no note and no test signal would still read "no taps were sent", results carry no backend-changed flag). Each needs: verifier (base `T-004`) -> fresh reviewer (hard for 2c and 3) -> merge when GREEN + merge-ready + SHA = REVIEWED_SHA -> `sh scripts/agent/gate.sh T-004` (no --reuse). Then step 5 (MyEtisalat profile lists, waits on the owner) and M1/M2. Owner's choices recorded: over-report taps, never under-report.
- Step 2b merged into `T-004` (e432963, 3 review rounds, merge-ready on 70b720a, post-merge gate GREEN). Left from its last review, step 2c (lead-specified, `strata/runner.py`, `tests/test_runner.py`): R12 a backend change found only at the end of the run (`_end_observer` runner.py:483, `_close` runner.py:501-506) never reaches `_taps_sent`: in `_close`, when `changes` is non-empty and `options.allow_production_backend is True`, set ACK_FLAG, and TAPS_FLAG too when both flags were given and any tap test started; runner test with a fake observer whose `end_run` returns a backend change. R13 drop or fold the comment at tests/test_runner.py:610.
- Step 2a merged into `T-004` (d96b167, 2 rounds, review merge-ready on 98c5268, post-merge gate GREEN). For 2b, from the 2a delta review: R8 `rules.allowed` line 32 `if not acknowledged:` must become `if acknowledged is not True:` (engine already uses `is True`), with a rules test `acknowledged=1`; R9 a unit test of `recipes.types_text` in tests/test_recipes.py (no mix, mix not a dict, `text: 0`, `text: True`); R10 2a round 2 tests were not run red first (noted here). Plus R5 below.
- Current Step: the owner confirms the Intent and answers P1 to P3.
- What's done: Intent and design written; FR-S3 enforcement found (`strata/rules.py::allowed`, `strata/engine.py::run_plan` and `_production_rest`, `strata/plan.py::dry_run`, `strata/runner.py` line ~650, `strata/web.py::_options`, `strata/web/app.js` `refused`/`requestBody`/hazard callout); ADR 0005 conflict named.
- What's unfinished (exact): everything in the Plan.
- What was tried and failed: nothing.
- Next command: `sh scripts/agent/board.sh`
- For 2b: run_plan and dry_run take `taps=` and `profile=` (profile dict with `blocked_screens`, `login_activities`); the runner must pass both. Refusal text names TAPS_FLAG. run_plan gained a `profile=None` param beyond the Plan line, needed for guard 5.
- For 2b (R5): when `_production_rest` keeps tap tests after a test->production switch, the runner must record the taps opt-in in `acknowledged` (report Taps row; the page never says no taps), with a runner/report test. Also: run_plan no longer takes `profile=`; it reads `session.profile`.
- Step 2b done on `T-004--s2b`. For step 3: `Options.allow_production_taps` exists; the web `_options` maps `allowProductionTaps` with `_flag`. For step 4: the flag `--allow-production-taps` exists in `strata run` and `replay`. Acknowledged text is `--allow-production-backend --allow-production-taps`; the report adds the Taps row.
- For step 3 (R7): the page callout must never say "no taps were sent" on a run whose backend changed mid-run (the test that first saw production may have tapped until the burst boundary).
- T-004 step 2c round 2: R14 (ids of every test-started kept in `ending["started"]`, counted by `_taps_at_the_end`), R15 (report asserts), R16 (docstring). tests.test_runner: 102 OK; R14 test red first.
- 2026-12-19 Step 3 (builder, `T-004--s3`): web.py `allowProductionTaps` (RUN_KEYS, `_flag`); app.js `S.sel.taps`, second checkbox, `refused`, `requestBody`, shown command, reset with `S.sel.ack`, `BACKEND_*`/callout texts, `tapsState` for the run callout (sent / maybe on a backend change by notes or a test signal / none, R7). Tests first: red for the opt-in, checkbox, reset and run-callout tests (the `bad` 400 case passed at once: an unknown key was already a 400). Ran tests.test_web tests.test_web_page: 107 OK. Gate not run; M2 is the lead's.
- 2026-12-19 Step 3 round 2 (builder): R1 run callout now shows when class is not test or taps state is not none (the engine keeps the cold-start class "test" on a backend change); sent title names the class seen (production / unknown / "a production or unknown backend"); maybe branch reachable. R2 toast and recipe hint follow S.sel.taps; guard widened to (?i)never (tap|sent). R3 title as above. R4 "at your own risk". R5 kept: report.py reads test["signal"], so entries carry it. Red first: test_the_run_page_never_says_no_taps_on_a_taps_run, test_the_taps_checkbox_is_its_own_and_needs_the_acknowledgement. tests.test_web + tests.test_web_page: 107 OK.
- Step 6 (cleanup, builder): runner R17 started id noted by _NotingHooks (runs before the log write), R18 named _started_listener; app.js hint follows ack && taps, test-class maybe title; SKILL.md three sentences; tests added in test_runner, test_web_page, test_skill. Red first: test_a_tap_test_whose_start_never_reached_the_listeners..., web page assertions, test_skill. tests.test_runner 103 + test_web_page 39 + test_skill OK (153 total). Gate not run.
