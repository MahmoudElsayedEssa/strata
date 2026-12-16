# T-001 Strata first release (P1)
Status: building | Owner: lead | Branch: main | LastUpdated: 2026-12-16 | Next: step 2 (skeleton, adb interface, recovery journal), test-first

## Goal (1 line)
A developer connects an emulator or phone, picks screens and recipes, and gets a report of everything that broke, with statistics, after a plan that never stops early and leaves the device as it was.

## Intent
- Asked (the product owner's words, copied, not reworded):
  - "i see we could build some tool of it, select the screen and select. the options and. try to break. it"
  - "i want. something helpffull and. realy matter"
  - "look it will work with emulator or real device open, and  i like it to. gether reports and statistics and if something breaks it dont stop to all the test finich and so on"
  - "why we cant do Rotation??, in android 17 is required, so the tool should provide all possible things, so what its my mind is see the exicting tool what it capable of and we just use them together and add on them to build our own custom one?"
  - "could we measure the cpu and frames?"
  - "and note its should be lite weight as possible"
  - "lets choose Python"
  - "it sould work on any debug variant !"
  - "also i want do deal with somme UI. for user can use it, and also it shoulld support agent to use it, cli? or what?"
  - "and review your specs more"
  - "does tag id could help u?? also theres codesoul tool that see all the code and i think it could help u also"
  - "Add to draft 5"
  - "we want. to close the specs and the expolration to start developing in Strata"
- Done looks like:
  - Works on whatever single emulator or phone is connected, with any debuggable build of the app (staging, prod, huawei, ppt, mockup), with no per-device setup.
  - A person picks screens (from the app's deeplink screens or the whole app) and options (recipes, single stressors, events, seed) in a local web page, watches the run live, and reads reports and history there.
  - An agent does the same through the command line with JSON: start a detached run, wait, read findings with stacks and replay commands.
  - Crashes, hangs and leaks are recorded and the plan carries on to the last test.
  - A report with statistics per test: frames, CPU, memory, network, and the unique problems with replay commands.
  - Rotation, large screen, process death, dark mode, font scale, language, network and permission stressors, each one checking that it took effect.
  - The device is put back exactly as it was, whatever interrupts a run.
  - On a production or unknown backend Strata does not tap (the owner's choice is open: spec section 11, question 6).
  - Python standard library only; nothing added to the app; nothing installed on the device.
- Guesses: the open questions in `docs/spec.md` section 11, each with the answer picked. The three that matter most: no taps on a production backend in P1 (question 6), an unknown backend gets production rules (question 7), Strata writes the input and Monkey's script runner injects it (question 8).
- Confirmed by the product owner: 2026-12-16 ("good" on spec draft 3)

## Definition of Done
- [ ] Every P1 requirement in `docs/spec.md` has a passing test or a named manual check on a device.
- [ ] Every item in spec section 9 is settled on an emulator and on the Xiaomi test phone, and the spec says how each one turned out.
- [ ] The smoke plan runs to the end on an emulator and on the Xiaomi test phone, with a crash injected mid-run, and the report shows it.
- [ ] The device is the same after a run as before it, also when Strata is stopped at any step of a change, the device restarts, or the cable is pulled. A permission denied before the run is still denied after it.
- [ ] On each of the five debug variants the backend class is right, and a recipe with taps is refused on prod, ppt and huawei.
- [ ] A passing test leaves no screenshot or UI dump on disk, stored HTTP lines hold no header or body, and the shareable report holds no image, UI dump or raw log line.

## Contract
Step 2 (skeleton, adb interface, recovery journal). Tests first, standard library `unittest`, run with `python3 -m unittest discover -s tests -t .`. Each must fail before its code exists.

`tests/test_cli.py`
- `test_version_prints_name_and_version` — `python3 -m strata --version` exits 0 and prints `strata <version>`.

`tests/test_adb.py` (FR-D1, FR-D2, NFR-5)
- `test_finds_adb_on_path_first` — adb on PATH wins over ANDROID_HOME.
- `test_falls_back_to_android_home_then_sdk_root` — `$ANDROID_HOME/platform-tools/adb`, then `$ANDROID_SDK_ROOT/...`.
- `test_missing_adb_says_how_to_fix` — a clear error naming PATH and ANDROID_HOME.
- `test_one_device_is_chosen` — parsing real `adb devices -l` output (fixture from the Xiaomi).
- `test_several_devices_need_a_serial` — refused with the serials listed; never guessed.
- `test_no_device_is_an_error` — offline and unauthorized devices do not count.
- `test_shell_timeout_becomes_device_timeout` — a hung call raises a timeout error naming the command.

`tests/test_journal.py` (FR-S4, FR-S5)
- `test_original_is_saved_before_the_change_reaches_the_device` — the journal file holds the entry when the apply command runs.
- `test_change_is_read_back_after_applying` — the result says whether the new value took.
- `test_restore_puts_every_original_back_in_reverse_order_and_empties_the_journal`
- `test_entry_stays_when_restore_cannot_be_confirmed` — restore reports the key, expected and actual value; the file keeps the entry.
- `test_original_is_never_overwritten_by_a_later_change` — two changes of one key keep the first original.
- `test_leftover_journal_is_restored_by_the_next_run` — a new Journal for the same serial finds and restores it.
- `test_journals_are_kept_per_device` — two serials never share entries.
- `test_restore_stops_monkey_before_anything_else`
- `test_restore_is_safe_to_repeat` — a second restore changes nothing and reports nothing.
- `test_journal_file_is_written_atomically` — no temporary file is left and the file is always valid JSON.

Fakes: `tests/fakes.py` — `FakeDevice`, a device with settings that commands read and write, and a log of every command in order. No real device in this step.


## Constraints
- AGENTS.md "What the business depends on": no app changes, never stop the plan, evidence kept small and redacted, measure at boundaries only, standard library only.
- Debuggable builds only; no taps on a production or unknown backend; every device change through the recovery journal (FR-S1 to FR-S5).

## Out of scope
- P2 and P3 items in `docs/spec.md` section 10 (Fastbot, recording, shrinking, Maestro, MCP server).
- Jenkins.

## Current Step (ONE sentence)
Step 2: write the step 2 contract tests, see them fail, then build the skeleton, adb interface and journal.

## Plan (max 7)
- [x] 1) Device check, round 1 (Xiaomi, Android 17: docs/device-check.md). Round 2 moved to T-003: a throwaway probe (not product code) tries every item in spec section 9 on an emulator and the Xiaomi phone, with all five debug variants for items 6 and 7, saves the real output into `tests/fixtures/`, and the spec is updated with the results — ready: after the Intent is confirmed; needs a connected device with a logged-in debug build
- [~] 2) Skeleton and safety base (built, 19 tests green; gate waits for a first commit on main): package, `python -m strata`, the single `adb` interface, a fake device built from the fixtures, the recovery journal (FR-S4, FR-S5, FR-S11) — files: `strata/`, `tests/`, `pyproject.toml` — ready: after step 1
- [ ] 3) Device, app, backend class and rules, text and capture policy (FR-D, FR-S) — ready: after step 2
- [ ] 4) Screens: profile builder (Codesoul when available, else source files), open, confirm by marker, flag-aware reasons, locked-screen and logged-out handling (FR-SC, FR-D9) — ready: after step 2
- [ ] 5) Input (event lists through Monkey's script runner), stressors and the keep-going loop (FR-I, FR-ST, FR-K) — ready: after steps 3 and 4
- [ ] 6) Detectors, measurements, evidence, findings, manifest and replay (FR-DT, FR-M, FR-E, FR-F) — ready: after step 2
- [ ] 7) Faces: event stream and detached runs, command line with JSON, reports and history, then the web page (FR-R, FR-C, FR-U) — ready: after steps 5 and 6; the planner may split the web page into its own task

## Blockers
- none (device check round 2 is T-003)

## Progress Log (append-only)
- 2026-12-16 Setup (lead (Opus)): project created from agentic-template @ e826bb7; spec drafted in `docs/spec.md`; ADR 0002 proposed.
- 2026-12-16 Spec draft 2 (lead (Fable)): any debuggable variant, web page and agent interface added, review fixes listed in the spec; ADR 0003 proposed.
- 2026-12-16 Spec draft 3 (lead (Fable)): the owner had draft 2 reviewed by a second model ("i asked gpt to review it see it"). Its points are answered in spec section 12.1; claims were checked against the app's code and Monkey's source (spec section 8); six draft-1 requirements that draft 2 had dropped silently were restored; ADR 0004 proposed. Checked by script: all 117 draft-2 IDs present, 11 added, no priority moved.

- 2026-12-16 Step 1 round 1 (lead (Opus)): device check on the Xiaomi 25080RABDG, Android 17, prod-flavor debug build, no taps. Four probe runs (first two invalid: LeakCanary's launcher opened the chooser, then the screen was locked); every change restored and read back each time. 15 items proven, 2 partial, 1 not proven, 2 false (lock-task, per-app language), 2 not tested. Spec moved to draft 4 (section 12.6). Fixtures: tests/fixtures/device/xiaomi-25080RABDG-api37/, redacted.

- 2026-12-16 Spec draft 5 (lead (Opus)): tag ids and Codesoul added as optional sources (FR-SC10 to SC12 in P1; FR-I9, F7, F8, R11 in P2), ADR 0005 proposed, schema extended. Checked by script: every draft-4 ID present, no priority moved.

- 2026-12-16 Spec closed for P1 at the owner's word; remaining device items moved to T-003. Tests switched to the standard library's unittest (nothing to install). Step 2 (lead (Opus)): contract written, 19 tests written first and seen failing (no `strata` package), then `strata/` built: `cli.py` (`--version`), `adb.py` (find adb, parse and choose devices, shell with timeout), `journal.py` (save original before apply, read back, restore in reverse with stop-Monkey first, keep unconfirmed entries, per-device atomic file). All 19 green. `gate.sh main` cannot run yet: the repo has no commits, so there is no `main` to compare with.

## Handoff (READ FIRST if resuming)
- Current Step: product owner confirms the Intent and the choices in `docs/spec.md` section 11.
- What's done: spec closed (draft 5); design done; device round 1 done; step 2 code and 19 tests green.
- What's unfinished (exact): first commit on `main` (needs the owner's yes), then a green gate receipt for step 2; steps 3 to 7.
- What was tried and failed: nothing yet.
- Next command: `python3 -m unittest discover -s tests -t .`
