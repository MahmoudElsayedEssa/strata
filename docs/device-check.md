# Device check, round 1: Xiaomi on Android 17

Date: 2026-12-16. Device: Xiaomi 25080RABDG, Android 17 (API 37), USB, `log.tag=I`. App: `com.etisalat` 88.8.8, a local debuggable build of a production-backend flavor. No emulator, no staging or mockup build. No taps were sent: input was scrolls and Back only.

Probe: `probe/device_check.py` (and `probe/language_check.sh`). Raw, redacted output: `tests/fixtures/device/xiaomi-25080RABDG-api37/`. Every setting the probe changed was journaled, put back and read back after each of the four runs; the journal ended empty every time.

## Results per item (spec section 9)

| # | Assumption | Result | Evidence |
|---|---|---|---|
| 1 | `monkey -f` injects Strata's event lists | **Proven** on Android 17: 36 events (2 drags, Back, waits, markers), `Events injected: 36`, no launch of its own | `monkey-script-run.txt` |
| 2 | Markers from inside the list (`RunCmd`) reach the log | **Proven**: 3 of 3 | `monkey-marks.txt` |
| 3 | A screen survives Home and process death | **Proven**: `SettingActivity` opened by deeplink came back after Home and after `am kill` + launcher | `probe-results.json` |
| 4 | Deeplinks open screens | **Proven** with a host the app accepts, sent straight to `SplashActivity`: `MyUsage` → `ConsumptionActivity`, `AccountHistory` → `AccountHistoryActivity`, `settings` → `SettingActivity`. The spec's `myeand://vgv47.app.goo.gl` template does **not** work: the app ignores hosts it doesn't own and lands on Home | `probe-results.json` |
| 5 | Debuggable flag readable | **Proven**: `pkgFlags` has `DEBUGGABLE`; `run-as` works | |
| 6 | HTTP lines visible, with durations | **Proven** on a cold start: 9 requests, 9 responses with `(NNNms)`, tag `okhttp.OkHttpClient`, info level (visible with `log.tag=I`). A warm start makes no calls, so classification needs a cold start | `http-lines-cold-start.txt` |
| 7 | Backend class per variant | **Partial**: this build is *production* (`mab.etisalat.com.eg`). It also called `api.twistmena.com`, which the profile must list as neutral. Other variants not installed | `http-lines-cold-start.txt` |
| 8 | LeakCanary lines visible | **Not proven**: after `setprop log.tag.LeakCanary D` no line from LeakCanary itself appeared (no leak was triggered). The earlier count matched adb's own command lines | `leakcanary-lines.txt` |
| 9 | Screen-open lines in the log | **Proven**: `ActivityTaskManager: START u0 … cmp=…` with the component | `screen-open-lines-cold-start.txt` |
| 10 | Edge-zone sizes readable | **Proven**: `InsetsSource` lines for status bar, navigation bar and gesture zones | `insets.txt` |
| 11 | Collapse the shade, read guard settings | **Proven**: `cmd statusbar collapse` exit 0; all 7 guard settings readable | |
| 12 | Lock-task from the shell | **Failed**: `am task lock` had no effect. Not used (FR-S8 d) | |
| 13 | Large screen makes the app 600dp+ and overrides the portrait lock | **Proven**: `wm density 260` + rotation 90 → the portrait-locked `MainActivity` reported `w1706dp h788dp … land`. Effective width is read from `mLastReportedConfiguration` | `largescreen.txt` |
| 14 | `am kill` ends the backgrounded app | **Proven** | |
| 15 | "Don't keep activities" without restart | **Proven**: the app's activity records went from 14 to 8 after Home | |
| 16 | Per-app language switches the app | **False**: with `set-app-locales ar` the app stayed in English (19 then 17 English texts, the same 2 Arabic ones). MyEtisalat uses its own language setting, so the language stressor moves to P2 | `ui-before-language.txt`, `ui-after-ar.txt` |
| 17 | Permission back to its exact state | **Proven**: CAMERA revoked then restored with the same flags (`pm grant` + `pm set-permission-flags … user-set`) | |
| 18 | `/proc/<pid>/stat`, `ps`, `gfxinfo`, `meminfo` readable | **Proven**. `meminfo` took 0.3 s, cheap enough per burst. `gfxinfo` on Android 17 reports two janky figures: `Janky frames: 30 (0.28%)` (deadline-based) and `Janky frames (legacy): 9117 (85.23%)` | `gfxinfo.txt`, `meminfo.txt` |
| 19 | Boundary work within budget | **Proven** with a raw screenshot: 0.4–0.5 s per boundary (PNG 1.0–1.5 s, no screenshot 0.2 s) | |
| 20 | Black screenshot means capture blocked | **Partial**: a normal screen capture has ~1000 distinct colours; no `FLAG_SECURE` screen was reachable to compare | |
| 21 | Emulator snapshot load | Not tested: no emulator on this Mac | |
| 22 | Journal copy survives a restart | Not tested: needs a reboot of the phone | |

## What else the device taught us

1. **Debug builds have two launchers.** LeakCanary adds `leakcanary.internal.activity.LeakLauncherActivity` beside the app's `IconDefault`. A generic launch (`resolve-activity`) opens Android's chooser. Strata must launch the app's own launcher by name, and Monkey's random mode would sometimes start LeakCanary.
2. **A locked phone silently invalidates a run.** With the keyguard up, activities start but never show: deeplinks stop at Home, screenshots and UI dumps show the lock screen or always-on display (`com.miui.aod`). Strata must check `isKeyguardShowing` before a run and before each test, and treat a lock mid-run as an interruption, not a test result.
3. **"Stay awake while charging" is not enough on this Xiaomi** (`stay_on_while_plugged_in=2` but `mStayOn=false`). Raising `screen_off_timeout` for the run (journaled) is what keeps it on.
4. **Monkey resets rotation when it ends** (`:Sending rotation degree=0, persist=false`). Rotation must be applied after each burst's Monkey exits, never assumed to survive it.
5. **Density changes are global**: other apps (here Telegram) reflow too. Restore is already journaled; the report should say the whole device was resized.

## Still open

- Items 7 (other variants), 8 (a real leak line), 20 (a secure screen), 21 (emulator), 22 (reboot): need a staging or mockup build, a triggered leak, an emulator, and the owner's OK to reboot the phone.
