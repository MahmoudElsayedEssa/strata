# T-001 Strata first release (P1)
Status: building | Owner: lead | Branch: T-001 (local task branch; not merged into main) | LastUpdated: 2026-12-16 | Next: step 3d (review follow-ups), then steps 4 and 6 in parallel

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

### Step 3 (device, app, backend class and rules, text and capture policy): split into 3a, 3b, 3c

Planner (Opus), 2026-12-16. Too big for one builder run (13 requirements), so three steps. **Order: 3a and 3c in parallel (no shared files); 3b after 3a** (it imports `strata/errors.py` from 3a). No migrations. Every test fails before its code exists (import error first, then a wrong result once a stub is in). Python 3.9: no `match`, no `X | Y` in annotations at runtime, standard library only. Pure functions over text and plain dicts; only 3a talks to a device (through `FakeDevice`).

**Not in step 3, and where it goes:** FR-D6 disconnect wait and FR-S8/S9 (step 5); FR-D9 locked screen (step 4); FR-D8 `doctor`, FR-S10 web page, FR-S13 `--shareable` copy (step 7); FR-S11 revoke stressor (step 5; its restore is in the step-2 journal); the profile file and loader (step 4). Step 3 code takes the profile keys below as a plain `dict`.

**Shared names (one contract for all three; later steps rely on them).** Profile keys: `packages` (list), `launcher_activity` (optional, `pkg/.Class`), `hosts` = `{"production": [...], "test": [...], "neutral": [...]}` (a host matches itself and its subdomains; the port is ignored), `http_patterns` = `{"request": regex with groups method, url; "response": regex with groups status, url, optional ms}`, `redact_patterns` (list of regex, added to built-in ones), `no_capture_screens` (activity class names or screen ids). Recipe dict keys used here: `name`, `no_tap` (missing means taps: fail closed), `needs_captures`. Backend classes are the strings `test`, `production`, `unknown`. `strata/errors.py`: `class Refused(Exception)` with `exit_code = 2` (FR-R8); every refusal in step 3 raises it with a message naming what to fix.

#### Step 3a: device and app facts, debuggable only, what the device can do

Files: `strata/errors.py`, `strata/device.py`, `strata/capabilities.py`, `tests/fakes.py` (extend), `tests/test_device.py`, `tests/test_capabilities.py`, fixtures in `tests/fixtures/device/written/` (new).

Fake: `FakeDevice(settings=None, refuse=(), answers=None)`: `answers` maps an exact command to its output text; unknown commands still return `""`. The existing journal tests must stay green unchanged.

Fixtures: the folder `tests/fixtures/device/xiaomi-25080RABDG-api37/` has no raw `getprop`, `dumpsys package`, `dumpsys battery`, `wm` or launcher-query output. Write them in `tests/fixtures/device/written/` in each command's real format, with the values the device check recorded (Xiaomi, 25080RABDG, Android 17, API 37, `com.etisalat` 88.8.8, `pkgFlags` with `DEBUGGABLE`, launchers `com.etisalat/.IconDefault` and `com.etisalat/leakcanary.internal.activity.LeakLauncherActivity`, 1280x2772), plus `README.md`: "written from the documented format, not recorded; T-003 replaces them with recorded output". Commands the code sends (the fake keys on these exact strings): `getprop`, `wm size`, `wm density`, `dumpsys battery`, `pm list packages`, `pm list features`, `dumpsys package <pkg>`, `cmd package query-activities --brief -a android.intent.action.MAIN -c android.intent.category.LAUNCHER <pkg>`.

`tests/test_device.py`
- `test_device_facts_are_read_for_the_report` (FR-D4): model, manufacturer, Android version, API level, ABI, physical size and density (and any override), battery level and temperature in °C (the `temperature` value is in tenths), from the fixtures.
- `test_emulator_and_network_connection_are_recognised` (FR-D4): `emulator-5554` or `ro.kernel.qemu=1` means emulator; a serial with `:` or `._adb-tls-connect.` means network adb; the Xiaomi serial is a real phone over USB.
- `test_device_below_api_26_is_refused` (constraint: API 26+): raises `Refused`, names the API level.
- `test_the_installed_package_is_used` (FR-D3): of `["com.etisalat", "com.etisalat_testing"]`, only the installed one is picked; an exact match on `package:<name>`, so `com.etisalat` does not match `com.etisalat_testing`.
- `test_both_packages_installed_need_package_flag` (FR-D3): `Refused` names both and `--package`; with the chosen package given it is used.
- `test_no_profile_package_installed_is_refused` (FR-D3).
- `test_app_launcher_is_named_and_leakcanary_is_never_used` (FR-D3): the launcher is `com.etisalat/.IconDefault` and the launch command is `am start -W -n com.etisalat/.IconDefault`; a profile `launcher_activity` wins; two non-LeakCanary launchers and no profile entry: `Refused` naming both.
- `test_app_facts_are_read` (FR-D4): version name, version code, debuggable `True`.
- `test_app_that_is_not_debuggable_is_refused` (FR-S1): no `DEBUGGABLE` in `pkgFlags`: `Refused`, no override argument exists.
- `test_unreadable_debuggable_flag_is_refused` (FR-S1, fail closed): `dumpsys package` output without a `pkgFlags` line: `Refused` saying the flag could not be read.
- `test_reading_facts_changes_nothing_on_the_device` (FR-S4): every command in the fake's log is a read (no `settings put`, `am`, `wm size <n>`).

`tests/test_capabilities.py` (FR-D5, FR-S6). `skipped(stressors, facts)` returns `[(stressor, reason)]`; `offline_method(facts)` returns `"wifi_and_data"`, `"data_only"`, `"emulator"` or `None`.
- `test_nothing_is_skipped_on_a_usb_phone` — the P1 stressors on the Xiaomi facts.
- `test_emulator_only_stressor_is_skipped_on_a_real_phone_with_reason` — `slow_network` (FR-ST14) is in the table, marked emulator-only.
- `test_stressor_above_the_device_api_is_skipped_with_reason` — a table entry with a minimum API above the device's.
- `test_offline_never_turns_wifi_off_over_network_adb` (FR-S6): network adb phone with telephony: `data_only`; network adb emulator: `emulator`.
- `test_offline_is_skipped_over_network_adb_without_mobile_data` (FR-S6): no `android.hardware.telephony` in `pm list features`: skipped, reason names network adb and Wi-Fi.

Builder's own run: `python3 -m unittest tests.test_device tests.test_capabilities tests.test_journal -v`.

#### Step 3b: backend class, what each class may run, one run per device, asking once on a phone

Files: `strata/backend.py`, `strata/rules.py`, `strata/lock.py`, `tests/test_backend.py`, `tests/test_rules.py`, `tests/test_lock.py`. Fixture: the recorded `tests/fixtures/device/xiaomi-25080RABDG-api37/http-lines-cold-start.txt`; test-backend lines are written inline in the test with a made-up host (`api.staging.example.test`). The MyEtisalat request/response patterns are written in the test module (the profile file is step 4).

`tests/test_backend.py` (FR-S2). `classify(lines, profile)` returns `Backend(cls, hosts_by_kind, evidence, note)`; `BackendWatch(backend, profile).see(line)` returns `"stop"` or `None`.
- `test_recorded_cold_start_is_production` — the fixture with `mab.etisalat.com.eg` production and `api.twistmena.com` neutral; the evidence lists both hosts and their kind.
- `test_any_production_host_wins_over_test_hosts`.
- `test_test_needs_a_test_host_and_nothing_unlisted` — test host plus neutral host: `test`.
- `test_unlisted_host_makes_it_unknown` — test host plus an unlisted host: `unknown`.
- `test_no_calls_is_unknown` and `test_only_neutral_calls_is_unknown`.
- `test_host_matches_subdomains_and_ignores_port` — `mab.etisalat.com.eg:11003` matches `etisalat.com.eg`; `etisalat.com.eg.evil.test` does not.
- `test_lines_not_matching_the_patterns_are_ignored` — header and body lines carry no host evidence.
- `test_note_says_calls_outside_the_logged_client_are_not_seen`.
- `test_watch_stops_input_when_production_or_unlisted_host_appears_under_test` — then the watch's class is `production` (the rest of the run follows production rules); a later test-host line changes nothing back.
- `test_watch_changes_nothing_under_production_rules` — under `production` or `unknown` a new host returns `None`.

`tests/test_rules.py` (FR-S3, FR-S14, FR-C5). `allowed(tests, cls, acknowledged, skip_refused)` returns `(to_run, not_run)`; `not_run` items carry the reason `"not run: not allowed on this backend"`.
- `test_test_backend_runs_every_recipe`.
- `test_production_without_acknowledgement_is_refused` — also for a no-tap plan; the message names `--allow-production-backend`; `exit_code == 2`.
- `test_unknown_gets_production_rules` (spec 11 question 7).
- `test_tap_recipe_is_refused_on_production_even_with_acknowledgement` — the message names the recipe.
- `test_recipe_without_no_tap_key_counts_as_taps`.
- `test_skip_refused_runs_the_allowed_tests_and_marks_the_others` — order of the allowed tests kept.
- `test_skip_refused_with_nothing_allowed_is_refused`.
- `test_real_phone_asks_once_and_lists_the_settings` (FR-S14) — `consent_needed(serial, is_emulator, folder)` true the first time on a phone; the question text lists the given setting keys; after `record_consent` it is false; never needed on an emulator.
- `test_missing_consent_without_a_terminal_is_refused_naming_yes` (FR-C5) — non-interactive or `--json` without `--yes`: `Refused` naming `--yes`.

`tests/test_lock.py` (FR-D7). `DeviceLock(serial, run_id, folder, alive=callable)`.
- `test_second_run_on_the_same_device_is_refused_with_the_first_run_id`.
- `test_lock_is_per_device` — two serials both lock.
- `test_release_frees_the_device`.
- `test_lock_of_a_dead_process_is_taken_over` — `alive` returns false for the recorded pid.
- `test_lock_file_is_created_exclusively` — two acquires race through `os.O_EXCL`; exactly one wins.

Builder's own run: `python3 -m unittest tests.test_backend tests.test_rules tests.test_lock -v`.

#### Step 3c: text evidence and capture policy (parallel with 3a)

Files: `strata/redact.py`, `strata/captures.py`, `tests/test_redact.py`, `tests/test_captures.py`. Fixtures: the recorded `http-lines-cold-start.txt` and `screen-open-lines-cold-start.txt`; header, body, token and other-app lines are written inline (made-up values only, no real secret-shaped strings the gate would flag: build them by concatenation, for example `"eyJ" + "hbGci..."`).

`tests/test_redact.py` (FR-S7). Lines are logcat `threadtime` format.
- `test_only_the_apps_own_lines_are_kept` — `keep_line(line, app_pids, package)`: a line from another pid is dropped.
- `test_system_lines_about_the_app_are_kept` — `ActivityTaskManager` START/Displayed for the package (fixture), `AndroidRuntime` and `ActivityManager` ANR lines naming the package; the same tags about another package are dropped.
- `test_http_request_and_response_are_reduced` — `reduce_http(line, patterns)` gives method, host, path, status, ms; query values are dropped (parameter names stay, `?a&b`).
- `test_http_headers_and_bodies_are_never_kept` — an `Authorization:` header line, a `Cookie:` line and a JSON body line from the HTTP tag give `None`.
- `test_tokens_cookies_jwts_sessions_and_phone_numbers_are_redacted` — built-in patterns; each replaced by `<redacted>`.
- `test_profile_patterns_are_added_to_the_built_in_ones`.
- `test_redaction_note_never_calls_evidence_safe` (FR-S7, FR-S13) — the note says "best effort" and does not contain "safe to share" without "not".

`tests/test_captures.py` (FR-S12, FR-S13). `CapturePolicy(no_capture_screens, captures_off)`.
- `test_capture_is_kept_only_for_a_finding_or_an_aborted_test` (a) — `keep("finding")`, `keep("aborted")` true; `keep("passed")` false.
- `test_no_capture_on_a_listed_screen` (b) — `may_take(activity, screen_id)` false; the evidence text is `"capture withheld"`.
- `test_no_captures_flag_turns_them_off_and_says_evidence_is_reduced` (c).
- `test_recipe_that_needs_captures_is_announced_before_the_run` (d) — `notes_before_run(recipes, captures_off)` names `bigtext`; with `--no-captures` it says the recipe runs with reduced evidence.
- `test_run_folder_is_private_to_its_owner` (FR-S13) — `make_private_folder(path)` gives mode `0o700` on POSIX (`skipUnless(os.name == "posix")`).
- `test_run_folders_are_git_ignored` (FR-S13) — `.gitignore` holds `strata-runs/`.

Builder's own run: `python3 -m unittest tests.test_redact tests.test_captures -v`.

#### Gate and Definition of Done (each of 3a, 3b, 3c)
- Gate (the verifier runs it, not the builder): `sh scripts/agent/gate.sh main`.
- [ ] Every test above written first and seen failing for the right reason; the Log names the failure.
- [ ] Its tests and the 19 earlier tests green; receipt `build/agent-receipt.md` GREEN.
- [ ] Standard library only; no new device-changing command (step 3 only reads the device).
- [ ] No count of tests is pinned anywhere today; nothing else to update.
- [ ] Log line with who, model, test count; Handoff updated.

#### Builder brief (one per step; fill in the letter)
1. Task: `tasks/T-001-strata-p1.md`, step 3a / 3b / 3c; base `main`; no migration.
2. Read the "Shared names" paragraph and your sub-step only; do not change step 2's modules except `tests/fakes.py` (3a, compatible).
3. Write the named tests first, run your own run command, see them fail, then write the code.
4. Exact command strings and dict keys are in the Contract; do not rename them.
5. 3a: write the fixtures in `tests/fixtures/device/written/` with the README line.
6. Python 3.9, standard library, `unittest` only.
7. Do not run `gate.sh` or the whole suite; the verifier does.
8. Commit on your step branch; report DONE, CHECKPOINT or BLOCKED.


## Constraints
- AGENTS.md "What the business depends on": no app changes, never stop the plan, evidence kept small and redacted, measure at boundaries only, standard library only.
- Debuggable builds only; no taps on a production or unknown backend; every device change through the recovery journal (FR-S1 to FR-S5).

## Out of scope
- P2 and P3 items in `docs/spec.md` section 10 (Fastbot, recording, shrinking, Maestro, MCP server).
- Jenkins.

## Current Step (ONE sentence)
Step 3 is merged into the task branch `T-001` (3a, 3b, 3c; gate GREEN, 113 tests). Next: 3d (review follow-ups), 4 (screens), 6 (detectors and evidence); 5 needs 3 and 4.

## Plan (max 7)
- [x] 1) Device check, round 1 (Xiaomi, Android 17: docs/device-check.md). Round 2 moved to T-003: a throwaway probe (not product code) tries every item in spec section 9 on an emulator and the Xiaomi phone, with all five debug variants for items 6 and 7, saves the real output into `tests/fixtures/`, and the spec is updated with the results — ready: after the Intent is confirmed; needs a connected device with a logged-in debug build
- [x] 2) Skeleton and safety base (19 tests; gate GREEN @ dc05808): package, `python -m strata`, the single `adb` interface, a fake device built from the fixtures, the recovery journal (FR-S4, FR-S5, FR-S11) — files: `strata/`, `tests/`, `pyproject.toml` — ready: after step 1
- [x] 3) Device, app, backend class and rules, text and capture policy (FR-D, FR-S), split: 3a device and app facts (FR-D3, D4, D5, S1, S6), 3b backend class and rules (FR-S2, S3, S14, D7), 3c text and capture policy (FR-S7, S12, S13) — ready: after step 2; 3a and 3c in parallel, 3b after 3a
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

- 2026-12-16 First commit on `main` at the owner's yes (dc05808). Gate: GREEN, 0 secret-looking strings, tests ok. Receipt: `build/agent-receipt.md` @ dc05808.

- 2026-12-16 Step 3a (builder, Sonnet 5.5, branch T-001--s3a): 18 tests written first (13 in `tests/test_device.py`, 5 in `tests/test_capabilities.py`, plus `answers` option in `tests/fakes.py`) and seen failing (ImportError: no `strata.device`, `strata.capabilities`, `strata.errors`), then built `strata/errors.py` (`Refused`, exit_code 2), `strata/device.py` (`read_facts`, `choose_package`, `find_launcher`, `read_app`; `DeviceFacts`, `AppFacts`), `strata/capabilities.py` (`STRESSORS` table, `skipped`, `offline_method`). Written fixtures in `tests/fixtures/device/written/` with README. Run: `python3 -m unittest tests.test_device tests.test_capabilities tests.test_journal -v`: 28 tests OK (18 new, 10 journal). Choices the Contract left open: `skipped` returns `(stressor name, reason)`; stressor table entries are dicts with `name`, `min_api`, optional `emulator_only`; `dark_mode` has min_api 29 (my assumption for `cmd uimode night`, T-003 should confirm); `offline_method` is `emulator` for any emulator, `None` only for a network-adb non-emulator without telephony. Extra test beyond the Contract: `test_app_with_only_a_leakcanary_launcher_is_refused`, `test_a_size_and_density_override_is_reported`. Gate not run (verifier).

- 2026-12-16 Step 3c (builder, Sonnet 5.5): 14 tests in `tests/test_redact.py` (8) and `tests/test_captures.py` (6) written first; seen failing with ImportError (no `strata.redact` / `strata.captures`). Built `strata/redact.py` (`keep_line`, `reduce_http` returning a dict with method, host, path, status, ms, `format_http`, `evidence_line`, `redact`, `redaction_note`, `DEFAULT_HTTP_PATTERNS`) and `strata/captures.py` (`CapturePolicy.keep/may_take/evidence_text/report_note`, `notes_before_run`, `make_private_folder`, `WITHHELD`). One test failed on first run (a short activity name `.pay.CardActivity` did not match a listed full class); fixed by expanding `pkg/.Cls` to the full class name. `python3 -m unittest tests.test_redact tests.test_captures`: 14 ok. Gate not run (verifier's).

- 2026-12-16 Step 3c review fixes (builder, Sonnet 5.5): R1 scheme (`Bearer|Basic|Token`) taken with the key so `Authorization: Bearer x` is fully redacted; R2 reduced HTTP lines go through `redact()` and a query part without `=` is a value, dropped; R3 user info stripped from the URL host; R4 cookie headers redacted to the end of the line; R6 `may_take(None, None)` is False when `no_capture_screens` is non-empty; R7 `00` international and dashed or spaced local phone forms; R10 missing parent folders created 0700; R11 patterns renamed `_REPLACED_WHOLE`, `_KEY_THEN_VALUE`, no comment lines. Six new tests in `test_redact.py` and two changed assertions in `test_captures.py` written first and seen failing on assertions (8 failures), then green: 20 ok. R5, R8, R9 left to the lead.

- 2026-12-16 Step 3c review round 2 (builder, Sonnet 5.5): R12 optional `[`/`(` and quote before the scheme, `]` and `)` end a value; R13 `may_take` is False for an empty or missing activity whenever `no_capture_screens` is non-empty (a screen id alone cannot allow); R14 cookie pattern is multi-line and key patterns use `[ \t]` so they stay on their line; R15 `make_private_folder` tolerates a parent created by another run (only folders it made are chmod 0700); R16 user-info strip cannot cross `?` or `#`; R17 keys take a word prefix (`fcmToken`, `newPassword`, `csrftoken`), `sid` stays whole-word so `inside` is left alone. Tests first: 5 failed (4 assertions, 1 FileExistsError error), then 23 ok. R18 (profile HTTP tags) left to the lead.

- 2026-12-16 Step 3b (builder, Sonnet 5.5, branch T-001--s3b, cut from T-001 @ 22be6df): 39 tests written first (`tests/test_backend.py` 13, `tests/test_rules.py` 16, `tests/test_lock.py` 10, extras included) and seen failing (ModuleNotFoundError: no `strata.backend`, `strata.rules`, `strata.lock`), then built `strata/backend.py` (`classify`, `Backend(cls, hosts_by_kind, evidence, note)`, `BackendWatch`), `strata/rules.py` (`allowed`, `NOT_ALLOWED`, `consent_needed`, `record_consent`, `consent_question`, `ensure_consent`), `strata/lock.py` (`DeviceLock`, `pid_alive`). Run: `python3 -m unittest tests.test_backend tests.test_rules tests.test_lock`: 39 tests OK. Choices the Contract left open: `hosts_by_kind` has the keys production, test, neutral and `unlisted`; `evidence` is a list of `(host, kind)` in first-seen order; `not_run` items are `(recipe, reason)` tuples; a class other than `test` gets production rules; the acknowledgement is checked before the recipes, also with `--skip-refused`; `ensure_consent(serial, is_emulator, folder, setting_keys, yes, interactive, json_mode, ask=None)` records consent after `--yes` too; consent is a file `consent-<serial>.json` in the folder given; lock file is `<serial>.lock` (serial characters outside `A-Za-z0-9._-` become `_`) holding `{"run_id", "pid"}`; an unreadable lock file is refused naming the file (fail closed). Known narrow gap: two runs taking over the same dead lock at the same instant could move aside each other's fresh file; a dead lock is rare and the next acquire sees a live pid. Extra tests beyond the Contract: responses count as evidence, unknown stays unknown under the watch, a class nobody knows is not test, skip-refused does not hide a missing acknowledgement, yes records consent, lock file contents, unreadable lock file, default pid check, context manager. Gate not run (verifier).

- 2026-12-16 Step 3b fix round 1 (builder, Sonnet 5.5, review of d7a5af2): tests first, seen failing (TypeError on the new consent arguments, AttributeError on a `None` profile, ImportError for `windows_alive`; run against the old lock code the new lock tests failed 7 of 20, including the two-takers race). R1: taking over a dead lock now goes through a guard file `<serial>.lock.take` (O_EXCL; an existing guard is refused naming it); under it the lock is read again, must still be the same dead `{run_id, pid}` or the taker refuses naming the new holder, and is replaced by `os.replace` of a temp file; the guard is always removed; this closes the gap logged in the first 3b line. R3: the lock record is written to a temp file and put in place with `os.link` (atomic, fails if the lock exists), falling back to O_EXCL on file systems without hard links; a reader that still sees an empty file waits up to 10 x 50 ms, then refuses with "a run may be starting" (no delete advice). R2: `--yes` records no consent (it covers that run only); consent is recorded only after a person answers yes in a terminal. R4: the consent file stores the agreed setting keys; `consent_needed(serial, is_emulator, folder, setting_keys=())` is true when the requested keys are not a subset; an unreadable consent file means ask again. R5: `windows_alive(pid, kernel32, get_last_error)` treats OpenProcess failing with access denied (5) as alive; tested with a fake kernel32, the real ctypes call is two lines and not run here (no Windows). R6: the refusal for a live holder names the lock file and says to delete it if that run is gone (pid reuse). R7: `classify` and `BackendWatch` accept `None` as the profile (unknown). R8: Handoff base corrected to T-001. Run: `python3 -m unittest tests.test_backend tests.test_rules tests.test_lock tests.test_journal`: 63 tests OK; `tests.test_lock` 15 times in a row stable. Gate not run (verifier).

- 2026-12-16 Step 3 merged (lead (Sonnet 5.5), autopilot): 3a reviewed once and merged (22be6df); 3c bounced twice (Bearer token leaks, unredacted HTTP line, fail-open capture, bracketed headers) and merged on the third review (b5fb820); 3b bounced once (lock takeover race, `--yes` stuck consent) and merged on the second (ef6bf23). Gate on `T-001` after each merge, no --reuse: GREEN; suite 113 tests OK. Planner split step 3 into 3a/3b/3c. Review follow-ups are listed in the Handoff for step 3d.

## Handoff (READ FIRST if resuming)
- Current Step: step 3 is done and merged into `T-001` (3a `22be6df`, 3c `b5fb820`, 3b `ef6bf23`; gate GREEN without --reuse, 113 tests). `T-001` is a local branch cut from `main`; merging it into `main` and pushing need the product owner's yes.
- What's done: spec closed (draft 5); design done; device round 1 done; steps 2 and 3 built, reviewed (3c: 3 rounds, 3b: 2 rounds) and merged. Modules: `strata/{cli,adb,journal,errors,device,capabilities,backend,rules,lock,redact,captures}.py`.
- What's unfinished (exact): 3d (the follow-up list below), 4 (screens), 5 (needs 3 and 4), 6, 7. 4 and 6 depend only on step 2 and share no files: they can run in parallel, one planner at a time writes their Contracts.
- What was tried and failed: nothing open.
- Next command: `python3 -m unittest discover -s tests -t .`
- API for later steps: `redact.evidence_line(line, app_pids, package, patterns, extra_patterns)` returns the storable text or None; `redact.DEFAULT_HTTP_PATTERNS` is the default for profile key `http_patterns`. `rules.ensure_consent(...)`: `--yes` covers one run and records nothing. `lock` takes a dead lock over under `<serial>.lock.take`.
- Review follow-ups for step 3d (none blocks; each was found in review and deliberately not done in its step):
  - 3a: emulator detection also by `ro.boot.qemu=1` and `ro.hardware` ranchu/goldfish (API 31+ emulators over TCP are classed as phones); `dark_mode` min API 29 is an unconfirmed assumption (T-003 must confirm it and replace `tests/fixtures/device/written/`); test for a missing `ro.build.version.sdk`; refuse a profile `launcher_activity` of another package or LeakCanary; `--package` outside the profile candidates; `min_api` default and a weak assertion in `tests/test_device.py:102`.
  - 3c: HTTP tags from the profile, not hard-coded (R5); keep ANR `Reason:` and native-crash tombstone follow-up lines (R8, for step 6); compile profile patterns at profile load and refuse a bad one there (R9, step 4); escaped JSON keys, `secret_key`/`privateKey`/`pwd`/`pass`, quoted values with spaces, `cookies:`, `Digest` credentials, `[ "Basic x" ]` with a space, `user:p@ss@host`; tighten an existing `strata-runs/` to 0700; a whitespace-only activity counts as unknown; JWT pattern bound.
  - 3b: when `os.link` is unsupported, the takeover falls back to `os.replace` (can overwrite a fresh lock; use the `O_EXCL` path); Windows `OpenProcess` needs `use_last_error=True`, `restype`/`argtypes` and `get_last_error`, plus a named manual check on Windows; an empty lock file left by a crash in the fallback needs a way out in the message; full paths in lock messages; `FileNotFoundError` in `_read` becomes a refusal; consent keys merge as a union; `strata`-user wording for `--yes`; `IndexError` on a profile pattern with no `url` group (check at profile load); tests' temp folders removed.
- Next command: `python3 -m unittest discover -s tests -t .`


