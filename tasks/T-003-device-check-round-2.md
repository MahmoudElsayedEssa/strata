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
