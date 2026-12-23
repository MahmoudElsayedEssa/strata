# T-003 Device check, round 2
Status: waiting-human | Owner: product owner (emulator and build) | Branch: main | LastUpdated: 2026-12-16 | Next: an emulator and a staging or mockup debug build

## Goal (1 line)
Settle the spec section 9 items round 1 could not: 7 (other variants' backend class), 8 (a real LeakCanary line), 20 (a FLAG_SECURE screen), 21 (emulator snapshot), 22 (journal copy after a reboot), 23 (Compose tags in UI dumps), 24 (Codesoul answers as JSON).

## Intent
- Asked: "we want. to close the specs and the expolration to start developing in Strata" (round 2 does not block building).
- Confirmed by the product owner: 2026-12-16

## Contract
Run `probe/device_check.py` on an emulator and with a staging or mockup build; update docs/device-check.md and spec section 9.

## Blockers
- 2026-12-16 `needs-person` — emulator (none on this Mac) and a staging or mockup debug build; a reboot OK for item 22 — product owner — since 2026-12-16

## Manual checks from T-001 (need a device or Windows; not tests)
Copied from `tasks/T-001-strata-p1.md`, "Manual checks for T-003". Each one is done by a person or a probe run; record the result under it.
- T3-1 Windows: `python -m unittest tests.test_lock`, then a real `DeviceLock` held by a live process is refused and one held by an ended process is taken over.
- T3-2 Emulators API 26, 28, 29: `cmd uimode night yes` takes effect (read back with `cmd uimode night`); set `dark_mode` `min_api` to the lowest that works.
- T3-3 Record `getprop`, `wm`, `dumpsys battery`, `pm list`, `dumpsys package`, launcher query, `dumpsys window` (keyguard), `dumpsys activity activities`, a `uiautomator dump`, a Java crash, a native crash, an ANR, a StrictMode line and a LeakCanary leak; replace every file under `tests/fixtures/device/written/` and rerun the suite.
- T3-4 `strata profile build myetisalat --repo <MyEtisalat checkout>` gives 315 screens plus `app` (324 entries before case-insensitive duplicates); the repo's `git status` is unchanged after it.
- T3-5 A deeplink screen confirmed by activity, one by marker (`AdminTool.CardList` on Home) and one left "opened, not confirmed" on the Xiaomi.
- T3-6 Lock the phone mid-run: the test ends aborted "screen locked", the run waits and goes on after unlock; `screen_off_timeout` is back after the run.
- T3-7 Emulator: logged out mid-run with a snapshot named in the profile loads it and carries on; with a snapshot of an older build the run ends interrupted.
- T3-8 A `FLAG_SECURE` screen (`SubscribeUsingNewCardActivity`) gives a flat black raw screenshot recorded as "screenshot blocked" (item 20).
- T5-1 Monkey event costs of `Tap`, `PressAndHold`, `PinchZoom`, `DispatchString` (send a list of each, read `Events injected`).
- T5-2 `// CRASH:` and `// NOT RESPONDING:` output of `monkey -f` with a crash and an ANR injected; replace `tests/fixtures/device/written/input/monkey-*.txt`.
- T5-3 `mCurrentRotation` in `dumpsys window` after a rotation, and the insets after it.
- T5-4 Each stressor's effect read on an emulator API 26, 29 and the Xiaomi (rotation on a portrait-locked screen is `no-effect`; large screen `applied`).
- T5-5 The guard's put-back commands (`svc bluetooth`, `cmd connectivity airplane-mode`, `cmd notification set_dnd`) on API 26 and 37.
- T5-6 Pull the cable mid-burst and plug it back within 60 s: the run goes on; reboot the emulator mid-run: the test ends "device restarted" and the journal is empty after the run.
- T5-7 Does Android's toybox `date '+%m-%d %H:%M:%S.%N'` give nine digits on API 26 and 37? (6c-2 evidence clock; falls back to the last log line's time if not.)
- T5-8 `cmd notification set_dnd` exists on API 26 and 27? `pm set-permission-flags` exists on API 26 to 28? Does `pm revoke`/`pm grant` change system flags so the journal's whole-line read-back (`grep -m1 '<perm>: granted'`) mismatches?
- T5-9 `system screen_brightness` false escapes with adaptive brightness on (Xiaomi); async `svc wifi|data|bluetooth enable` settle time vs `SETTLE_S` 1.0 s; radios after airplane mode off.
- T7-1 Each of the five MyEtisalat variants: `strata doctor --launch` and a run's cold start give the right backend class with its hosts; `strata run --recipe taps` exits 2 on prod, ppt and huawei (Definition of Done item 5).
- T7-2 The smoke plan on an emulator and on the Xiaomi with a crash injected mid-run (`am crash <pkg>` from another shell): the run goes to its last test, the report shows the crash with its screenshot before it and a replay command (Definition of Done item 3).
- T7-3 `strata run --detach --json`, then from another terminal `status`, `wait --timeout 30`, `stop` once and twice, on macOS, Linux and Windows; closing the first terminal does not stop the run.
- T7-4 Ctrl+C once, then twice, in a foreground run: `strata doctor` shows nothing pending; the report is written.
- T7-5 Pull the cable mid-run and leave it out: status `interrupted`, exit 3 (4 if a change stayed), report written; plug it back within 60 s: the run goes on.
- T7-6 `report.html` opens with the computer offline in Chrome, Safari and Firefox; `report-shareable.html` holds no image, UI dump or raw log line (`grep -c '<img\|data:' report-shareable.html` is 0) (Definition of Done item 6).
- T7-7 After a run where every test passed, `find strata-runs -name '*.png' -o -name '*.ui.xml'` prints nothing (Definition of Done item 6).
- T7-8 `strata ui`: reachable on 127.0.0.1 only (another computer on the network gets no answer), 404 without the token, a POST from another page refused; closing the browser does not stop a run and reopening shows it (FR-S10, FR-U7).
- T7-9 Screenshots of every place in light and dark, at 1400 px and 420 px, and of each state in `docs/ux.md` "States every screen must handle" (production, unknown, interrupted, not restored, no device, several devices, busy, first run on a phone), compared with the prototype.
- T7-10 Walk J1 to J6 of `docs/ux.md` on an emulator: start a run from the page, watch it, stop it, read the report, replay a finding, restore a device.
- T7-11 NFR-3 (item 19): time spent at a boundary on the Xiaomi and an emulator API 26 from `events.ndjson` (`t` of `burst` against the next `stressor`/`burst`), under 2 s; the observer's boundary calls are `screencap`, `date`, the front read and the drain.
- T7-12 A LeakCanary leak near the end of a run: the run waits for the analysis and the leak is listed as approximate (FR-DT5).
- T7-13 First run on a real phone asks once; the second does not; `--json` without consent exits 2 naming `--yes` (FR-S14, FR-C5).
- T7-14 Replay of a crash on the same emulator is `same-input-env`; on another device `same-input` with what differs; `reproduced` counts in the original run (FR-F3).
- T7-15 `logcat -v threadtime -T '<MM-DD HH:MM:SS.mmm>'` is accepted on API 26 and 37 (the per-test stream start), and `date '+%Y-%m-%dT%H:%M:%S'` answers.
- T7-16 FR-S9 (item 9): with a `blocked_screens` activity in the profile, the `START ... cmp=` line arrives fast enough that Monkey is stopped within about a second; how many events still landed.
- T7-17 Windows: a burst of 500 events fits the command line (`MAX_BURST`); the detached child runs with no window; the stop file works.
- T7-18 `logcat -v threadtime -T '<MM-DD HH:MM:SS.mmm>'` across the year change, both directions: a stream started at `12-31 23:59:59.000` while the device clock reads `01-01`, and one started at `01-01` while the old lines are `12-31`: which lines come, and what year logcat gives an `MM-DD` time. The code (7z22) never resumes a test's log across a year change (it starts at the test's own start), so this check only decides whether it could. Also the gap between two tests: it is read at the first `burst_started` and at the boundary; a line that reaches the stream after the first read waits for the boundary (accepted: at most one burst), so check how long the stream takes to give the lines logged between two tests.

## Results (read-only checks on the Xiaomi 25080RABDG, API 37, 2026-12-19; no tap, no change, production build `com.etisalat` installed)
- T5-7 (API 37 only): `date '+%m-%d %H:%M:%S.%N'` gives nine digits (`12-19 11:39:48.287441319`). API 26 open (no emulator).
- T7-15 (API 37 only): `date '+%Y-%m-%dT%H:%M:%S'` answers; `logcat -d -v threadtime -T 'MM-DD HH:MM:SS.000'` is accepted and returns lines from that time on. API 26 open.
- T5-8 (API 37 only): `cmd notification set_dnd` and `pm set-permission-flags` both exist. API 26 to 28 open; the journal read-back question (does `pm revoke`/`pm grant` change system flags) needs a change on the phone and was not run.
- T5-3 (partly): `mCurrentRotation=ROTATION_0` is readable; a rotation was not applied.
- Not run, and why: everything that taps or sends events (T5-1, T5-2, T5-4, T7-1 to T7-2, T7-11, T7-16) because the only installed build is production and Strata never taps there; items 7, 20, 21, 24 and T3-2/T3-7 need a staging or mockup build, an emulator or Codesoul; item 22 and T5-6 need a reboot or cable pull (owner's OK); T7-18 needs a clock change.
- Item 22 (Xiaomi, API 37, 2026-12-19, owner's yes): a file written to `/data/local/tmp` before `adb reboot` was still there with the same content after boot (`sys.boot_completed=1`), read before the phone was unlocked. So the device-side journal copy survives a restart; spec item 22 and FR-S5 can drop "unverified" for this phone. Marker removed. Other phones and emulators not tried.
