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

### Steps 3d, 3e, 4 and 6 (review follow-ups, device interface, screens, detectors and evidence)

Planner (Opus), 2026-12-16. Base branch `T-001` for every step; gate `sh scripts/agent/gate.sh T-001` (the verifier runs it, not the builder). No migrations in this project, so no version is reserved. Python 3.9, standard library, `unittest`; every new test is seen failing for the right reason before its code exists (the one exception is named). No step edits `tests/fakes.py` or `strata/adb.py` except 3e. No count of tests is pinned anywhere; no existing test needs a count update.

**Order (who waits for whom).** Each wave's steps share no file.
- Wave 1, all parallel: **3d-1**, **3d-2**, **3e**, **4a**, **6b**.
- Wave 2: **4b** after 3e (uses `FakeDevice.emu`); **6a** after 3d-1 (`evidence_line(http_tags=)`) and 3e (`stream`). 4b and 6a in parallel.
- Wave 3, parallel: **4c** after 4a (both edit `strata/cli.py`, `tests/test_cli.py`, `profiles/myetisalat/profile.json`); **6c** after 6a (imports `Detection`, `Keeper`); **6d** after 6a (imports `Detection`).
- **4d** (Codesoul as a source) waits for the owner's decision D1 (end of this section), then runs after 4c.
- 3d goes in wave 1, not alone: it edits only step-2/3 modules, which 4 and 6 import but never edit; the two things later steps use from it are named in Shared names, and 6a waits for them. Step 5 needs 3d, 3e, 4a, 4b; step 7 needs 4c, 6c, 6d.

| Step | Creates | Edits |
|---|---|---|
| 3d-1 | — | `strata/redact.py`, `strata/captures.py`, `tests/test_redact.py`, `tests/test_captures.py` |
| 3d-2 | — | `strata/device.py`, `strata/capabilities.py`, `strata/lock.py`, `strata/rules.py`, `tests/test_device.py`, `tests/test_capabilities.py`, `tests/test_lock.py`, `tests/test_rules.py`, `tests/test_journal.py` |
| 3e | `tests/test_fakes.py` | `strata/adb.py`, `tests/fakes.py`, `tests/test_adb.py` |
| 4a | `strata/profile.py`, `profiles/myetisalat/profile.json`, `tests/test_profile.py`, `tests/fixtures/profiles/sample/{profile.json,catalogue.json}` | `strata/cli.py`, `tests/test_cli.py` |
| 4b | `strata/screens.py`, `strata/ready.py`, `tests/test_screens.py`, `tests/test_ready.py`, `tests/fixtures/device/written/screens/` | — |
| 4c | `strata/build_profile.py`, `tests/test_build_profile.py`, `tests/fixtures/source/` | `strata/cli.py`, `tests/test_cli.py`, `profiles/myetisalat/profile.json` |
| 4d | `strata/codesoul.py`, `profiles/myetisalat/codesoul.rules.yaml`, `tests/test_codesoul.py`, `tests/fixtures/codesoul/` | `strata/build_profile.py` |
| 6a | `strata/detectors.py`, `strata/logstream.py`, `tests/test_detectors.py`, `tests/test_logstream.py`, `tests/fixtures/device/written/detectors/` | — |
| 6b | `strata/measure.py`, `tests/test_measure.py`, `tests/fixtures/device/written/measure/` | — |
| 6c | `strata/evidence.py`, `strata/findings.py`, `strata/manifest.py`, `tests/test_evidence.py`, `tests/test_findings.py`, `tests/test_manifest.py` | `docs/schema.md` (manifest section only) |
| 6d | `strata/http.py`, `tests/test_http.py` | — |

**Shared names (added to step 3's; later steps rely on them; a change goes here first).**
- Profile folder `profiles/<name>/`: `profile.json`, `catalogue.json` (reviewed), `catalogue.proposed.json` (written by `strata profile build`, never read by a run), `codesoul.rules.yaml` (4d). Spec NFR-10's `profiles/myetisalat.json` becomes this folder; the lead updates that spec line.
- Profile keys beyond step 3's: `name`; `http_tags` (list, default `list(redact.HTTP_TAGS)`); `http_patterns.failed` (optional regex with group `error`; default `http.DEFAULT_FAILED = r"^<-- HTTP FAILED: (?P<error>.+)$"`); `login_activities` (list); `blocked_screens` (list); `app_frame_prefixes` (list); `open` = `{"entry_activity": class name, "deeplink_template": "...{id}..."}`; `snapshot` (emulator snapshot name or null); `hot_battery_c` (default 40); `codesoul` = `{"rules": file name in the profile folder, "branch": name}`; `source` = `{"registry_file", "registry_pattern" (groups id, cls, optional name, extras), "endpoint_pattern" (groups method, path), "blocked_words": {"en": [], "ar": []}, "no_capture_words": []}`. `load_profile` returns a plain `dict` with defaults filled; patterns stay strings (compiled at load only to check them).
- Catalogue entry (docs/schema.md `catalogue.json`): `id`, `name`, `open{kind, url?, activity?, extras?}` (`kind`: `app`|`deeplink`|`activity`), `expectedActivity`, `confirm` (`activity`|`marker`|`unconfirmed`), `keywords[]`, `marker{ids[], texts[]}`, `gatedBy[{flag, default}]`, `blocked{ids[], texts[]}`, `noCapture`, `source` (`codesoul`|`source-files`|`person`), `evidence` (`file:line`).
- `redact.evidence_line(line, app_pids, package, patterns, extra_patterns=(), http_tags=HTTP_TAGS)` (3d-1).
- Device interface (3e): `Adb.exec_out(command, timeout=30) -> bytes`; `Adb.emu(command, timeout=30) -> str` (argv `adb -s <serial> emu <command split on spaces>`); `Adb.stream(command) -> LineStream` with `lines()` (UTF-8 text lines, errors replaced; after `stop()` it ends cleanly, never `ValueError`; a read already waiting when `stop()` is called ends when that read returns, and its line is dropped), `alive()` (false only at real end of output or after `stop()`; a reader drains `lines()` before it trusts `alive()`), `reason()` (None while running, after a clean exit with empty stderr, or after `stop()` unless the process had already exited by itself; else "adb exited with code N: <last 500 chars of stderr>"; stderr is drained by a small daemon thread into a bounded buffer, so a chatty command cannot block the stream), `stop()` (terminate, then kill; never closes a pipe a read is waiting on, so it returns in bounded time, about 11 s at most, even when another process still holds the pipes; the reader that is waiting closes its pipe when its read returns); `Adb(..., popen=subprocess.Popen)`. `FakeDevice(..., binary=None, emu_answers=None, streams=None)`: `exec_out` answers from `binary` (default `b""`), `emu` from `emu_answers` (default `"OK"`), `stream` pops the next list of lines from `streams` (empty when none), its `alive()` turns false once its lines are read, and its `reason()` pops from `reasons=[...]` (None when empty); every call goes into `log` as `exec-out <cmd>`, `emu <cmd>`, `stream <cmd>`; `shell` is unchanged.
- `ready.after_logout(device, profile, start_app, emulator)` (4b): `start_app` is an `AppFacts` with `package`, `version_code` and `last_update_time`; `device.read_app` fills `last_update_time` from the same `dumpsys package` text at run start (step 5a). The build check fails closed: when either side's `lastUpdateTime` or `versionCode` is unknown, or the snapshot answer does not start with `OK`, or a device call times out, the outcome is `interrupted` with a reason. After a `continue`, the engine calls `keep_screen_on` again (step 5f; a snapshot load undoes settings the journal still holds).
- `strata/detectors.py` (6a): `@dataclass Detection(kind, signature, frame, stack, time, pid, detail, approximate=False)`; `kind` from docs/schema.md findings (`crash`, `native-crash`, `anr`, `process-death`, `leak`, `strictmode`, `http-error`, `http-loop`, `input-escaped`); `stack` is a list of message texts, not yet redacted; `time` the device time text of the first line (`MM-DD HH:MM:SS.mmm`).
- Signatures (FR-F1): crash `<exception type>|<first app frame without line number>` (the root `Caused by:` type when there is one; the first frame starting with an `app_frame_prefixes` entry, else the first frame); native `<signal name>|<first frame in a library under the package's path, else frame #00, without pc>`; ANR `<component>|<Reason text with digits and parenthesised times removed>`; leak LeakCanary's `Signature:` value; HTTP error `<METHOD> <endpoint> <status or "failed">`; HTTP loop `<METHOD> <endpoint>`; process death `process-death|<activity in front>`; StrictMode `<violation class>|<first app frame>`; input escaped `input-escaped|<setting>`.
- Replay command (6c writes it, step 7 parses it): `strata replay <F-NNNN|tN> --run <runId> [--until-first]`. Replay classes `same-input`, `same-input-env`, `best-effort`.
- Not in these steps: sending a replay and the `replay` command (steps 5 and 7); calling the lock, logout and measurement functions from the run loop (step 5); `doctor` (step 7).

**Where each review follow-up went.** 3a: emulator by `ro.boot.qemu`/`ro.hardware`, missing SDK test, profile launcher of another package or LeakCanary, `--package` outside the candidates, `min_api` default, weak assertion → 3d-2; `dark_mode` min API → manual check T3-2. 3c: R5 HTTP tags → parameter in 3d-1, profile value in 4a; R8 ANR `Reason:` and tombstone lines → 6a; R9 compile at load → 4a; escaped JSON keys, more key names, quoted values with spaces, `cookies:`, `Digest`, `[ "Basic x" ]`, `user:p@ss@host`, tighten `strata-runs/`, whitespace activity, JWT bound → 3d-1. 3b: `os.link` fallback, Windows `OpenProcess` set-up, empty-file way out, full paths, `FileNotFoundError` in `_read`, consent union, `--yes` wording, test temp folders → 3d-2; the real Windows call → manual check T3-1; `IndexError` on a pattern with no `url` group → 4a (refused at load). Written fixtures replaced by recorded ones → manual check T3-3.

**Manual checks for T-003 (need a device or Windows; not tests).**
- T3-1 Windows: `python -m unittest tests.test_lock`, then a real `DeviceLock` held by a live process is refused and one held by an ended process is taken over.
- T3-2 Emulators API 26, 28, 29: `cmd uimode night yes` takes effect (read back with `cmd uimode night`); set `dark_mode` `min_api` to the lowest that works.
- T3-3 Record `getprop`, `wm`, `dumpsys battery`, `pm list`, `dumpsys package`, launcher query, `dumpsys window` (keyguard), `dumpsys activity activities`, a `uiautomator dump`, a Java crash, a native crash, an ANR, a StrictMode line and a LeakCanary leak; replace every file under `tests/fixtures/device/written/` and rerun the suite.
- T3-4 `strata profile build myetisalat --repo <MyEtisalat checkout>` gives 315 screens plus `app` (324 entries before case-insensitive duplicates); the repo's `git status` is unchanged after it.
- T3-5 A deeplink screen confirmed by activity, one by marker (`AdminTool.CardList` on Home) and one left "opened, not confirmed" on the Xiaomi.
- T3-6 Lock the phone mid-run: the test ends aborted "screen locked", the run waits and goes on after unlock; `screen_off_timeout` is back after the run.
- T3-7 Emulator: logged out mid-run with a snapshot named in the profile loads it and carries on; with a snapshot of an older build the run ends interrupted.
- T3-8 A `FLAG_SECURE` screen (`SubscribeUsingNewCardActivity`) gives a flat black raw screenshot recorded as "screenshot blocked" (item 20).

#### Step 3d-1: text and capture follow-ups (3c reviews)

`tests/test_redact.py` (FR-S7)
- `test_escaped_json_keys_are_redacted` — `{\"token\":\"abc123\"}` inside a logged string: the value is gone.
- `test_more_secret_key_names_are_redacted` — values after `secret_key=`, `privateKey:`, `pwd=`, `pass=` are replaced; `passenger=x` and `compass=y` are left alone.
- `test_quoted_value_with_spaces_is_redacted_whole` — `password: "my long pass"`: no word of the value remains.
- `test_cookies_header_is_redacted` — `cookies: a=1; b=2` to the end of the line.
- `test_digest_credentials_are_redacted` — `Authorization: Digest username="u1", realm="r", nonce="n1", response="ab12"`: none of `u1`, `n1`, `ab12` remains.
- `test_bracketed_basic_with_a_space_is_redacted` — `[ "Basic dXNl..." ]` (built by concatenation).
- `test_user_info_with_at_sign_in_password_is_stripped` — `https://user:p@ss@host.example.test/a`: host is `host.example.test`; the formatted line holds neither `user` nor `ss@`.
- `test_jwt_is_replaced_whole_and_only_as_a_token` — a JWT after `=`, `:` or a quote is replaced including `-`/`_` in its signature; a word that only contains `eyJ` in its middle is left alone.
- `test_http_tags_come_from_the_caller` (R5) — `evidence_line(..., http_tags=("myhttp",))` drops a header line from tag `MyHttp`; with the default tags the same line is kept (redacted); the default stays `HTTP_TAGS`.

`tests/test_captures.py` (FR-S12, FR-S13)
- `test_whitespace_only_activity_counts_as_unknown` — `may_take("  ", None)` is false when `no_capture_screens` is non-empty.
- `test_existing_runs_folder_is_tightened_to_owner_only` — `make_private_folder(path, root=runs)`: an existing `runs` folder at 0o755 owned by the user becomes 0o700; folders above `root` are untouched (`skipUnless(os.name == "posix")`).

Own run: `python3 -m unittest tests.test_redact tests.test_captures -v`.

#### Step 3d-2: device, lock and consent follow-ups (3a and 3b reviews)

`tests/test_device.py` (FR-D3, FR-D4)
- `test_emulator_is_recognised_by_boot_qemu_and_hardware` — serial `192.168.1.5:5555` with `ro.boot.qemu=1`, or `ro.hardware` `ranchu` or `goldfish`: emulator and network adb; the Xiaomi stays a USB phone.
- `test_missing_sdk_level_is_refused` — getprop without `ro.build.version.sdk`: `Refused` naming the serial and "API level". This pins existing behaviour, so it passes at once; say so in the Log.
- `test_profile_launcher_of_another_package_or_leakcanary_is_refused` — `find_launcher(dev, "com.etisalat", "com.other/.Main")` and `"com.etisalat/leakcanary.internal.activity.LeakLauncherActivity"`: `Refused` naming the activity and why.
- `test_package_flag_outside_the_profile_is_refused` — `choose_package(dev, ["com.etisalat"], chosen="com.other")` with `com.other` installed: `Refused` naming the profile's packages.
- Change `test_both_packages_installed_need_package_flag` (weak: `com.etisalat` is a substring of `com.etisalat_testing`): assert `com.etisalat` as a whole name, for example `re.search(r"\bcom\.etisalat\b(?!_)", message)`.

`tests/test_capabilities.py` (FR-D5)
- `test_stressor_without_min_api_needs_api_26` — `{"name": "x"}` on facts with `api=25` is skipped with a reason naming 26.

`tests/test_lock.py` (FR-D7)
- `test_takeover_without_hard_links_never_overwrites_a_fresh_lock` — `os.link` patched to raise `OSError`; the dead lock vanishes and another run's fresh lock appears before the taker writes: `Refused` naming the new run id; the fresh lock's content is unchanged (the fallback uses `O_EXCL`, never `os.replace`).
- `test_windows_kernel32_is_set_up_for_last_error` — `windows_pid_alive(pid, ctypes_module)` with a fake module: `WinDLL("kernel32", use_last_error=True)`, `OpenProcess.restype` and `.argtypes` and `CloseHandle.argtypes` set, and the error read through `ctypes_module.get_last_error`; `pid_alive` on `nt` calls it.
- `test_empty_lock_file_message_says_how_to_get_out` — names the lock file's full path and says to delete it if no run is starting.
- `test_lock_messages_name_the_full_path` — the live-holder refusal holds `str(lock.path)` (absolute).
- `test_lock_that_vanishes_while_being_read_is_refused` — `_create` fails and the file is gone on both reads: `Refused` saying to try again; no `FileNotFoundError` escapes `acquire`.

`tests/test_rules.py` (FR-S14, FR-C5)
- `test_consent_keys_are_merged_not_replaced` — record `["a"]`, then `["b"]`: `consent_needed(..., ["a", "b"])` is false.
- `test_yes_refusal_speaks_to_the_person_running_strata` — names `--yes`; does not contain "product owner".

Temp folders: `tests/test_journal.py`, `tests/test_lock.py`, `tests/test_rules.py` use `tempfile.TemporaryDirectory()` with `self.addCleanup(tmp.cleanup)`; no new test (reviewer check: `grep -n mkdtemp tests/` prints nothing).

Own run: `python3 -m unittest tests.test_device tests.test_capabilities tests.test_lock tests.test_rules tests.test_journal -v`.

#### Step 3e: device interface additions for steps 4 and 6

API as in Shared names. `tests/test_adb.py` (NFR-4, NFR-5)
- `test_exec_out_returns_raw_bytes` (FR-E1) — argv `[adb, -s, serial, exec-out, "screencap"]`, bytes unchanged.
- `test_exec_out_timeout_becomes_device_timeout`.
- `test_emu_sends_a_console_command` (FR-SC8) — `emu("avd snapshot load clean")` runs `[adb, -s, emulator-5554, emu, avd, snapshot, load, clean]`.
- `test_stream_yields_utf8_lines_and_says_when_it_ended` — a fake `popen` whose stdout gives bytes with Arabic text; `lines()` gives `str` lines; `alive()` false after EOF; `stop()` terminates the process.

`tests/test_fakes.py`
- `test_fake_device_answers_bytes_emulator_commands_and_streams` — `binary`, `emu_answers`, `streams` (popped in order, `alive()` false when read), each call logged with its prefix; `shell` answers and settings as before.

Own run: `python3 -m unittest tests.test_adb tests.test_fakes tests.test_journal -v`.

#### Step 4a: profile file and loader, `strata screens` (FR-SC1, FR-SC6, NFR-10)

API: `strata/profile.py`: `load_profile(name_or_path) -> dict` (a name is looked up in `profiles/` beside the `strata` package; a path is used as is), `load_catalogue(profile) -> list`, `search(screens, text) -> list` (id, name, keywords; case-insensitive; Arabic). Every problem raises `Refused` (exit 2) naming the file and the key. `profiles/myetisalat/profile.json`, exact values: `packages` `["com.etisalat", "com.etisalat_testing"]`; `hosts.production` `["mab.etisalat.com.eg"]`, `hosts.test` `["stg.etisalat.eg"]`, `hosts.neutral` `["api.twistmena.com"]`; `open.entry_activity` `com.etisalat.view.splash.SplashActivity`; `open.deeplink_template` `https://app.eand.com.eg/?appScreen={id}`; `app_frame_prefixes` `["com.etisalat."]`; `no_capture_screens` `["SubscribeUsingNewCardActivity", "CashRoutingFlutterActivity"]`; `login_activities` `[]` (open item below); `codesoul` `{"rules": "codesoul.rules.yaml", "branch": "Production"}`; `snapshot` null; no `source` key (4c adds it). Unlisted hosts fail closed already (unknown = production rules).

`tests/test_profile.py`
- `test_profile_loads_with_defaults` — the sample without `http_patterns`/`http_tags` gets `redact.DEFAULT_HTTP_PATTERNS` and `list(redact.HTTP_TAGS)`.
- `test_bad_regex_is_refused_at_load` (R9) — `redact_patterns: ["(unclosed"]`: the message names the file, `redact_patterns[0]` and the `re.error` text.
- `test_http_pattern_without_its_groups_is_refused` (R9, 3b `IndexError`) — request without `url` or `method`, response without `url` or `status`: refused naming `http_patterns.request`/`.response` and the group.
- `test_failed_pattern_needs_an_error_group` (FR-DT7).
- `test_http_tags_come_from_the_profile` (R5) — `["MyHttp"]` is kept; an empty list is refused.
- `test_unknown_key_is_refused_with_the_closest_known_key` (fail closed: a misspelt `no_capure_screens` would turn a safety list off silently) — uses `difflib`.
- `test_required_keys_are_checked` — missing `packages` or `hosts` refused.
- `test_launcher_activity_must_belong_to_the_profile_and_not_be_leakcanary` (FR-D3).
- `test_catalogue_entries_are_checked` (FR-SC1) — a case-insensitive duplicate id, an `open.kind` outside the three, a missing `expectedActivity` on a non-`app` screen: refused naming the entry.
- `test_myetisalat_profile_is_valid` (NFR-10) — the shipped file loads with the values above.
- `test_profile_by_name_or_path` — an unknown name is refused listing the available names.

`tests/test_cli.py` (FR-SC6, FR-R8)
- `test_screens_lists_and_searches_the_catalogue` — `python3 -m strata screens usage --profile tests/fixtures/profiles/sample`: exit 0, `MyUsage` listed, others not; an Arabic keyword finds it too.
- `test_screens_json_output` — `--json` prints `{"schema": "strata/1", "screens": [...]}`.
- `test_screens_with_a_bad_or_missing_catalogue_exits_2` — the message says how to build one (`strata profile build`).

Own run: `python3 -m unittest tests.test_profile tests.test_cli -v`.

#### Step 4b: open, confirm, why not; locked screen and logged out (FR-SC3 to SC5, SC7, SC8, SC11, FR-D9)

Commands (the fake keys on these exact strings; written fixtures in `tests/fixtures/device/written/screens/` with a README saying they are written, not recorded, and T-003 replaces them): open deeplink `am start -W -n <package>/<entry_activity> -a android.intent.action.VIEW -d '<url>'`; open activity `am start -W -n <package>/<activity>` plus `--es <key> <value>` per string extra in catalogue order; open `app` `AppFacts.launch_command`; front activity `dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity:'`; lock state `dumpsys window | grep -E 'mKeyguardShowing|isKeyguardShowing'`; UI dump through the journal: key `file:/data/local/tmp/strata-ui.xml`, read `ls /data/local/tmp/strata-ui.xml 2>/dev/null`, apply `uiautomator dump /data/local/tmp/strata-ui.xml`, restore `rm -f /data/local/tmp/strata-ui.xml`, then `cat /data/local/tmp/strata-ui.xml`; screen timeout key `settings system screen_off_timeout`, apply `settings put system screen_off_timeout 1800000`, restore `settings put system screen_off_timeout {original}`; snapshot `device.emu("avd snapshot load <name>")`, then `dumpsys package <pkg>` for `versionCode` and `lastUpdateTime`. Clock and sleep are passed in; no real sleeps.

API: `strata/screens.py`: `open_screen(device, entry, package, profile, app, journal, policy, clock, sleep, timeout=10) -> Opened(state, activity, reason, launch_ms)` with `state` `confirmed`|`unconfirmed`|`not-opened`; `top_activity(device)`; `marker_seen(xml, marker)`. `strata/ready.py`: `screen_locked(device)`, `refuse_if_locked(device)`, `wait_for_unlock(device, clock, sleep, limit=60)`, `keep_screen_on(journal)`, `on_login_screen(activity, profile)`, `after_logout(device, profile, start_app, emulator) -> (outcome, reason)` with outcome `continue`|`interrupted`.

`tests/test_screens.py`
- `test_deeplink_is_sent_to_the_entry_activity_by_name` (FR-SC3) — exact command; for `com.etisalat_testing` the component is `com.etisalat_testing/com.etisalat.view.splash.SplashActivity`.
- `test_app_screen_opens_through_the_named_launcher` (FR-SC3, FR-D3).
- `test_screen_is_confirmed_when_the_expected_activity_is_in_front` (FR-SC4) — in front on the second read; `launch_ms` from `TotalTime`.
- `test_shared_activity_screen_without_marker_is_opened_not_confirmed` (FR-SC4) — `unconfirmed`, no UI dump taken.
- `test_marker_confirms_a_screen_inside_one_activity` (FR-SC4) — resource id `AdminTool.CardList` or an Arabic text in the written dump: `confirmed`; the dump went through the journal and the file is gone after `journal.restore()`.
- `test_marker_not_seen_means_not_opened` (FR-SC4, FR-SC5) — reason says the marker was not seen.
- `test_screen_that_does_not_open_ends_with_a_reason_not_a_finding` (FR-SC5) — Home in front after the timeout: `not-opened`, reason names expected and shown activity.
- `test_reason_names_the_flags_that_gate_the_screen` (FR-SC11) — `gatedBy [{"flag": "Data_Advocate_Enable", "default": false}]` gives "`Data_Advocate_Enable` is false by default" beside what the app showed.
- `test_no_ui_dump_while_a_no_capture_screen_is_in_front` (FR-S12, FR-E2) — no dump command sent; `unconfirmed` with "capture withheld".
- `test_waiting_reads_the_device_a_bounded_number_of_times` (NFR-3) — timeout 10 s, interval 1 s: at most 11 front-activity reads.

`tests/test_ready.py`
- `test_locked_screen_is_seen` (FR-D9) — locked and unlocked fixtures.
- `test_unreadable_lock_state_counts_as_locked` (fail closed).
- `test_locked_before_the_run_is_refused_saying_unlock` (FR-D9).
- `test_lock_mid_run_waits_up_to_60_seconds` (FR-D9) — unlocked at 30 s: true; never: false at 60 s.
- `test_screen_timeout_is_raised_through_the_journal` (FR-D9, FR-S4) — entry saved before the put; restore puts the original back.
- `test_login_screen_is_recognised_by_profile_activity_names` (FR-SC7).
- `test_logged_out_with_a_snapshot_loads_it_and_checks_the_build` (FR-SC8) — `emu avd snapshot load clean` logged; same build: `continue`.
- `test_snapshot_with_another_build_interrupts_the_run` (FR-SC8) — the reason says the snapshot holds a different build.
- `test_logged_out_without_a_snapshot_marks_the_rest_not_run` (FR-SC8) — `interrupted`, reason `not run: logged out`.
- `test_snapshot_is_never_loaded_on_a_real_phone` (FR-SC8) — no `emu` call.

Own run: `python3 -m unittest tests.test_screens tests.test_ready tests.test_journal -v`.

#### Step 4c: profile builder from source files, `strata profile build` (FR-SC2, FR-SC10)

The app repo is opened read-only; output goes only to `profiles/<name>/catalogue.proposed.json` (a person reviews it and copies it to `catalogue.json`). Fixtures in `tests/fixtures/source/`: a made-up `DeeplinkRegistry.kt` (5 entries, one a case-insensitive duplicate, two sharing one activity), `values/strings.xml` and `values-ar/strings.xml`, a Retrofit interface. If the lead gives the MyEtisalat checkout path, add the `source` block to `profiles/myetisalat/profile.json` matching the real `DeeplinkRegistry.kt` (read-only); otherwise leave it out and say so in the Log.

`tests/test_build_profile.py`
- `test_screens_come_from_the_registry_with_source_and_evidence` (FR-SC2, SC10) — id, `expectedActivity` from `cls`, extras, name from `searchName`; `source` `source-files`; `evidence` `file:line`.
- `test_case_insensitive_duplicates_are_kept_once` (FR-SC2) — 4 screens plus `app`; the dropped id is in the notes.
- `test_deeplink_url_comes_from_the_profile_template` (FR-SC3).
- `test_screen_in_a_shared_activity_is_marked_unconfirmed` (FR-SC4).
- `test_blocked_texts_come_from_strings_in_english_and_arabic` (FR-SC10).
- `test_no_capture_candidates_are_listed_not_applied` (FR-SC10, FR-S12) — candidates named by `no_capture_words`; the profile's `no_capture_screens` is not changed.
- `test_endpoints_are_listed_for_http_grouping` (FR-SC10) — `@GET("v1/users/{id}")` gives `GET /v1/users/{id}`.
- `test_without_codesoul_markers_and_flags_are_empty_and_the_note_says_so` (FR-SC12, ADR 0005).
- `test_build_never_writes_into_the_app_repo` — the fixture copy's files and mtimes are unchanged.
- `test_build_never_overwrites_the_reviewed_catalogue` (FR-SC10).

`tests/test_cli.py`
- `test_profile_build_writes_a_proposed_catalogue` — `python3 -m strata profile build --profile <temp copy of sample> --repo tests/fixtures/source`: exit 0, prints the file and the counts.

Own run: `python3 -m unittest tests.test_build_profile tests.test_cli tests.test_profile -v`.

#### Step 4d: Codesoul as the first source (FR-SC10, FR-SC12) — waits for D1

Outline only; the Contract is finished once D1 is answered and Codesoul's answers are recorded as fixtures (spec item 24). Tests to come: `test_missing_codesoul_falls_back_to_source_files`, `test_rules_file_from_the_profile_is_passed_with_each_call`, `test_codesoul_runs_outside_the_app_repo_and_writes_nothing_there`, `test_answers_record_the_commit_they_describe`, `test_answer_for_another_branch_is_reported`, `test_markers_flags_strings_and_endpoints_fill_the_catalogue_with_source_codesoul`.

#### Step 6a: detectors and the log stream (FR-DT1 to DT6, DT8, FR-S7 R8)

Written fixtures in `tests/fixtures/device/written/detectors/` (README: written from the documented formats, T-003 replaces them): `crash.txt` (`AndroidRuntime` `FATAL EXCEPTION: main`, `Process: com.etisalat, PID: 31687`, a `Caused by:`), `native-crash.txt` (`DEBUG` lines from a `crash_dump64` pid: `*** *** ***`, `Build fingerprint`, `pid: 31687, tid: 31687, name: ...  >>> com.etisalat <<<`, `signal 11 (SIGSEGV)`, `backtrace:`, `#00 pc ...`), `anr.txt` (`ActivityManager` `ANR in com.etisalat (com.etisalat/.mvvm.presentation.screens.home.MainActivity)`, `PID:`, `Reason: Input dispatching timed out (...)`, `Load:`, CPU lines), `strictmode.txt`, `leakcanary.txt` (LeakCanary 2.x text: `Dumping heap`, `HEAP ANALYSIS RESULT`, `1 APPLICATION LEAKS`, `Signature: <hex>`; 3.0-alpha unverified, item 8). Made-up values only.

API: `LogScanner(package, app_frame_prefixes).feed(line) -> [Detection]`, `.flush()`, `.heap_dumped`; `process_death(old_pids, new_pids, app_in_front, killed_by_stressor, crash_seen, time, activity)`; `escaped(setting, before, after, time)`; `LeakWait(clock, limit_s)`. `strata/logstream.py`: `LogStream(device, start_time)` (command `logcat -v threadtime -T '<time>'` through `device.stream`), `.lines()`, `.gaps`; `Keeper(package, profile)` with `.pids`, `.see_pids(pids)`, `.store(line) -> str or None`.

`tests/test_detectors.py`
- `test_java_crash_gives_type_and_first_app_frame` (FR-DT1, FR-F1).
- `test_crash_with_caused_by_uses_the_root_cause` (FR-F1).
- `test_crash_of_another_package_is_ignored` (FR-DT1).
- `test_crash_without_an_app_frame_uses_the_first_frame` (FR-F1).
- `test_native_crash_from_tombstone_lines` (FR-DT2) — another package's tombstone gives nothing.
- `test_anr_takes_the_component_and_the_reason_line` (FR-DT3, FR-F1) — digits and times removed from the signature.
- `test_process_death_without_a_crash_line` (FR-DT4) — none when a stressor killed it, a crash was seen, or the app was not in front.
- `test_leak_signature_comes_from_leakcanary_and_is_approximate` (FR-DT5).
- `test_heap_dump_is_noise_not_a_finding` (FR-M7).
- `test_end_of_run_waits_for_a_running_leak_analysis_up_to_the_limit` (FR-DT5) — virtual clock.
- `test_strictmode_violation` (FR-DT6).
- `test_input_escaped_detection` (FR-DT8).

`tests/test_logstream.py`
- `test_stream_starts_from_a_device_timestamp` (5.6).
- `test_dead_stream_restarts_from_the_last_line_and_notes_the_gap` (5.6) — no line given twice.
- `test_app_pids_follow_start_proc_lines_and_boundary_reads` (FR-S7).
- `test_anr_reason_and_following_lines_are_kept` (R8) — not for another package's ANR.
- `test_tombstone_lines_are_kept_once_the_header_names_the_package` (R8) — the lines before the header are held and released; another package's are dropped.
- `test_stored_lines_are_redacted_and_http_reduced_with_the_profiles_tags` (FR-S7) — a body line from the profile's HTTP tag is dropped.

Own run: `python3 -m unittest tests.test_detectors tests.test_logstream tests.test_redact -v`.

#### Step 6b: measurements at burst boundaries (FR-M1 to M4, M6, M7, NFR-3)

Recorded fixtures `gfxinfo.txt`, `proc-stat.txt`, `ps-rss.txt`, `meminfo.txt`, `am-start-launch.txt`; written `tests/fixtures/device/written/measure/gfxinfo-api30.txt` (one `Janky frames` line, no legacy) with README. One shell call per boundary: `dumpsys gfxinfo <pkg>; echo ---strata---; cat /proc/<pid>/stat ...; echo ---strata---; ps -A -o PID,RSS,NAME`; test start sends `dumpsys gfxinfo <pkg> reset`. `CLK_TCK` 100 unless the caller passes another. API: `parse_gfxinfo`, `parse_proc_stat`, `parse_ps_rss`, `parse_meminfo_pss`, `parse_launch_ms`, `Meter(device, package)` with `start_test(pids=())` (optional `pids`: the processes whose CPU ticks are read in the same call as the gfxinfo reset, so CPU is per test), `boundary(pids, events)`, `summary()` (schema `metrics`), `context(...)`, `noise(heap_dumped, temp_start_c, temp_end_c, hot_c=40)`.

`tests/test_measure.py`
- `test_gfxinfo_headline_is_the_deadline_janky_figure` (FR-M1) — 10697 total, 30 (0.28%); legacy 9117 kept beside it.
- `test_gfxinfo_before_android_12_has_one_janky_figure` (FR-M1).
- `test_frames_are_summed_over_process_lives_and_percentiles_come_from_the_summed_histogram` (FR-M1).
- `test_slow_frame_causes_are_read` (FR-M1).
- `test_frame_counters_are_reset_at_test_start` (FR-M1).
- `test_cpu_is_summed_over_process_lives_and_marked_at_least_when_a_process_died` (FR-M2) — 8609 + 2269 ticks = 108.78 s; per 1,000 events.
- `test_rss_peak_and_trend_from_ps` (FR-M3).
- `test_total_pss_from_meminfo` (FR-M3).
- `test_start_time_from_am_start` (FR-M4) — "Activity not started" gives None with a note.
- `test_unreadable_figure_is_none_with_a_note_never_zero` (schema `metrics`).
- `test_one_device_call_per_boundary` (NFR-3).
- `test_nothing_is_read_between_boundaries` (AGENTS: never polled) — `summary()` alone makes no device call and starts no thread.
- `test_context_says_numbers_compare_only_on_the_same_device_and_build` (FR-M6).
- `test_noise_flag_for_heap_dump_or_hot_device` (FR-M7).

Own run: `python3 -m unittest tests.test_measure -v`.

#### Step 6c: evidence, findings, manifest (FR-E1 to E3, FR-F1 to F3, F6, FR-S12, FR-K5)

Raw `screencap` (12-byte header width, height, format; 16 bytes with a colour-space field on newer Android) through `device.exec_out("screencap")`; PNG written with `zlib`/`struct` only when kept. Run folder layout: `strata-runs/<folder>/tests/<tN>/manifest.json`, `.../evidence/<F-NNNN>.png`. The UI dump is a callable passed in (4b's journaled dump, wired by step 5). Update docs/schema.md "Not settled yet" with the manifest shape below.

Manifest keys (FR-F6): `schema`, `strata`, `app{package, versionName, versionCode, buildType, installTime}`, `backend{class, evidence}`, `device{model, android, widthPx, heightPx, density, rotation, fontScale, darkMode, language, navigation}`, `start{cold, snapshot, loggedIn, screen{id, confirmed}}`, `recipe` (full dict), `seed`, `bursts[{n, seed, eventsFile, injected}]`, `stressors[{order, burst, name, values, effect}]`, `recoveries[{burst, detail}]`, `ended{state, reason}`.

`tests/test_evidence.py`
- `test_screenshot_is_taken_raw_with_exec_out` (FR-E1) — never `screencap -p`.
- `test_only_the_last_two_screenshots_are_held` (FR-E1).
- `test_finding_evidence_is_the_last_screenshot_before_it` (FR-E1).
- `test_passing_test_leaves_no_capture_on_disk` (FR-S12 a, DoD).
- `test_black_screenshot_is_recorded_as_blocked` (FR-E3) — no image written.
- `test_no_capture_screen_gives_withheld_and_captures_off_gives_off` (FR-S12 b, c).
- `test_ui_dump_only_after_a_finding` (FR-E2) — never at a boundary.
- `test_log_window_is_30_seconds_before_to_5_after` (FR-E1).
- `test_stored_evidence_holds_no_http_header_or_body` (FR-S7, DoD).

`tests/test_findings.py`
- `test_findings_are_grouped_by_kind_and_signature` (FR-F1).
- `test_finding_has_every_schema_field` (FR-F2).
- `test_first_position_is_test_burst_event_and_a_leak_is_approximate` (FR-F2, FR-DT5).
- `test_finding_ids_are_sequential` — `F-0001`, `F-0002`.
- `test_stacks_are_redacted_when_stored` (FR-S7).
- `test_replay_command_names_the_finding_and_the_run` (FR-F3).
- `test_replay_class_and_what_differs` (FR-F3) — lists changed: `best-effort`; same lists and environment: `same-input-env`; same lists, other build or device: `same-input` with `differs`.

`tests/test_manifest.py`
- `test_manifest_holds_every_fr_f6_field` (FR-F6).
- `test_manifest_keeps_the_full_recipe_not_its_name` (FR-F6).
- `test_manifest_is_written_after_every_burst_atomically` (FR-K5).
- `test_manifest_round_trips_for_replay` (FR-F3) — event-list files and stressor order read back.
- `test_manifest_is_in_a_private_run_folder` (FR-S13, POSIX only).

Own run: `python3 -m unittest tests.test_evidence tests.test_findings tests.test_manifest -v`.

#### Step 6d: HTTP errors, loops and network figures (FR-DT7, FR-M5)

API `strata/http.py`: `DEFAULT_FAILED`, `endpoint(method, path)`, `HttpTracker(patterns, loop_count=8, loop_seconds=10)` with `feed(line) -> [Detection]` and `stats()` (schema `metrics.http`). Fixture: recorded `http-lines-cold-start.txt`; other lines inline with `api.staging.example.test`.

`tests/test_http.py`
- `test_endpoint_is_method_and_path_with_ids_replaced` — numbers, long hex, UUIDs become `{id}`; query values dropped.
- `test_recorded_cold_start_gives_requests_and_latency` (FR-M5) — 9 requests, 9 durations, p50 and p90.
- `test_4xx_and_5xx_are_errors_per_endpoint` (FR-DT7).
- `test_failed_call_is_paired_with_the_request_on_the_same_thread` (FR-DT7, spec 8.1).
- `test_same_endpoint_more_than_8_times_in_10_seconds_is_a_loop` (FR-DT7) — 9 in 10 s: one loop; 8: none.
- `test_lines_belong_to_a_test_by_device_time` (FR-DT7).
- `test_latency_not_available_without_durations` (FR-M5).
- `test_profile_patterns_are_used` (FR-DT7).

Own run: `python3 -m unittest tests.test_http -v`.

#### Gate and Definition of Done (each of 3d-1, 3d-2, 3e, 4a, 4b, 4c, 6a, 6b, 6c, 6d)
- Gate (verifier): `sh scripts/agent/gate.sh T-001`; receipt `build/agent-receipt.md` GREEN.
- [ ] Every named test written first and seen failing for the right reason (3d-2's `test_missing_sdk_level_is_refused` excepted, logged); the Log names the failure.
- [ ] The step's tests and all earlier tests (113 plus merged steps) green.
- [ ] Standard library only; Python 3.9 syntax; only the files in the table above changed.
- [ ] Every device change goes through the journal (4b: UI dump file, screen timeout); nothing is read from the device during a burst (6b).
- [ ] No real secret-shaped strings in tests (build them by concatenation); no file written into the app repo (4c).
- [ ] Log line with who, model, test count; Handoff updated; manual checks T3-1 to T3-8 copied into `tasks/T-003-*.md` by the lead.

#### Builder brief (one per step; fill in the step)
1. Task `tasks/T-001-strata-p1.md`, step <id>; base `T-001`; no migration.
2. Read "Shared names" and your step only; change only the files in your row of the table.
3. Write the named tests first, run your own run command, see them fail, then write the code.
4. Command strings, keys, signatures and the replay format are fixed here; do not rename them.
5. Written fixtures go in your own `written/<area>/` folder with a README line; made-up values only.
6. Virtual clock and fake device only: no real sleeps, no device, no network, no write outside temp folders.
7. Python 3.9, standard library, `unittest`.
8. Do not run `gate.sh` or the whole suite; the verifier does.
9. Commit on your step branch; report DONE, CHECKPOINT or BLOCKED.

#### Open: for the product owner, and data gaps
- **D1 (owner: Codesoul is the owner's tool).** FR-SC12 says Strata reads Codesoul's JSON answers with Strata's own rules passed per call. Codesoul 0.2.0's query commands (`deeplink`, `flags`, `strings`, `endpoints`) take `--rules` but print text, with no JSON option; `codesoul mcp` speaks JSON but takes no `--rules`; `codesoul ui` serves JSON with `--rules` but is a server. Options: (a) add `--json` to Codesoul's query commands: smallest and sturdiest for Strata, work in Codesoul; (b) Strata starts `codesoul ui --rules <file> --port 0` per build and reads its JSON on 127.0.0.1: no Codesoul change, but a server per build, and its port and token must be read from its output; (c) parse the text output: no Codesoul change, breaks on any wording change and contradicts FR-SC12. Planner's lean: (a). Step 4d waits on it; nothing else does.
- Data gap (not a decision): MyEtisalat's login activity names for `login_activities` and its OTP, card and ID screens for `no_capture_screens`; and the path of a MyEtisalat checkout for 4c's `source` block. The lead fills them in or asks the owner; until then FR-SC7 never fires on MyEtisalat.

### Step 5 (input, stressors, keep going): split into 5a to 5g

Planner (Opus), 2026-12-16. Base `T-001`; gate `sh scripts/agent/gate.sh T-001` (the verifier runs it). No migrations, no version. Python 3.9, standard library, `unittest`; every new test is seen failing for the right reason first. Only `FakeDevice` and merged modules: nothing here imports `strata/detectors.py`, `logstream.py`, `evidence.py`, `findings.py` or `manifest.py`; they plug in later through `hooks` (below). No step edits `strata/adb.py` or `tests/fakes.py`: sequences of answers use `FakeDevice.on(command, action)` to change `answers`, and a device failure is an `on` action that raises. Clock and sleep are passed in; no real sleeps.

**Order.** Wave 1, parallel: **5a**, **5b**, **5c**, **5d**. Wave 2, parallel: **5e** (needs 5a `check_marker`), **5f** (needs 5a `last_update_time`; takes `run_test` as a parameter, so it does not wait for 5g). Wave 3: **5g** (imports 5a to 5f). No two steps share a file.

| Step | Creates | Edits |
|---|---|---|
| 5a | — | `strata/measure.py`, `strata/screens.py`, `strata/ready.py`, `strata/device.py`, `strata/profile.py`, `tests/test_measure.py`, `tests/test_screens.py`, `tests/test_ready.py`, `tests/test_device.py`, `tests/test_profile.py` |
| 5b | `strata/events.py`, `strata/monkey.py`, `tests/test_events.py`, `tests/test_monkey.py`, `tests/fixtures/device/written/input/` | — |
| 5c | `strata/stress_display.py`, `tests/test_stress_display.py`, `tests/fixtures/device/written/stress-display/` | — |
| 5d | `strata/stress_app.py`, `tests/test_stress_app.py`, `tests/fixtures/device/written/stress-app/` | — |
| 5e | `strata/guard.py`, `strata/boundary.py`, `tests/test_guard.py`, `tests/test_boundary.py`, `tests/fixtures/device/written/guard/` | — |
| 5f | `strata/engine.py`, `strata/runlog.py`, `tests/test_engine.py`, `tests/test_runlog.py` | — |
| 5g | `strata/bursts.py`, `tests/test_bursts.py` | — |

**Shared names for step 5 (fixed; a change goes here first).**
- Stressor names are the ones in `capabilities.STRESSORS`: `rotation`, `large_screen`, `dark_mode`, `font_size` (5c); `process_death`, `dont_keep_activities`, `background`, `offline`, `permission_revoke` (5d). docs/schema.md's recipe names (`largescreen`, `darkmode`, ...) are replaced by these; the lead updates schema.md.
- Recipe dict (JSON file keys, camelCase; step 7 ships the built-in files): `name`, `noTap` (only `true` counts as no-tap), `events` (default 1000), `burst` (default 100), `throttleMs` (default 250), `mix` = weights for `tap`, `doubleTap`, `longPress`, `scroll`, `fling`, `pinch`, `back`, `text` (missing = 0; all zero = `scroll` 90, `back` 10), `stressors` = `{name: chance 0..1}` (listed order kept), `stressorOrder` (`random` default, `each` for `sweep`), `stay` (`stay`|`roam`; default `roam` for an `app` screen, else `stay`), `markerEvery` (default 10), `maxMinutes` (per test, optional), `capturesEveryBurst`. For `rules.allowed` the engine passes `{"name": recipe["name"], "no_tap": recipe.get("noTap") is True, "test": test}`.
- Test dict (one plan entry): `id` (`t1`), `n`, `screen` (catalogue entry), `recipe` (dict), `seed` (int), `events` (int), optional `maxSeconds` (set by the engine), optional `replay` = `{"bursts": [{"n", "eventsFile"}], "stressors": [{"burst", "name", "values"}], "untilFirst": bool}`.
- A stressor is a dict in `STRESSORS = {name: {...}}` of `stress_display`/`stress_app`: `pick(rng, facts) -> values`, `apply(session, values) -> result`, `undo(session, values)` or None (only `offline` has one), `display` (True for `rotation`, `large_screen`: the safe area is read again), `kills` (True for `process_death`, `permission_revoke`). Result: `{"name", "label" (short text, for example "rotation 90"), "values" (concrete values used, so a replay repeats them), "effect": "applied"|"no-effect"|"failed", "detail", "reopen": bool, "killed": bool}`. `apply` never raises for a device problem: a `DeviceTimeout` or other `Exception` gives `failed` with the error in `detail` (FR-K3). A stressor waits `SETTLE_S = 1.0` (through `session.sleep`) before reading its effect.
- `session` attributes (5f's `engine.Session` dataclass; 5c/5d/5g tests may use `types.SimpleNamespace`): `device`, `journal`, `profile`, `app` (`AppFacts`), `facts` (`DeviceFacts`), `policy` (`CapturePolicy`), `runlog`, `hooks`, `stressors` (dict merged from both modules), `skipped` (set of stressor names `capabilities.skipped` gave), `clock`, `sleep`, `stop` (`() -> 0|1|2`: none, finish the burst, at once), `connected` (`() -> bool`; step 7 wires `adb get-state`).
- `hooks` (every method optional; a missing one is a no-op; 6a/6c/7 fill them later): `test_started(test, folder)`, `boundary(test_id, burst_n) -> [dict]` (a dict with `kind` in the findings kinds is a finding; `{"kind": "backend", "class", "host"}` means the watch saw a production or unlisted host), `test_ended(result)`.
- Test result (5g returns it, 5f records it; schema `tests[]` plus): `id`, `n`, `screen{id, confirmed}`, `recipe{name, noTap}`, `seed`, `events{planned, sent}`, `state` (`passed`|`found`|`aborted`|`error`|`notrun`), `reason`, `findingIds` ([] in step 5), `findings` (hook dicts), `metrics` (`Meter.summary()` or None), `bursts[]` (`n`, `seed`, `events`, `eventsFile` (relative to the test folder, `bursts/b001.mks`), `injected`, `stoppedBy` (Monkey's crash or ANR dict or None), `rssMb`, `stressor` (result dict or None), `findings[]`, `recovery`, `reopened`, `back`, `escaped[]`), `stressors[]` (`order`, `burst`, plus the result dict), `recoveries[]` (`burst`, `detail`), `reopens` (int), `signal` (None|`locked`|`logged-out`|`backend`|`stopped`).
- `runlog` events (docs/schema.md `events.ndjson`, with these additions the lead copies into schema.md): `burst` gains `seed`, `eventsFile`, `injected`; `stressor` gains `values`; `test-ended` gains `reason`; new type `strata-error` (`test`, `detail`).
- Monkey script: header `type= raw events\ncount= 1\nspeed= 1.0\nstart data >>\n`; one line per event: `Tap(x,y)`, `PressAndHold(x,y,800)`, `Drag(x1,y1,x2,y2,steps)`, `PinchZoom(x1a,y1a,x1b,y1b,x2a,y2a,x2b,y2b,steps)`, `DispatchPress(KEYCODE_BACK)`, `DispatchString(text)`; markers `RunCmd(log -t STRATA <test>b<burst>e<event>)`. A double tap is two `Tap` lines (two events). Monkey event cost per line (pinned by the recorded run, 36 injected): `Drag` steps + 2, `DispatchPress` 2, `RunCmd` 1, `UserWait` 1; unverified (T-003 check T5-1): `Tap` 2, `PressAndHold` 3, `PinchZoom` steps + 4, `DispatchString` 1. Device file `/data/local/tmp/strata-burst.mks`, journal key `file:/data/local/tmp/strata-burst.mks`.

**Not in step 5, and where it goes:** the backend class at the cold start and the HTTP watch (step 7 wires `backend.classify`/`BackendWatch` on 6a's stream into `hooks.boundary`); detectors, evidence, findings ids, manifest file (6a, 6c through `hooks` and `runlog` events); stopping a burst the moment a blocked screen opens in the log (FR-S9, second half: after 6a; step 5 checks at boundaries); the lock file, consent, `run`/`replay` commands, `--dry-run`, built-in recipe files (step 7); recognising a pulled cable inside `adb.py` (step 7 or a 3e-3; step 5 asks `session.connected()`); language stressor and tap shield (P2).

**Manual checks for T-003 (device; not tests).** T5-1 Monkey event costs of `Tap`, `PressAndHold`, `PinchZoom`, `DispatchString` (send a list of each, read `Events injected`). T5-2 `// CRASH:` and `// NOT RESPONDING:` output of `monkey -f` with a crash and an ANR injected; replace `written/input/monkey-*.txt`. T5-3 `mCurrentRotation` in `dumpsys window` after a rotation, and the insets after it. T5-4 Each stressor's effect read on an emulator API 26, 29 and the Xiaomi (rotation on a portrait-locked screen is `no-effect`; large screen `applied`). T5-5 The guard's put-back commands (`svc bluetooth`, `cmd connectivity airplane-mode`, `cmd notification set_dnd`) on API 26 and 37. T5-6 Pull the cable mid-burst and plug it back within 60 s: the run goes on; reboot the emulator mid-run: the test ends "device restarted" and the journal is empty after the run.

#### Step 5a: follow-ups 6b R1 to R5, 4b R8 and R11, `last_update_time`, `check_marker`, `alsoActivities` (about 14 tests)

API: `measure.parse_proc_lives(text) -> {pid: (starttime or None, ticks)}` (field 22; `<digits>` or another non-number gives None); `Meter` keys a process by `(pid, starttime)`: a pid whose starttime changed closes the old life (its ticks kept) and sets `atLeast`; the existing fall-below rule stays for a starttime of None. `Meter(device, package)` raises `ValueError` naming the package when it does not match `^[A-Za-z]\w*(\.[A-Za-z]\w*)+$`. `measure.app_pids(device, package) -> list` (one call `ps -A -o PID,RSS,NAME`, keys of `parse_ps_rss`). `Meter.pids` (sorted pids of the package in the last boundary's `ps`, [] before one). `Meter.record_launch_ms(ms)` (None is kept with the same note as `record_launch`). `AppFacts.last_update_time: Optional[str] = None` (last field), set by `read_app` from `lastUpdateTime=` in the text it already reads, stripped exactly as `ready._UPDATED` does. `screens._read_dump`: `rm -f <file>` before `journal.change`, and the `cat` inside `try/finally` with `rm -f` in the `finally`. `screens.check_marker(device, journal, entry, package, policy) -> (seen: bool or None, reason)`: None with "capture withheld" when `entry["noCapture"]` or `policy.may_take` refuses the front activity; otherwise one journaled dump (same `_read_dump`) and `marker_seen`. `ready.after_logout` loads the snapshot with `timeout=120`. Catalogue entry key `alsoActivities` (list of class names, optional, default []) accepted by `profile.load_catalogue`.

`tests/test_measure.py` (FR-M2, NFR-3)
- `test_starttime_is_read_from_field_22` — `stat_line` gains `start=5`; the recorded `proc-stat.txt` (`<digits>`) gives None.
- `test_a_pid_reused_after_the_first_boundary_closes_the_old_life_and_marks_at_least` (6b R1) — pid 7 start 5 at 100 ticks, then pid 7 start 900 at 40 ticks: CPU counts 100 minus start plus 40, `atLeast` true.
- `test_package_name_is_checked_before_it_reaches_a_shell_string` (6b R3) — `"com.x; rm -rf /"` raises `ValueError`.
- `test_app_pids_come_from_one_ps_call` (6b R2) — `pkg` and `pkg:remote` found, `pkg.other` not; one call.
- `test_meter_remembers_the_pids_of_the_last_boundary` (6b R2).
- `test_a_failed_boundary_call_keeps_device_call_failed_in_the_notes` (6b R4) — if it passes at once, say so in the Log.
- `test_no_histogram_note_when_no_frame_was_drawn` (6b R5) — `total == 0`: no `notes["percentiles"]`.
- `test_launch_ms_can_be_recorded_directly` (FR-M4).

`tests/test_device.py` (FR-SC8): `test_read_app_fills_last_update_time` — the written `dumpsys-package-com.etisalat.txt` gives `"2026-12-10 09:41:09"`; `after_logout` with that `AppFacts` and the same text after the snapshot: `continue`.

`tests/test_screens.py` (FR-S12, FR-SC4): `test_a_leftover_dump_file_is_removed_before_the_journal_reads_it` (4b R8) — `ls` answers the file before the first `rm -f`: the journal's original is "" and `journal.restore()` reports nothing. `test_a_dump_whose_cat_times_out_is_still_removed` (4b R8) — `cat` raises `DeviceTimeout`: `rm -f` after it, result not `confirmed`. `test_check_marker_reads_one_dump_or_withholds` (FR-I4, FR-S12). **Update first:** `test_dump_file_is_removed_after_it_is_read_so_an_old_one_cannot_confirm_a_screen` (`tests/test_screens.py:174`) compares with the first `rm -f`, which now comes before the `cat`: compare with the last index of `DUMP_RESTORE`.

`tests/test_ready.py` (FR-SC8): `test_snapshot_load_waits_up_to_120_seconds` (4b R11) — a `FakeDevice` subclass records the `timeout` given to `emu`.

`tests/test_profile.py` (FR-I4): `test_also_activities_is_a_list_of_class_names` — accepted; a non-list is refused naming the entry.

Own run: `python3 -m unittest tests.test_measure tests.test_device tests.test_screens tests.test_ready tests.test_profile -v`.

#### Step 5b: event lists and Monkey's script runner (FR-I1 to I3, I7, S8 a and b, F3; about 23 tests)

API `strata/events.py`: `Area(left, top, right, bottom)` (namedtuple, the safe rectangle in px, inclusive); `AREA_COMMAND = "wm size; echo ---strata---; dumpsys window | grep -E 'mCurrentRotation|InsetsSource.*(statusBars|navigationBars|systemGestures|mandatorySystemGestures)'"`; `parse_area(text, facts) -> (Area, note)`: size = `Override size` else `Physical size` else `facts.size`; swapped when `mCurrentRotation=ROTATION_90|270` (or `=1|3`); each inset frame `[l,t][r,b]` cuts its side by `sideHint` (TOP: top = max bottom; BOTTOM: bottom = min top; LEFT/RIGHT likewise); with no inset line: margins top 8%, bottom 8%, sides 6% and the note "edge zones not readable; fixed margins used" (item 10 fallback); `read_area(device, facts)` (one call); `burst_seed(test_seed, n) = int(sha256(f"{test_seed}:{n}").hexdigest()[:8], 16)`; `make_burst(seed, recipe, area, count, marker) -> str` (`random.Random(seed)`; `count` input lines plus markers before event 1, 1 + markerEvery, ...); `count_events(script) -> int`; `position(script, injected) -> int` (1-based index of the event Monkey was at, by the cost table); `stressor_for(test_seed, n, recipe, available) -> name or None` (n = the burst about to run; burst 1 never; `random`: `random.Random(f"{test_seed}:stress:{n}")`, one `random()` per name in sorted order, the first below its chance wins; `each`: burst n gets the (n-1)th of the recipe's listed names that are in `available`; names not in `available` are never chosen); `values_rng(test_seed, n) = random.Random(f"{test_seed}:values:{n}")`. Shapes: scroll is a vertical `Drag` of at least 40% of the area height with 20 steps; fling a `Drag` of 5 steps and at least 10% of the shorter side; every `Drag` has 5 or more steps; text `DispatchString` of 6 to 12 characters from `[a-z0-9]`. No-tap (`noTap` true): only scrolls at `x = (left + right) // 2` and `DispatchPress(KEYCODE_BACK)`, with the recipe's `scroll`/`back` weights (default 90/10); every other weight is ignored.

API `strata/monkey.py`: `SCRIPT_FILE`, `SCRIPT_KEY`; `put_script(device, journal, text)`: `rm -f <file>`, then `journal.change(SCRIPT_KEY, read="ls <file> 2>/dev/null", apply="cat > <file> <<'STRATA_EOF'\n<text>STRATA_EOF", restore="rm -f <file>")`; `run(device, package, throttle_ms, events, timeout=None) -> MonkeyResult(injected, finished, crash, anr, error, tail)`: command `monkey -p <package> -f <file> --throttle <ms> -v 1`, timeout default `30 + events * (throttle_ms + 100) / 1000` s, then `rm -f <file>`; a `DeviceTimeout` sends `journal.STOP_MONKEY` and gives `error` "Monkey did not finish within N s" (never raises); `parse(output, package)`: `Events injected: N`, `// Monkey finished`, `// CRASH: <proc> (pid N)` with `// Short Msg:` (`crash = {"process", "pid", "shortMsg"}`), `// NOT RESPONDING: <proc> (pid N)` with its next `Reason:` or `ANR in` line (`anr = {"process", "pid", "reason"}`); a crash or ANR of a process outside `<package>` and `<package>:*` is ignored; no `Events injected` line and no crash/ANR gives `error` "Monkey printed something unexpected: <last line>".

Written fixtures `tests/fixtures/device/written/input/` with README (written from Monkey's source, T-003 replaces them, T5-2/T5-3): `monkey-crash.txt`, `monkey-anr.txt`, `monkey-other-app-crash.txt`, `window-rotated.txt`. Recorded: `xiaomi-25080RABDG-api37/insets.txt`, `monkey-script-run.txt`.

`tests/test_events.py`
- `test_burst_seed_is_derived_from_the_test_seed_and_stable` (FR-I1, NFR-6) — pinned value for `(42, 1)`; `n` changes it.
- `test_same_seed_gives_the_same_list_byte_for_byte` (NFR-6, FR-F3).
- `test_list_has_the_script_header_and_the_asked_number_of_events` (FR-I1).
- `test_mix_follows_the_recipe_weights` (FR-I1) — 1000 events, `tap` 50 `scroll` 50: each 40 to 60%; kinds with weight 0 never appear.
- `test_every_touch_stays_inside_the_safe_area` (FR-S8 a) — every coordinate of every line, all kinds on.
- `test_back_presses_are_list_entries_and_home_never_is` (FR-I3).
- `test_no_tap_list_holds_only_long_vertical_scrolls_through_the_middle_and_back` (FR-I7, FR-S3) — with `tap` 100 in the mix too.
- `test_every_drag_has_move_steps_so_it_is_never_a_tap` (spec 8.2).
- `test_typed_text_only_when_the_recipe_asks` (FR-I1) — and never `,`, `(`, `)`.
- `test_markers_are_written_every_n_events` (FR-I2) — `RunCmd(log -t STRATA t3b2e1)`, `...e11`; text matches `^[A-Za-z0-9]+$`.
- `test_position_from_events_injected_uses_monkey_event_costs` (FR-I2) — the recorded probe script (in the test, as in `probe/device_check.py`) with 36 is its last event; with 15 it is inside the second `Drag`.
- `test_safe_area_from_the_recorded_insets` (FR-S8 a) — top edge 191 (mandatory gesture zone).
- `test_rotated_screen_swaps_width_and_height` (FR-S8 a).
- `test_unreadable_insets_fall_back_to_fixed_margins_and_say_so` (item 10).
- `test_stressor_choice_follows_chance_seed_and_device` (FR-ST, FR-D5, NFR-6) — chance 0 never, 1 always, unavailable never, burst 1 none, same seed same choice.
- `test_each_order_applies_the_listed_stressors_in_turn` (FR-I7 `sweep`).

`tests/test_monkey.py`
- `test_script_is_written_through_the_journal_after_removing_a_leftover` (FR-S4, ADR 0004) — log order `rm -f`, `ls`, the heredoc, `ls`; entry key and restore.
- `test_monkey_runs_the_script_with_the_package_guard_and_throttle` (FR-I1, FR-S8 b) — exact command, then `rm -f`.
- `test_recorded_run_gives_events_injected_and_finished` (FR-I1) — 36, finished, no crash, no error.
- `test_crash_and_anr_are_read_from_monkey_output` (FR-I2, FR-K1).
- `test_another_apps_crash_is_ignored` (FR-I1).
- `test_monkey_that_does_not_finish_is_stopped_and_reported` (FR-K3, FR-S4) — `STOP_MONKEY` sent; no exception.
- `test_unexpected_output_is_an_error_never_a_pass` (FR-K3).

Own run: `python3 -m unittest tests.test_events tests.test_monkey -v`.

#### Step 5c: display stressors (FR-ST0, ST1, ST2, ST6, ST7; about 13 tests)

API `strata/stress_display.py`: `CONFIG_COMMAND = "dumpsys window windows | grep -A80 'Window{{.* {package}/' | grep -m6 -E 'mFrame=|Configuration|mAttrs'"`; `parse_config(text) -> {"fontScale", "widthDp", "heightDp", "orientation", "night", "rotation"}` from `mLastReportedConfiguration={...}` (else the first `Configuration={...}`): first number, `w(\d+)dp`, `h(\d+)dp`, `land`|`port`, `night` (a whole word; absent = False when a configuration was found), `mRotation=ROTATION_(\d+)` as degrees; all None when nothing is found. Every change through `session.journal.change`:
- `rotation`: values `{"rotation": 90|180|270}`; keys `settings system accelerometer_rotation` (put 0) and `settings system user_rotation` (put 1, 2 or 3), restore `settings put system <name> {original}`. Effect: `applied` when the app's `rotation` after differs from before, `no-effect` when equal (portrait-locked screen).
- `large_screen`: values `{"density": short side px * 160 // 720}` (from `facts.size_override or facts.size`); key `wm density`, read `wm density`, apply `wm density <d>`, restore `wm density reset` when `facts.density_override` is None, else `wm density <override>`. Effect: `applied` when `widthDp >= 600`, else `no-effect`.
- `dark_mode`: values `{"night": "toggle"}`; key `uimode night`, read `cmd uimode night` (answer `Night mode: <word>`), apply `cmd uimode night yes` unless the word is `yes` (then `no`), restore `cmd uimode night <original word>` (built at apply time). Effect from `night`.
- `font_size`: values `{"fontScale": 1.3|1.5|2.0}`; key `settings system font_scale`. Effect: `applied` when `fontScale` equals the value.
- An unreadable configuration after the change gives `failed` ("could not read the app's configuration"), never `applied`.

Written fixtures `tests/fixtures/device/written/stress-display/` (README; T5-4 replaces them): config dumps portrait/landscape/night/font 1.3. Recorded: `largescreen.txt`, `rotation.txt`.

`tests/test_stress_display.py`
- `test_app_configuration_is_read_from_the_recorded_window_dump` (FR-ST2) — `largescreen.txt`: 1706, 788, `land`, night True, 1.5, 90.
- `test_unreadable_configuration_gives_none_and_a_failed_effect` (FR-ST0).
- `test_rotation_locks_auto_rotate_then_sets_the_rotation_through_the_journal` (FR-ST1, FR-S4) — both originals saved before the puts.
- `test_rotation_counts_only_when_the_app_turned` (FR-ST0) — applied and no-effect.
- `test_large_screen_density_gives_a_600dp_window` (FR-ST2) — 1280x2772 gives 284.
- `test_large_screen_restore_puts_back_an_existing_override` (FR-S4).
- `test_large_screen_on_a_window_under_600dp_is_no_effect` (FR-ST0).
- `test_dark_mode_toggles_and_checks_the_app_configuration` (FR-ST6).
- `test_dark_mode_restore_puts_back_the_original_word` (FR-S4) — `auto` back to `auto`.
- `test_font_scale_is_set_and_checked` (FR-ST7).
- `test_values_come_from_the_rng_and_are_recorded` (NFR-6, FR-F3) — same rng, same values; `apply` with recorded values repeats them.
- `test_device_timeout_during_a_stressor_is_failed_not_raised` (FR-K3).
- `test_names_and_flags_match_the_capabilities_table` (FR-D5) — keys in `capabilities.STRESSORS`; `display` True only for rotation and large screen.

Own run: `python3 -m unittest tests.test_stress_display -v`.

#### Step 5d: app, network and permission stressors (FR-ST0, ST3, ST4, ST5, ST9, ST10, S6, S11; about 14 tests)

API `strata/stress_app.py`, commands fixed:
- `process_death`: values `{}`; `input keyevent KEYCODE_HOME`, `pidof <pkg>`, `am kill <pkg>`, `pidof <pkg>`; if the pid is still there, `run-as <pkg> kill -9 <pid>`, `pidof <pkg>`; then `session.app.launch_command`, `pidof <pkg>`. Effect `applied` when the pid after the launch differs from the first one (detail names the way: `am kill` or `run-as kill`), else `no-effect`. `killed` True when the first pid went away; `reopen` False (the launcher brings the saved screen back; the boundary's stay check reopens if not).
- `background`: values `{"waitS": 5}`; `input keyevent KEYCODE_HOME`, `session.sleep(waitS)`, `launch_command`, then `screens.top_activity`: `applied` when an activity of the package is in front, else `failed`.
- `dont_keep_activities`: key `settings global always_finish_activities`, apply put 1, restore put `{original}`; `applied` when read back `1`. Lasts until the test ends.
- `offline`: values `{"method": capabilities.offline_method(facts)}`; `emulator` and `wifi_and_data` turn off Wi-Fi and data, `data_only` only data, None gives `failed` "no safe way to go offline here" (FR-S6, belt and braces). Only a radio that is on (`settings get global wifi_on` / `mobile_data` is `1`) is turned off, through the journal: key `settings global wifi_on`, apply `svc wifi disable`, restore `svc wifi enable` (data: `mobile_data`, `svc data disable`/`enable`). Effect from `dumpsys connectivity | grep -m1 -E 'Active default network'`: `applied` when it says `none`. `undo`: `svc wifi enable` / `svc data enable` for what it turned off (the journal entry stays for the final restore).
- `permission_revoke`: eligible = lines of the `runtime permissions:` section of `dumpsys package <pkg>` with `granted=true` and none of `ONE_TIME`, `POLICY_FIXED`, `SYSTEM_FIXED` in `flags=[...]`; values `{"pick": rng.randrange(1000)}`, concrete `{"permission": eligible[pick % len]}` (a recorded `permission` is used as is). Key `permission:<pkg>:<perm>`, read `dumpsys package <pkg> | grep -m1 '<perm>: granted'`, apply `pm revoke <pkg> <perm>`, restore `pm grant <pkg> <perm>` plus `; pm set-permission-flags <pkg> <perm> <flag>` for each of `USER_SET` (`user-set`) and `USER_FIXED` (`user-fixed`) in the original flags. Effect `applied` when the read shows `granted=false`; `killed` and `reopen` True. No eligible permission: `no-effect`, no `pm` command.

Written fixtures `tests/fixtures/device/written/stress-app/` (README): `dumpsys-package-permissions.txt` (CAMERA granted `USER_SET|USER_SENSITIVE_WHEN_GRANTED`, ACCESS_FINE_LOCATION granted `ONE_TIME`, READ_SMS granted `POLICY_FIXED`, RECORD_AUDIO `granted=false`), `connectivity-none.txt`, `connectivity-wifi.txt`.

`tests/test_stress_app.py`
- `test_process_death_goes_home_kills_and_comes_back_through_the_launcher` (FR-ST3) — exact command order.
- `test_process_death_uses_run_as_kill_when_am_kill_had_no_effect` (FR-ST3).
- `test_process_that_cannot_be_killed_is_no_effect` (FR-ST0).
- `test_background_goes_home_waits_and_returns` (FR-ST5) — `sleep(5)` recorded.
- `test_dont_keep_activities_goes_through_the_journal` (FR-ST4, FR-S4).
- `test_offline_turns_off_wifi_and_data_and_checks_for_no_network` (FR-ST9, FR-ST0).
- `test_offline_never_turns_off_wifi_over_network_adb` (FR-S6) — no `svc wifi` in the log.
- `test_offline_turns_off_only_what_was_on_and_undo_turns_it_back` (FR-ST9).
- `test_offline_without_a_safe_method_is_failed` (FR-S6).
- `test_permission_revoke_picks_only_a_granted_permission_it_can_restore` (FR-S11) — only CAMERA is eligible.
- `test_permission_is_saved_before_revoke_and_restored_with_its_flags` (FR-ST10, FR-S11) — `journal.restore()` sends `pm grant ...; pm set-permission-flags ... user-set`.
- `test_permission_not_granted_before_is_never_granted` (FR-S11) — no eligible: no `pm` call; RECORD_AUDIO never in the log.
- `test_permission_revoke_asks_for_the_app_to_be_brought_back` (FR-ST10).
- `test_names_and_flags_match_the_capabilities_table` (FR-D5) — `kills` True only for process death and permission revoke; `undo` only on offline.

Own run: `python3 -m unittest tests.test_stress_app -v`.

#### Step 5e: input guard and boundary checks (FR-S8 c, FR-DT8, FR-I4, FR-S9, FR-SC7, FR-SC8, FR-D9; about 15 tests)

API `strata/guard.py`: `GUARD_SETTINGS = ("global wifi_on", "global mobile_data", "global airplane_mode_on", "global bluetooth_on", "system accelerometer_rotation", "system screen_brightness", "global zen_mode")`; `guard_command()` = `cmd statusbar collapse; echo ---strata---; settings get global wifi_on; ...` (one call, one value per line in that order); `Guard(device)` with `baseline()` (one call) and `check() -> [{"setting", "before", "after", "putBack": bool}]` (one call, then a put-back and one read-back call only when something changed). Put-back commands: `wifi_on` `svc wifi enable|disable`, `mobile_data` `svc data enable|disable`, `airplane_mode_on` `cmd connectivity airplane-mode enable|disable`, `bluetooth_on` `svc bluetooth enable|disable`, `zen_mode` `cmd notification set_dnd off` when the baseline is `0` else `on`, the other two `settings put system <name> <baseline>`. A value `null` or unreadable in the baseline is not guarded and gives a note. The put-back restores the device's own earlier value, so it needs no journal entry; the escape is still reported.

API `strata/boundary.py`: `Boundary(device, journal, profile, package, policy, entry, stay, guard, marker_every=5)`; `check(n) -> {"front", "reopen", "signal", "back", "blocked", "escapes", "markerChecked", "notes"}`, in this order: `guard.check()`; `screens.top_activity`; front on a `login_activities` entry: `signal` `logged-out` (nothing else); front not in the package: `ready.screen_locked` (only then), locked gives `signal` `locked`; front in `blocked_screens` (matched like `captures._matches`): `input keyevent KEYCODE_BACK`, `back` True; `stay`: front is not `expectedActivity` nor in `alsoActivities` gives `reopen`; on a `confirm: marker` screen with the activity right, every `marker_every`-th call `screens.check_marker`: `False` gives `reopen`, None (withheld) does nothing; `roam`: `reopen` only when the front is not the package's; an unreadable front counts as not the screen. `rebaseline()` calls `guard.baseline()` (after a stressor).

Written fixtures `tests/fixtures/device/written/guard/` (README; T5-5): `guard-before.txt`, `guard-wifi-off.txt`. Front-activity and keyguard fixtures: reuse `written/screens/`.

`tests/test_guard.py`
- `test_shade_is_collapsed_and_seven_settings_read_in_one_call` (FR-S8 c, NFR-3).
- `test_a_change_strata_did_not_make_is_put_back_and_reported` (FR-S8 c, FR-DT8) — Wi-Fi went off: `svc wifi enable`, read back, `putBack` True.
- `test_a_put_back_that_does_not_take_is_reported` (FR-S8 c).
- `test_strata_own_change_is_not_an_escape_after_a_new_baseline` (FR-S8 c).
- `test_unreadable_setting_is_not_guarded_and_noted`.
- `test_nothing_changed_means_one_call_only` (NFR-3).

`tests/test_boundary.py`
- `test_stay_asks_for_a_reopen_when_another_activity_is_in_front` (FR-I4).
- `test_an_activity_listed_as_part_of_the_screen_counts_as_the_screen` (FR-I4) — `alsoActivities`.
- `test_roam_reopens_only_when_the_app_left_the_front` (FR-I4).
- `test_marker_is_checked_every_fifth_boundary_on_a_marker_screen` (FR-I4, FR-SC4, NFR-3) — dumps at calls 5 and 10 of 10.
- `test_marker_check_is_withheld_on_a_no_capture_screen` (FR-S12).
- `test_login_screen_in_front_signals_logged_out` (FR-SC7, FR-SC8).
- `test_app_gone_and_keyguard_up_signals_locked` (FR-D9).
- `test_lock_is_not_read_while_the_app_is_in_front` (NFR-3).
- `test_blocked_screen_is_left_with_back` (FR-S9).
- `test_unreadable_front_counts_as_not_the_screen` (fail closed).

Own run: `python3 -m unittest tests.test_guard tests.test_boundary -v`.

#### Step 5f: the plan engine and the run log (FR-K2 to K7, FR-D6, D9, SC8, S3, S4, I5, R8, R9; about 21 tests)

API `strata/runlog.py`: `RunLog(folder, clock)`: the folder made with `captures.make_private_folder(folder, root=folder.parent)`; `emit(type, **fields)` appends one JSON line `{"t": seconds since the log began, "type", ...}` to `events.ndjson` (UTF-8, `ensure_ascii=False`), then `flush()` and `os.fsync`; `test_folder(test_id) -> Path` creates `tests/<id>/bursts/` private.

API `strata/engine.py`: `@dataclass Session` (attributes above; `hooks` None means no-op, `stop` default `lambda: 0`, `connected` default `lambda: True`, `stressors` None means `{**stress_display.STRESSORS, **stress_app.STRESSORS}` imported inside the function); `BOOT_ID = "cat /proc/sys/kernel/random/boot_id"`; `WAIT_DEVICE_S = 60`, polled every 2 s; `outcome(results, restored, stopped, interrupted) -> (status, exit_code)` (FR-R8 order 4, 2, 3, 1, 0; FR-R9 status); `run_plan(session, tests, backend_class, acknowledged=False, skip_refused=False, max_minutes=None, run_id="run", run_test=None) -> {"runId", "status", "reason", "exitCode", "restored", "tests", "problems"}` (`run_test` None imports `strata.bursts.run_test` inside the function). Order: `rules.allowed` (a `Refused` propagates before any device call); `ready.refuse_if_locked`; read `BOOT_ID`; `ready.keep_screen_on`; `run-started`; per test: plan time left (`max_minutes`) gives `maxSeconds = min(test limit, time left)`, none left marks the rest `not run: time limit` and status `stopped`; `ready.screen_locked` before the test (locked: `wait_for_unlock`, 60 s, else the rest `not run: screen locked`, `interrupted`); `run_test` (an `Exception` from it gives state `error`, `strata-error` event; then `connected()` is asked); after the test `journal.restore()` (problems kept) and `keep_screen_on` again; signals: `locked` as above, `logged-out` calls `ready.after_logout(device, profile, app, facts.emulator)` (`continue`: `keep_screen_on` again, go on; `interrupted`: the rest `not run` with its reason), `backend`: the rest follows production rules (`rules.allowed(rest, "production", True, True)`: tap tests `not run: not allowed on this backend`), `stopped`: the rest `not run: stopped`, status `stopped`. Not connected: wait up to 60 s; back with the same boot id: the test is `aborted` "device disconnected", go on; back with another boot id: `journal.restore()`, test `aborted` "device restarted", `keep_screen_on`, go on (FR-K7); not back: the rest `not run: device lost`, `interrupted`. A `KeyboardInterrupt` (second stop request) from `run_test`: `journal.restore()` (it stops Monkey first), test `aborted` "stopped at once", rest `not run: stopped`, status `stopped`. Always at the end, also after any exception: `journal.restore()`, `restored = not journal.pending()`, `run-ended{status, exitCode}`; each `not run` test gets a result (Shared names shape) and a `test-ended` event.

`tests/test_runlog.py`
- `test_each_event_is_one_json_line_on_disk_at_once` (FR-K5, FR-R6) — `os.fsync` patched and counted; another open reads the line; Arabic kept.
- `test_run_and_test_folders_are_private` (FR-S13; POSIX only).
- `test_test_folder_has_a_bursts_folder` (FR-I1).

`tests/test_engine.py` (fake `run_test` returning result dicts)
- `test_tap_recipe_on_production_is_refused_before_the_device_is_touched` (FR-S3) — `device.log` empty.
- `test_skip_refused_marks_tap_tests_not_run` (FR-S3).
- `test_locked_screen_before_the_run_is_refused` (FR-D9).
- `test_screen_timeout_is_raised_before_the_first_test_and_again_after_each_restore` (FR-D9, FR-S4).
- `test_device_settings_are_put_back_after_every_test` (FR-S4, FR-K1).
- `test_lock_before_a_test_waits_and_goes_on_after_unlock` (FR-D9).
- `test_lock_not_lifted_in_60_seconds_interrupts_the_run` (FR-D9).
- `test_logged_out_with_a_snapshot_goes_on_and_raises_the_screen_timeout_again` (FR-SC8, 4b R9) — `last_update_time` from `read_app`.
- `test_logged_out_without_a_snapshot_marks_the_rest_not_run` (FR-SC8).
- `test_device_back_within_60_seconds_goes_on` (FR-D6).
- `test_device_gone_for_60_seconds_marks_the_rest_not_run_and_still_ends_the_log` (FR-D6).
- `test_device_restart_restores_and_aborts_the_running_test` (FR-K7).
- `test_strata_error_in_a_test_never_stops_the_plan` (FR-K3).
- `test_stop_request_marks_the_rest_not_run_and_restores` (FR-K4).
- `test_second_stop_request_stops_at_once_and_still_restores` (FR-K4) — `STOP_MONKEY` is the first command after the interrupt.
- `test_plan_time_limit_stops_the_run` (FR-I5).
- `test_production_host_mid_run_makes_the_rest_no_tap` (FR-S2, FR-S3).
- `test_every_test_ends_in_exactly_one_state` (FR-K6).
- `test_status_and_exit_code` (FR-R8, FR-R9) — subTests for 0, 1, 3, 4 and each status.
- `test_unconfirmed_restore_gives_exit_code_4` (FR-S5, FR-R8).

Own run: `python3 -m unittest tests.test_engine tests.test_runlog -v`.

#### Step 5f, round 3 Contract (review findings R1 to R5 of round 2, at c8116ca)

Cause (R1, R2): `_Run.go` (`strata/engine.py:148-160`) raises a `KeyboardInterrupt` from outside `run_test` again after `_finish`, so the summary (metrics, bursts, stressors, findings: only in the result dicts) is lost. `stop()` is asked only between tests, so in the lock wait (`_unlocked`, :193, through `ready.wait_for_unlock`) and the device wait (`_device_state`, :295-304) a first stop request does nothing and the second Ctrl+C lands on that path. A Ctrl+C inside the `except KeyboardInterrupt` restore of `_run_one` (:211) skips `self.results[...]`, and `_finish` only covers `self.pending`, which no longer holds that test.

Files: `strata/engine.py`, `tests/test_engine.py`, this task file (Log line). Nothing else: not `strata/adb.py`, `tests/fakes.py`, `strata/ready.py`, `strata/journal.py`, `strata/runlog.py` (no change needed there), `tests/test_runlog.py`, nor any other section of this file. Migration version: none (no migrations in this project).

Keep as round 2 has it: every engine write goes through `_emit` (never raises; the first failure noted as the `run log` problem); `_finish` restores and reads `journal.pending()` before it writes anything; the boot-id rules (unknown learned, unreadable skipped, re-read after a snapshot); duplicate ids refused before any device call; per-test restore problems with their `test` id and a `strata-error`; an `Exception` outside `run_test` returns the summary `interrupted`; `outcome` and the interrupted/stopped rules; `blank_result` shapes.

Design (exact):
1. **No `KeyboardInterrupt` leaves `run_plan`** (R1). New attribute `self.at_once = False`. In `go`, the `except KeyboardInterrupt` branch sets `at_once = True`, `stopped = True`, `reason = reason or "stopped at once"`, `rest_reason = NOT_RUN_STOPPED`, and does not raise again; `go` returns `_finish()`'s summary in every case (drop the `interrupt` variable). The `_run_one` handler also sets `self.at_once = True`. (`Refused` from `run_plan`'s own checks before `_Run` exists still propagates: that is exit 2, not a run.)
2. **Every test gets a result in `_finish`** (R1 companion). `_finish` no longer walks `self.pending`; after the restore it walks `self.tests` in order and gives each id missing from `self.results`: if it is `self.last_test`: when `at_once`, `blank_result(test, "aborted", "stopped at once", confirmed=None)` with `signal = "stopped"`; otherwise `blank_result(test, "error", "Strata error: " + (self.reason or "Strata failed"), confirmed=None)`; any other test: `notrun` with `self.rest_reason or NOT_RUN_FAILED` (via `_not_run`). Each gets its `test-ended` event. Then `self.pending = []`.
3. **A stop request is honoured inside both waits** (R2). `_unlocked` stops calling `ready.wait_for_unlock` and runs its own loop (same timing): `while ready.screen_locked(device)`: if `session.stop()` is non-zero return `"stopped"`; `left = LOCK_WAIT_S - (clock() - started)`; `left <= 0` returns `"locked"`; `session.sleep(min(ready.UNLOCK_INTERVAL_S, left))`. Returns `"unlocked"` otherwise; an `Exception` from reading the lock keeps today's handling (a `strata-error`, then `"unlocked"`). `_loop`: `"locked"` as today; `"stopped"` gives `_end_rest(NOT_RUN_STOPPED, "stopped on request", stopped=True)` (the test was not popped, so it is `notrun`). `_device_state` asks `session.stop()` before each `sleep` of its wait and returns `"stopped"` when non-zero. An `Exception` from `stop()` inside either wait propagates as today (engine failure, `interrupted`).
4. **A disconnected test is marked before the wait** (so a Ctrl+C in the wait leaves an honest state). In `_after`, when `_connected()` is False, call `_override(test, result, "device disconnected")` before waiting; `_override` returns without a new event when the result already has that state and reason. Back with another boot id still overrides to "device restarted" (its own `test-ended`; the last one holds the final state). `_after` on `"stopped"`: no per-test restore (the final one does it), `_end_rest(NOT_RUN_STOPPED, "stopped on request", stopped=True)`. `"lost"`, `"disconnected"`, `"restarted"`, `"ok"` behave as today.
5. **After a stop at once `_after` does nothing on the device** (R2): its first line is `if self.at_once: return self._end_rest(NOT_RUN_STOPPED, self.reason, stopped=True)`: no `connected()`, no boot-id read, no wait, no second restore. The in-test restore in `_run_one` and the final restore in `_finish` stay.
6. **`_finish` survives a Ctrl+C in the final restore** (R3). The restore and the `journal.pending()` read sit in `try/except KeyboardInterrupt`: on it, `restored = False` and the final problems are `[{"key": "journal", "expected": "restored", "actual": "restore stopped at once"}]`; status is not changed by it (every test already has its result); then the rest of `_finish` runs as usual (`run-ended`, summary). The journal on disk keeps its entries for the next start (FR-S5), so exit 4 is the honest code.
7. **`run-started` first** (R4). `go` emits `run-started` before the boot-id read and `keep_screen_on` (this replaces the 5f order "read BOOT_ID; keep_screen_on; run-started"; nothing touches the device in between).
8. **A run-log failure leaves the exit code to FR-R8** (R5). FR-R8 (`docs/spec.md:237`) defines exit 3 only as "at least one test was not run, was aborted or hit a Strata error"; a log write failure is none of these, and FR-R9 says the JSON carries every part so no caller relies on the exit code alone. So: status and exit code stay as `outcome` gives them; the failure is the `run log` entry in `problems` (as round 2). Exit 3 for a log failure would change FR-R8, which is the product owner's (open, see the Log line).

Tests in `tests/test_engine.py`, written first and seen failing (each in the class named; helpers `rig`, `make_tests`, `Connected`, `FailingLog` as they are):
- `KeepGoingTest.test_a_stop_at_once_outside_a_test_returns_the_summary` — **replaces** `test_a_stop_at_once_outside_a_test_restores_ends_the_log_and_is_raised_again` (same `stop()` raising `KeyboardInterrupt` on the 2nd call): no exception; `(status, reason, exitCode)` == `("stopped", "stopped at once", 3)`; t1 `passed`, t2 and t3 `notrun` "not run: stopped"; last event `run-ended` `stopped`; journal empty, timeout `60000`; `test-ended` for t1 to t3. (R1)
- `DeviceTest.test_a_stop_at_once_during_the_device_wait_returns_the_summary` — t1's action returns `{"metrics": {"launchMs": 900}}`, sets `session.connected = lambda: False` and `session.sleep` to a function raising `KeyboardInterrupt`: no exception; `run["tests"][0]["metrics"] == {"launchMs": 900}` (the summary kept what only the result held); t1 `("aborted", "device disconnected")`; t2, t3 `notrun` "not run: stopped"; `("stopped", "stopped at once", 3)`; last event `run-ended`; `script.calls` ids `["t1"]`. (R1)
- `ScreenTest.test_a_stop_at_once_during_the_lock_wait_returns_the_summary` — t1's action sets the lock answer to `LOCKED` and `session.sleep` to raise `KeyboardInterrupt`: no exception; t1 `passed`; t2, t3 `notrun` "not run: stopped"; `("stopped", "stopped at once", 3)`; `restored` True; last event `run-ended`. (R1)
- `KeepGoingTest.test_a_stop_at_once_while_the_stopped_test_is_put_back_still_ends_that_test` — t1 raises `KeyboardInterrupt`; `r.journal.restore` wrapped so its 1st call raises `KeyboardInterrupt` and later calls run the real one: no exception; t1 `("aborted", "stopped at once")`, `signal` `"stopped"`, `screen.confirmed` None; t2, t3 `notrun` "not run: stopped"; ids of `run["tests"]` are `["t1", "t2", "t3"]`; the last `test-ended` of t1 is `aborted`; `restored` True; status `stopped`. (R1 companion)
- `KeepGoingTest.test_a_stop_at_once_skips_the_device_wait_and_the_second_restore` — t1 sets `session.connected = lambda: False`, notes `len(r.device.log)`, raises `KeyboardInterrupt`: elapsed clock 0 (no wait); `engine.BOOT_ID` sent once (the start); `STOP_MONKEY` appears exactly 2 times after the mark (the in-test restore and the final one; round 2 gives 3). (R2)
- `DeviceTest.test_a_stop_request_during_the_device_wait_ends_the_wait` — t1 unplugs (`connected` always False) and sets `session.stop = lambda: 1`: elapsed `< engine.POLL_S`; t1 `("aborted", "device disconnected")`; t2, t3 `notrun` "not run: stopped"; `("stopped", "stopped on request", 3)`. (R2)
- `ScreenTest.test_a_stop_request_during_the_lock_wait_ends_the_wait` — t1 locks the screen; `session.stop` returns 0 for its first 2 calls (before t1, before t2) and 1 after: elapsed after t1 `< ready.UNLOCK_INTERVAL_S`; `script.calls` ids `["t1"]`; t2, t3 `notrun` "not run: stopped"; `("stopped", "stopped on request", 3)`. (R2)
- `RestoreProblemTest.test_a_stop_at_once_during_the_final_restore_still_ends_the_log` — 2 tests; `r.journal.restore` wrapped so its 3rd call (the final one) raises `KeyboardInterrupt`: no exception; status `completed`, `exitCode` 4, `restored` False; a problem with key `journal` and actual `restore stopped at once`; last event `run-ended` with `exitCode` 4. (R3)
- `BootIdTest.test_a_failing_screen_timeout_at_the_start_still_starts_and_ends_the_log` — `mock.patch.object(engine.ready, "keep_screen_on", side_effect=OSError("adb gone"))`: first event `run-started`, last `run-ended` `interrupted`; every test `notrun` "not run: Strata failed"; `script.calls` empty; summary returned. (R4)
- `LogFailureTest.test_a_run_log_failure_is_a_problem_but_leaves_the_exit_code_to_fr_r8` — `FailingLog(r.runlog, 3)`, all tests pass: `("completed", 0)`; `"run log"` in the problem keys. (R5)

Existing tests that pin what changes: `test_a_stop_at_once_outside_a_test_restores_ends_the_log_and_is_raised_again` (replaced above, before the first own run); `test_device_gone_for_60_seconds_marks_the_rest_not_run_and_still_ends_the_log` (t1 `test-ended` states stay `["passed", "aborted"]` thanks to the no-repeat rule in 4: keep it green, do not edit it); `test_lock_before_a_test_waits_and_goes_on_after_unlock` and `test_lock_not_lifted_in_60_seconds_interrupts_the_run` (the own lock loop keeps their timing). All other round 1 and 2 tests stay unchanged and green.

Own run: `python3 -m unittest tests.test_engine tests.test_runlog -v`. Gate (verifier): `sh scripts/agent/gate.sh T-001`; receipt `build/agent-receipt.md` GREEN.

Definition of Done (round 3):
- [ ] The 10 tests above written first, each seen failing for the right reason (a returned-vs-raised, wrong state or wrong count, not an import error); any that passes at once named in the Log.
- [ ] Own run green; gate GREEN.
- [ ] Only the three files above changed; standard library only; Python 3.9 syntax; no real sleep, no thread.
- [ ] Log line (who, model, test count; says choice (7) of the 5f Log is superseded: a `KeyboardInterrupt` now returns the summary; and that exit 3 for a run-log failure is open for the product owner). The Handoff is the lead's.

What step 7's caller can rely on after this: `run_plan` raises only `Refused` (before anything runs, exit 2); for anything else, `KeyboardInterrupt` included, it restores, ends the log with `run-ended` when the disk allows, and returns the summary with every test of the plan in it, once, in plan order.

#### Step 5g: one test, burst by burst (FR-I1, I2, I4, I5, K1 to K6, ST0, ST1, F3, F6, M; about 20 tests)

API `strata/bursts.py`: `run_test(session, test) -> result` (Shared names shape). Order: `runlog.test_folder`; `hooks.test_started`; `test-started`; `screens.open_screen` (`not-opened`: `aborted` with its reason, FR-SC5; front on a login activity: `aborted` "logged out", `signal` `logged-out`); `meter.record_launch_ms`; `measure.app_pids` then `Meter.start_test(pids)`; `Guard.baseline()`; `events.read_area`. Then per burst n while events are left, the time limit (`maxSeconds`, else `recipe.maxMinutes`) is not reached and `stop()` is 0: (1) write `bursts/b<nnn>.mks` (generated, or the replay file's bytes unchanged), then `monkey.put_script`, `monkey.run`; (2) `meter.boundary(meter.pids, events)` (first, before anything that could kill the process); (3) `sent` += events (when Monkey stopped early: `events.position`); (4) `hooks.boundary`; a Monkey crash/ANR or a hook `crash`, `native-crash`, `anr`, `process-death` starts a recovery (FR-K1): `am force-stop <pkg>`, `journal.restore()`, `ready.keep_screen_on`, `open_screen`; a hook `backend` ends input: `aborted` "backend changed: <host>", `signal` `backend`; (5) `Boundary.check(n)`: `signal` ends input (`aborted` "screen locked" / "logged out"), `reopen` calls `open_screen` (`reopens` += 1); (6) `undo` the last non-lasting stressor; (7) `events.stressor_for` (names in `session.stressors` minus `session.skipped`), `pick(values_rng)`, `apply`, record, `rebaseline()`, `read_area` again when `display`, `open_screen` when `reopen`; (8) `burst` and `stressor` events. Limits (FR-K2): 3 failed reopens in a row, or an 11th recovery, end the test `aborted` with the reason. A Monkey `error` ends the test as `error` and a `strata-error` event (FR-K3), never a finding. `stop()` 1: the burst finishes, then `aborted` "stopped on request", `signal` `stopped`. Replay (FR-F3): the recorded files in order and the recorded stressors with their values at their bursts; nothing is generated; `untilFirst` ends after the first burst with a finding. State (FR-K6): `aborted`/`error` as set; else `found` when any finding or Monkey crash/ANR; else `passed`. `metrics` = `meter.summary()`; `hooks.test_ended(result)`; `test-ended`.

`tests/test_bursts.py` (session from `engine.Session` with `FakeDevice`, temp run folder, fake clock)
- `test_event_list_is_saved_in_the_test_folder_before_it_is_sent` (FR-I1) — the file exists when the heredoc command runs (`device.on`).
- `test_bursts_spend_the_event_budget` (FR-I1) — 250 events, burst 100: 100, 100, 50; `sent` 250.
- `test_same_seed_gives_the_same_lists` (NFR-6).
- `test_no_tap_recipe_sends_only_scrolls_and_back` (FR-I7, FR-S3) — every saved list.
- `test_measurements_are_read_once_per_boundary_and_never_during_a_burst` (NFR-3, FR-M1) — between two Monkey commands exactly one boundary measure call; none between `put_script` and `run`.
- `test_meter_starts_with_the_apps_pids` (FR-M2, 6b R2) — `start_command(pkg, [pids])` sent.
- `test_stressor_runs_after_monkey_exits_and_is_recorded_with_its_effect` (FR-ST0, FR-ST1, FR-F6).
- `test_measurements_are_read_before_a_stressor_that_kills_the_process` (spec 5.5).
- `test_stressor_the_device_cannot_do_is_never_applied` (FR-D5).
- `test_crash_reported_by_monkey_recovers_and_spends_the_rest_of_the_budget` (FR-K1) — `am force-stop`, restore, timeout raised again, reopened, `sent` reaches the budget, state `found`.
- `test_three_failed_reopens_abort_the_test` (FR-K2).
- `test_more_than_ten_recoveries_abort_the_test` (FR-K2).
- `test_monkey_error_is_a_strata_error_not_a_finding` (FR-K3).
- `test_screen_that_does_not_open_ends_aborted_with_its_reason` (FR-SC5).
- `test_login_screen_at_start_ends_the_test_at_once` (FR-SC7).
- `test_boundary_reopen_is_counted_and_a_signal_ends_input` (FR-I4, FR-D9).
- `test_test_time_limit_ends_the_test` (FR-I5).
- `test_stop_request_finishes_the_burst_and_signals_stopped` (FR-K4).
- `test_replay_resends_the_saved_lists_and_stressors_unchanged` (FR-F3) — the device gets the same bytes; nothing generated; `untilFirst` stops at the first finding.
- `test_burst_and_stressor_events_hold_seed_file_injected_and_values` (FR-K5, FR-F6).

Own run: `python3 -m unittest tests.test_bursts tests.test_engine -v`.

#### Gate and Definition of Done (each of 5a to 5g)
- Gate (verifier): `sh scripts/agent/gate.sh T-001`; receipt `build/agent-receipt.md` GREEN.
- [ ] Every named test written first and seen failing for the right reason; a test that passes at once (5a R4) is named in the Log.
- [ ] The step's tests and all earlier tests green; `tests/test_screens.py:174` updated first in 5a.
- [ ] Standard library only; Python 3.9 syntax; only the files in the table changed; `tests/fakes.py` and `strata/adb.py` untouched.
- [ ] Every device change goes through the journal (burst file, rotation, density, uimode, font, always-finish, Wi-Fi, data, permission, screen timeout); the guard's put-back is the only direct write and restores the device's own value. Nothing is read from the device while Monkey runs.
- [ ] No real sleeps; no thread; no write outside temp folders; made-up values only.
- [ ] Log line with who, model, test count; the Handoff block is the lead's.

Builder brief: as for steps 3d to 6 above, with step <5x>, "Shared names for step 5" read in full, and the own run command of the step.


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
- [ ] 5) Input (event lists through Monkey's script runner), stressors and the keep-going loop (FR-I, FR-ST, FR-K) — ready: after steps 3 and 4; split into 5a to 5g (section "Step 5"): 5a, 5b, 5c, 5d in parallel, then 5e and 5f in parallel, then 5g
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
- 2026-12-16 Step 3e (builder, Sonnet 5.5, branch T-001--s3e, cut from T-001 @ 378cc83): 7 new tests written first and seen failing (AttributeError no `exec_out`, TypeError on `popen=` and `binary=`): `tests/test_adb.py` (exec_out bytes, exec_out timeout, emu argv, emu timeout, stream lines, stop) and `tests/test_fakes.py` (1). Built `Adb.exec_out`, `Adb.emu`, `Adb.stream` -> `LineStream(lines, alive, stop)` in `strata/adb.py` (`shell` now shares one `_run`) and `FakeDevice(binary, emu_answers, streams)` with `FakeStream` in `tests/fakes.py`. Run: `python3 -m unittest tests.test_adb tests.test_fakes tests.test_journal`: 25 OK. Choices the Contract left open: `stream` runs `adb -s <serial> shell <command>` with stdout piped and stderr discarded; `alive()` is false once `lines()` has reached EOF or `stop()` was called, else true while the process has not exited; `stop()` terminates then kills after 5 s; fake `binary` and `emu_answers` are dicts keyed by command (defaults `b""` and `"OK"`); a fake stream with no lines is not alive. Extra test: emu timeout. Gate not run (verifier).

- 2026-12-16 Step 3d-2 (builder, Sonnet 5.5, branch T-001--s3d2, cut from T-001 @ 378cc83): 13 tests written first (device 4 and one changed assertion, capabilities 1, lock 5, rules 2) and seen failing for the right reason (assertions: emulator not recognised by `ro.boot.qemu`/`ro.hardware`, no refusal for foreign launcher or `--package`, `min_api` default 0, consent keys replaced, "product owner" wording; lock tests: import error for `windows_pid_alive` first, then with a stub: `os.replace` over a fresh lock, `FileNotFoundError` escaping, short names in messages). Exception named in the Contract: `test_missing_sdk_level_is_refused` passed at once (pins existing behaviour). Built: `strata/device.py` (emulator also by `ro.boot.qemu=1` or `ro.hardware` ranchu/goldfish; `--package` must be one of the profile's packages, checked before "installed"; profile `launcher_activity` refused when it is LeakCanary's or not `<package>/...`), `strata/capabilities.py` (`min_api` defaults to `device.MIN_API`), `strata/lock.py` (takeover without hard links uses `O_EXCL` and refuses naming the fresh holder, never `os.replace`; new `windows_pid_alive(pid, ctypes_module)` sets `WinDLL("kernel32", use_last_error=True)`, `OpenProcess.restype/argtypes`, `CloseHandle.argtypes` and reads `ctypes_module.get_last_error`; `pid_alive` on `nt` calls it; messages hold the full absolute path; the empty-file message says to delete it if no run is starting; a lock that vanishes between two reads is a refusal "Try again"), `strata/rules.py` (consent keys are merged on record; `--yes` refusal says "if you agree to these changes for this run"). Tests in `test_journal`, `test_lock`, `test_rules` use `TemporaryDirectory` with `addCleanup` (`grep -rn mkdtemp tests/` prints nothing). Renamed the existing `test_an_empty_lock_file_that_stays_empty_is_refused_without_delete_advice` to `..._is_refused` (its name contradicted the new Contract; its assertion is unchanged). Run: `python3 -m unittest tests.test_device tests.test_capabilities tests.test_lock tests.test_rules tests.test_journal`: 79 tests OK; `tests.test_lock` 6 runs in a row stable. Gate not run (verifier). The real Windows call is still manual check T3-1.

- 2026-12-16 Step 4a (builder, Sonnet 5.5, branch T-001--s4a, cut from T-001 @ 378cc83): 22 tests in `tests/test_profile.py` (the 10 named plus 12 extras: good patterns load, wrong types, source block, bad JSON profile, catalogue defaults, more entry problems, missing and bad catalogue, search cases) and 3 in `tests/test_cli.py` written first; seen failing (`ModuleNotFoundError: strata.profile`; the CLI tests failed with argparse "unrecognized arguments: screens"). Built `strata/profile.py` (`load_profile`, `load_catalogue`, `search`, `available_profiles`, `default_profile_name`), `strata screens [search] [--profile] [--json]` in `strata/cli.py`, `profiles/myetisalat/profile.json`, `tests/fixtures/profiles/sample/` with a README. Run: `python3 -m unittest tests.test_profile tests.test_cli`: 27 tests OK (24 new). Choices the Contract left open: a bare word without `/`, `\\` or `.json` is a name, anything else a folder or a `profile.json` path; the loaded dict carries `_file` and `_folder` (used by `load_catalogue`) and `source`/`codesoul`/`launcher_activity` are `None` when absent; `--profile` is optional only when exactly one profile is installed (else refused listing them); catalogue entries are checked for unknown keys too (a misspelt `noCapture` must not pass), `confirm: marker` needs marker ids or texts, `open.kind: activity` needs `open.activity`; missing `name` in an entry defaults to the id; catalogue top level is `{"schema", "screens"}`; text output is `id<TAB>name<TAB>open kind` per line plus a count line; stdout and stderr are switched to UTF-8 in `main` when they are not. Gate not run (verifier).
- 2026-12-16 Steps 3e-2 and 3d-3 (builder, Sonnet 5.5, branch T-001--s3e2, cut from T-001): `LineStream` (`strata/adb.py`): the ended flag is set only at real end of output (R1), `stop()` waits after `kill()` and closes both pipes in a `finally` (R2), the stream argv and kwargs are asserted (R4), `stderr` is now a pipe and `reason()` returns "adb exited with code N: <last 500 characters of stderr>" after the process ends by itself, None while running, after `stop()` or after a clean exit with no stderr (R6; stderr is read once, after exit, up to 1 MiB; an adb that writes more than a pipe buffer to stderr while running would block, not expected for logcat). `FakeStream` consumes its lines once like the real one, has `reason()`, and `FakeDevice(reasons=[...])` feeds it (R5). `DeviceLock._read_held` raises the "appeared and vanished, try again" `Refused` in all three places (3d-2 R1); the Windows setup test compares the `argtypes` and `restype` values (R4). Not done: the `ro.hardware` near-miss case (R5) lives in `tests/test_device.py`, outside this step's file list; the `now == dead` `os.replace` nit (R2) left, the stdlib has no compare-and-swap for a file and the window is the guard's own. Tests: `python3 -m unittest tests.test_adb tests.test_fakes tests.test_lock tests.test_journal`, 60 OK (13 new or changed: 9 in test_adb, 1 in test_fakes, 2 new and 1 changed in test_lock). Left: the `ranchu_phone` case.
- 2026-12-16 Step 3e-2 round 2 (builder, Sonnet 5.5, branch T-001--s3e2), review fixes: `LineStream.lines()` reads with `readline`, returns at once when stopped and ends cleanly on `ValueError`/`OSError` raised while stopped (other errors surface); `alive()` depends only on the ended and stopped flags; a daemon thread drains stderr into a `deque(maxlen=2000)` of bytes while the command runs, so `reason()` never reads a pipe and a chatty command cannot block; `stop()` captures the reason first when the process had already exited, so `reason()` survives `stop()`. `FakeStream` matches (reason kept after `stop()` only if it had ended by itself; `items = list(lines)`). Test name in `tests/test_lock.py` carries the scenario instead of a comment. Seen failing first (ValueError on closed pipe, alive depended on the process, reason lost after stop, a 300 KB stderr hung the run). Run: `python3 -m unittest tests.test_adb tests.test_fakes tests.test_lock tests.test_journal`: 67 OK. Left open as agreed: `ranchu_phone` (test_device.py), the `os.replace` nit.
- 2026-12-16 Step 3e-2 round 3 (builder, Sonnet 5.5, branch T-001--s3e2), R8 to R10: `LineStream.stop()` no longer closes a pipe a read waits on (the buffer lock made `close()` wait for the other end). A `_guard` lock and a `_reading` flag tell who closes stdout: `stop()` closes it only when no read is in flight, otherwise `lines()` closes it when its read returns and drops that line. Stderr is closed only by the drain thread, in a `finally` at EOF. `reason()` copies the stderr buffer under `_stderr_lock` (R9). `FakeStream` docstring notes it is done when built with no lines (R10). Four new tests in `tests/test_adb.py` (drain blocked on a held stderr, reader blocked in `lines()`, real `sh` child with a grandchild holding the pipes, copy under the lock) seen failing first by timing (stop still alive after 2 s) and by the missing `_stderr_lock`; one in `tests/test_fakes.py` pins R10 (passes at once, it pins the docstring). Two existing tests now `join` the drain thread before asserting stderr is closed. Run: `python3 -m unittest tests.test_adb tests.test_fakes tests.test_lock tests.test_journal`: 72 OK, 0.4 s. Gate not run (verifier).

- 2026-12-16 Step 6b (builder, Sonnet 5.5, branch `T-001--s6b`): `strata/measure.py`, `tests/test_measure.py` (27 tests), written `tests/fixtures/device/written/measure/{gfxinfo-api30.txt,README.md}`. Tests first: ImportError for `strata.measure` (the right reason), then green; `python3 -m unittest tests.test_measure` OK (27 tests, no device, no sleep, no thread). Choices the Contract left open: `parse_*` return plain values or None (`parse_gfxinfo` a dict with snake_case keys, `parse_proc_stat` `{pid: ticks}`, `parse_ps_rss(text, package)` `{pid: KB}` for `pkg` and `pkg:name`, `parse_meminfo_pss` KB); `measure.boundary_command(package, pids, pss=False)` is the one shell string (no pids: `cat /dev/null`; `pss=True` appends `; echo ---strata---; dumpsys meminfo <pkg>` to the same call); `Meter(device, package, clk_tck=100)`: `start_test()` sends `dumpsys gfxinfo <pkg> reset` and `dumpsys meminfo <pkg>` (start PSS) and forgets the last test, `boundary(pids, events, pss=False)` returns `{"rssMb", "pssMb"}`, `record_launch(am_start_output)` (FR-M4, step 5 passes the `am start -W` text), `context(build_type, version_code, backend, temp_start_c, temp_end_c, model=None)` and `noise(heap_dumped, temp_start_c, temp_end_c, hot_c=40)` exist as module functions and Meter methods (`Meter.noise` also stores the flags for `summary()`); hot means at or above `hot_c`. `summary()` is None when nothing ran, else `{frames{total, janky, jankyPct, jankyLegacy, jankyLegacyPct, p50Ms..p99Ms, causes{missedVsync, highInputLatency, slowUiThread, slowBitmapUploads, slowDraw}}, cpu{seconds, atLeast, per1kEvents}, memory{pssStartMb, rssPeakMb, pssEndMb, rssTrendMb}, launchMs[], noise[], notes{figure: reason}}`: schema `metrics` plus `per1kEvents`, `rssTrendMb`, two more causes and `notes` (docs/schema.md is not in this row; the lead may add them). A process life is a new gfxinfo pid or a falling counter; the last reading of a life replaces the earlier one, lives are added; percentiles come from the summed histogram (the recorded fixture gives 14/18/22/48 ms as gfxinfo itself). CPU: the last reading per pid, summed; `atLeast` when a pid read earlier or asked for is missing from a boundary. A failed device call is caught and becomes None with a note. What is left: nothing in this step; step 5 wires the calls.
- 2026-12-16 Step 6b fix round 1 (builder, Sonnet 5.5, review of 3774fa7): tests first, seen failing (AttributeError for `start_command` and 4 assertion failures), then green; `python3 -m unittest tests.test_measure` OK (36 tests; the Contract's 108.78 s test unchanged). R1: `start_test(pids=())` sends ONE call `measure.start_command`: `dumpsys gfxinfo <pkg> reset; echo ---strata---; cat /proc/<pid>/stat ... (or /dev/null); echo ---strata---; dumpsys meminfo <pkg>` (folds the two old start calls, NFR-3); CPU is each pid's last reading minus its starting value, a pid first seen later counts from 0, a pid that fell below its start value (reused) counts from 0, a pid present at start and gone at the first boundary marks `atLeast`. R2: a failed start call puts a note on `frames`, `cpu` and `pssStartMb` (values kept, noted as possibly including earlier activity). R3: a missing histogram in any process life gives null percentiles and `notes["percentiles"]`; a cause missing in any life is null with `notes["causes"]`. R4 `clk_tck <= 0` falls back to 100. R5 `int(pid)` in the shell string (a non-number raises ValueError). R6 comment in `parse_gfxinfo`: only the first process section is read. Two existing tests changed to the new start call (the reset and the start PSS are one command now). Handoff untouched. Gate not run (verifier).
- 2026-12-16 Step 3d-1 (builder, Sonnet 5.5): the 11 named tests written first and seen failing (9 assertion failures on the old regexes and `may_take`; `TypeError` for `http_tags=` and `root=`); then `strata/redact.py` (escaped quotes, quoted values to the matching quote, key names `secret_key`/`private_key`/`pwd`/`pass`, `cookies`, Digest to end of line, bracketed scheme with space, JWT only at a token start, user info up to the last `@`, `http_tags` parameter) and `strata/captures.py` (whitespace activity is unknown; `make_private_folder(path, root=None)` tightens an existing folder from root down, owned by the user, never above root). Ran `python3 -m unittest tests.test_redact tests.test_captures`: 34 tests, OK. Left: nothing for this step; 6a can use `evidence_line(http_tags=)`.
- 2026-12-16 Step 3d-1 fix round 1 (builder, Sonnet 5.5, review of d4a14ff): five tests written first, six failed (5 on assertions in `tests.test_redact`, 1 in `tests.test_captures`), then green. R1 JWT is now `eyJ..` `.` `eyJ..` `.` signature with no lookbehind, so `%3D`, `%22` and a hyphen before it no longer leak; `wordeyJhbGci.abcdefg.hijklmn` and `KeyJsonParser.parseValue.inner` stay. R2 an unquoted value stops at a backslash only before a quote (`token=ab\/cd` redacted whole). R3 quoted values skip escaped characters; an escaped quoted value (JSON inside a string) ends at the first `\"` not preceded by a backslash. R4 a quote that never closes redacts to the end of the line. R5 `pass:` before a digit, `true`, `false` or `null` is left alone (`pass=` still redacted). R7 `captures._tighten` uses `os.lstat` and skips a symlink. R6, R8, R9 are notes, not changed. Ran `python3 -m unittest tests.test_redact tests.test_captures -v`: 40 tests, OK. Left: nothing.
- 2026-12-16 Step 4a-2 with 3d-4 (builder, Sonnet 5.5, branch `T-001--s4a2`): 4a R1 to R7 and 3d-2 R5. Tests first: 8 failed for the right reasons (R1 unknown key in `open`, R2 gatedBy default/unknown keys, R3 name from `.` was "", R4 `C:app` looked up as a name, R5 codesoul.rules with `/`, `\\`, `..`, drive, R6 `reconfigure` raising ValueError/OSError escaped, R7 text line without expectedActivity); the `ranchu_phone`, `goldfish2` and `Ranchu` negative cases in `tests/test_device.py` passed at once (code already compares exactly; `strata/device.py` untouched). Code: `strata/profile.py` (`_check_unknown` on `open` and each `gatedBy`; `default` must be a bool; `file.resolve().parent.name`; `":"` a name separator; `codesoul.rules` must be a plain file name), `strata/cli.py` (`_utf8_output` try/except around `reconfigure`; `screens` text line gets a fourth tab column with `expectedActivity` when present). Ran `python3 -m unittest tests.test_profile tests.test_cli tests.test_device -v`: 50 tests OK. Not run: gate, whole suite. Left: nothing.
- 2026-12-16 Step 4b (builder, Sonnet 5.5, branch T-001--s4b, cut from T-001 @ 5a0aaa4): 27 tests (`tests/test_screens.py` 16, `tests/test_ready.py` 11; the 20 named plus extras: activity open with ordered extras, Arabic text marker, `marker_seen`, failed `am start`, `noCapture` entry, `top_activity`, unreadable snapshot) written first and seen failing (ModuleNotFoundError: no `strata.screens`, `strata.ready`), then built `strata/screens.py` and `strata/ready.py`; one assertion failed once (a failed `am start` named `Error type 3` instead of the `Error:` line), fixed. Run: `python3 -m unittest tests.test_screens tests.test_ready`: 27 OK. Written fixtures in `tests/fixtures/device/written/screens/` with README. Choices the Contract left open: `policy` is a `CapturePolicy` and its `may_take(activity, id)` decides on the UI dump; `clock()` returns seconds, `sleep(s)` advances it; reads are 1 s apart (11 reads in 10 s); `app` screens are `confirmed` when an activity of the package is in front; `confirm: activity` is confirmed by the activity alone; the marker is looked for on every interval until timeout; `wait_for_unlock` reads every 2 s; `start_app` of `after_logout` is an `AppFacts`-like object and the `lastUpdateTime` check runs only when it carries `last_update_time` (AppFacts has no such field yet: step 5 must set it, or the check is `versionCode` only); a `KO` answer from `emu` or an unreadable build interrupts the run. Gate not run (verifier).

- 2026-12-16 Step 4b fix round 1 (builder, Sonnet 5.5, review of da31a84): 7 new tests written first (4 failures, 3 errors: no `rm -f` after the `cat`, a null `open`, an unquoted-URL assertion, no front re-read, no fail-closed build check, no `DeviceTimeout` catch), then fixed. R1 `after_logout` is `interrupted` ("could not confirm the snapshot holds the same build") when either side's `versionCode` or `lastUpdateTime` is unknown; R2 the dump file is removed with `rm -f` right after the `cat` (journal entry stays); R3 snapshot load counts only when the `emu` answer starts with `OK`; R4 the front activity is read again after the dump, a refused one gives `unconfirmed` "capture withheld", any other change drops the XML; R5 `DeviceTimeout` in `after_logout` gives `interrupted` with a reason; R6 the deeplink URL is always `-d '<url>'`; R7 `entry.get("open") or {}`. Run: `python3 -m unittest tests.test_screens tests.test_ready`: 34 OK. Gate not run (verifier).
- 2026-12-16 Step 4c (builder, Sonnet 5.5, branch `T-001--s4c`, cut from T-001 @ 134b499): `strata/build_profile.py` (`build(profile, repo)` returns the proposal; `write_proposed(profile, repo)` writes `catalogue.proposed.json` in the profile folder, refuses a profile folder inside the repo), `strata profile build [name] [--profile] --repo [--json]` in `strata/cli.py`, fixtures `tests/fixtures/source/` (`DeeplinkRegistry.kt` 5 entries, `values/` and `values-ar/strings.xml`, `UsersApi.kt`, README). 16 tests in `tests/test_build_profile.py` (the 10 named plus 6 extras: no-template opens by activity, loader accepts the proposal, profile inside repo refused, missing registry key refused, missing repo or registry file refused, no match refused) and 2 in `tests/test_cli.py` (the named one plus refusals exit 2). Seen failing first (ImportError for `strata.build_profile`; `invalid choice: 'profile'` in the CLI), then green: `python3 -m unittest tests.test_build_profile tests.test_cli -v` 22 tests OK; `tests.test_profile` 23 OK. Proposal keys beyond `screens`: `duplicatesDropped`, `blockedTexts` (lang, name, text, evidence; app-wide, not tied to a screen without Codesoul), `noCaptureCandidates` (screens by id, name or class words; strings by name or text), `endpoints` (method, path with leading slash, evidence), `notes`. Words match at the start of a word (Latin) or anywhere (Arabic). Deeplink entries keep `open.extras` from the registry. A class without an import is assumed to sit in the registry's package (noted). NOT done: the `source` block of `profiles/myetisalat/profile.json` is left out because no MyEtisalat checkout path was given and the real `DeeplinkRegistry.kt` format is unseen (data gap, lead to give the path); the 4a refusal text says `strata profile build <name> --repo`, so a positional name works too. Tests made-up only; nothing is written outside temp folders.
- 2026-12-16 Step 4c fix round 1 (builder, Sonnet 5.5, review of 257b513): 7 tests written first, 7 failed (5 assertions, 2 errors), then green: `python3 -m unittest tests.test_build_profile tests.test_cli tests.test_profile -v` 52 tests OK. R1 any file but the registry is skipped with a note naming path and reason (Latin-1 `.java`, dangling `.kt` symlink); the registry still refuses. R2 inside-the-repo check walks the folder and its parents with `os.path.samefile` (test skipped on a case-sensitive file system). R3 notes that `blockedTexts` are only listed and that `no_capture_words` is empty. R4 every `*.xml` in `values/` and `values-ar*/` is read; fixture `values/extra_texts.xml` added. R5 a match with an empty `id`, `cls`, `path` or `method` group is skipped with a note. R6 files read as `utf-8-sig`. R7 had no text in the message I received: nothing done. R8 fixture README corrected.
- 2026-12-16 Step 5 contract (planner, Opus 5.5): split into 5a to 5g (section "Step 5"), about 120 tests: 5a follow-ups (6b R1 to R5, 4b R8 and R11, `AppFacts.last_update_time`, `check_marker`, `alsoActivities`), 5b event lists and Monkey, 5c display stressors, 5d app/network/permission stressors, 5e guard and boundary checks, 5f plan engine and run log, 5g one test burst by burst. Order: 5a to 5d parallel; 5e and 5f parallel; 5g last. No file shared; `adb.py` and `fakes.py` untouched; detectors and evidence plug in through `hooks`. For the lead: docs/schema.md recipe keys and stressor names, `events.ndjson` additions, catalogue `alsoActivities`, 6b `metrics` additions; manual checks T5-1 to T5-6 into T-003.
- 2026-12-16 Step 5c (builder, Sonnet 5.5, branch `T-001--s5c`, cut from T-001): `strata/stress_display.py` (`CONFIG_COMMAND`, `SETTLE_S`, `parse_config`, `STRESSORS` with `rotation`, `large_screen`, `dark_mode`, `font_size`), `tests/test_stress_display.py` (14 tests: the 13 named plus `test_an_unset_setting_is_deleted_again_not_put_back_as_null`), fixtures `tests/fixtures/device/written/stress-display/` (README, portrait, landscape, night, font-1.3, tablet; written, T5-4 replaces). Tests written first: failed on the missing module (import error), then 14 OK with `python3 -m unittest tests.test_stress_display -v`. Choices the Contract left open: `reopen` is False for all four (a configuration change keeps the screen; 5g reads the safe area again for `display` ones and the boundary check decides a reopen); a setting that was unset (`null`) is restored with `settings delete`, not put back as the text "null" (rotation and font settings); without `facts.size` the density falls back to a 1080 px short side; `dark_mode` result values are concrete (`yes` or `no`) so a replay repeats them; `rotation` needs a readable configuration after the change only. Nothing left in 5c.
- 2026-12-16 Step 5a (builder, Sonnet 5.5, branch `T-001--s5a`): done. Edited `strata/{measure,screens,ready,device,profile}.py` and their five test files only. measure: `parse_proc_lives` (field 22; `parse_proc_stat` now wraps it), `Meter` keys a process by `(pid, starttime)` (a changed starttime keeps the old life's ticks, sets `atLeast`; the fall-below rule stays for a starttime of None), package name check in `Meter.__init__` (ValueError names the package, `fullmatch`, so a trailing newline is refused), `app_pids`, `Meter.pids`, `Meter.record_launch_ms` (`record_launch` now calls it), no `percentiles` note when `total == 0`; `PS_COMMAND` constant shared with `boundary_command` (command text unchanged). device: `AppFacts.last_update_time` set by `read_app`. screens: `_read_dump` runs `rm -f` before `journal.change` and the `cat` in `try/finally` with `rm -f` in the `finally`; `check_marker` (reads the front activity once, a dump, and re-reads the front activity after it like `open_screen`; a screen change to a refused one gives withheld, to an allowed one `(False, "")`). ready: `SNAPSHOT_TIMEOUT_S = 120`. profile: `alsoActivities` (list of non-empty texts, default []). Notes: (1) 6b R4 test passed at once (the `setdefault` notes already kept `device call failed`); it stays as a guard. (2) 4b R8: a `DeviceTimeout` from `cat` still reaches the caller of `open_screen` (the test asserts that and that `rm -f` ran after it; the next open with a dump that writes nothing is not `confirmed`); 5g/5f must catch it (FR-K3). (3) Updated `test_dump_file_is_removed_after_it_is_read...` as the Contract says (last `DUMP_RESTORE` index). (4) `tests/test_device.py` now imports `strata.ready.after_logout` for the `last_update_time` test. Tests run: `python3 -m unittest tests.test_measure tests.test_device tests.test_screens tests.test_ready tests.test_profile`: 129 tests OK; with `strata/` stashed the new device, ready, profile and screens tests fail (missing field, timeout 30, missing key, missing `check_marker`). Full suite not run (verifier's gate). Left: nothing for 5a; the lead adds `alsoActivities` to the docs catalogue notes.
- 2026-12-16 Step 5f (builder, Sonnet 5.5, branch `T-001--s5f`, cut from T-001): `strata/runlog.py` (`RunLog`: `emit`, `test_folder`, `close`; file opened once, mode 0600, `flush` + `os.fsync` per line; a test id must match `[A-Za-z0-9_-]+`, else ValueError), `strata/engine.py` (`Session`, `BOOT_ID`, `WAIT_DEVICE_S`, `outcome`, `blank_result`, `run_plan`), `tests/test_runlog.py` (4 tests: the 3 named plus append-on-reopen and test-id safety) and `tests/test_engine.py` (31 tests: the 20 named plus extras). Tests written first (both files failed on the missing module), then `python3 -m unittest tests.test_engine tests.test_runlog -v`: 35 OK. Full suite not run (verifier's gate). Choices the Contract left open: (1) `run_test` is called with a copy of the test dict (`maxSeconds` added, the caller's plan is not edited); `maxSeconds` is only set when `max_minutes` or the recipe's `maxMinutes` exists. (2) `test-ended` events: 5g emits its own; when the engine changes a result (device disconnected, restarted, lost, stopped at once, Strata error) or marks a test not run it emits a `test-ended` too, so the last `test-ended` of a test holds its final state. (3) `connected()` is asked after every test; the boot id is compared only after a disconnect. Back with the same boot id: the test is `aborted` "device disconnected" (also when the device is then lost), another id: `aborted` "device restarted"; a test that stopped for its own reason (aborted with a signal) keeps it. (4) `keep_screen_on` after a restore only when more tests are left; the final `journal.restore()` then finds nothing to put back. (5) `outcome` never returns exit 2 (refusal raises `Refused` before anything runs); `interrupted` wins over `stopped`; status `completed` with a `notrun` test gives exit 3. (6) `problems` in the return value are the dicts of the final restore (`key`, `expected`, `actual`); a restore that raises counts as a problem (`restored` False, exit 4). (7) An exception outside `run_test` (engine or hook failure) still restores, marks the rest `not run: Strata failed`, writes `run-ended` and now returns the summary with status `interrupted` and the error in `reason` (round 2; it used to raise again). A `KeyboardInterrupt` outside `run_test` restores, ends the log (status `stopped`) and is raised again. (8) `Session.hooks` None becomes an empty namespace, so 5g can `getattr(session.hooks, name, None)`; `Session.__post_init__` imports `strata.stress_display` and `strata.stress_app` and merges both tables when `stressors` is None, so it needs 5c and 5d merged (the test patches `sys.modules`). (9) A `logged-out` signal on the last test does not load the snapshot (nothing left to run). (10) After a `backend` signal the rest goes through `rules.allowed(rest, "production", True, True)`; a `Refused` there marks all of it `not run: not allowed on this backend`. For 5g: it must emit its own `test-started` and `test-ended` and create the folder with `runlog.test_folder`; it gets `maxSeconds` in the test dict. Nothing left in 5f.
- 2026-12-16 Step 5f round 2 (builder, Sonnet 5.5, branch `T-001--s5f`, review fixes R1 to R11): `strata/engine.py`, `strata/runlog.py`, `tests/test_engine.py`, `tests/test_runlog.py` only. Tests first (18 failed or errored for the right reasons; the snapshot boot-id test failed once R3a was in and R3b was not), then `python3 -m unittest tests.test_engine tests.test_runlog`: 48 OK. Full suite not run (verifier's gate). R1: every engine emit goes through `_emit`, which notes the first failure (a `run log` entry in `problems`, `restored` unchanged) and never raises; `_finish` restores and reads `journal.pending()` before it writes anything. R2: the boot id read at the start failing leaves it unknown (""), the first read after a test then learns it. R3: after a test that left the device connected the boot id is read once; a different known id makes the test `aborted` "device restarted"; after `after_logout` returns `continue` the id is re-read. A boot id that cannot be read is skipped, never a restart. R4: duplicate test ids raise `Refused` in `run_plan` before any device call. R5: a restore after a test or a stop keeps its problems with `test` in `problems` and writes a `strata-error` each. R6: a `backend` signal that leaves nothing to run sets status `interrupted` with a reason. R7: see choice (7). R8: a final restore that raised counts as not restored. R9: `emit` ignores fields named `t` (and `type` cannot be a field). R10: a result the engine replaced (Strata error, stop at once) has `screen.confirmed` None; only `notrun` says `not-opened`. R11: choice (8) corrected. Note for the lead: a `KeyboardInterrupt` outside `run_test` is raised after the log is closed out, so the caller (step 7) gets no summary from it; it has to catch it and read `run-ended` or end with exit 3.
- 2026-12-16 Step 5f round 3 (builder, Sonnet 5.5, branch `T-001--s5f`, review R1 to R5): `strata/engine.py` and `tests/test_engine.py` only. 10 tests written first (1 replaced, 9 new); 8 failed for the right reason (a `KeyboardInterrupt` raised instead of the summary returned in 4 tests and in the final-restore test; 60 s waited instead of 0 or under 2 s in 3; `test-ended` before `run-started` in 1); `test_a_run_log_failure_is_a_problem_but_leaves_the_exit_code_to_fr_r8` passed at once (round 2 already left the exit code to `outcome`; it pins design 8). Built: no `KeyboardInterrupt` leaves `run_plan` any more (choice (7) of the 5f Log, "raised again after the log ends", is superseded: the summary is returned, `status` `stopped`, reason `stopped at once`); `at_once` flag; `_finish` gives every test of the plan a result in plan order (the one running when the stop came: `aborted` "stopped at once", or `error` when not at once); `_unlocked` has its own loop and `_device_state` asks `stop()` before each sleep (`stopped` ends the wait, the rest `not run: stopped`); a disconnected test is marked `aborted` before the wait (`_override` does not repeat a state it already has); after a stop at once `_after` touches nothing on the device (no wait, no boot-id read, no second restore); a stop during the final restore gives `restored` False with the problem `restore stopped at once` (exit 4); `run-started` is the first event, before the boot-id read and `keep_screen_on`. Own run `python3 -m unittest tests.test_engine tests.test_runlog`: 57 tests OK. Open for the product owner: exit 3 for a run-log write failure (FR-R8 does not list it; kept as the `run log` problem only).

## Handoff (READ FIRST if resuming)
- Step 5 review leftovers for the builders of 5e, 5f and 5g (lead, 2026-12-16; read with their Contracts): (a) `screens.open_screen` and `check_marker` can raise `DeviceTimeout` from the dump's `cat` (5a): in 5g a `DeviceTimeout` from `open_screen` during a reopen counts as one failed reopen (FR-K2, limit 3), not as a test error; in 5e a `DeviceTimeout` from `check_marker` gives a `reopen` or a note. (b) `stress_app.offline.undo` turns the radios back on; 5g calls `guard.rebaseline()` after `undo` too, not only after a new stressor's `apply`, or the next `Guard.check()` "puts back" Wi-Fi off. (c) "in front" always means the package owning the front activity (`screens._front(device)[0]`), never a class-name prefix (5d R1): 5e `Boundary` ("front not in the package", roam) too. (d) 5b: `events.position(script, injected)` and `count_events` count input events only (RunCmd/UserWait cost Monkey events but are not events), so `sent += events.position(script, result.injected)`; the Contract line "position with 15 injected is inside the second Drag" is a wording slip (by the cost table 15 is the end of the first Drag). (e) 6a public extras not in the Shared names (once 6a merges): `LogScanner(..., pids=None)`, `parse_line`, `seconds`, `reset_heap_dumped`, `analysis_running`, `LeakWait.waiting`/`.timed_out`, `Keeper.store_lines` (can return several lines joined by `\n`). (f) `stress_display` and `stress_app` results carry `reopen` False except `permission_revoke` and `process_death` which set it when they took effect; 5g re-reads the safe area after a `display` stressor.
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
- Step 3e (branch `T-001--s3e`): done, waits for verifier and review. Steps 4b (`FakeDevice.emu`) and 6a (`stream`) may start after it merges. Note for them: fake `binary`/`emu_answers` are dicts keyed by the exact command; `streams` is a list of line lists.
- Step 3e follow-up (3e-2, small, edits `strata/adb.py`, `tests/fakes.py`, `tests/test_adb.py`, `tests/test_fakes.py`; **6a waits for it**, 6a leans on `stream`): R1 `LineStream.lines()` sets the ended flag in `finally`, so leaving the loop early makes `alive()` False while logcat still runs; set it only at real EOF or use `process.poll()`. R2 `stop()` never waits after `kill()` and never closes `process.stdout` (zombie and open pipe per stopped stream); wait, close in a try. R5 make `FakeStream.alive()` behave as the real one. R3 test the `wait` timeout then `kill` branch. R4 assert the exact stream argv. R6 stderr is discarded, so a failed stream ends silently: 6a's Contract should say how the reason is learned.

- Step 3d-2 (branch `T-001--s3d2`): done, ready for the gate and review. Touched only `strata/{device,capabilities,lock,rules}.py` and their tests plus `tests/test_journal.py`. New public name: `lock.windows_pid_alive(pid, ctypes_module)`. One test renamed (see Log). Windows behaviour needs manual check T3-1.
- Step 3d-2 review left (not blocking; fold into the next step that edits `strata/lock.py`, or into 3e-2's wave as 3d-3): R1 `_take_over` calls `self._refuse(self._read())` at `strata/lock.py:155` and `:159`; if the fresh holder releases before the read, a raw `FileNotFoundError` escapes `acquire`: use one helper that raises the same "appeared and vanished, try again" `Refused` in all three places, with a test. R4 the Windows setup test should compare `argtypes`/`restype` values, not only that they are set. R5 add a near-miss `ro.hardware` negative case (`ranchu_phone`). R2 (nit) the `now == dead` branch still uses `os.replace` after a manual delete.
- Step 3d-1 round 1 BOUNCED, fixed and MERGED 39b69da (old fix list kept for reference; review of d4a14ff; builder session `a7fc6abbaf18f8c53` or a fresh Sonnet builder from this list, worktree `.claude/worktrees/agent-a7fc6abbaf18f8c53`, branch `T-001--s3d1`). Blocking, both are regressions against base `T-001`:
  - R1 `strata/redact.py:21` the JWT lookbehind `(?<![\w\-])eyJ...` misses a JWT after URL encoding or a hyphen: `cb?id_token%3DeyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sigsig`, `data %22eyJ...%22`, `u=x-eyJ...` all leak (base redacts). Bound the token by shape (`eyJ[\w\-]{5,}\.eyJ[\w\-]{5,}\.[\w\-]*`, no lookbehind, or also allow `(?<=%[0-9A-Fa-f]{2})`); keep `wordeyJhbGci.abcdefg.hijklmn` and stack frames like `com.app.KeyJsonParser.parseValue.inner` untouched. Tests with `%3D` and `%22` before the token.
  - R2 `strata/redact.py:37` `\\` now ends an unquoted value, so `token=ab\/cdEF` becomes `token=<redacted>\/cdEF` (org.json writes `/` as `\/`; base64 tokens contain `/`). Stop only at a backslash right before a quote: value `(?:[^\s"'&,;})\]\\]|\\(?![\"']))+`. Test `token=ab\/cd` and a URL inside a JSON string.
  - Should: R3 `_QUOTED_VALUE` (redact.py:34) stops at an escaped inner quote: `password: "my \"long\" pass" end` and `{"password":"p@ss\"w0rd tail"}` leak the tail; let the value skip escaped characters. R4 a quoted value with no closing quote (logcat cut) must redact to the end of the line.
  - Nits to take if cheap: R5 `\bpass` redacts `pass: 3 of 5 tests` (require `=` or a non-numeric, non-boolean value); R7 `captures._tighten` follows symlinks (use `os.lstat`, skip `S_ISLNK`); R9 Handoff line placement. R6 (Digest with spaces around `=`) and R8 (nothing calls `make_private_folder(root=)` or `evidence_line(http_tags=)` yet: step 5 passes `root=`, 6a passes `http_tags=`) are notes.
  - Then: verifier, fresh reviewer, merge only when GREEN, `merge-ready`, SHA = `REVIEWED_SHA`.


- Step 4a (branch `T-001--s4a`, not merged): profile loader and `strata screens` done, 27 tests green in its own run. For 4c: `profile["_folder"]` is where `catalogue.proposed.json` goes; `profile["source"]` is validated when present (groups of `registry_pattern`: id, cls; `endpoint_pattern`: method, path); `strata/cli.py` has `parser()` with a `screens` sub-command, add `profile build` next to it; refusals are caught once in `main` (exit 2). `profiles.PROFILES` is the profiles folder; `load_profile` accepts a name, a folder or a `profile.json` path. Open data gap unchanged: `login_activities` is `[]` for MyEtisalat.
- Step 4a review left (merged; not blocking; fold into 4b/4c, which edit `strata/profile.py` or `cli.py`, or a small 4a-2): R1 [should] `strata/profile.py:272-281` unknown keys inside a catalogue entry's `open` object are not refused (a misspelt `extras` is silently ignored): `_check_unknown(opening, ("kind","url","activity","extras"), ...)` plus a subTest. R2 `gatedBy[].default` must be a bool and unknown `gatedBy` keys refused. R3 `file.resolve().parent.name` for the name fallback. R4 add `":"` to the name separators. R5 refuse `codesoul.rules` containing a path separator or `..` before 4d joins it. R6 wrap `reconfigure` in `try/except (ValueError, OSError)`. R7 text output of `screens` could show `expectedActivity` for parity with `--json`.
- Step 6b round 1 BOUNCED, fixed and MERGED cba42e1 (old fix list kept for reference; review of 3774fa7; builder session `a4ffd495cba7c8c55` or a fresh Sonnet builder, worktree `.claude/worktrees/agent-a4ffd495cba7c8c55`, branch `T-001--s6b`). Blocking:
  - R1 `strata/measure.py:188-195, 225-233, 290-299`: CPU is not per test. `utime+stime` from `/proc/<pid>/stat` counts from process start; the Meter keeps no starting value, so a test whose process outlives the previous test also reports that test's CPU and the launch and idle time before it (the reviewer got 108.78 s for a 100-event test, and about 109 s again for a second test on the same process). Fix: `start_test(pids=())` takes a starting reading in the same single call as the gfxinfo reset (`dumpsys gfxinfo <pkg> reset; echo ---strata---; cat /proc/<pid>/stat ... (or /dev/null); echo ---strata---; dumpsys meminfo <pkg>`, which also folds today's two start calls into one, NFR-3); count each pid as last reading minus its starting value; a pid first seen later counts from 0. The Contract's own 108.78 s test never calls `start_test` and stays unchanged. Add a test: a pid present at `start_test` with N ticks gives only the difference. Step 5 needs the optional `pids` parameter: note it in the 6b API line of the Contract.
  - Should: R2 `measure.py:192` a failed `gfxinfo reset` is silently ignored: register the figure (`("frames",)`) so the failure becomes a note. R3 `measure.py:283-287, 37-40` a missing or partial histogram or cause gives percentiles from part of the frames (or None) with no note; schema `metrics` wants null with a note: add `notes["percentiles"]` or None plus note.
  - Nits: R4 `clk_tck <= 0` raises ZeroDivisionError in `summary()`: refuse in `__init__` or fall back to 100. R5 use `int(pid)` in `boundary_command`. R6 `parse_gfxinfo` reads only the first process section: check the `[package]` header or comment it. R7 keep the Handoff block untouched (the lead owns it).
  - For the lead after merge: add to `docs/schema.md` `metrics`: `frames.janky`, `frames.jankyLegacy`, `frames.jankyLegacyPct`, `frames.causes.missedVsync`, `frames.causes.slowBitmapUploads`, `cpu.per1kEvents`, `memory.rssTrendMb`, `notes{figure: reason}`, `boundary()` returns `{rssMb, pssMb}`, `context()` returns `device, buildType, versionCode, backend, batteryTempStartC, batteryTempEndC, note, notes`.
  - Then: verifier, fresh reviewer, merge only when GREEN, `merge-ready`, SHA = `REVIEWED_SHA`.


- 3d-1 done on `T-001--s3d1`: `redact.evidence_line(..., http_tags=HTTP_TAGS)` exists (6a waits for it); `captures.make_private_folder(path, root=None)`. Run `python3 -m unittest tests.test_redact tests.test_captures`.
- Merged 2026-12-16 (lead, Sonnet 5.5): 6b `cba42e1`, 3d-1 `39b69da`; gate on `T-001` GREEN after each, no --reuse.
- Step 3d-1 review left (merged; fold into the next step that edits `strata/redact.py`, small 3d-5): R1 [should] `redact.py:21` JWT pattern needs a `eyJ` second segment: a 5-part JWE and a JWT whose payload starts `eyA` leak when no key name precedes them; anchor on the header instead (`eyJ(?:hbGci|0eXAi|raWQi|lbmMi|jdHki|6)[\w\-]*\.[\w\-]{2,}(?:\.[\w\-]*){1,3}`), tests for both. R2 [should] `redact.py:30` the `pass` exception skips any value starting with a digit (`pass: 9Kx7secret` stays in clear): skip only a plain count. R3 `Digest username = "u1"` (spaces around `=`) leaks: `(?=\w+[ \t]*=)`.
- Step 6b review left (merged; fold into step 5's Contract or a small 6b-2): R1 [should] a pid reused after the first boundary adds CPU from before the test: key each process by `(pid, starttime)` (field 22 of `/proc/<pid>/stat`), close the old life when it changes, set `atLeast`. R2 `start_test()` without pids counts from process start again: step 5 must call `start_test(pids)`, or the start call finds the package's pids itself. R3 check the package name against `^[A-Za-z]\w*(\.[A-Za-z]\w*)+$` in `Meter.__init__` (it goes into a shell string). R4 keep the "device call failed" reason when a boundary call fails; R5 skip the "no histogram" note when `total == 0`. Also still for the lead: the `docs/schema.md` `metrics` additions listed in the old 6b fix list above.
- Step 3e-2 (branch `T-001--s3e2` @ 6fe0fb8) BOUNCED once (stop-then-read ValueError, stderr drain thread, `reason()` after stop); fix list sent to the builder; Shared names updated (c3257b4 and 134b499). Open and acceptable: 3d-2 R5 `ranchu_phone` negative test is in the step 4a-2 builder's brief; 3d-2 R2 nit (`os.replace` after a manual lock delete) is left.
- Step 4b (branch `T-001--s4b` @ da31a84) BOUNCED once (build check failed open on unknown `lastUpdateTime`; a stale dump file could confirm a screen; snapshot answer not checked for `OK`; front activity not re-read after the dump); fix list sent to the builder. Notes for step 5: R8 a leftover `/data/local/tmp/strata-ui.xml` from a crashed session makes `restore()` report a problem every run (T-003 manual check, or the journal treats "file absent" as the target); R9 call `keep_screen_on` again after `after_logout` returns `continue`.
- Started 2026-12-16 after those merges: 4c (`T-001--s4c`), 4a-2 with 3d-4 (`T-001--s4a2`), both builders running, reviews not yet done.
- Merged 2026-12-16 (lead, Sonnet 5.5): 4a-2 with 3d-4 `f81faba`, 4b `2f3f5bc`; gate on `T-001` GREEN after each, no --reuse. 4c (`T-001--s4c` @ 257b513) is GREEN, reviewer was running; 3e-2 (`T-001--s3e2` @ 8c79f64) is GREEN, reviewer was running.
- Step 4b review left (merged; fold into a small 4b-2 or step 5's Contract): R8 [should] `screens.py:93-96` put the `cat` in `try/finally` with the `rm -f` in the `finally`, and run `rm -f` before `journal.change` so the journal's original state is always "absent" (also fixes the old R8 restore problem); test: `cat` times out, the next dump writes nothing, result not `confirmed`. R9 [should] test the branch where the screen changes to another capturable screen (`front("main","home")`, card-list dump gives `not-opened`), and make the reason name the screen actually shown, and say "the dump could not be read" when every dump failed. R10 [should] on a marker screen each 1 s interval does two front-activity reads and one `uiautomator dump`: dump less often (every 2 to 3 s, or after the activity has been in front one interval) and extend the NFR-3 bound test to the marker path. R11 `avd snapshot load` needs a longer timeout than 30 s (say 120). Step 5: `AppFacts` has no `last_update_time` field yet (the tests set it by hand); fill it at run start and call `keep_screen_on` again after `continue`.
- Step 4a-2 review left (merged; for step 4d at the latest): R1 `codesoul.rules` of `.`, `.. ` or `...` passes the check in `profile.py:203`: refuse any name made only of dots and spaces. R2 `gatedBy[].default` must now be a bool: 4d's Contract must say how an unknown default is written (leave out, or allow `null` here). Nits: unused `Stuck.reconfigure` in `tests/test_cli.py:70-82`, dead `message = ""` at `tests/test_profile.py:186`, add `""` to the `codesoul.rules` subTests, check the whole `usage` line in `tests/test_cli.py:66`.
- Step 3e-2 BOUNCED round 2 of 2 (review of 8c79f64, branch `T-001--s3e2`, worktree `.claude/worktrees/agent-aea5583b3699cfa7f`). Round 1 items R1 to R3, R5 to R7 and the 3d-3 work are all confirmed fixed and tested. One blocking finding, so the step goes one rung up (planner, Opus, writes the exact fix into this Handoff; then a fresh Sonnet builder): R8 `strata/adb.py:155-159` `stop()` can hang for as long as any other process holds the pipe (a grandchild that inherited stdout or stderr; a process that cannot be reaped), because CPython's `BufferedReader.close()` waits for the lock a blocked `readline()` holds. Reproduced: 4.7 s and 29.7 s with a real `sh -c` popen. A frozen `stop()` freezes the run ("one failure never stops the plan"). Fix the reviewer asked for: do not close stderr from `stop()`; let the drain thread close it in a `finally` at EOF, or close it only after `join(DRAIN_WAIT)` shows it ended; close stdout only when no read is in flight (or leave it to whoever hits EOF and have `lines()` return once `_stopped` is set); test with a real `os.pipe` whose write end stays open that `stop()` returns within 1 to 2 s, with the drain thread blocked and with a reader blocked in `lines()`. The existing test `test_stop_still_closes_the_pipes_when_the_process_cannot_be_reaped` passes only because its fake pipes never block. Nits: R9 copy the stderr deque under a lock or `list()` inside a try; R10 a one-line docstring on `FakeStream` (built with no lines it is already done, so `reason()` answers before `lines()` is read). **6a waits for this step.**
  - **Fix plan for round 3 (planner, Opus, 2026-12-16; fresh Sonnet builder in worktree `.claude/worktrees/agent-aea5583b3699cfa7f`, branch `T-001--s3e2` @ 8c79f64; do not merge into `T-001`).** Files: `strata/adb.py`, `tests/test_adb.py`, `tests/fakes.py`, `tests/test_fakes.py` only. No migration. Shared names line (3e) reworded by the planner: `stop()` never closes a pipe a read is waiting on; a waiting read ends when it returns and its line is dropped.
  - Cause: `stop()` closes `stdout`/`stderr` (`adb.py:155-159`); `BufferedReader.close()` takes the buffer lock that a blocked `readline()` (in `lines()`) or `read1()` (drain thread) holds, so it waits until the other end hits EOF, which a grandchild holding the write end delays without limit.
  - Options: (a) close only from the thread that reads (chosen: no waits, no leaks once the writer goes); (b) `os.close(fileno())` under the reader (unblocks reads on Linux but not reliably on macOS/Windows, and the buffer object stays half-open); (c) never close, leave to GC (leaks a pipe per stream for the whole run).
  - Design (exact):
    1. `LineStream.__init__`: add `self._guard = threading.Lock()`, `self._reading = False`, `self._stderr_lock = threading.Lock()`.
    2. `_drain_stderr`: wrap the loop in `try/finally`; the `finally` closes `self.process.stderr` (inside `try/except (OSError, ValueError, AttributeError): pass`). `self._stderr.extend(chunk)` runs under `with self._stderr_lock:`. The drain thread is the only code that closes stderr.
    3. `_capture_reason` (R9): `with self._stderr_lock: data = bytes(self._stderr)`, then decode as now. Keep `self._drain.join(DRAIN_WAIT)` (reason stays bounded to about 1 s).
    4. `lines()`: loop: `with self._guard:` if `self._stopped`: return; else `self._reading = True`. Then `try: raw = self.process.stdout.readline()` / `except (ValueError, OSError) as error: raw, failure = None, error` / `finally: with self._guard: self._reading = False; stopped = self._stopped`. If `stopped`: call `self._close_stdout()` and return (the line read, if any, is dropped; no error surfaces). If `failure`: raise it. If `not raw`: `self._ended = True`, return. Else yield the decoded line as now.
    5. New `_close_stdout()`: `try: self.process.stdout.close()` except `(OSError, ValueError, AttributeError)`: pass.
    6. `stop()`: keep the early return, the `_capture_reason()` call and terminate/wait 5/kill/wait 5. Replace `self._stopped = True` with `with self._guard: self._stopped = True; close_now = not self._reading`. Replace the `finally` loop with: `if close_now: self._close_stdout()`. Never touch stderr; never join the drain thread in `stop()` beyond what `_capture_reason` does.
    7. `tests/fakes.py` (R10): `FakeStream` docstring gains: "Built with no lines it is already done, so reason() answers before lines() is read." No behaviour change.
  - Contract (tests first; new ones must fail on 8c79f64 for the right reason, by timing, not by hanging: every blocking call runs in a `daemon=True` thread and the test waits with `join(timeout=...)`):
    - `test_stop_returns_quickly_while_the_drain_thread_is_blocked_on_a_held_stderr`: `os.pipe()` for stderr, write end kept open; `FakeProcess(b"", stderr=<read end>)` with `process.poll = lambda: None`; call `stream.stop()` in a daemon thread, `join(2)`; assert the thread is not alive (stop returned) and `process.stdout.closed`. Then close the write end, `stream._drain.join(2)`, assert the stderr read end is closed (the drain closed it at EOF).
    - `test_stop_returns_quickly_while_a_reader_is_blocked_in_lines`: `os.pipe()` for stdout, write end kept open, write `b"one\n"`; reader daemon thread collects `list(stream.lines())` into a list and records any exception; wait until it has `"one"` (poll the list with a `threading.Event` set after the first line, `wait(2)`); stop in another daemon thread, `join(2)`, assert it returned; assert `stream.alive()` is False. Then write `b"late\n"` and close the write end; join the reader (2 s): it ended, collected exactly `["one"]`, raised nothing, and the stdout read end is closed.
    - `test_stop_returns_quickly_when_a_real_child_leaves_a_grandchild_holding_the_pipes` (`@unittest.skipUnless(os.name == "posix", ...)`): `subprocess.Popen(["sh", "-c", "echo one; (sleep 3) & exec sleep 30"], stdout=PIPE, stderr=PIPE)` passed through `stream_of`; read the first line, start a reader daemon thread on `lines()`, call `stop()` in a daemon thread, `join(2)`, assert it returned and `process.poll() is not None`. Do not wait for the grandchild.
    - `test_reason_copies_stderr_while_the_drain_thread_writes` (R9): `FakeProcess(b"", stderr=b"boom", code=1)`; `stream._drain.join(2)`; the test takes `stream._stderr_lock`, calls `stream.reason()` in a daemon thread, `join(0.2)` and asserts the thread is still waiting (the copy is taken under the lock); releases the lock, `join(2)`, asserts the thread ended and the reason contains `"boom"`.
    - `test_fake_stream_with_no_lines_answers_reason_before_lines_are_read` in `tests/test_fakes.py`: `FakeStream([], reason="x").reason() == "x"` (pins the docstring of R10).
    - Existing tests to update before the first run: `test_stop_still_closes_the_pipes_when_the_process_cannot_be_reaped` (`test_adb.py:277`): add `stream._drain.join(2)` before asserting `process.stderr.closed` (stderr is now closed by the drain thread, not by `stop()`). `test_a_pipe_closed_by_stop_during_a_read_ends_the_loop_cleanly_but_other_errors_surface` (`:211`) must still pass unchanged (stop is called during a read, so it does not close; the ValueError ends the loop because `_stopped` is set). All other StreamTest tests must pass unchanged.
  - Builder runs only: `python3 -m unittest tests.test_adb tests.test_fakes`; the whole `tests.test_adb` must finish in under 10 s. The verifier runs the gate: `sh scripts/agent/gate.sh T-001`.
  - Definition of Done: the five new tests and all existing tests pass; no test leaves a non-daemon thread; `stop()` contains no `close()` of stderr and closes stdout only when no read is in flight; Log line and a Handoff line written; commit on `T-001--s3e2` as `T-001 step 3e-2 round 3: stop never closes a pipe a read waits on`; then verifier, fresh reviewer, merge by the lead only when GREEN.
- Step 4c (`T-001--s4c` @ 257b513) BOUNCED round 1 of 2: R1 [blocking] one unreadable non-registry file (Latin-1 .java, dangling symlink) stops the whole build: skip with a note; R2 case-insensitive repo path check (use `samefile`); R3 notes that blockedTexts are only listed and that `no_capture_words` is empty; R4 read every `*.xml` in `values/` and `values-ar*`; nits R5 to R8. Fix list sent to the builder (SendMessage, same worktree `.claude/worktrees/agent-a376c9275cd12c3f2`). Merge notes: `strata/cli.py` merges cleanly with T-001; `tests/test_cli.py` and the task file conflict (keep both sides); run the gate on `T-001` after the merge.
- Merged 2026-12-16 (lead, Sonnet 5.5): 4c `d8c6c93` (after 1 bounce; reviewed SHA c819291); gate on `T-001` GREEN, no --reuse.
- Step 4c review left (merged; fold into 4d, which edits `strata/build_profile.py`, or a small 4c-2): R9 [should] `build_profile.py:83` and `:47-48` an absolute `source.registry_file` (or `../x`) points outside the repo and `_rel` raises an uncaught ValueError (traceback, exit 1, not a refusal): refuse an absolute path or one that leaves the repo in `_registry` or `profile._source_block`, like the 4a rule for `codesoul.rules`; test. R10 [should] `os.walk` skips an unreadable folder silently: pass `onerror=` and add a "Skipped <dir>: cannot read" note; POSIX-only test. R11 [should] `tests/test_build_profile.py:218` `os.symlink` needs rights on Windows: guard like `tests/test_captures.py:116` or skip only that part. R12 skip anything that is not a regular file (a named pipe called `*.kt` blocks the read) and files over a few MB, each with a note. R13 `urllib.parse.quote(ident, safe="")` for the id in `deeplink_template`. Round-1 R7 (regex time limit) is a note only: the profile is the owner's local file.
- Merged 2026-12-16 (lead, Sonnet 5.5): 3e-2 with 3d-3 `99602d4` (after 2 builder bounces, then planner fix plan a7e1d1f, round 3 reviewed SHA 2406a5e); gate on `T-001` GREEN, no --reuse. **6a is unblocked** (3d-1, 3e, 3e-2 merged).
- Step 3e-2 review left (merged; for 6a's builder and a small 3e-3): R11 [should, for 6a] a reader already inside `lines()` when `stop()` is called stays blocked until every holder of the write end lets go (an adb server forked by this client): 6a must read `lines()` on a daemon thread, or start the server (`adb start-server`) before streaming, so a stuck read never blocks the run. R12 `_drain_stderr`: move `read = getattr(pipe, "read1", None) or pipe.read` inside the `try` (an injected popen with `stderr=None` kills the thread with a traceback). R13 rename `test_a_pipe_closed_by_stop_during_a_read_ends_the_loop_cleanly_but_other_errors_surface` (stop no longer closes a pipe during a read). R14 record an exception from the `stop()` thread in the grandchild test and assert none. R15 `reason()` sets `_reason_read` before the up-to-1 s capture: set it after, or lock, if 6a calls it from two threads. Still open and acceptable: 3d-2 R2 nit (`os.replace` after a manual lock delete).
- Step 5c (branch `T-001--s5c`): done, waits for verifier and review. Only `strata/stress_display.py`, its test and fixtures. 5g imports `stress_display.STRESSORS`; every result has `reopen` False.
- Step 5f (branch `T-001--s5f`): done, waits for verifier and review. Only `strata/engine.py`, `strata/runlog.py` and their tests. 5g imports `engine.Session` (via `run_plan`) and `RunLog`; it emits its own `test-started` and `test-ended`, makes the folder with `runlog.test_folder`, and reads `maxSeconds` from the test dict. Choices: see the 5f Log line. Round 2 (review R1 to R11) done: a log failure never skips a restore, the engine returns a summary instead of raising (status `interrupted`, error in `reason`) except for a `KeyboardInterrupt` outside a test, which is raised after restore and `run-ended`; duplicate test ids are refused; `problems` carry the test id of per-test restore problems. Waits for verifier and review again.
