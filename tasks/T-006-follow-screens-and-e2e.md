# T-006 Taps follow the screen they open; a screen flow in every run; end-to-end check on the Xiaomi
Status: contract | Owner: lead | Branch: `T-006` (from `main` at 21d2628) | LastUpdated: 2026-12-19 | Next: the lead creates `T-006`, starts wave 1 (1a, 1b, 2, 3 in parallel) and asks the owner's yes for M1

## Goal (1 line)
A tap test that opens another screen of the same app keeps testing there for a bounded depth and comes back, never leaving the app or tapping money screens; every run shows the screens reached as a flow; every Strata feature and observer is shown working on the Xiaomi.

## Intent
- Asked (the product owner's words, copied, not reworded):
  - "make taps follow the opened screen, start autopilot and test new screens and how could u flow of screens and make sure all the tool feature are working and observes"
  - Earlier: "continue the autopilot without stopping, u are the owner of the tool do decide and manage every thing"
  - Earlier: "its tool for us as developer not testers, so it help and gives the development superpowers"
- In my own words: when a tap on the screen you are building opens another screen of your app, Strata should test that screen too (a few steps, at most two screens deep), then come back, instead of stopping the burst and reopening as it does today; it must still never leave the app, never tap Pay/Confirm-like buttons and never work on a payment screen. Each run should say which screens were reached from which, how often and how deep. Then the whole tool (every observer and every face: files, `--json`, web page) is checked on the Xiaomi against MyEtisalat on production, and what is broken is fixed and checked again.
- Done looks like (what you get as a developer):
  - DL1: A `taps` run on one screen follows a screen it opens (up to 2 levels deep, up to 5 steps on each) and comes back with Back, so most bursts are no longer cut and reopened (the last run: 21 of 22 cut, 22 reopens). (tests 4b; M2)
  - DL2: Input never leaves the app: blocked, login and other-app screens stop input as today; a followed screen that is a payment screen by name, is not captured, or shows a Pay/Confirm-like button is left at once without a tap. (tests 4b; M2)
  - DL3: An aimed step holds one tap, so a tap that opens a menu or sheet is never followed by blind taps aimed at the screen that was there before (the last run reached RechargeOrPaymentActivity 3 times that way). (tests 1b; M2)
  - DL4: `results.json`, the HTML report, `run --json` (a `screen` line per move) and the web page (Runs view, Live) show the screen flow: from screen, what was tapped, to screen, counts, level, outcome. (tests 4a, 6a, 6b; M3)
  - DL5: A replay of a followed test follows the same way and says best-effort when a step went to another screen than recorded. (tests 5; M3)
  - DL6: More of a screen's controls are tapped (rows inside a big clickable card get their own points), and the first UI tree of each screen reached is kept (redacted) so "why so few targets" can be read from the run folder. (tests 2, 4c; M2)
  - DL7: Calls the app cancels because Strata closed a screen (`IOException: Canceled`) are counted, not reported as HTTP-error findings. (tests 3; M1/M2)
  - DL8: Buttons that change the account (log out, delete, remove, transfer, redeem, unlink; English and Arabic) are skipped like Pay. (tests 2)
  - DL9: A coverage matrix in this file names, for every feature and observer, the check on the Xiaomi and its pass signal; each row passes or is a named, accepted gap after the rerun. (M1 to M3, R)
- Guesses: none open; the design choices are decided below (D01 to D20) under the owner's hand-over.
- Confirmed by the product owner: not needed, the owner said 'u are the owner of the tool do decide and manage every thing' and 'continue the autopilot without stopping'

## Findings from the last runs (evidence for the design)
- Target count (run `strata-runs/2026-12-19_18-23-05`, `taps` on MyUsage = `com.etisalat.view.consumption.ConsumptionActivity`): 26 of 27 dumps gave exactly 5 clickable elements with a centre in the input area, 4 targets, 1 left out by the skip list (`aim` per burst: `targets 4, skipped 1` per dump). All 22 burst files tap only the same four points `(212,388) (1202,243) (1126,549) (643,1705)`, also after Drags. Not the cause: the skip list (1 element per dump), Flutter (ConsumptionActivity is a native activity). Not provable from the files: the run keeps no tree of MyUsage; the two evidence trees (`tests/t1/evidence/F-0001.ui.xml`, `F-0002.ui.xml`) show MainActivity's Daily Gifts popup (28 nodes, 3 clickable). Most likely: MyUsage shows its usage cards without clickable nodes inside one big clickable container, and `(643,1705)` is that container's centre, so each tap there hits the same row. Fix: D11 (points inside big clickable containers) and D12 (keep the first tree per screen, count clickables outside the area); M2 confirms from the kept trees.
- The 21 cuts went to: MobileInternetActivity 9, MainActivity 3, RechargeOrPaymentActivity 3 (blocked, cut by the log watcher), MyDevicesActivity 2, addressManagement HomeActivity 2, BundlesActivity 1, NotificationsActivity 1. MyDevices, Addresses, Notifications and a payment screen from MyUsage with the same four points means a first tap opened a menu or sheet and the later taps of the same step hit its items: the per-step guarantee of T-005 (D5 there) does not hold on this app. Fix: D19.
- `getGenericConsumptionsV2` "fails in every run": every failure in the runs since 13-09-04 is `java.io.IOException: Canceled` (once `Socket closed`), first seen at event 1 or 11 of a burst, i.e. right after Strata's reopen or Back; the M2 run of T-005 (2026-12-19_18-16-34, 0 reopens) has none. OkHttp says `Canceled` when the app cancels the call as its screen closes: Strata's own reopen causes it, the app is not at fault. `No address associated with hostname` failures in 13-38-24 come from the offline stressor (not changed here). Fix: D13.

## Design

### Options for following (part A)
- A. Follow in the step loop (chosen). `_steps` already reads the front task before each step. Today, in a `stay` test, another activity of the app gives the cut `input left the tested screen` and the boundary reopens. With `follow`, a screen stacked above the tested one (task depth above the depth recorded at open) is tapped like the tested screen (one dump, aimed taps), up to a level and step budget; then Strata sends Back (only under the 1c rule, so the tested screen is underneath) and reads the front again. No new device command, no change to Monkey files or ADR 0004; the burst file still holds every step sent.
- B. A `roam` test with a fence: let input go anywhere in the app and only pull back when the level is too deep. Simpler, but the tested screen loses its focus (a developer runs a test on the screen they build), and roam sends Back at depth 2 (1b rule), which on a deeplinked screen goes below the tested screen.
- C. Reopen the followed screen as its own test (catalogue lookup, then a new `stay` test on it). Clean data per screen, but most reached screens are not confirmed in the catalogue, deeplinks lose the state the tap built, and a reopen costs 1 to 3 s plus the `Canceled` noise.
- Choice: A. It keeps the developer's screen as the anchor, reuses the front read and the 1c Back rule, and costs nothing when the recipe does not follow.

### Decisions (the owner delegated them; the lead may overrule)
- D01 Following happens only in a `stay` test whose recipe has `follow`; a `roam` test (the Whole app screen `app`) and a recipe without `follow` behave as today. The flow (D07) is recorded for every test.
- D02 Level of a screen = task depth read before the step minus `open_depth` (the depth at the first front read after each open, step 1c). Only a screen at level 1 or more is followed (it sits above the tested screen, so one Back returns toward it). A screen at level 0 or below that is not the tested screen (the tested screen was replaced or closed, e.g. MainActivity after Up) keeps today's cut `input left the tested screen: <activity> is in front` and the boundary reopens. An unreadable depth (0) or no `open_depth` keeps the cut (fail closed).
- D03 Recipe key `follow`: `{"depth": 0..5, "stepsPerScreen": 1..50}`; absent or `depth` 0 = off. Defaults written into the built-in `taps` recipe only: `{"depth": 2, "stepsPerScreen": 5}` (with D19 that is about 5 taps and their scrolls per visit; 2 levels keep a visit short and close to the developer's screen). `follow` needs `"aim": "elements"` (a followed screen is only tapped after its dump); the checker refuses it otherwise.
- D04 Leaving a followed screen: Strata sends `input keyevent KEYCODE_BACK` (`boundary.BACK_COMMAND`) between steps, only when `_back_allowed(depth)` (the 1c stay rule: depth >= 2 and depth > open_depth), then the loop reads the front again before anything else. At most `depth + 1` leaving Backs in a row without a step sent; then the burst is cut `follow could not leave <activity>` and the boundary reopens. When Back is not allowed the burst is cut with today's text. At the end of a burst on a followed screen, Strata leaves it the same way, so the boundary measures on the tested screen (cheaper than a reopen, and no `Canceled` noise).
- D05 Leave at once, without a tap (reason in brackets, counted in `follow.left` and the flow): level above `follow.depth` (`depth`); `stepsPerScreen` steps sent in this visit (`budget`); the activity is not captured (`policy.may_take` false or the catalogue entry's `noCapture`) (`noCapture`); the activity's simple class name holds a money word (`flow.MONEY_NAME_WORDS`: pay, checkout, recharge, cash, wallet, purchase, buy, subscribe, topup, renew, bill, otp, transfer, creditcard) (`money`); the dump of the followed screen withholds at least one clickable element for a skip text or blocked id (`elements.withheld_count > 0`) (`money`); the end of the burst (`end`). Blocked screens, login screens and other apps keep their cuts from `_why_not`, unchanged and checked first. The tested screen itself is never left for skip words: the developer chose it and the skip list guards its buttons.
- D06 On a followed screen the taps leave out the tested entry's `blocked.texts`/`blocked.ids` plus those of the catalogue entry for that activity (`flow.entry_for`); an activity that several entries share with no `confirm: "activity"` entry (MainActivity) gets none of its own.
- D07 Flow data per test, always present: `flow{screens[], moves[], maxLevel}` (shape in the Contract). A move is recorded when a front read (or a log watcher cut naming a blocked screen) shows another activity than the last read; a reopen is not a move. `via`: labels of the elements tapped in the last step sent before the move (text, else content-desc, else short resource id, else `x,y`), redacted with the profile's `redact_patterns`, at most 40 characters each, at most 5 per move; a random recipe gives `[]`. The shareable report leaves `via` out.
- D08 A new `screen` line in `events.ndjson` per move (`run --json` prints it; Live shows the last one).
- D09 Replay: each burst records `stepsOn` (the activity's simple name each step was sent on, parallel to `steps`); a replay compares it over the common prefix and is `best-effort` when a step went to another screen, or when `follow.backs` differs; `differs` names it.
- D10 The built-in skip list grows with account-changing words: English `log out, logout, sign out, delete, remove, transfer, redeem, unlink`; Arabic `خروج, حذف, إزالة, تحويل, استبدال`. Following reaches settings, devices and address screens on production; one wrong tap there logs the owner out or removes a device. Matching too much stays the safe side.
- D11 More targets: a clickable target that covers at least 25% of the input area, or at least a third of its height, also offers the centres of its labelled descendants (text or content-desc, positive size, centre in the area and inside the container), at most 12 per container, each kept only when `_withheld` at that point is false. A container whose family shows a skip text is withheld whole, as today, so it offers no inner points.
- D12 Diagnostics: the first UI tree of each activity in a test is kept as `tests/<tN>/screens/<SimpleName>.ui.xml` (owner-only file, text through `redact.redact` with the profile's patterns), only when captures are on and the screen may be captured; the flow names it (`tree`). Burst `aim` gains `outside` (clickable elements with a size whose centre is outside the input area) and `inner` (inner points offered).
- D13 An HTTP failure whose error ends with `IOException: Canceled` is counted in `metrics.http.cancelled` (and per endpoint), not in `errors`, and makes no `http-error` finding. Other failures are unchanged.
- D14 No avoid list for elements whose step ended on a blocked screen: with D19 a step holds one tap, so the move names the element (`via`); blocked screens are cut and left as today. Revisit after M2 if the same element opens a blocked screen again and again.
- D15 ANR is not forced on the phone (no safe way on a production app); it stays covered by the unit tests. Matrix row says so.
- D16 Crash detection on the phone: the lead runs `adb -s rwjjs4emin5pqsuk shell am crash com.etisalat` once during M3, with the owner's yes for that kind.
- D17 M1 (sweep, no taps, several new screens) runs now on `main`, beside wave 1: it needs no new code and finds broken observers early.
- D18 `CashRoutingFlutterActivity` stays in `blocked_screens` (T-005 Q1 decision); not changed here.
- D19 Recipe key `tapsPerStep` (1..20; absent = no limit beyond the 20-event step); an aimed step ends after that many tap groups (a double tap is one group). The built-in `taps` gets 1. A step that ends this way gets a last line `RunCmd(log -t STRATA_STEP end)` (`events.STEP_MARK`; not input), and `split_steps` ends a step after that line, so a replay cuts the recorded file the same way; old files have no mark and split as before. Cost: about one front read and one dump per tap (a 300-event `taps` test takes roughly twice as long); a developer on a test backend can write a recipe with a higher value.
- D20 No new flag: following on production is tapping, so `--allow-production-taps` (T-004) stays the only opt-in (T-005 Q3 stands).

## Definition of Done
- [ ] Contract tests of 1a, 1b, 2, 3, 4a, 4b, 4c, 5, 6a, 6b written first, failing for the right reason, then passing.
- [ ] Gate GREEN on `T-006` after each merge (`sh scripts/agent/gate.sh T-006`, no `--reuse`); each step reviewed by a fresh reviewer against this Intent; 1b, 4b and 5 get a hard review (they decide where input goes).
- [ ] `docs/schema.md` lists `follow`, `tapsPerStep`, `flow`, `stepsOn`, burst `follow`, `aim.outside`/`aim.inner`, `metrics.http.cancelled` and the `screen` event.
- [ ] M1, M2, M3 done on the Xiaomi with the owner's yes for each kind, written in the Log; every coverage-matrix row passes or is an accepted gap after R.
- [ ] Screenshots of the Runs view flow and Live in English (the only page language, O1).
- [ ] Standard library only; no change to the app under test; every device change through the journal.

## Contract
Tests are `unittest`, run by the builder with `python3 -m unittest <module>`; fakes from `tests/fakes.py`; the burst rig is `tests/test_bursts.py::Rig` (`task_answers` for `FRONT_TASK_COMMAND`, `answers[CAT_DUMP]` for dumps); written fixtures under `tests/fixtures/device/written/screens/` with one README line each.

### Step 1a: `strata/flow.py`, the flow record (pure)
- Build: new module `strata/flow.py`: `Flow` (`seen(activity, level, screen_id)`, `sent(activity, events)`, `move(frm, to, level, outcome, by, via)`, `left(activity, reason)`, `tree(activity, path)`, `to_dict()`), `level(depth, open_depth)`, `money_name(activity)` with `MONEY_NAME_WORDS` (D05), `entry_for(catalogue, activity)` (matching as `boundary._listed` does, through `captures._matches`; D06), `label(element)` (D07, no redaction here), `simple(activity)`.
- Names (1a R1, built in 4a): screens and moves are keyed inside by full class name; `activity`, `from`, `to` in `to_dict()` hold the simple name for display only (two classes with one simple name show as two entries with the same name).
- `to_dict()` shape (the contract 4a, 4b, 5, 6a, 6b share): `{"screens": [{"activity", "screen" (id or null), "level" (lowest seen), "visits", "steps", "events", "left" ({reason: n}), "tree" (path or null)}], "moves": [{"from", "to", "level", "count", "by" ("tap"|"back"|"other"|"none"), "via" [labels], "outcome" ("tested"|"followed"|"left"|"cut"|"blocked"|"login"|"other-app"|"roam")}], "maxLevel"}`; screens and moves in first-seen order; moves keyed by `(from, to, outcome)`.
- `tests/test_flow.py::FlowTest::test_steps_count_on_the_screen_they_were_sent_on`
- `::test_a_move_is_counted_once_per_from_to_and_outcome` — three equal moves: one entry, `count` 3; `via` is the union in first-seen order, at most 5.
- `::test_visits_count_each_return` — A, B, A: A has 2 visits.
- `::test_left_reasons_are_counted`
- `::test_levels_and_max_level` — `level` keeps the lowest seen; `maxLevel` the highest.
- `::test_to_dict_is_plain_json_with_exactly_the_contract_keys`
- `::test_an_empty_flow` — `{"screens": [], "moves": [], "maxLevel": 0}`.
- `LevelTest::test_level_is_depth_above_the_opened_depth` — `level(3, 2) == 1`, `level(1, 2) == -1`, `level(2, None) is None`, `level(0, 2) is None`.
- `MoneyNameTest::test_payment_names_are_money` — RechargeOrPaymentActivity, CashRoutingFlutterActivity, BuyAddonsActivity, PayBillActivity, RenewBundleWalletPinCodeActivity, OTPWebViewActivity, BalanceTransferActivity: true; ConsumptionActivity, MobileInternetActivity, NotificationsActivity, MyDevicesActivity, BundlesActivity, DisplaySettingsActivity: false.
- `EntryForTest::test_a_confirmed_entry_is_found_by_full_or_listed_name`, `::test_also_activities_match`, `::test_a_host_activity_of_many_unconfirmed_entries_gives_none`.
- `LabelTest::test_text_then_desc_then_short_id_then_point`.
- Pins: none.

### Step 1b: recipe keys `follow` and `tapsPerStep`; one tap per aimed step (D03, D19)
- `tests/test_recipes.py::FollowKeyTest::test_follow_takes_depth_and_steps_per_screen`
- `::test_follow_out_of_range_or_unknown_inner_key_is_refused` — depth -1, 6, `"2"`, `true`; stepsPerScreen 0, 51; inner key `levels` (with the closest-key hint): refusal names `follow`.
- `::test_follow_needs_aim_elements` — refusal text `follow needs "aim": "elements".`
- `::test_follow_helper` — `recipes.follow(recipe)` gives `(depth, steps)` or None (absent, depth 0).
- `::test_taps_per_step_range` — 1..20 whole numbers; `recipes.taps_per_step(recipe)` None when absent.
- `::test_taps_recipe_follows_and_taps_once_per_step` — built-in `taps`: `follow == {"depth": 2, "stepsPerScreen": 5}`, `tapsPerStep == 1`.
- `tests/test_events.py::TapCapTest::test_an_aimed_step_ends_after_its_tap_cap` — `tapsPerStep` 1: every step holds one tap group (a double tap counts once) and ends with `STEP_MARK`.
- `::test_split_steps_ends_a_step_after_the_mark` — and a burst without marks splits as before (existing `SplitStepsTest` unchanged).
- `::test_capped_aimed_steps_join_into_a_burst_that_splits_the_same_way` — as T-005's `test_aimed_steps_join_into_a_burst_that_splits_the_same_way`, with the cap.
- `::test_the_mark_is_not_input` — `count_events` and `position` ignore it.
- Pins: the `taps` digest changes (search `taps` and `digest` in `tests/test_recipes.py`, `tests/test_history.py`, `tests/test_plan.py`); tests that load the built-in `taps` and count steps or Monkey runs (search `load_recipe("taps")` and `"taps"` in `tests/test_cli.py`, `tests/test_bursts.py`); `recipes.KEYS` listings. `docs/schema.md` recipes line: `follow`, `tapsPerStep`; bursts: the step mark.
- Builder runs: `python3 -m unittest tests.test_recipes tests.test_events tests.test_bursts tests.test_cli tests.test_replay`.

### Step 2: skip words, inner points, counts (`strata/elements.py`; D10, D11, D12)
- `tests/test_elements.py::AccountWordsTest::test_account_changing_words_are_left_out` — new fixture `ui-dump-account.xml`: buttons `Log out`, `Delete address`, `Remove device`, `Balance transfer`, `Redeem`, `تسجيل الخروج`, `حذف`, `إزالة`, `تحويل الرصيد`, `استبدال النقاط`, `Details`: only `Details`.
- `InnerPointsTest::test_a_big_clickable_container_offers_its_labelled_children` — new fixture `ui-dump-big-card.xml` (a clickable container over 60% of the area holding four labelled TextViews): the container and the four children, in the fixed order.
- `::test_a_small_clickable_offers_only_its_centre`
- `::test_a_container_with_a_skip_text_inside_offers_nothing` — a `Renew` child: neither the container nor any child.
- `::test_inner_points_are_capped_at_twelve`
- `::test_inner_points_outside_the_area_are_left_out`
- `::test_lands_on_skip_agrees_with_inner_points` — no inner point lands on the skip list.
- `CountsTest::test_withheld_count` — `elements.withheld_count(items, area, texts, ids)` on `ui-dump-pay.xml` gives 4.
- `::test_outside_count` — `elements.outside_count(items, area)`: clickable with a size and the centre outside the area.
- `::test_inner_count` — `elements.inner_count(...)` = targets offered as inner points.
- Pins: run `tests.test_elements` and `tests.test_bursts` (`AimedBurstTest`) first; a test whose fixture holds a big clickable container (`ui-dump-card-list.xml`, `ui-dump-home.xml`) changes its expected targets: name each in the Log. No schema edit in this step.

### Step 3: cancelled calls are not errors (`strata/http.py`; D13)
- `tests/test_http.py::CancelledTest::test_a_cancelled_call_is_counted_not_an_error` — `<-- HTTP FAILED: java.io.IOException: Canceled` after a known request: no detection; `stats()["errors"] == 0`, `["cancelled"] == 1`, the endpoint has `cancelled` 1.
- `::test_other_failures_stay_errors` — `java.net.SocketException: Socket closed` and `UnknownHostException`: `http-error` as today.
- `::test_a_cancelled_call_with_no_known_request_is_counted` — no `unknown failed` finding.
- Pins: `tests/test_http.py` endpoint dicts at lines 75 and 94 gain `"cancelled": 0`; any test that compares `metrics.http` or an endpoint dict whole (search `"loops": 0` in `tests/`). `docs/schema.md` `metrics.http`: `cancelled`.

### Step 4a: the flow in the burst loop, results, events, catalogue (D07, D08, D09 data)
- Build: `engine.Session.catalogue: list` (default empty), passed by `runner.py` where the Session is made; `_Test.flow = flow.Flow()`; each front read before a step feeds `seen`; each step sent feeds `sent` and `burst["stepsOn"]`; a change of activity is a `move` (outcome from `_why_not`: `cut`, `blocked`, `login`, `other-app`; back on the tested screen `tested`; in a roam test `roam`); an observer cut `blocked screen <activity> opened` is a move to that activity with outcome `blocked`; `_open` clears the last activity so a reopen is no move; `_aim` remembers the labels of the targets whose centres the step tapped (`via`); `by` from the last step sent. `result["flow"] = flow.to_dict()`; `engine.blank_result` holds the empty flow; `results.test_entry` copies `flow`; a `screen` event per move `{test, burst, from, to, level, outcome, by, via}`.
- `tests/test_bursts.py::FlowRecordTest::test_each_step_counts_on_the_screen_in_front` — `stepsOn` parallel to `steps`; one screen with `steps` and `events`.
- `::test_a_stay_cut_to_another_screen_is_a_move` — MobileInternetActivity at depth+1 before step 2: move outcome `cut`, level 1, `by` `tap`, `via` the labels tapped in step 1.
- `::test_a_blocked_screen_opened_cut_from_the_log_is_a_move`
- `::test_other_app_and_login_moves_carry_their_outcome`
- `::test_a_reopen_is_not_a_move`
- `::test_a_roam_test_records_roam_moves`
- `::test_labels_are_redacted_and_short` — a profile pattern masks a number in a label; 40 characters at most.
- `::test_each_move_is_a_screen_event`
- `tests/test_results.py::TestEntryTest::test_flow_is_copied`; `tests/test_engine.py::…::test_a_blank_result_has_an_empty_flow`; `tests/test_runner.py::…::test_the_session_gets_the_catalogue`.
- Pins: the key lists at `tests/test_results.py:129`, `tests/test_engine.py:570`, `tests/test_bursts.py:772` gain `flow`; tests that compare a whole burst dict gain `stepsOn` (search `"steps": [` and `assertEqual(burst` in `tests/`). `docs/schema.md`: `tests[]` `flow`, `bursts[]` `stepsOn`, events table `screen`.
- Builder runs: `python3 -m unittest tests.test_flow tests.test_bursts tests.test_results tests.test_engine tests.test_runner tests.test_replay`.

### Step 4b: follow the opened screen (D01 to D06; safety step, hard review)
- Build: in `_steps`, when `_why_not` gives `input left the tested screen` and `recipes.follow(self.recipe)` is set, decide `tap`, `leave` or `cut` by D02, D05; `tap` sends the step on that screen (its own dump; D06 blocked lists; a dump with `withheld_count > 0` is `leave`/`money`, no step, the dump counts in `aim.dumps`); `leave` sends Back by D04 and reads again, keeping the planned step (an aimed `plan` is not drawn again); the visit (activity, steps) resets when the activity changes. `burst["follow"] = {"steps", "backs", "left": {reason: n}}` only when the recipe follows. Moves get `followed` and `left`.
- `tests/test_bursts.py::FollowTest::test_a_screen_opened_above_the_tested_one_is_followed` — two Monkey runs, no cut, move `followed`, `follow.steps` 1.
- `::test_a_followed_screen_is_left_by_back_after_its_steps` — `stepsPerScreen` 2: after 2 steps there, one `BACK_COMMAND`, a front read, the next step on the tested screen; `follow.backs` 1, `left {"budget": 1}`.
- `::test_a_screen_deeper_than_the_depth_is_left_at_once` — level 3 with depth 2: Back, no Monkey run there, `left {"depth": 1}`.
- `::test_a_money_named_screen_is_left_without_a_dump`
- `::test_a_no_capture_screen_is_left_without_a_dump`
- `::test_a_followed_screen_showing_a_skip_word_is_left_at_once` — its dump has a `Buy` button: Back, no step there, `left {"money": 1}`.
- `::test_the_tested_screen_with_a_skip_word_is_still_tapped`
- `::test_no_back_when_the_depth_is_unreadable_or_not_recorded` — cut with today's text, no `BACK_COMMAND`.
- `::test_a_screen_under_the_tested_one_is_cut_and_reopened_as_today`
- `::test_blocked_login_and_other_app_still_cut_with_follow_on`
- `::test_leaving_is_bounded` — Back keeps showing followed screens: after `depth + 1` Backs, cut `follow could not leave <activity>`, the boundary reopens.
- `::test_a_burst_ending_on_a_followed_screen_goes_back_before_the_boundary` — `left {"end": 1}`, `reopens` unchanged.
- `::test_a_followed_screen_uses_its_catalogue_blocked_texts`
- `::test_followed_steps_spend_the_test_budget` — `events.sent` counts them; never above `planned`.
- `::test_an_observer_cut_during_a_followed_step_stops_the_burst`
- `::test_follow_off_keeps_todays_cut` (existing stay tests unchanged).
- Pins: none expected (the Rig recipes have no `follow`). `docs/schema.md` bursts `follow`, the new cut text, the `follow` sentence of `stay`.
- Builder runs: `python3 -m unittest tests.test_bursts tests.test_replay tests.test_boundary tests.test_results`.

### Step 4c: keep the first tree per screen; `aim.outside`, `aim.inner` (D12)
- `tests/test_bursts.py::TreeKeptTest::test_the_first_tree_of_each_screen_is_kept_redacted` — two dumps of the tested screen and one of a followed screen: `screens/ConsumptionActivity.ui.xml` and one for the other, owner-only (POSIX mode 0o600, as `evidence._write_private`), a profile pattern masked; `flow.screens[].tree` names them.
- `::test_no_tree_with_captures_off_or_on_a_screen_not_captured`
- `AimCountsTest::test_aim_counts_outside_and_inner`
- Pins: `AimedBurstTest::test_burst_records_aim_counts` (exact `aim` keys). `docs/schema.md`: `aim` keys, `screens/` in the Files list.

### Step CL: cleanup of review leftovers (Contract by the lead; items are in the Log lines "step 4b merged", "step 4c merged", "F1 merged")
- Do all of: 4c R1 (tree file names unique case-insensitively, Windows reserved names avoided, created with O_EXCL) with tests R2/R3 (hostile activity names, built-in redaction with no profile patterns, name clash, no tree for a no-capture screen); 4b R4 (a screen left after its own dump records outcome `left`, not `followed`), R5 (`after[:2]==front[:2]`), R6 (reset/reword `changed`), R7 (inner_count from found); 6a R1 (tests above the `__main__` guard), R3 (refuse `..` segments in tree), R4 (no empty Via column in the shareable copy), R5 (hostile text in more fields); 6b R1 (Live clears model.screen on test-started; show `via` in Live; no empty moves ul; assert [None, None]); F1 R1-R5 (recovery-path and no-carry-over tests, real-shape test, document the window in comment and schema, report shows `killedByStress` like `cancelled`, schema clauses for cancelled/killedByStress).
- Tests: each item gets one test that fails without the fix. Files: strata/bursts.py, flow.py, report.py, http/observe docs, web/app.js, docs/schema.md and their tests. DoD: own tests green; no gate (the verifier runs it).

### Step 5: replay stays honest with followed screens (D09; hard review)
- `tests/test_replay.py::FollowReplayTest::test_a_recorded_followed_step_is_followed_again` — same fronts: every step sent, class as today.
- `::test_a_step_sent_on_another_screen_is_best_effort` — `differs`: `burst 1: step 2 was sent on ConsumptionActivity, recorded on MobileInternetActivity`.
- `::test_a_differing_follow_back_count_is_named`
- `::test_a_recording_without_steps_on_is_not_compared`
- `::test_a_recorded_step_mark_splits_the_replay_the_same_way` (D19).
- Files: `strata/replay.py`, `tests/test_replay.py`, `docs/schema.md` (replay sentence in `steps`).

### Step 6a: the flow in the HTML report
- `tests/test_report.py::FlowSectionTest::test_each_test_lists_screens_and_moves` — per test a "Screens reached" table (simple name, screen id, level, visits, steps, events, left) and moves (`ConsumptionActivity → MobileInternetActivity`, by, via, ×count, level, outcome).
- `::test_results_without_flow_render` (old runs).
- `::test_the_shareable_copy_leaves_labels_and_tree_links_out`
- `::test_flow_text_is_escaped`
- Files: `strata/report.py`, `tests/test_report.py`. Parallel with 4b, 4c, 5, 6b.

### Step 6b: the flow on the web page
- `tests/test_web_page.py::FlowViewTest::test_the_run_view_shows_screens_and_moves` (in `testDetail`, the style of the existing page tests).
- `::test_live_shows_the_last_screen_event`
- `::test_flow_labels_go_through_the_safe_element_helper` (no HTML from server text, FR-S10).
- Files: `strata/web/app.js`, `strata/web/app.css` if needed, `tests/test_web_page.py`. Parallel with 4b, 4c, 5, 6a.

### Manual checks on the Xiaomi (the lead; device `rwjjs4emin5pqsuk`, MyEtisalat on production, profile `profiles/myetisalat`)
Before each: phone unlocked, app logged in, `python3 -m strata doctor --profile myetisalat --device rwjjs4emin5pqsuk --launch --json` (backend production). The owner's yes in chat before the first run of each kind: K1 sweep on production with `--yes`; K2 taps with follow (`--allow-production-taps`); K3 a replay that sends taps; K4 an induced crash (`am crash`). Write each run folder and result in the Log.
- **M1 (now, on `main`, K1; D17):** `python3 -m strata run --profile myetisalat --device rwjjs4emin5pqsuk --screen app --screen MyUsage --screen LocateUs --screen notifications --screen news --screen islamicService --recipe sweep --events 120 --allow-production-backend --yes --json`, with `strata ui` open on Live during it. Then `strata status latest --json`, `strata findings latest --json`, `strata history --json`, `strata report latest`, the page's Runs and Findings views (screenshots).
- **M2 (after 1b, 2, 3, 4b, 4c merged and reviewed; K2):** `--screen MyUsage --screen notifications --screen news --screen LocateUs --recipe taps --events 300 --allow-production-backend --allow-production-taps --yes --json`, Live open. Read `flow`, `follow`, `aim`, the kept trees (target-count cause: write it in the Log; a fix goes to an F-step), `reopens`, `metrics.http.cancelled`.
- **M3 (after 5, 6a, 6b merged; K3, K4):** (a) `python3 -m strata replay <F-NNNN of M2> --run <M2 run> --until-first --allow-production-backend --allow-production-taps --yes --json`; (b) a sweep on MyUsage (`--events 120`) during which the lead runs `adb -s rwjjs4emin5pqsuk shell am crash com.etisalat` once after the second `burst` line; (c) M1's request again (`--from-request <M1 folder>`) for history; (d) the page: Runs view flow, Findings, Live (screenshots).

### Coverage matrix (every row: the check, the pass signal; filled in the Log as pass / fail -> F-step / accepted gap)
| Feature or observer | Check | Pass signal |
|---|---|---|
| Crash | M3b | a `crash` finding with the shell-induced stack, a `recovery` line, the test goes on, report and page list it |
| ANR | none on the phone (D15) | accepted gap; `tests.test_detectors` green |
| Process death | M1 sweep (`process_death` stressor) | `stressors[]` effect `applied`, the app comes back, no Strata error |
| Memory / leak | M1, M2 | `metrics.memory` `pssStartMb`, `rssPeakMb`, `rssTrendMb` filled; a `leak` finding only with a LeakCanary trace; a note when none |
| Frames | M1, M2 | `metrics.frames` p50 to p99 and `jankyPct` filled on every test that ran |
| HTTP errors | M1, M2 | real failures (not `Canceled`) as `http-error` findings with endpoint; `cancelled` counted (after 3) |
| HTTP loops | M1, M2 | `metrics.http.loops` present (0 is fine); no false `http-loop` |
| Input escaped | M1, M2 | no `input-escaped` finding; the Monkey auto-rotate note once per test |
| Input stays in the app | M1, M2 | no `input left the app` cut; no launcher in kept screenshots |
| Follow and flow | M2 | moves `followed` and `tested`; `maxLevel` <= 2; `reopens` far below 22 per 300 events; no `blocked`/`money` screen with steps sent on it |
| Aimed targets | M2 | targets per dump above 4 on MyUsage, or the cause written from the kept tree |
| Captures and evidence | M1, M2 | `evidence/F-*.png` and `.ui.xml` for findings on captured screens; `withheld` on `no_capture_screens`; nothing kept with `--no-captures` (not run: unit tests) |
| Report | M1 to M3 | `report.html` opens offline, lists tests, findings, flow (after 6a) |
| History | M3c | the M1 findings show `seen`, `seenCount` up, `quietRuns` right |
| Findings command | M1 | `strata findings latest --json` lists stacks, evidence and replay commands |
| Replay | M3a | `replay-class` and `differs` printed; best-effort only with a named reason |
| `--json` | M1 to M3 | every line parses; `screen` lines after 4a; `run-ended` last |
| Web Live | M1, M2 | bursts and findings appear while the run goes; the last `screen` (after 6b) |
| Web Runs | M1 to M3 | the run, its tests, bursts, flow (after 6b) |
| Web Findings | M1, M3 | the findings with history and replay box |
| Doctor | before each M | backend `production`, device and app facts |
| Restore | every M | `restored: true`; `strata restore` finds nothing left |

### Fix steps and the rerun
- F1, F2, … (placeholders): each failing matrix row becomes one F-step, planned by the planner with its cause (evidence from the run folder), one builder each, gate on `T-006`.
- R (after every F-step is merged): M1 to M3 again with `--from-request` of their folders (owner's yes per kind as before); the matrix is filled again; an accepted gap needs one line of reason.

## Constraints
- AGENTS.md: no change to the app under test; standard library only, tests included; one failure never stops the plan and the report is always written; every device change through the journal (dumps through `screens._read_dump`, step files through `monkey.put_script`; the leaving Back is a key event, like `Boundary._leave`); captures follow FR-S12 (kept trees only where `may_take` and captures are on).
- Measuring must not change what it measures: front reads, dumps and leaving Backs only between steps, never while Monkey runs; RSS, frames and the guard stay at burst boundaries.
- ADR 0004 stays: Strata writes the list, Monkey's script runner injects it.
- Production: taps (and so following) only with `--allow-production-taps`; debuggable builds only; unknown is never treated as test.
- `docs/spec.md` is the owner's file: builders do not edit it; the lead writes the spec lines (FR-I9 follow and the tap cap, FR-R flow) after 4b is reviewed, under the owner's hand-over.
- `docs/e2e-2026-12-19.md` is the owner's file and is not edited; M results go into this Log.

## Out of scope
- An avoid list of elements that opened blocked screens (D14); telling a dialog from a screen before Back (T-005 G8).
- Scripted flows (Maestro, FR-SC9); FR-F7, FR-F8, FR-R11 coverage.
- Forcing an ANR on the phone (D15); the offline stressor's `UnknownHost` failures.
- Serving `screens/*.ui.xml` through the web API (only `evidence/` is served today).
- The T-005 cleanup leftovers (its last Log lines) and docs/e2e-2026-12-19.md items 1 to 14.
- Changing `blocked_screens` in `profiles/myetisalat` (D18).

## Current Step (ONE sentence)
The lead creates branch `T-006` from `main`, starts 1a, 1b, 2 and 3 as parallel builder steps, and asks the owner's yes for M1 (K1).

## Plan (max 7)
- [ ] 1a) `strata/flow.py` — files: `strata/flow.py`, `tests/test_flow.py` — gate: `sh scripts/agent/gate.sh T-006` — migration: none — ready: now.
- [ ] 1b) recipe keys `follow`, `tapsPerStep`; tap cap and step mark — files: `strata/recipes.py`, `strata/events.py`, `recipes/taps.json`, `docs/schema.md` (recipes line, bursts step mark), `tests/test_recipes.py`, `tests/test_events.py` (+ pins named above) — gate: same — migration: none — ready: now; hard review.
- [ ] 2) skip words, inner points, counts — files: `strata/elements.py`, `tests/test_elements.py`, `tests/fixtures/device/written/screens/ui-dump-account.xml`, `ui-dump-big-card.xml` (+ README lines) — gate: same — migration: none — ready: now.
- [ ] 3) cancelled calls — files: `strata/http.py`, `tests/test_http.py`, `docs/schema.md` (`metrics.http`) — gate: same — migration: none — ready: now.
  - Wave 1 = 1a, 1b, 2, 3 in parallel (no shared code or test file; 1b and 3 edit different paragraphs of `docs/schema.md`: the lead merges one at a time and keeps both). M1 beside them (lead, phone, K1).
- [ ] 4a) flow recording — files: `strata/bursts.py`, `strata/engine.py`, `strata/runner.py`, `strata/results.py`, `docs/schema.md`, `tests/test_bursts.py`, `tests/test_results.py`, `tests/test_engine.py`, `tests/test_runner.py` — ready: after 1a merged.
- [ ] 4b) follow — files: `strata/bursts.py`, `docs/schema.md`, `tests/test_bursts.py` — ready: after 4a, 1b, 2 merged; hard review. 6a and 6b run beside it (after 4a).
- [ ] 4c) trees and aim counts — files: `strata/bursts.py`, `docs/schema.md`, `tests/test_bursts.py` — ready: after 4b merged. Then M2 (lead, K2).
- [ ] 5) replay — files: `strata/replay.py`, `docs/schema.md`, `tests/test_replay.py` — ready: after 4c merged (same schema line); hard review.
- [ ] 6a) report — files: `strata/report.py`, `tests/test_report.py` — ready: after 4a merged; parallel with 4b, 4c, 5, 6b.
- [ ] 6b) web page — files: `strata/web/app.js`, `strata/web/app.css`, `tests/test_web_page.py` — ready: after 4a merged; parallel with 4b, 4c, 5, 6a.
- [ ] M1 now (K1); M2 after 4c (K2); M3 after 5, 6a, 6b (K3, K4); F-steps from the matrix; R last. Spec lines by the lead after 4b is reviewed.

## Blockers
- none (M1 to M3 and R each wait on the owner's yes for their kind; no build step waits on a person).

## Progress Log (append-only)
- 2026-12-19 Plan (planner (Opus)): task written from the owner's words, run 2026-12-19_18-23-05 (target count, cut destinations, `Canceled` calls) and T-005; steps 1a, 1b, 2, 3, 4a, 4b, 4c, 5, 6a, 6b, M1 to M3, F, R; decisions D01 to D20.
- 2026-12-19 Step 1a (builder): added `strata/flow.py` and `tests/test_flow.py` (13 tests, contract names); `python3 -m unittest tests.test_flow` OK. Notes: flow keys screens and moves by simple class name; `seen` counts a visit when the activity differs from the last seen; a move keeps the level of its first record; `entry_for` takes the catalogue dict or its screens list.
- 2026-12-19 Step 3 (builder): `IOException: Canceled` failures count in `metrics.http.cancelled` and per endpoint, no finding, not in `errors` (`strata/http.py`); 3 new tests in `CancelledTest`, pins updated (`cancelled: 0` at 3 endpoint dicts), `docs/schema.md` updated. Ran `tests.test_http tests.test_observe`: 176 OK. No gate.
- 2026-12-19 Step 1b (builder): `follow` and `tapsPerStep` in `recipes.py` (checks, `follow()`, `taps_per_step()`), built-in `taps` follows and taps once per step; `events.STEP_MARK`, `AimedBurst` cap, `split_steps` ends a step after the mark; schema recipes line. Ran `tests.test_recipes tests.test_events tests.test_bursts tests.test_cli tests.test_replay tests.test_history tests.test_plan`: 398 OK. No pin edits were needed.
- 2026-12-19 Step 1b review fixes: R1 `replay._check_events` accepts `STEP_MARK` (test with a capped recording); R2 `split_steps` puts a mark that follows a closed step on that step (cap 20 and 10 cases added); R3 new test classes above the `__main__` guard; R4 `tapsPerStep` needs `aim: elements`. Same 7 modules: 400 OK.

- 2026-12-19 Step 4b (builder, branch T-006--s4b): following in `_steps` (`_follow_verdict`, `_leave_followed`, `_leave_at_end` in `strata/bursts.py`). Decisions: a followed screen is always dumped before any step (also a scroll-only one), its dump withholding a clickable by skip text OR blocked text/id, or giving no tree, leaves as `money`; leave Backs counted once per leave (reason), `follow.backs` per Back; a 0.3 s settle after each Back; Back failing to send cuts `follow could not leave`; the end-of-burst leave reads the front once per burst of a following test. The move fields `followed`/`left` of the Contract were not added: the move outcome is already `followed` and `Flow.left` records the reasons on the screen. Safety test from leftover 2 R2 added to `tests/test_elements.py::test_lands_on_skip_agrees_with_inner_points` (it passed with no code change). `FollowTest` has 17 tests (contract names plus roam). Ran `tests.test_bursts tests.test_replay tests.test_boundary tests.test_results tests.test_elements tests.test_flow`: 298 OK. No gate. docs/schema.md updated.

- 2026-12-19 Step 4b review fixes: R1 a leave after a dump needs the read after it to show the same followed screen with Back allowed and level 1+ (unreadable: cut `front not readable`, else keep the plan, no Back); R2 `_aim` returns before build/write when leaving; R3 visit resets on any front that is not followed; R4 screens left before the dump are moves `left` (a leave decided by the dump itself stays `followed`: the move was recorded at the read); R5 `_moved` uses the followed entry for may_take; R6 end leave checks `burst_cut_seen`; R7/R8 nits. 5 new tests. Same 6 modules: 303 OK.
- 2026-12-19 Step 4c (builder, branch T-006--s4c): `strata/bursts.py`: first tree per activity kept as `screens/<SimpleName>.ui.xml` (0o600, redacted, only after the dump passed `_moved`; `flow.tree` gets the path relative to the test folder); `aim` gains `outside`, `inner`; `skipped` now uses `elements.withheld_count` (safety, fixes the inner-point miscount). Leftovers: R9 a failed dump on a followed screen reads the front once, so the gated leave applies (an unreadable front still cuts `front not readable`); R10 a dump whose screen is not the front is counted, cut after depth+1 in a row (`front kept changing while <screen> was read: no input sent`), reset on a sent step; R11 `moved_reason` records `noCapture`; R13 `_leave_at_end` sets `leaving` first. Tests: `AimCountsTest`, `TreeKeptTest`, `FollowLeftoversTest` (R9 to R13, R12 both) in `tests/test_bursts.py`; pin of exact `aim` keys updated. `docs/schema.md` updated. Ran `tests.test_bursts tests.test_replay tests.test_boundary tests.test_results tests.test_elements tests.test_flow`: 314 ok. Not done: from 6a/6b leftovers (R2 to R5, web), R4 rest (`followed` record after a dump); replay `aim` leaves `outside`/`inner` at 0.

## Handoff (READ FIRST if resuming)
- Step 4c done on branch T-006--s4c; awaits verifier. Safety item (`skipped`) landed before any phone taps.
- Current Step: create `T-006`, wave 1 (1a, 1b, 2, 3) in parallel, M1 with the owner's yes.
- What's done: Intent, findings, design, Contract; step 1b built (branch T-006--s1b).
- What's unfinished (exact): every step.
- What was tried and failed: the run folder holds no tree of MyUsage, so the target-count cause is a hypothesis until 4c and M2.
- Next command: `sh scripts/agent/board.sh`

- Step 1a done on branch T-006--s1a (flow.py, test_flow.py); next: merge, then 4a (needs 1a).
- 2026-12-19 Step 2 (builder, branch T-006--s2): `strata/elements.py` gained the D10 account words in SKIP_TEXTS (only more skipped), `Element.inner`, inner points for big clickable containers (D11; 25% of area or a third of its height; max 12; labelled non-clickable descendants, centre in area and in the container, withheld ones dropped, a container with a skip text in its family offers nothing), `withheld_count`, `outside_count`, `inner_count`. New fixtures `ui-dump-account.xml`, `ui-dump-big-card.xml`; tests AccountWordsTest, InnerPointsTest, CountsTest in `tests/test_elements.py`. Ran `tests.test_elements` (25 ok) and `tests.test_bursts` (113 ok). No existing test expectation changed (`ui-dump-card-list.xml` row is 1000x200, not big; `ui-dump-home.xml` has no clickable). CONTRACT MISMATCH: `CountsTest::test_withheld_count` says 4 on `ui-dump-pay.xml`, but the fixture has 8 withheld clickables in the area (test_bursts already pins `skipped == 8`); the test asserts 8. Lead to confirm. Not done here (outside this step): `bursts._targets` computes `skipped = clickable_in_area - len(found)`, which goes wrong once inner points are offered (step 4c should use `inner_count`/`outside_count` and subtract inner).

- Step 2 done on branch T-006--s2 (see its Log line). Open: the lead confirms `withheld_count` is 8, not 4, on ui-dump-pay.xml. Step 4c must fix `skipped` in bursts.py for inner points (inner items are copies with `inner=True`, not clickable in the dump).
- 2026-12-19 Lead: steps 1a, 1b, 2, 3 merged into T-006 (gate GREEN each). Decisions: step 2 withheld_count is 8 on ui-dump-pay.xml (Contract's 4 was wrong). Leftovers, to be built with the steps named: 1a R1 flow.py keys screens/moves by simple class name, collide across packages: 4a keys by full class name and shows the simple name as display; 1a R2 ignore None/empty activity in seen/sent/move (4a); 2 R1 bursts.py `skipped` must use elements.withheld_count and outside/inner counts (4c, BEFORE any phone taps run); 2 R2 add the unlabelled-clickable-beside-Pay-label fixture to test_lands_on_skip_agrees_with_inner_points (safety, in 4b); 2 R3/R4 duplicate inner points, shallow copy (cleanup); 3 R1 report.py shows `cancelled` (6a), 3 R2 a finding when cancelled is high with no reopens/Backs (F-step if M2 shows it), 3 R4/R5 schema note and observe test (cleanup).
- 2026-12-19 M1 (lead, Xiaomi, production, owner's yes in chat; first try refused: phone locked; run `strata-runs/2026-12-19_18-46-33`, `main` at T-005, sweep 120 events on app, MyUsage, LocateUs, notifications, news, islamicService, 14.6 min, exit 1 = findings): status completed, restored true, `strata restore` finds nothing; 0 reopens, 0 cuts, no input-escaped; 6 tests, 3 found (4 http-error findings F-0001..F-0004, all with evidence png + ui.xml on captured screens), 3 passed. Matrix: Crash/ANR none seen (no induced crash yet: M3b); Process death pass (stressor `applied`, app came back); Frames pass (p50..p99, jankyPct on all 6); Memory partial (pssStartMb, rssPeakMb, rssTrendMb filled; `pssEndMb` null in all 6 -> F2: check notes/why); HTTP errors pass (4 findings, history `seenCount 5` since 13-09-04); HTTP loops pass (`loops` 0, present); Input escaped/stays pass (the Monkey auto-rotate note once per test); Captures/evidence pass; Report: report.html written (236 KB, not yet opened in a browser); `status`/`findings`/`history`/`restore --json` parse and are right (history carries `covered`, `seenCount`); run.pid still left in the run folder after the run (known item 7, -> F3); rotation stressor `no-effect` on every test ("the app stayed at 0 degrees": the app is locked to portrait; accepted gap, honest result). BROKEN: F-0001 `getGenericConsumptionsV2 ... SocketException: Socket closed`, `first.after: process death`, event 1 of the burst after Strata's own `process_death` stressor killed the app: Strata caused it, not the app -> F1: a failure at event 1 of the burst after a killing stressor (`killed: true`) is `Socket closed` of Strata's own kill: count it as `cancelled`-class (`killedByStress`) instead of an http-error finding (D13 widened). Web page (Live/Runs/Findings) not yet looked at: needs the `strata ui` pass (after 6b). `--json` of the run: 6 test-started/test-ended, 36 burst, 30 stressor, 4 finding, run-ended last; all lines parsed.
- 2026-12-19 Step 4a (builder, branch T-006--s4a): flow in the burst loop. `flow.py` now keys screens and moves by FULL class name (`flow.full`: `pkg/.a.Cls` and `pkg/pkg.a.Cls` both give `pkg.a.Cls`); the `activity`, `from`, `to` fields of `to_dict` hold the SIMPLE name for display, so two same-simple-name classes in two packages are two entries with the same name (1a R1; test `FullNameTest`). None/empty activity is ignored by seen/sent/move/left/tree (1a R2). `engine.Session.catalogue` (runner passes `prepared.catalogue`), `blank_result` and `results.test_entry` carry `flow`, `burst["stepsOn"]`, `screen` events (`_front_seen`, `_cut_move`, `_move`, `_sent_by`, `_via` in `bursts.py`). Choices: a reopen and the return after a cut burst are no move (`last_screen` cleared in `_open` and when a burst is cut); `by` is `back` after a Back step or a boundary Back, `tap` after a step with a tap, `other` after other steps or a stressor; roam test outcome `roam`, stay with the tested activity `tested`, else `followed`. Bursts `skipped` counting untouched (4c). docs/schema.md updated (flow, stepsOn, screen event). Ran `tests.test_flow tests.test_bursts tests.test_results tests.test_engine tests.test_runner tests.test_replay tests.test_cli tests.test_recipes tests.test_events`: 541 OK. No gate.

- Step 4a done on branch T-006--s4a (see its Log line); awaits verifier. `activity` in `flow.to_dict()` is the simple name (display); the internal key is the full class name, not in the output. 4b needs `Flow.left`, `tree`, `flow.entry_for`; 4c still owns bursts `skipped`.
- 2026-12-19 Step 4a review fixes: R1 `flow.label(element, patterns)` redacts the whole text first, then collapses and cuts to 40 (number crossing char 40 leaks no digits); R2 a stay test with no `expectedActivity` calls a non-cut move `roam`; R3 the in-run `results._entry` carries an empty `flow`; R4 `flow.seen` gets the test's screen id on the tested screen; R5 a move found by the read after the dump has `by` `none` and no `via`. Same 9 modules: 546 OK. No gate.
- 2026-12-19 Step 4a review round 2: R6 `flow.label` always runs `redact.redact` (built-in rules without profile patterns; tests in test_flow and a burst with no `redact_patterns`); R7 the no-`by` test checks `via` [] in the move and the screen event; R8 one `_is_tested` helper. Same 9 modules: 548 OK. No gate.
- 2026-12-19 Lead: step 4a merged into T-006 (review rounds 1 to 3: label redaction before the cut, built-in redaction when the profile has no patterns; delta merge-ready on e4b0b40, gate GREEN). Leftovers (cleanup): 4a R6 flow.screens lists other-app activities with 0 visits (decide in 6a); R9/R10 test_flow readability, move `from strata import redact` to module imports; 4a screen id for followed screens (4b via flow.entry_for).
- 2026-12-19 HANDOVER (lead, for size): merged in T-006: 1a, 1b, 2, 3, 4a (all gate GREEN). M1 done (Log). NEXT, in order: (1) 4b follow the opened screen (Contract above; planner not needed; builder on Sonnet in worktree ../strata-T-006--s4b from T-006; hard review; include leftover 2-R2 safety test and `followed` outcome only where 4b taps); (2) 4c (must fix bursts `skipped` = withheld_count and add aim.outside/inner BEFORE any phone taps run); (3) F1 (killed-by-stressor `Socket closed` is not an http-error finding), F2 pssEndMb null, F3 run.pid left behind: each a small step, planner not needed for F-steps with a clear cause; (4) 6a report and 6b web page in parallel with 4b (6a/6b only touch report.py/web: no overlap with bursts.py); (5) step 5 replay; (6) M2 taps with follow (owner's yes needed for the taps plan; show plan first), M3 replay/induced crash/page; R rerun; merge T-006 into main needs the owner's yes. Worktrees: ../strata-T-006 (task branch), ../strata-T-006--s1a,s1b,s2,s3,s4a are merged and can go with the owner's yes for deletes. Phone: Xiaomi rwjjs4emin5pqsuk must be unlocked by the owner before each run.
- 2026-12-19 Step 6a (builder, branch T-006--s6a): report.py shows per test "Screens reached, tN" (screen with tree link, id, level, visits, steps, events, left) and a moves table (from to, by, via, times, level, outcome) under Tests; no flow, empty or malformed flow renders nothing. Choice (4a R6): screens with 0 visits (other-app activities) are listed last and marked "passed through". Shareable copy drops `via` labels and tree links. `metrics.http.cancelled` (leftover 3 R1) shows in Test details as "N cancelled HTTP calls (not errors)" only when above 0 (no new column, so table pins stay). 7 new tests in test_report; `tests.test_report`: 49 OK. No gate.
- Handoff 6a: done, awaits verifier. Only report.py and test_report.py touched.
- 2026-12-19 Step 6b (builder, branch T-006--s6b): `app.js` gained `flowView` (screens and moves in `testDetail`), `screenNow` (last `screen` event in Live; `foldEvents` keeps `model.screen`); all text through `h()`. Tests `FlowViewTest` (3) in `tests/test_web_page.py`; ran `tests.test_web_page`: 45 OK. No gate, no css change.
- Step 6b done on branch T-006--s6b; awaits verifier. Not looked at in a browser (M-pass `strata ui` pending).
- Step 4b done on branch T-006--s4b (see its Log line); awaits verifier and hard review. 4c still owns bursts `skipped`; step 5 (replay) must know `follow` and `stepsOn`.

- 2026-12-19 Lead: step 4b merged into T-006 (review rounds 1 and 2; delta merge-ready on faa1396). LEFTOVERS for 4c (same file bursts.py, BEFORE any phone taps): 4b R9 failed dump on a followed screen cuts with the wrong text (read the front once after a failed dump so the gated leave applies, or own cut text; add test); 4b R10 the 'screen changed after the dump, keep the plan' branch is unbounded (count it like leaving Backs, at most depth+1 in a row, reset when a step is sent, then cut; add test); R11 record the real leave reason (noCapture vs money); R12 tests for R5 (may_take uses follow_entry) and R6 (burst_cut_seen before end Back); R13 `_leave_at_end` set self.leaving before _front_seen; R4 rest (screen left after its dump records `followed`). From 6a: R1 tests above __main__ guard, R2 pin `tree` as relative to tests/<tN>/ in the 4c Contract and schema line, R3 refuse `..` segments, R4 drop empty Via column in the shareable copy, R5 hostile text in more fields. From 6b: Live clears model.screen on test-started (stale screen), show via in Live, tests above guard, assert [None, None], no empty moves ul. Decision (lead): the owner's order stands; 4c then F1 to F3 then cleanup step for the report/web leftovers.
- 2026-12-19 Lead: step 4c merged into T-006 (review merge-ready on 15b31dd; `skipped` fixed before any phone taps). CLEANUP leftovers (one cleanup step, planner not needed): 4c R1 tree file names compared case-insensitively + Windows reserved names + O_EXCL; R2 tests for hostile activity names, built-in redaction with no patterns, name clash; R3 assert no tree for a no-capture screen in the R11 test; R4 (4b) a screen left after its own dump records `followed`, should be `left`; R5 compare after[:2]==front[:2]; R6 reset/reword `changed`; R7 inner_count from found; R8/R9 test tidy. Replay now also writes screens/*.ui.xml (note in schema). F1: report shows killedByStress. F2 and F3 await builder fixes.

- 2026-12-19 F1 (builder): `SocketException: Socket closed` at event 1 of a burst after a killing stressor (`process_death`, `permission_revoke`) or recovery is counted in `metrics.http.killedByStress` (and per endpoint), no finding; elsewhere it stays an `http-error`. Glue: `observe.py` sets `tracker.killed_by_stress` per row (killed and no event>=2 marker read since the kill). Ran `tests.test_http tests.test_observe tests.test_report tests.test_bursts tests.test_recorder`: OK. No gate. Handoff: nothing left; report.py could show `killedByStress` like `cancelled` (not done).
- 2026-12-19 Lead: F1 merged (review merge-ready on 4a5ceb2). CLEANUP leftovers: F1 R1 tests for the recovery path and for no carry-over into burst n+2; R2 test with real shapes (stressor burst=n, marker e11); R3 document the window in the comment and schema (from the kill until the second marker of the next burst); R4 report shows killedByStress like cancelled; R5 schema clauses for cancelled/killedByStress.

- 2026-12-19 F2 (M1 Memory partial): cause: `Meter.boundary(..., pss=True)` was never called, so `pssEndMb` was never read (note was the default "not read"). Fix: `strata/bursts.py` asks for PSS at the boundary after the last planned (or last replayed) burst only; `strata/measure.py` note now says the test ended before its last burst. Tests: new `test_the_end_pss_is_asked_at_the_last_boundary_only`; two boundary-command tests updated; `tests.test_bursts`, `tests.test_measure` OK (201).
- Handoff F2: done; the Xiaomi rerun should show pssEndMb filled.
- 2026-12-19 F2 review fixes: R1 time limit also asks end PSS; R2 replay, reopen-cut and limit tests check meminfo only at the last boundary; R3 neutral note + test. test_bursts, test_measure OK (202).
- 2026-12-19 F3 (builder, branch T-006--f3): DECISION: remove `run.pid` (not mark) as the last act of `runner.run`, after the `finally` cleanup and only when `results.json` exists; `control.status` already trusts final results before the pid, so a crash between results and removal still reads finished, and a crash before results leaves the pid so a dead pid reads `interrupted`. Added `runfolder.clear_pid` (quiet on missing/unwritable). Tests: clear_pid (runfolder), finished run without pid keeps status (control), runner and launch asserts now expect no pid. Ran test_control, test_launch, test_runner, test_runfolder, test_web: green. Left: nothing.
- 2026-12-19 F3 review fixes R1-R6 (builder): pid removed only when on-disk results have a final status (`runfolder.results_final`); `_child_refused` clears the parent's pid after its final write; tests for both and for the stay-on-failed-save branch; schema.md, runfolder docstring, detach race sentence, clear_pid and blank-line tidy. Ran test_control, test_launch, test_runner, test_runfolder, test_web.

- 2026-12-19 HANDOVER 2 (lead, for size; branch T-006 at the commit after f52bcf5, gate GREEN f52bcf5, nothing on main, nothing pushed). MERGED in T-006: 1a, 1b, 2, 3, 4a, 4b, 4c, 6a, 6b, F1, F2, F3. NEXT, in order: (1) ONE CLEANUP step (builder Sonnet, branch T-006--cl from T-006; no planner; hard review not needed except bursts.py parts): the leftovers in the Lead Log lines "step 4b merged", "step 4c merged", "F1 merged" (4c R1 tree name case-insensitive/Windows reserved/O_EXCL + tests R2/R3; 4b R4 `left` outcome for a screen left after its dump; R5 after[:2]==front[:2]; R6 changed reset; R7; 6a R1 tests above __main__, R3 refuse `..`, R4 drop empty Via column in shareable copy, R5 hostile text in more fields; 6b R1 Live clears model.screen on test-started (stale screen), via in Live, tests above guard, [None, None], no empty moves ul; F1 R1-R5 incl. report shows killedByStress and cancelled). (2) Step 5 replay (Contract above; hard review; D09 `stepsOn` compare, best-effort when a step went to another screen or follow.backs differ). (3) M2: a taps run WITH follow on the Xiaomi (production, `--allow-production-taps`, owner's yes, phone unlocked; SHOW THE RUN PLAN FIRST: profile myetisalat, recipe taps, which screens, events budget); check aim.skipped/outside/inner, follow.steps/backs/left, flow moves, pssEndMb filled (F2), no Socket closed finding after process death (F1), no run.pid left (F3). (4) M3: `strata ui` page pass with screenshots (flow on run view, Live last screen), report.html opened in a browser with screenshot, replay of an M2 run, induced crash `adb shell am crash com.etisalat` (owner's yes, D16). (5) R rerun and fill the coverage matrix in the Log; then ask the owner for: merge T-006 into main (fast-forward), STATE.md on main, spec lines (FR-I9 follow and the tap cap, FR-R flow; the lead writes them after the owner's hand-over), deleting worktrees ../strata-T-006--* (all merged: s1a s1b s2 s3 s4a s4b s4c s6a s6b f1 f2 f3). Run `sh scripts/agent/gate.sh T-006` (no --reuse) after each merge; a conflict is only the task-file Log: keep both sides with a script (never `sed -i -e` on macOS). Reviewer rule: SHA must equal REVIEWED_SHA; for tiny fixes the lead edited a test itself (F3) and proved it fails without the fix.
- 2026-12-19 Step 5 (builder, branch T-006--s5): `run_differences` compares `stepsOn` over the common prefix (`burst N: step K was sent on X, recorded on Y`) and `follow.backs` (only when the recording has `stepsOn`, same reach rule as `backSkipped`). The D19 step-mark test passed with no code change (replay already splits on `STEP_MARK`). `FollowReplayTest` subclasses `AimedReplayTest` for its helpers, so it re-runs those tests too. Ran `tests.test_replay tests.test_bursts tests.test_boundary`: 270 OK. No gate. Handoff: step 5 done; hard review next.
