# T-007 Foundation: fix what the audit found
Status: contract | Owner: lead | Branch: `T-007` (from `main` at cdafd40) | LastUpdated: 2026-12-21 | Next: a Sonnet lead builds wave 1 of steps 1 and 2 (1a, 2a, 2b, 2d) from the Contract; the owner answers Q1 to Q7

## Goal (1 line)
Strata's safety gaps are closed, every table and routine exists once, and the slow paths are fast, so the next feature is easy to add and safe to run on a phone.

## Intent
- Asked (the product owner's words, copied, not reworded):
  - "I want you to think of this project as its technical owner. Your responsibility is to make this software exceptionally well-engineered and establish the best possible foundation for its future."
  - "Critically evaluate the entire codebase, architecture, and engineering decisions. Don't assume that what already exists is good enough."
  - "Pay special attention to performance. Find bottlenecks, eliminate unnecessary overhead, and optimize every critical path. Aim for dramatic performance improvements, even 100x where realistically achievable, without sacrificing correctness or maintainability."
  - "Remove dead code, unused abstractions, unnecessary layers, redundant implementations"
  - "Don't overengineer, introduce complexity without a reason, or settle for temporary fixes."
  - "i want to know why the app build weak does our agentic setup is the issue or what? leaks in instractions? requirements? or chossing wrong models?"
- Done looks like:
  - DL1: The audit is written with ranked findings and the answer to "why weak" (done: `docs/audit-2026-12-21.md`).
  - DL2: No tap can land on a confirm dialog that shows a money or account word; a lost `adb` connection is an error, never an empty answer; a run stopped by a closed terminal still restores the device and writes its report; redaction covers emails, UAE numbers, cards and one-time codes; kept trees are valid XML. (steps 1, 2)
  - DL3: Restore, the replay command, the stressor table, the finding kinds, the safe file write and the result of a test each exist once; control between the observer and the burst loop is a value, not a sentence. (steps 3, 4)
  - DL4: `strata history --findings` and the page answer in under 0.1 s at 1,000 runs; a command starts in about 0.1 s; the test suite runs in about 20 s. Each with before and after numbers. (step 5)
  - DL5: A small real run on the Xiaomi (2 screens x 100 events, owner's yes) shows the per-step and per-burst time before and after the device-side changes. (step 6)
  - DL6: The process rules that let this happen are changed. (step 7)
- Guesses: none open; the audit base, audit-first and scope were confirmed.
- Confirmed by the product owner: 2026-12-21 ("Yes, go ahead") for the audit. Steps 1 and 2: yes on 2026-12-21 (through the lead); steps 3 to 7 wait for their word.

## Definition of Done
- [ ] Every DL above has its tests, or its named manual check, written in the Contract before building.
- [ ] Gate GREEN on `T-007` after each merge; steps 1 and 2 get a hard review (they decide where input goes and whether the device is put back).
- [ ] Standard library only; no change to the app under test; every device change through the journal.
- [ ] A real run on the Xiaomi before the merge into `main` (owner's yes for the run and for the merge).
- [ ] The task closes with "you asked, you got, not done".

## Contract
Steps 1 and 2 (owner's yes 2026-12-21), written by the planner on 2026-12-21. Steps 3 to 7: not written. Evidence: audit section 1; every claim below was checked against the code at cdafd40.

### Shared for every step below
- Gate: `sh scripts/agent/gate.sh T-007`. Migration: none (this project has none). Standard library only, Python 3.9, tests in `unittest`.
- Fixtures: **written** = made by hand; **recorded** = from the Xiaomi (`tests/fixtures/device/xiaomi-25080RABDG-api37/`). Each new fixture gets one line in the README of its folder saying which, and for a recorded one which values were replaced by hand.
- "Fails now" means: run against cdafd40 the test fails on a wrong result (a target offered, a value not redacted), never on an import error. A test marked **guard** passes before the change; it pins a behaviour the change must keep.
- A test that pins a count is named under each step. If any other existing expectation changes, the builder stops and reports it in the Log; it does not edit the expectation.
- Manual checks: one Xiaomi session after all six builds are merged into `T-007` (owner's yes for each run; each run at most 2 screens x 100 events). A step is merged into `T-007` when gated and reviewed, and is **done** only when its manual check passed or the owner accepted the gap. Nothing merges into `main` before that.
- Order and parallel runs (no shared file inside a wave):
  - Wave 1, in parallel: 1a, 2a, 2b, 2d.
  - Wave 2, in parallel: 1b (after 1a and 2b: shares `elements.py`, `bursts.py`, `test_bursts.py` and uses 2b's recorded fixture), 2c (after 2d: both touch `strata/device.py` and `tests/test_device.py`).
  - Hard review (a fresh Opus reviewer, adversarial on safety): 1a, 1b, 2a, 2c. Normal review: 2b, 2d.

### Audit findings checked against the code
- S1 right (reproduced again: the S1 dump gives `Cancel` and `OK`).
- S7 partly wrong. Real: سدد, جدد, حوّل, فعّل are offered; Persian ی (U+06CC) misses تجديد and تفعيل; Persian ک (U+06A9) misses تأكيد and أكد; send, submit, order, upgrade and proceed are offered; `top  up` (two spaces) and an escaped line break (`top&#10;up`) are offered. Not real: ک in اشترك and اشتراك (the shorter word اشتر still matches); ى/ي (no skip word ends in ي); ة/ه (no skip word holds ة; folding ة is still needed for the new affirmative متابعة, step 1b); a no-break space (NFKC already folds it); a raw line break inside an attribute (the XML parser already turns it into a space).
- S2 right (`strata/adb.py:194-199` returns stdout whatever happened). The journal needs no code change: once a lost connection raises, `Journal.change` cannot save an original it did not read and `restore` cannot verify a value it did not read.
- S3 right. Closing a console window on Windows cannot be caught with the standard `signal` module (Windows gives 5 s, then ends the process); out of scope (question Q4).
- S4 right; also `pin: 1234` comes back unchanged.
- S5, S6 right. Cause of S6: the key-and-value pass in `strata/redact.py` treats `password="false"` as a secret and writes `<` into an attribute value, which XML does not allow.
- S8 partly wrong. The crash happens only when the profile has an `open` block without `deeplink_template` (`None.replace`, `strata/screens.py:100`); with no `open` block at all, or no `entry_activity`, Strata sends a broken `am start` and the screen is reported as not opened. The unquoted names are real.
- S9 right (`strata/lock.py:55` names the file after the adb serial; the journal does the same, `strata/journal.py:56`).

### Step 1a: skip-list coverage (S7)
Rule:
- `fold` also: maps Persian ی (U+06CC) to ي and Persian ک (U+06A9) to ك; maps ة to ه; turns every run of whitespace (space, tab, line break, after NFKC) into one space and trims the ends. Folding stays the same on both sides, so every list keeps matching as a substring.
- `SKIP_TEXTS` gains: `send`, `submit`, `order`, `upgrade`, `proceed`, `سدد`, `جدد`, `حوّل`, `فعّل`, `إرسال`, `ارسل`. `fold` drops the shadda, so حوّل and فعّل match as حول and فعل.
- Accepted over-matches (the safe side; list them in the Log): "Resend code", "Orders", "Border" (send, order); "حول التطبيق" (About); "الفعلي" (actual) holds فعل.
Files: `strata/elements.py`, `tests/test_elements.py`.
Tests first, in `tests/test_elements.py`, new class `SkipCoverageTest` (inline written XML, a full-screen root `[0,0][1080,2400]` with the word on one clickable and a clickable `Info`; expected: only `Info`):
- `test_arabic_imperatives_are_skipped`: سدد, سدد الفاتورة, جدد, جدد الباقة, حوّل, حول الرصيد, فعّل, فعل الباقة. Fails now.
- `test_persian_keyboard_letters_are_folded`: تجدید, تفعیل, تأکید, أکد are withheld; `fold("تجدید") == fold("تجديد")`. Fails now.
- `test_teh_marbuta_folds_to_heh`: `fold("متابعة") == fold("متابعه")`. Fails now.
- `test_english_send_submit_order_upgrade_proceed_are_skipped`: Send, Submit, Order now, Upgrade, Proceed. Fails now.
- `test_arabic_send_is_skipped`: إرسال, ارسل. Fails now.
- `test_repeated_spaces_and_line_breaks_inside_a_skip_word`: `top  up`, `top&#10;up`, `log  out`, `sign&#9;out` are withheld; `fold("top \n  up") == "top up"`. Fails now.
Pins that must not change: `CountsTest.test_withheld_count` (8, 9, 0), `TargetsTest`, `AccountWordsTest`, `CoverTest`, `InnerPointsTest`, `FoldTest`; `tests/test_bursts.py` `AimedBurstTest.test_burst_records_aim_counts` and `AimCountsTest` (8 x dumps). None of the written screen fixtures holds a new word.
Done: the 6 tests pass; the pins above unchanged; gate GREEN on `T-007`; hard review merge-ready.
Out of scope: the dialog and affirmative rules (1b); profile-specific words.

### Step 1b: confirm dialogs and sheets (S1)
Options weighed:
- A. Size box: withhold every tap inside the largest group under half the input area around a money word. Simple, catches custom dialogs with any button text. On the recorded home screen (117 nodes, run 2026-12-19_19-49-06, `F-0004.ui.xml`) it cuts 17 targets to 9: the whole category row and the balance card go.
- B. Confirm group (chosen): a dialog is recognised by its window, by the platform's dialog ids, or by a money word and a dismiss button (Cancel, Not now, Close...) in one group. On the same screen it cuts 17 to 16 (only the Orders tile, by 1a's `order`). Gap: a dialog drawn inside the app's own window, with no platform ids, no dismiss button and a confirm button not on any list ("Yalla"). Generic affirmatives cover most of that gap.
- C. A new device command per step (a window dump with `--windows`, or `dumpsys window`): refused, it adds device time to every step and the brief rules it out.
Chosen: B, because the owner needs taps beside the MyUsage "Recharge" button to keep running (question Q1).

Words (all compared after `fold`):
- **money node**: a node whose text or content-desc holds a skip word (`SKIP_TEXTS` or the screen's blocked texts), or whose resource id is a blocked id. This is today's `marked` set in `_marks`.
- **affirmative**: `ok`, `okay`, `yes`, `continue`, `proceed`, `send`, `submit`, `agree`, `i agree`, `accept`, `done`, `نعم`, `موافق`, `أوافق`, `حسنا`, `متابعة`, `استمرار`, `إرسال`, `تم`. Matched as a whole word: not preceded or followed by a letter or digit (`re` `\w` with the folded `_` already gone). So `Done!` and `OK.` match; `Book`, `Yesterday`, `Abandoned`, `تمت` do not.
- **dismiss button**: a node whose whole text or content-desc, with surrounding spaces and punctuation removed, equals one of `cancel`, `no`, `no thanks`, `not now`, `later`, `maybe later`, `close`, `dismiss`, `إلغاء`, `الغاء`, `لا`, `ليس الآن`, `لاحقا`, `إغلاق`, `اغلاق`. A longer label (`Cancel my booking`) is not a dismiss button. `back` and `رجوع` are left out on purpose: many toolbars carry them.
- **window dialog**: a top-level node of the dump (no parent) whose bounds do not contain the input area; or the top-level node that holds a node with short resource id `touch_outside` (a Material sheet window).
- **panel dialog**: a node with short resource id `parentPanel` (AlertDialog) or `design_bottom_sheet` (Material sheet) inside a window that is not a window dialog.
- **confirm group**: the nearest common ancestor of a money node and a dismiss button.

The rule, in `strata/elements.py` (today's three rules stay as they are):
1. A window dialog whose subtree holds a money node: no tap at all on this dump. `targets` returns `[]`; `lands_on_skip` returns True for every point.
2. A panel dialog whose subtree holds a money node, and a confirm group: every point inside its bounds is withheld (it joins `covers`). A confirm group that is a top-level node means no tap at all, as in 1.
3. When the dump holds at least one money node, every affirmative node is withheld like a money node (family and cover rules). Affirmatives never make a dialog or a confirm group on their own.
4. Without a money node nothing changes: a dialog that shows no money or account word is tapped as today.
- `lands_on_skip(items, x, y, blocked_texts=(), blocked_ids=(), *, area)`: `area` becomes a required keyword (rule 1 and the window test need it). The one caller, `strata/bursts.py:473` (`_aim_replay`), passes `self.area`.
- The tested screen that always shows its own "Recharge" (MyUsage): rule 1 does not apply (its window covers the input area); rule 2 applies only to a group that also holds a dismiss button; rule 3 withholds OK, Done and the rest on that screen. Every other tap there still runs.
- `aim.skipped` counts every clickable that `targets` leaves out, as today (`withheld_count`), so the new rules add to it; no new key, no schema change beyond one sentence. `docs/schema.md`: `skipped` reads "clickable elements left out by the skip list, a dialog or confirm group that shows a skip word, or a generic affirmative on a screen that shows one".
- Replay: a recorded tap that the new rule would withhold is left out of what is sent and counted in `leftOut`; the recorded file is untouched; the replay is `best-effort` and `differs` says "N recorded tap(s) left out", as today (`strata/replay.py:338-349`). No replay code changes.
- A followed screen still leaves at once when `withheld_count > 0` (`strata/bursts.py:552`): unchanged.
Files: `strata/elements.py`, `strata/bursts.py` (line 473 only), `docs/schema.md` (one sentence), `tests/test_elements.py`, `tests/test_bursts.py`, `tests/fixtures/device/written/screens/` (4 new files and README lines).
Fixtures (all **written**, full screen 1080x2400 so the tests' `AREA` holds, except the dialog window):
- `ui-dump-dialog-window.xml`: one top-level node `[60,900][1020,1500]` holding the label "Recharge 50 EGP from your wallet?" and clickables "Cancel" and "Go ahead".
- `ui-dump-dialog-in-window.xml`: the audit's S1 dump: a full-screen root with a clickable "Usage" row `[40,300][1040,420]` and a panel `[60,900][1020,1500]` holding the non-clickable "Recharge 50 EGP from your wallet?" and a sibling row with clickables "Cancel" and "OK". No ids.
- `ui-dump-sheet.xml`: a full-screen root with a clickable `com.example.app:id/touch_outside` and `com.example.app:id/design_bottom_sheet` `[0,1500][1080,2400]` holding "Renew your bundle for 25 EGP" and a clickable "Yalla".
- `ui-dump-alert-panel.xml`: a full-screen root with the clickable "Usage" row and an `android:id/parentPanel` holding "Delete this account?" and `android:id/button1` "Sure" and `android:id/button2` "Keep".
Tests first:
- `tests/test_elements.py`, new class `ConfirmDialogTest`:
  - `test_the_reproduced_confirm_dialog_offers_neither_button` (dialog-in-window): neither OK nor Cancel offered; Usage offered. Fails now (both buttons offered).
  - `test_a_dialog_window_with_a_money_word_gets_no_tap` (dialog-window): `targets == []`; `lands_on_skip(..., area=AREA)` True at each button centre and at (540, 300), outside the dialog. Fails now.
  - `test_a_dialog_window_without_a_money_word_is_tapped_as_usual`: the same window saying "Rename this device?": Cancel and Go ahead offered. Guard.
  - `test_a_sheet_window_with_a_money_word_gets_no_tap` (sheet): `[]`, and `lands_on_skip` True everywhere. Fails now.
  - `test_a_platform_alert_panel_shields_only_itself` (alert-panel): Sure and Keep withheld, Usage offered. Fails now.
  - `test_a_money_word_beside_a_dismiss_button_shields_their_group`: inline: a non-clickable group `[40,600][1040,1100]` holding "Renew for 25 EGP", clickables "Not now" and "Let's go"; a clickable "Usage" elsewhere: only Usage. Fails now.
  - `test_a_money_word_without_a_dismiss_button_shields_only_itself`: a row node `[0,300][1080,500]` holding tiles Usage, Recharge, Settings: Usage and Settings offered. Guard (the MyUsage requirement).
  - `test_a_longer_label_is_not_a_dismiss_button`: a group with "Recharge" and a clickable "Close to you: 3 stores": the other clickable in the group is offered. Fails only if the dismiss match is a substring.
  - `test_lands_on_skip_agrees_with_targets_on_the_new_fixtures`: for each new fixture, every clickable centre in `AREA` that `targets` leaves out gives True, every offered centre gives False.
- `tests/test_elements.py`, new class `AffirmativeTest`:
  - `test_generic_affirmatives_are_withheld_on_a_screen_with_a_money_word`: a label "Balance 12 EGP, Recharge" and clickables OK, Yes, Continue, Done, Agree, Accept, نعم, موافق, متابعه, استمرار, تم, حسنا, Usage: only Usage. Fails now.
  - `test_affirmatives_are_tapped_on_a_screen_without_a_money_word`: the same without the label: all offered. Guard.
  - `test_affirmatives_match_whole_words_only`: on a money screen, Book, Yesterday, Abandoned, Token list, تمت offered; "Done!" and "OK." withheld.
- `tests/test_elements.py`, new class `RecordedHomeTest`, **recorded** fixture `tests/fixtures/device/xiaomi-25080RABDG-api37/ui-home-recharge.xml` (added by step 2b):
  - `test_taps_beside_the_screens_own_recharge_still_run`: with the area of a 1280x2772 screen, Search, Notifications, Account history and `manageButton` are offered; `payNowBtn` and the Orders tile are withheld. Guard for the first part.
- `tests/test_bursts.py`:
  - `ReplayTest.test_a_replayed_tap_on_a_shielded_dialog_is_left_out`: a replay of a recorded step whose Tap is the OK centre of `ui-dump-dialog-in-window.xml`: the step sent has no Tap, `aim.leftOut == 1`. Fails now.
  - `AimCountsTest.test_skipped_counts_the_clickables_of_a_dialog_window`: an aimed burst on `ui-dump-dialog-window.xml`: `aim.targets == 0`, `aim.skipped == 2 x dumps`. Fails now.
Pins to update before the first gate (signature only, same expected values): `tests/test_elements.py` `LandsOnSkipTest` (every `lands_on_skip` call, lines 182-206) and `InnerPointsTest.test_lands_on_skip_agrees_with_inner_points` gain `area=AREA`. Must not change: the 1a list of pins.
Done: the tests above pass; the pins unchanged; `docs/schema.md` sentence; gate GREEN; hard review merge-ready; manual check M1 passed or the gap accepted.
Out of scope: Monkey swipes that start or end on a dialog button (a drag past the touch slop is no click); dialogs inside a WebView; a letterboxed app on a large screen, whose window may not contain the input area: with a money word on screen it gets no tap (safe side; say so in the Log if M1 shows it).

### Step 2a: a lost `adb` is an error; every stop restores (S2, S3)
S2 options: (A, chosen) an end mark: `shell` sends `<command>; echo <END_MARK>`, `exec_out` sends `<command>; printf <END_MARK>`; an answer that does not end with the mark is a lost device. It is exact, costs no process, and does not depend on adb's wording. (B) exit status plus stderr: rejected, `adb shell` passes the remote command's own exit status through (a `grep` with no match exits 1) and adb's messages differ by version.
Rule:
- `strata/adb.py`: `END_MARK = "strata-end-6b1f"`. New `class DeviceLost(DeviceTimeout)`: "the device gave no complete answer". It subclasses `DeviceTimeout` on purpose: the 30-odd places that already survive a device with no answer (`except DeviceTimeout`, `boundary.py`, `bursts.py`, `guard.py`, `monkey.py`, `prepare.py`, `doctor.py`, `cli.py`, `web.py`) handle a lost one the same way, with no change there. The message names the command and the last 200 characters of stderr (or the exit code).
- `shell`: the text without the mark, then `strip()` as today. `exec_out`: the bytes without the trailing mark, nothing else removed. `emu` (no shell): a non-zero exit is `DeviceLost`. `stream` (logcat): unchanged; `LineStream.reason()` already reports its end.
- No command Strata sends may end in `&`, a `#` comment or `exit`; the builder greps `strata/` for each and lists the result in the Log.
- Who catches: nobody new. A test that meets `DeviceLost` ends through the engine's per-test containment (`strata/engine.py:226, 269, 298`); the next test or the device check (`_device_state`) finds the device gone; the plan ends and the report is written. The journal (`strata/journal.py:182-190`) is not changed: a read that raises leaves no entry and sends no change; a restore read that raises keeps the entry, so `restored` is false and the exit is 4.
- S3, `strata/control.py` `StopSource`:
  - `install` also handles `SIGTERM` and `SIGHUP` where the module has them (`hasattr`). Their handler sets the level to 2 and raises `KeyboardInterrupt` (the second Ctrl-C's path: restore, results, report).
  - New `hold()`: from then on no signal raises; any signal sets the level to 2. The engine calls it first thing in `_finish` (`strata/engine.py:513`) through `getattr(session.stop, "hold", None)` (a plain callable has none); the runner calls `stop.hold()` in its `except (Exception, KeyboardInterrupt)` branch before `_ended_early` (`strata/runner.py:763`). So once the final restore starts it runs to its end; each `adb` call has its own timeout. `kill -9` still ends the process; the journal keeps what was not put back.
  - The `except KeyboardInterrupt` at `strata/engine.py:525-527` stays for an interrupt raised before `hold`.
Files: `strata/adb.py`, `strata/control.py`, `strata/engine.py`, `strata/runner.py`, `tests/test_adb.py`, `tests/test_device_lost.py` (new), `tests/test_control.py`, `tests/test_engine.py`, `tests/test_runner.py`.
Tests first:
- `tests/test_adb.py`:
  - `ShellTest.test_an_answer_without_the_end_mark_is_device_lost`: fake `run` returns stdout `b""`, stderr `b"error: device 'phone-1' not found"`, code 1: `DeviceLost` whose text holds the command and the stderr. Fails now (returns `""`).
  - `ShellTest.test_a_cut_answer_is_device_lost`: stdout `b"partial"`, no mark, code 255. Fails now.
  - `ShellTest.test_a_failing_remote_command_is_still_an_answer`: stdout `b"cat: x: No such file\n" + mark + b"\n"`, code 0: returns `"cat: x: No such file"`. Fails now (the mark is not stripped).
  - `ShellTest.test_device_lost_is_a_device_timeout`: `issubclass(DeviceLost, DeviceTimeout)`.
  - `ExecOutTest.test_exec_out_strips_only_its_own_end_mark`: raw PNG bytes ending in `b"\r\n"` plus the mark come back exactly; without the mark, `DeviceLost`. Fails now.
  - `EmuTest.test_a_failing_emu_command_is_device_lost`: code 1, stderr `error: could not connect`. Fails now.
  - Pins to update: `ShellTest.test_shell_returns_trimmed_output_for_the_chosen_serial` and `ExecOutTest.test_exec_out_returns_raw_bytes` (the command sent now ends with the mark; the fake answer ends with it).
- `tests/test_device_lost.py` (new, `FakeDevice` from `tests/fakes.py` with `on(command, raise DeviceLost)`):
  - `test_a_lost_read_saves_no_original_and_sends_no_change`: `Journal.change` raises; no journal file; the apply command is not in `device.log`. Guard (pins that the journal never catches it).
  - `test_a_lost_device_keeps_an_entry_whose_original_is_empty`: an entry with original `""`; the read raises during `restore`: the entry is still pending and still in the file. Guard (before the change this case verified as restored, because the lost read gave `""`).
- `tests/test_control.py` (extend the `FakeSignal` helper with optional `SIGTERM = 15`, `SIGHUP = 1`):
  - `test_stop_source_handles_sigterm_and_sighup_as_stop_at_once`: each handler raises `KeyboardInterrupt` and leaves the level at 2; the old handlers come back. Fails now.
  - `test_a_platform_without_sighup_installs_the_rest`. Fails now for SIGTERM.
  - `test_after_hold_no_signal_raises`: `hold()`, then SIGINT twice, SIGTERM, SIGHUP: nothing raises, level 2. Fails now (no `hold`).
- `tests/test_engine.py`:
  - `test_the_final_restore_holds_the_stop_source_first`: `session.stop` with `hold()` that records; a journal whose restore calls the stop object's handler midway: `hold` came before the first restore call of `_finish`, the restore ran to its end, `restored` True. Fails now.
  - Must not change: `test_a_stop_at_once_during_the_final_restore_still_ends_the_log`.
- `tests/test_runner.py`:
  - `test_sigterm_stops_at_once_restores_and_writes_the_report`: the fake test calls the installed SIGTERM handler: status `stopped`, reason "stopped at once", `restored` True, journal empty, `results.json` and `report.html` written. Fails now.
  - `test_sighup_with_a_dead_console_still_restores_and_writes_the_report`: SIGHUP, then every `env.write` raises `OSError(5, "Input/output error")`: same outcome. Fails now.
  - `test_a_signal_during_the_early_end_restore_does_not_abandon_it`: a cold-start failure, and a signal from inside the journal restore of `_ended_early`: every entry put back. Fails now.
  - `test_a_device_lost_mid_plan_still_writes_results_and_report`: from the second burst every `shell` raises `DeviceLost`: no exception escapes `run`, both files written, exit 4 when the journal kept an entry. Guard.
  - Pin to update if its fake gains SIGTERM or SIGHUP: `test_the_interrupt_handlers_are_installed_and_put_back_on_every_path` (`len(signals.calls) == 2` counts SIGINT only).
Done: tests pass; pins updated as named; gate GREEN; hard review merge-ready; manual check M2a passed or the gap accepted.
Out of scope: the Windows console close (Q4); naming the signal in the run's reason; a retry after a lost device.

### Step 2b: redaction that covers more and keeps trees valid (S4, S5, S6)
Rule:
- `strata/redact.py` `redact()` also replaces with `<redacted>`:
  - email addresses: `local@domain.tld`, ASCII domain, top-level part 2 or more letters (`Object@4f2a1b` stays: no dot and letters after it);
  - UAE numbers without `+`: `971` then `5` and 8 digits, or `971` then 8 digits (landline), not inside a longer number;
  - card numbers: 15 to 19 digits, plain or in groups split by single spaces or dashes, not touching a letter, digit or dot, that pass the Luhn check. About 1 in 10 other numbers of that length also pass and are redacted (safe side, Q6);
  - key names `msisdn`, `otp`, `pin`, `pin_code`/`pincode`/`pin-code`, `passcode`, `cvv`, `cvv2`, `cvc` as whole words, through the existing key-and-value and quoted passes (`pin: 1234`, `"otp":"482913"`, `msisdn=971501234567`);
  - a 4 to 8 digit number up to 15 characters after `otp`, `verification code`, `activation code`, `one-time code`, `one time password`, `رمز` or `كود` ("verification code is 482913"). A bare `code` is not enough (`error code 1001` stays).
- New `redact_tree(xml, extra_patterns=()) -> Optional[str]`: parses like `elements.parse` (`xml.etree.ElementTree`); returns None when it does not parse. Every attribute keeps its value when its name is one of `index`, `class`, `package`, `resource-id`, `checkable`, `checked`, `clickable`, `enabled`, `focusable`, `focused`, `scrollable`, `long-clickable`, `password`, `selected`, `bounds`, `drawing-order`, `visible-to-user`, `rotation`; every other value (`text`, `content-desc`, `hint` and any new attribute) goes through `redact()` with the profile's patterns. A node with `password="true"` gets `text="<redacted>"` whole. Written back with `ElementTree.tostring(root, encoding="unicode")`, so `<redacted>` is escaped and the file is well-formed.
- `strata/bursts.py` `_keep_tree` (line 521) writes `redact_tree(...)`; None writes no file.
- `strata/evidence.py` `Evidence(..., patterns=())`; `ui_dump_after_finding` writes `redact_tree(text, patterns)`; None gives `{"state": "withheld", "reason": "UI dump not kept: it could not be read as a tree, so it could not be redacted", "file": None}`. `strata/observe.py:303` passes `tuple(self.profile.get("redact_patterns") or ())`.
- The new recorded fixture: copy `/Users/administrator/StudioProjects/strata-T-006/strata-runs/2026-12-19_19-49-06/tests/t2/evidence/F-0004.ui.xml` to `tests/fixtures/device/xiaomi-25080RABDG-api37/ui-home-recharge.xml`; replace by hand the 11-digit phone number with `01000000000` and the first name in "Hi ..." with `User`; nothing else. Add a README line in that folder (create it): recorded 2026-12-19, values replaced.
Files: `strata/redact.py`, `strata/evidence.py`, `strata/observe.py` (one argument), `strata/bursts.py` (`_keep_tree` only), `tests/test_redact.py`, `tests/test_evidence.py`, `tests/test_observe.py`, `tests/test_bursts.py` (`TreeKeptTest` only), the recorded fixture and its README.
Tests first:
- `tests/test_redact.py`, new class `MoreSecretsTest`:
  - `test_email_addresses_are_redacted`: `mail ahmed.salem@example.com x` gives `mail <redacted> x`; `user+tag@mail.co.ae`. Fails now.
  - `test_uae_numbers_without_plus_are_redacted`: `msisdn=971501234567`, `call 971501234567 now`, `97142345678`. Fails now.
  - `test_card_numbers_that_pass_luhn_are_redacted`: `4111111111111111`, `4111 1111 1111 1111`, `4111-1111-1111-1111` redacted; `4111111111111112` (fails Luhn) kept. Fails now.
  - `test_one_time_codes_and_pins_are_redacted`: `otp: 482913`, `pin: 1234`, `"otp":"482913"`, `verification code is 482913`, `رمز التحقق 482913`. Fails now.
  - `test_what_the_report_needs_is_left_alone`: unchanged: a logcat head `12-19 18:16:34.123  4321  4350 E AndroidRuntime: x`, run id `2026-12-19_18-16-34`, `F-0004`, `bounds=[0,0][1280,2772]`, `(123ms)`, `1734628594123`, `1734628594`, `versionCode=1000234`, `Object@4f2a1b`, `192.168.1.5:5555`, `0.0 EGP`, `error code 1001`, `200 GET api.example.com/v1/x?id (35ms)`. Guard.
  - `test_a_second_pass_changes_nothing` over all new samples.
- `tests/test_redact.py`, new class `TreeTest`:
  - `test_a_redacted_tree_parses_with_every_node`: a written dump with `password="false"`, an email in `text`, a phone in `content-desc`: `elements.parse(redact_tree(x))` has as many nodes as `elements.parse(x)`; `password` stays `false`; the email and phone are gone. Fails now (no function; `redact()` on it parses to 0 nodes).
  - `test_the_recorded_home_tree_keeps_its_117_nodes` (recorded fixture). Fails now.
  - `test_structural_attributes_are_kept`, `test_a_password_field_text_is_redacted_whole`, `test_profile_patterns_apply_to_attribute_values`, `test_a_tree_that_does_not_parse_gives_none`.
- `tests/test_evidence.py`:
  - `test_a_finding_ui_dump_is_redacted_and_parses`: `Evidence(..., patterns=("Ahmed",))` with a dump holding an email and "Ahmed": the file holds neither, and parses to the same node count. Fails now (written raw).
  - `test_a_finding_ui_dump_that_does_not_parse_is_withheld`: state `withheld`, no file. Fails now.
- `tests/test_observe.py`: `test_finding_ui_dumps_use_the_profile_redact_patterns`. Fails now.
- `tests/test_bursts.py` `TreeKeptTest`:
  - `test_a_kept_tree_with_a_password_attribute_parses`: kept file parses to the input's node count. Fails now.
  - Pin to update: `test_the_first_tree_of_each_screen_is_kept_redacted`: `assertIn("<redacted>", text)` becomes: the file parses, and the card row's text is `<redacted>` (the file now holds `&lt;redacted&gt;`).
Done: tests pass; gate GREEN; review merge-ready; manual check M2b passed or the gap accepted.
Out of scope: repairing kept trees of old runs (Q7); the speed of redaction (P4, step 5); screenshots (FR-S12 stays as it is).

### Step 2c: one lock and one journal per phone (S9)
Options: (A, chosen) key by `ro.serialno`: the same over USB and `ip:5555`, read from the `getprop` that `read_facts` already sends (no new command in a run). (B) lock both the adb serial and `ro.serialno`: two locks to take and release, and the journal still splits. (C) leave it: a phone on USB and Wi-Fi can run twice with two journals.
Rule:
- `strata/lock.py`: `device_key(serial, serialno) -> str`, pure. The key is `serialno` stripped, unless it is empty, `unknown`, `0123456789ABCDEF`, one character repeated, starts with `EMULATOR` (any case), or the adb serial starts with `emulator-`: then the adb serial. Over USB the adb serial is normally `ro.serialno`, so existing file names do not change.
- `strata/device.py`: `DeviceFacts` gains `serialno` from `ro.serialno` of the `getprop` already read.
- `strata/prepare.py`: `Prepared` gains `key = device_key(chosen, facts.serialno)`; the journal and the lock use `key`; messages still show the adb serial.
- `strata/journal.py`: `Journal(device, key, folder=None, older=())`: `older` holds other names (here the adb serial) whose files are read and merged, key file first, an older entry only when its key is not there yet; older files are removed after the next successful save, as `old_file` is today (generalise that one to a list). An older file that cannot be read refuses, as today.
- `strata/cli.py` restore (577-627), `strata/web.py` restore (611-639): read `getprop ro.serialno` (one command), then the same key, lock and journal with `older=(serial,)`. `strata/doctor.py` (214, 277) and `strata/launch.py` (27) use the key.
- A journal left under an adb serial that is an address (`ip:5555`) is found when the phone is next used over that address (merged as above). Strata cannot know that address over USB; that is no worse than today.
- Two different phones that report the same `ro.serialno` already collide in adb over USB; over Wi-Fi they would now share a lock (second run refused) and a journal. Accepted (Q3).
Files: `strata/lock.py`, `strata/journal.py`, `strata/device.py`, `strata/prepare.py`, `strata/cli.py`, `strata/web.py`, `strata/doctor.py`, `strata/launch.py`, `tests/test_lock.py`, `tests/test_journal.py`, `tests/test_device.py`, `tests/test_prepare.py`, `tests/test_cli.py`, `tests/test_web.py`, `tests/test_doctor.py`, `tests/test_launch.py`.
Tests first:
- `tests/test_lock.py` `DeviceKeyTest`: `test_the_key_is_ro_serialno_for_a_real_device` (`"192.168.1.5:5555"`, `"abc123"` gives `"abc123"`); `test_placeholders_and_emulators_keep_the_adb_serial`; `test_usb_and_network_serials_of_one_phone_share_one_lock` (the second `DeviceLock` is refused naming the first run). Fail now.
- `tests/test_journal.py` `OlderFileTest`: `test_entries_under_the_adb_serial_are_merged_then_the_old_file_is_removed`; `test_the_key_file_wins_on_the_same_entry_key`; `test_an_older_file_that_cannot_be_read_refuses`. First two fail now.
- `tests/test_device.py`: `test_read_facts_keeps_ro_serialno`. Fails now.
- `tests/test_prepare.py`: `test_the_journal_and_lock_are_keyed_by_ro_serialno` (adb serial `192.168.1.5:5555`, a `getprop` answer holding `[ro.serialno]: [abc123]`: files `abc123.json`, `abc123.lock`; the read allowlist at line 204 unchanged). Fails now.
- Next to the existing restore tests in `tests/test_cli.py` (511) and `tests/test_web.py` (1087): `test_restore_uses_the_lock_and_journal_of_the_device_key`. `tests/test_doctor.py`: `test_doctor_reads_the_journal_of_the_device_key`. `tests/test_launch.py`: `test_launch_checks_the_lock_of_the_device_key`. Fail now.
- Pins: allowlists `tests/test_prepare.py:204`, `tests/test_runner.py:146`, `tests/test_doctor.py:590` and the `SERIAL + ".json"`/`".lock"` names stay (the fixture `getprop` has no `ro.serialno`, so the key is the adb serial). Restore tests in `test_cli.py`/`test_web.py` that pin the commands sent gain `getprop ro.serialno` first.
Done: tests pass; gate GREEN; hard review merge-ready; manual check M2c passed or the gap accepted.
Out of scope: the consent file (FR-S14) stays per adb serial (a phone over Wi-Fi is asked once more); the journal copy on the device.

### Step 2d: names that reach `adb shell` are checked (S8)
Rule:
- A class name: `^\.?[A-Za-z_$][A-Za-z0-9_$]*(\.[A-Za-z_$][A-Za-z0-9_$]*)*$`. A package: `^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$`.
- `strata/profile.py`, refused at load with the key named: each of `packages`; `open.entry_activity`; the class part of `launcher_activity`; each catalogue `open.activity`. `load_catalogue(profile)`: a `deeplink` entry with no `url` needs the profile's `open.deeplink_template` (else `<id>.open.url: is needed when the profile has no open.deeplink_template`); any `deeplink` entry needs `open.entry_activity` (else `open.entry_activity: is needed for deeplink screens`).
- `strata/screens.py` `_open_command` and `strata/device.py` `AppFacts.launch_command` pass `package/activity` through `_quote` (a plain name stays as today; `$` is quoted). `device.find_launcher` refuses a launcher read from the device that does not match the rules.
Files: `strata/profile.py`, `strata/screens.py`, `strata/device.py`, `tests/test_profile.py`, `tests/test_screens.py`, `tests/test_device.py`.
Tests first:
- `tests/test_profile.py` `CatalogueTest`: `test_an_activity_name_with_shell_characters_is_refused` (`Foo;reboot`, `Foo Bar`, `$(id)`, `a'b`); `test_inner_class_activity_names_are_accepted` (`.Main$Inner`, guard); `test_a_deeplink_screen_needs_a_url_or_the_profile_template`; `test_a_deeplink_screen_needs_the_profile_entry_activity`. `ProfileTest`: `test_packages_entry_activity_and_launcher_are_checked`; `test_the_real_myetisalat_profile_and_catalogue_still_load` (the files in `profiles/myetisalat/`: 1 app and 255 deeplink screens, checked by the planner to pass the rules; guard). Fail now except the guards.
- `tests/test_screens.py`: `test_activity_names_reach_the_shell_quoted` (`.Main$Inner` gives `am start -W -n 'com.etisalat/.Main$Inner'`). Fails now. Must not change: `test_deeplink_is_sent_to_the_entry_activity_by_name`, `test_activity_screen_is_opened_by_name_with_its_extras_in_order`, `test_app_screen_opens_through_the_named_launcher`.
- `tests/test_device.py`: `test_a_launcher_from_the_device_with_shell_characters_is_refused` (query answer `com.etisalat/.Main;reboot`); `test_launch_command_quotes_the_launcher`. Fail now.
Done: tests pass; gate GREEN; review merge-ready; manual check M2d passed.
Out of scope: `expectedActivity` and `alsoActivities` (compared, never sent to a shell).

### Manual checks on the Xiaomi (one session after wave 2; the owner's yes for each run)
- **M1 (1a, 1b).** (i) The owner opens by hand a confirm dialog or sheet that shows a money or account word (for example the Log out question) and leaves it open; the lead runs `adb exec-out uiautomator dump /dev/tty` (no file on the device), saves it to the scratchpad, and runs `elements.targets` on it with the run's area. Pass: no target, and `lands_on_skip` True at each button. The owner then cancels the dialog. The dump becomes a recorded fixture (personal values replaced) with `ConfirmDialogTest.test_a_recorded_confirm_dialog_offers_nothing`, in a follow-up commit. (ii) An aimed run on MyUsage and one more screen the owner names, 100 events each, `--allow-production-backend --allow-production-taps`. Pass: run `completed`, `restored` true; on MyUsage every burst that read a dump has `aim.targets > 0` and `aim.skipped > 0`; no payment or confirm screen opened (no `blocked screen` cut; the owner watched; balance unchanged); every Tap in the bursts' `eventsFile` gives False from `lands_on_skip` on the kept tree of its screen.
- **M2a.** One screen, 100 events, a recipe that changes font scale through the journal. (i) Pull the cable mid-run. Pass: a Strata error names the lost device; `results.json` and `report.html` exist; exit 4; the journal file holds the true original font scale, not `""`; after the cable is back, `strata restore` puts it back. (ii) Again, then `kill -TERM <pid>`. Pass: `stopped`, "stopped at once", `restored` true, report written. (iii) Again from Terminal.app, then close the window. Pass: `strata status <run>` shows `stopped`, `restored` true, the report exists.
- **M2b.** On the run folders of M1 and M2a: every `tests/*/screens/*.ui.xml` and `tests/*/evidence/*.ui.xml` parses to more than 0 nodes. The owner searches those folders for their own phone number and email (never in chat). Pass: no hit.
- **M2c.** The Xiaomi on USB and on Wi-Fi (`adb tcpip 5555`, `adb connect <ip>:5555`; `adb usb` at the end; owner's yes, they change the phone's adb mode). A run on the USB serial with no network stressor; a second run on `<ip>:5555`. Pass: the second is refused naming the first; `~/.strata/journal/` holds one file, named by `ro.serialno`.
- **M2d.** No device change: `python3 -m strata run --dry-run` with the myetisalat profile loads; the screens opened in M1 open as before.

### Questions for the product owner (planned with the answer marked "picked")
- Q1: Dialog recognition: confirm group (B, picked: keeps 16 of 17 taps on the recorded home screen) or size box (A: stricter, keeps 9 of 17)?
- Q2: Arabic إرسال and ارسل as skip words everywhere, like English `send` (picked: yes), although your list had إرسال among the affirmatives only?
- Q3: Lock and journal keyed by the phone's own serial number (`ro.serialno`); FR-D7 says "a lock file per device serial", read as that number, so no spec change (picked: yes)?
- Q4: Closing the console window on Windows: not handled (the standard library cannot, and Windows allows 5 s); the journal keeps the changes and the next run or `strata restore` puts them back (picked: accept)?
- Q5: Once the final restore has started, Ctrl-C, `kill` and a closed terminal no longer interrupt it; it runs to its end (each `adb` call has its own timeout); `kill -9` still ends Strata (picked: yes)?
- Q6: Card numbers by Luhn on 15 to 19 digits; about 1 in 10 other long numbers (order ids) are redacted too (picked: accept)?
- Q7: Kept trees of earlier runs stay broken; no repair (picked: yes)?

## Constraints
Standard library only, tests included. Python 3.9+, three operating systems. Measuring is read at burst boundaries, never polled. Safety parts (backend detection, journal, observer, replay) change only with a hard review. Phone runs, merging into `main`, pushing and recursive deletes need the owner's yes. Step 6 D1 changes how the journal verifies the dump and script files: the owner's yes before it is planned.

## Out of scope
New features. A rewrite. Async. The persistent Monkey (audit D5) beyond a spike. The MyEtisalat app. Windows-only checks nobody can run here.

## Current Step (ONE sentence)
Build wave 1 of the step 1 and 2 Contract (1a, 2a, 2b, 2d in parallel); steps 3 to 7 wait for the owner's word.

## Plan (max 7)
- [ ] 1) Tap safety (audit S1, S7), in two builds; gate `sh scripts/agent/gate.sh T-007`; migration none; Contract written.
  - [ ] 1a) Skip-list coverage (S7) — `strata/elements.py`, `tests/test_elements.py` — wave 1; hard review.
  - [ ] 1b) Confirm dialogs and sheets, affirmatives (S1) — `strata/elements.py`, `strata/bursts.py` (line 473), `docs/schema.md`, `tests/test_elements.py`, `tests/test_bursts.py`, written screen fixtures — wave 2, after 1a and 2b; hard review; manual check M1.
- [ ] 2) Device and data safety (S2 to S6, S8, S9), in four builds; gate `sh scripts/agent/gate.sh T-007`; migration none; Contract written.
  - [ ] 2a) Lost `adb` is an error; SIGTERM, SIGHUP and the final restore (S2, S3) — `strata/adb.py`, `strata/control.py`, `strata/engine.py`, `strata/runner.py`, tests — wave 1; hard review; manual check M2a.
  - [ ] 2b) Redaction gaps, valid kept trees, redacted evidence dumps (S4, S5, S6) — `strata/redact.py`, `strata/evidence.py`, `strata/observe.py`, `strata/bursts.py` (`_keep_tree`), tests, one recorded fixture — wave 1; review; manual check M2b.
  - [ ] 2c) One lock and one journal per phone (S9) — `strata/lock.py`, `strata/journal.py`, `strata/device.py`, `strata/prepare.py`, `strata/cli.py`, `strata/web.py`, `strata/doctor.py`, `strata/launch.py`, tests — wave 2, after 2d; hard review; manual check M2c.
  - [ ] 2d) Checked and quoted names for `adb shell` (S8) — `strata/profile.py`, `strata/screens.py`, `strata/device.py`, tests — wave 1; review; manual check M2d.
- [ ] 3) One of each, small: one restore (A2), one replay command (A4), one stressor table and one kinds table sent to the page (A3), one writer, reader and ids module, public shared names, dead code out (A6) — ready: after step 2.
- [ ] 4) One of each, core: the `Cut` value and the written hook list (A1), one result type (A5), a public status read on the observer for the tests (A8) — ready: after step 3; hard review (observer). Then, only if the owner wants it now: aiming and following out of the burst object (A7).
- [ ] 5) Host speed: P1 to P6 with before and after numbers — ready: after step 3 (touches `history.py`, `runfolder.py`, `redact.py`, `cli.py`).
- [ ] 6) Device speed: D2, D3, D4, then D1 with the owner's yes; a small Xiaomi run before and after — ready: after step 4; needs the phone.
- [ ] 7) Process: the eight changes in audit section 4 written into `AGENTS.md`, `docs/autopilot.md`, the guides and the agent files — ready: now (no code); the owner's yes per rule, since these are the owner's rules.

## Blockers
- 2026-12-21 `needs-decision` — steps 3 to 7: which start, and when — product owner — since 2026-12-21. Steps 1 and 2 are not blocked.

## Progress Log (append-only)
- 2026-12-21 Audit (lead (Fable 5.2), with 5 read-only auditors: 3 Opus, 1 Sonnet for dead code, 1 Opus for the build record): written to `docs/audit-2026-12-21.md`. Reproduced by the lead: S1 (dialog `OK` offered), S4 (4 of 5 samples not redacted), S6 (5 kept trees invalid XML, run 2026-12-19_19-49-06), P1 (5.2 s at 1,000 runs), the full suite (1,952 tests, 30 s, OK on `T-006` at bb3598e). No gate run, no code changed, nothing on a device.

- 2026-12-21 Lead: the owner said yes to steps 1 and 2 through the planner. Correction: `T-006` is already on `main` (`git log main..T-006` is empty; `main` = `T-006` + cdafd40, and `origin/main` is at cdafd40), so no merge was needed; `STATE.md` is stale on both points (it says T-006 is on a branch and nothing is pushed). Branch `T-007` created from `main`.
- 2026-12-21 Planner (Opus): Contract for steps 1 and 2 written, split into 1a, 1b, 2a, 2b, 2c, 2d in two waves. Checked every finding against the code: S7 and S8 partly wrong (see "Audit findings checked against the code"), the rest right. Dialog rule chosen by simulation on recorded dumps of run 2026-12-19_19-49-06: confirm group keeps 16 of 17 taps on the home screen, a size box 9 of 17. Seven questions for the owner, planned with the picked answers. No code changed, nothing run on a device.

## Handoff (READ FIRST if resuming)
- Current Step: build steps 1 and 2 from the Contract: wave 1 (1a, 2a, 2b, 2d), then wave 2 (1b, 2c), then one Xiaomi session for M1 and M2a to M2d (owner's yes). Q1 to Q7 are planned with the picked answers; a different answer from the owner changes 1b, 2a, 2b or 2c before they are built.
- What's done: the audit; this task file; nothing built.
- What's unfinished (exact): every step of the Plan.
- What was tried and failed: nothing.
- Scratch (may be gone after a reboot): `/private/tmp/claude-502/s/576128966460/scratchpad/` holds `h2.py` (S1 and S4), `xmlcheck.py` (S6), `perf/bench_readers.py` (P1, P3) and the auditors' prototypes for P1 and P4.
- The main checkout holds uncommitted copies of this file, the audit and the README row (for the owner to read); they are committed on `T-007`. Before merging `T-007` into `main`, remove the untracked copies there or git refuses the merge.
- Next command: `sh scripts/agent/board.sh`
