# Strata: requirements and functional spec

Status: **closed for P1** (2026-12-16). Draft 5 is the spec P1 is built against; changes from here go through a task and a note in section 12. Items still unproven on a device (section 9: 7, 8, 20, 21, 22, 23, 24) are task T-003 and do not block building.

## 1. What Strata is

Strata stress-tests an Android app from the outside. It drives the tools that already ship on every device (Monkey, `am`, `wm`, `settings`, `svc`, `cmd`, `dumpsys`, `logcat`, `screencap`, `uiautomator`) against one connected emulator or phone. It picks a screen, applies a recipe of stresses, keeps going when the app breaks, and writes a report of what broke, with statistics and a way to replay each problem.

Strata adds four things the device tools do not have:

1. **Orchestration**: run screens × recipes × seeds as one plan.
2. **Keep going**: survive crashes, hangs and its own errors until the plan is finished.
3. **Detection and measurement**: crashes, hangs, leaks, network problems, frames, CPU and memory, per test.
4. **Reporting**: unique problems with replay commands, statistics, and history between runs.

The name: a run is built from layers (strata) of stress, input, device changes and network, stacked per recipe.

## 2. Users and how each one uses it

| User | Uses | For |
|---|---|---|
| Developer, QA | The **web page** on their own computer (`strata ui`) | Pick screens and options, watch a run, read reports, replay a problem |
| AI agent, script | The **command line with JSON output** | Start a run, wait for it, read findings, replay |
| Anyone in a terminal | The same command line, human output | Quick single test |

All three sit on one engine (section 6). Strata is generic: everything app-specific lives in a profile (`profiles/<app>.json`). MyEtisalat is the first profile.

## 3. Goals and non-goals

Goals:
- G1. Find crashes, hangs and leaks that normal manual testing misses.
- G2. Work with whatever is connected: emulator or real phone, **any debuggable build of the app**, no special setup per device.
- G3. Never stop early: every test in a plan runs, and the report is always written.
- G4. Give numbers: frames, CPU, memory and network per screen, comparable between runs.
- G5. Make every problem reproducible: the exact input, stressors, build and device are recorded and can be sent again.
- G6. Be as light as possible: Python standard library, nothing added to the app, nothing installed on the device for the core.
- G7. Be usable by people (a web page) and by agents (JSON) without a second code path.
- G8. Do no harm: never tap on a production backend, always put the device back as it was, and never leave account data where it can leak.

Non-goals:
- N1. Not a scripted UI test framework (that's Maestro or Espresso).
- N2. Not a CI service. Jenkins has no emulator today; Strata runs locally. Its exit codes and JSON make CI possible later.
- N3. No change to the app under test. Ideas that need app code (a bad-backend interceptor) live outside Strata.
- N4. Not a cloud device farm, and no upload of results anywhere.
- N5. Not for release builds: they are not debuggable and Strata refuses them.

## 4. Words used in this spec

| Word | Means |
|---|---|
| Device | One emulator or phone that `adb` sees |
| Profile | App settings: package names, production and test hosts, how to open a screen, log patterns, screen catalogue |
| Screen | A place in the app Strata can open: `app` (launcher), a deeplink screen id, or an activity |
| Input | The events sent to the app: a list Strata writes from the seed and Monkey injects; Fastbot later |
| Event list | The exact input for one burst, saved before it is sent |
| Stressor | One device-level change: rotate, kill the process, go offline, dark mode, and so on |
| Recipe | Input settings plus which stressors fire between bursts and how often |
| No-tap recipe | A recipe whose input cannot tap: scrolls and Back only (FR-I7) |
| Burst | A short block of input events (default 100). Stressors, checks and measurements happen between bursts, never during one |
| Test | One screen + one recipe + one seed + an event count |
| Plan | An ordered list of tests |
| Run | One execution of a plan, in its own folder, as its own process |
| Finding | A unique problem (crash, hang, leak, …), grouped across tests by its signature |
| Backend class | *Test*, *production* or *unknown*: where the app's calls really go (FR-S2) |
| Journal | The record of every device change and its original value, used to put the device back (FR-S4) |
| Manifest | The record of what one test actually did, used to replay it (FR-F6) |
| Capture | A screenshot or a UI tree dump |

## 5. Functional requirements

Priority: **P1** = first release, **P2** = next, **P3** = later.

### 5.1 Device and app

| ID | Requirement | P |
|---|---|---|
| FR-D1 | Find `adb` on PATH, else under `ANDROID_HOME` / `ANDROID_SDK_ROOT`. Say clearly if it is missing. | P1 |
| FR-D2 | Use the only connected device. With several, require `--device <serial>`; never guess. | P1 |
| FR-D3 | Find the app: the profile lists its package names (MyEtisalat: `com.etisalat`, `com.etisalat_testing`). Use the one that is installed; with both installed, require `--package`. Launch it through its own launcher activity, named explicitly: debug builds also carry LeakCanary's launcher (`leakcanary.internal.activity.LeakLauncherActivity`), and a generic launch opens Android's chooser. | P1 |
| FR-D4 | Record for the report: device model, manufacturer, Android version, API level, ABI, screen size and density, emulator or real, USB or network connection, battery level and temperature; app package, version name and code, debuggable or not. | P1 |
| FR-D5 | Skip any stressor the device can't do (API level, emulator-only, network adb) and list it in the report as skipped with the reason. | P1 |
| FR-D6 | If the device disconnects, wait up to 60 s for it to come back. If it doesn't, mark the rest of the plan "not run" and still write the report. | P1 |
| FR-D7 | One run per device at a time (a lock file per device serial). A second run on the same device is refused with the id of the first. | P1 |
| FR-D8 | `strata doctor` checks and explains: adb present, one device, app installed and debuggable, logged in, debug logs visible (the Xiaomi test phone drops them), the backend class with each piece of evidence behind it (FR-S2), device changes still waiting to be put back (FR-S5), free storage on the device. | P1 |
| FR-D9 | **A locked screen invalidates a run**: activities start but never show, so deeplinks stop at Home and captures show the lock screen. Strata checks `isKeyguardShowing` before the run and before each test; a lock mid-run ends that test as aborted ("screen locked") and the run waits up to 60 s for an unlock, then ends as interrupted. During a run it raises the screen timeout (journaled), because "stay awake while charging" is not honoured on every device. | P1 |

### 5.2 Safety

| ID | Requirement | P |
|---|---|---|
| FR-S1 | **Debuggable builds only.** Strata reads the app's debuggable flag from the device (**unverified** on every device, item 5) and refuses anything else. No override. This is what "any debug variant" means: staging, prod, huawei, ppt and mockup debug builds all work. | P1 |
| FR-S2 | **Know the backend, and fail closed.** The backend is *test*, *production* or *unknown*. The package name can't tell (four of five MyEtisalat variants share one), and neither can the build alone (a staging build's server address can be changed inside the app at run time), so the evidence is the hosts the app actually calls, read from its HTTP log lines. The profile lists production hosts, test hosts and neutral hosts (analytics and the like). Rules: any call to a production host → *production*. *Test* needs at least one call to a test host and no call to a production host or to a host the profile does not list. Anything else, including seeing no calls at all, is *unknown*. The class is decided during the first launch, before any input is sent, and watched for the whole run: if a production or unlisted host shows up later, input stops, that test ends as aborted, and the rest of the run follows production rules. Calls that do not pass through the app's logged client (web views, Flutter, image loading) are not seen, and the report says so. Each variant's class is proven once on a device (**unverified**, items 6 and 7). | P1 |
| FR-S3 | **What each class may run.** *Test*: every recipe. *Production* and *unknown*: no-tap recipes only (FR-I7), and only after an explicit acknowledgement (a checkbox in the web page, `--allow-production-backend` on the command line). A recipe with taps runs there only with a second opt-in for that one run (a second checkbox in the web page, `--allow-production-taps` with `--allow-production-backend` on the command line; T-004): the first acknowledgement says the person knows where they are, it does not make random taps safe. The taps opt-in is never remembered, `--yes` and `--json` never stand in for it, it needs a profile with non-empty `blocked_screens` and `login_activities` (else the whole run is refused, also with `--skip-refused`), and a recipe that types text stays refused there ("not run: typing is not allowed on this backend"). With it, real purchases, plan changes, tickets and orders on the live account are possible: the report says taps were sent at the owner's risk. A run that asks for a refused recipe is refused with exit code 2 and names the recipe; with `--skip-refused` the allowed tests run and the others are marked "not run: not allowed on this backend". The report header shows the class, the evidence and anything refused. | P1 |
| FR-S4 | **Recovery journal.** Every change Strata makes to the device follows one order: read the original value → write it to the journal → apply the change → read back to confirm it → run → put the original back → read back to confirm → only then drop the entry. This covers settings, display size and density, permissions, app language, network switches, lock-task mode, "don't keep activities", emulator console changes, files Strata put on the device, and processes it started there (Monkey). | P1 |
| FR-S5 | **The journal survives anything.** It is saved per device in a fixed per-user folder (not the folder Strata is started from), flushed to disk before the change is sent, and copied to the device's temp folder so a different computer can put that device back (**unverified** that the copy survives a restart, item 22). An original value is written once and never overwritten by a later run. Every Strata command that touches a device first finishes any pending restore on it, starting by stopping a Monkey left running; `strata restore` does it by hand and `doctor` shows what is pending. Restoring is safe to repeat and works after the device restarts. If a value cannot be confirmed as restored (device gone, value refused), the entry stays, the run reports "device not restored" and exits with code 4 (FR-R8). | P1 |
| FR-S6 | Never turn off Wi-Fi on a device connected over network adb (it would cut Strata off). The offline stressor uses mobile data or emulator network controls there, or is skipped. | P1 |
| FR-S7 | **Text evidence: keep little, then redact.** Stored log lines are only those of the app's own processes plus the system's lines about the app (crash, ANR, screens opening); other apps' lines are never stored. HTTP lines are reduced to method, path without query values, status and duration: MyEtisalat's debug builds log full headers and bodies, and those are never written to disk. What remains is redacted by the profile's patterns: tokens, cookies, JWTs, session ids, phone numbers. Redaction is best effort; the report says so and never calls evidence safe to share (FR-S13). | P1 |
| FR-S8 | **Keep input inside the app.** (a) Strata's event lists never put a touch in the system's edge zones: status bar, navigation bar or gesture strip, and the side strips of the Back gesture (sizes read from the device; **unverified**, item 10). (b) Monkey, while it injects, refuses to open any other app's screen. (c) As a net, at every burst boundary Strata collapses the status bar and compares a guard list of settings (Wi-Fi, mobile data, airplane mode, Bluetooth, rotation lock, brightness, do-not-disturb); a change Strata did not make is put back and counted as an "input escaped" event in the report (**unverified**, item 11). (d) Pinning the app (lock-task mode) is used only on devices where the device check shows it works from the shell: it did not work on the Xiaomi with Android 17 (item 12), so (a) to (c) carry the guarantee. | P1 |
| FR-S9 | Profile option `blocked_screens`: screens input should not stay on, for example payment confirmation. Strata sees a screen open in the log stream it is already reading (**unverified** per Android version, item 9), stops the burst and goes Back. That takes up to about a second, so a few events can still land there, and a screen that is only a route inside one activity is not seen at all. It lowers the risk; it is not a guarantee, which is why production gets tap recipes only behind the second per-run opt-in, and only with `blocked_screens` listed (FR-S3). Avoiding one button inside an allowed screen needs Fastbot (FR-I6). | P1 |
| FR-S10 | The web page listens on `127.0.0.1` only, with a random token in its address, and checks the request's origin, so no other page or computer can start a run. | P1 |
| FR-S11 | **Permissions go back exactly.** The revoke stressor touches only permissions it can restore exactly: granted now, not a one-time grant, not fixed by policy. The journal stores each one's state and flags; restore returns it to that state and never grants a permission that was not granted before the run (**unverified**, item 17). | P1 |
| FR-S12 | **Captures (screenshots and UI tree dumps) cannot be redacted reliably**, so they follow a policy instead. (a) They are written to disk only as evidence for a finding or an aborted test; the rolling pair held during a test (FR-E1) is otherwise thrown away. (b) They are never taken while a screen from the profile's `no_capture_screens` is in front (OTP, payment, card entry, ID capture), nor kept when the screen blocks capture itself (FR-E3): the evidence then says "capture withheld". (c) `--no-captures` turns them off for a run, and the report says its evidence is reduced. (d) A recipe that needs a picture of every burst (`bigtext`) says so, and the run shows that before it starts. A sensitive screen that is only a route inside one activity cannot be recognised; for such runs `--no-captures` is the answer. | P1 |
| FR-S13 | **Run folders are private by default.** They are created readable by their owner only where the system allows it, and stay git-ignored. A report that holds captures carries a visible note that it shows a logged-in account. `strata report <run> --shareable` writes a copy with no captures and no raw log lines: only redacted stacks, signatures, statistics and replay commands. | P1 |
| FR-S14 | On a real phone, before the first run on that device, Strata lists the settings it will change and put back, and asks once (web page: a dialog; command line: a question, or `--yes`). Restored from draft 1, where it was FR-S8. | P1 |

### 5.3 Screens

| ID | Requirement | P |
|---|---|---|
| FR-SC1 | Screen catalogue file per profile: id, name, how to open it (deeplink, activity, or `app`), the activity expected in front, optional extras, optional marker (a text or view id that proves the screen is showing). | P1 |
| FR-SC2 | Generate the MyEtisalat catalogue from `DeeplinkRegistry.kt` (`screenIdentifier`, `cls`, `extras`, `searchName`; 324 `screenIdentifier` entries today, 315 after removing case-insensitive duplicates). The generator takes the path to the app repo and patterns from the profile, so other apps can use their own. | P1 |
| FR-SC3 | Open a screen with `am start -n <entry activity>` and the profile's deeplink template, sent to the entry activity by name. MyEtisalat: `https://app.eand.com.eg/?appScreen=<id>` to `SplashActivity` (proven on Android 17, item 4). The host must be one the app accepts: the app sends any other host to Home. | P1 |
| FR-SC4 | Confirm a screen opened: the expected activity is in front within a timeout. Many MyEtisalat screens are tabs or Compose routes inside one activity (`MainActivity`), where the activity alone proves nothing: there Strata uses the marker if the catalogue has one (a resource id from a UI dump: a Compose `testTag` exposed with `testTagsAsResourceId`, or an XML `android:id`; or a text in English or Arabic), and otherwise reports the screen as "opened, not confirmed". That state is shown per test and counted in the summary (FR-R3, FR-R4), and a finding on such a screen carries it. | P1 |
| FR-SC5 | If a screen does not open (not eligible, feature flag off, wrong build), the test ends as aborted with that reason and a screenshot. It is a test status, not a finding. | P1 |
| FR-SC6 | `strata screens [search]` lists and searches the catalogue. | P1 |
| FR-SC7 | Login is not Strata's job in P1: the app must already be logged in. Strata recognises login screens by the profile's activity names, and a test that starts on one ends at once (FR-SC8) instead of sending input to it. | P1 |
| FR-SC8 | **Logged out**, at the start of a test or during it (random taps can reach Logout; a session can expire): if the profile names an emulator snapshot, load it (**unverified**, item 21), check that the installed build is still the one the run started with (a snapshot can hold an older build; if so the run ends as interrupted and says why), and carry on. Without a snapshot the remaining tests are "not run: logged out" and the run ends as interrupted. A snapshot puts the device back, not the account on the server. | P1 |
| FR-SC9 | Login and screens without deeplinks through an optional Maestro flow run before the test. | P3 |
| FR-SC10 | **Profile builder.** `strata profile build` writes the app's profile from what is known about its code, and the person reviews it before use: the screen catalogue with target activities, each screen's marker (tag ids and texts it shows), the remote-config flags gating each screen, the blocked texts and ids (English and Arabic: pay, confirm, subscribe, log out), candidate `no_capture_screens` (screens showing OTP, card or ID strings), and the app's endpoints for HTTP grouping. Sources, in order: Codesoul when it is installed and indexed for the app repo (FR-SC12), else reading the source files with the profile's patterns (FR-SC2). Every entry records its source and evidence line. | P1 |
| FR-SC11 | **Why a screen did not open.** When a screen does not open (FR-SC5), the reason names the remote-config flags that gate it, from the profile ("`Data_Advocate_Enable` is false by default"), beside what the app showed. | P1 |
| FR-SC12 | **Codesoul is optional.** Strata calls the `codesoul` command when it is on PATH, with the app repo and its rules; it never requires it, and every feature works without it with less detail. Strata passes its own rules file from the profile naming the app's main branch (MyEtisalat: `Production`) and never writes into the app repo; `doctor` says when Codesoul answers for a different branch or is missing. Strata reads only its JSON answers and records the commit they describe. | P1 |

### 5.4 Input

| ID | Requirement | P |
|---|---|---|
| FR-I1 | **Strata writes the input; Monkey injects it.** For each burst Strata generates an event list from the burst's seed (taps, double taps, long presses, scrolls and flings, pinches, Back, and typed text when the recipe asks), with the recipe's mix and pace, sized to the device's screen and kept out of the edge zones (FR-S8). The burst's seed is derived from the test seed. The list is saved in the test folder before it is sent; it is the record a replay uses (FR-F6). Monkey's script runner (`monkey -f`) injects it on the device, keeping Monkey's guard against other apps and its stop on crash. A burst is sent in steps of at most 20 events; before each step Strata reads the front app and task depth, and sends nothing when another app, a blocked screen, a login screen or (in a one-screen test) another screen is in front, so input never leaves the app under test (T-005). Checked in Monkey's source (section 8.2); **unverified** on devices (item 1). Fallback: FR-I8. | P1 |
| FR-I2 | Monkey stops a burst at a crash or hang and prints how many events it injected. Strata also writes a marker into the device log every few events from inside the list. Together they place a finding in the event list to within a few events (**unverified**, item 2). | P1 |
| FR-I3 | Back presses are entries in the event list, at the recipe's rate. A Back is sent only when it cannot leave the app: the task holds at least two screens and, in a one-screen test, more than when the tested screen was opened; otherwise it is left out and counted (`backSkipped`). (Monkey's own random mode keeps Back and Home in one key group, so it cannot send one without the other.) | P1 |
| FR-I4 | Stay mode per test: `stay` (default for a screen) reopens the target when the activity in front is not the screen's expected activity or one the profile lists as part of that screen; `roam` (default for `app`) lets input go anywhere in the app. Reopens are counted. For screens inside one activity, `stay` can only use the marker (FR-SC4). | P1 |
| FR-I5 | Limits: `--max-minutes` per test and per plan, so a plan always ends. | P1 |
| FR-I6 | Fastbot as a second input: taps real buttons instead of random pixels, has activity allow and block lists, and a widget block list (never tap "Pay" or "Logout"). Pushed to the device only when used. | P2 |
| FR-I7 | **No-tap input.** An event list that holds only long vertical scrolls through the middle of the screen and Back presses. It cannot tap, so it cannot press a button, tick a box, confirm a dialog or type. Recipes built only on it are marked no-tap and are the only ones allowed on a production or unknown backend without the taps opt-in (FR-S3). Built-in: `sweep`, which opens the screen, scrolls it, then applies each stressor in turn with a scroll after each. Opening a screen still makes the app's normal loading calls, and a scroll can trigger what the app does on scroll (refresh, paging). | P1 |
| FR-I8 | **Fallback, only if the device check fails item 1:** Monkey's own random mode with a seed per burst. Its costs, from its source: it starts the app's launcher screen at the beginning of every burst (item 3 decides whether a target screen survives that); about one in ten of its swipes is really a tap, so it has no no-tap mode and Strata's own slow swipe commands would have to do that job; it cannot keep touches out of the edge zones; and its event order for a seed may differ between Android versions, so a replay is best effort (FR-F3). Adopting the fallback changes this spec and needs the owner's yes. | P1 |
| FR-I9 | **Tap shield.** Every few bursts (recipe setting) and after each finding, Strata takes a UI dump and keeps the bounds of blocked elements (FR-SC10). The event lists it writes until the next dump put no tap or long press inside those bounds. It lowers the chance of submitting a real flow on a test backend; the screen can change mid-burst, so it never makes taps safe on a production or unknown backend. The `taps` recipe (`aim: elements`) goes further: it dumps before each step that holds a tap, aims every tap at the centre of a clickable element, and leaves out elements that show pay, confirm, buy, subscribe, recharge, top up or renew texts (English and Arabic) or are blocked by the profile; the front is read again after the dump and a changed screen sends nothing. The dump covers one step, so a tap that opens a sheet can still move later taps in that step. A replay checks recorded taps the same way and is labelled best-effort when it leaves taps out or its Back and cut differ from the recording (T-005); there they still need the taps opt-in (FR-S3 stands). The report counts taps moved away. | P2 |

### 5.5 Stressors

Each runs between bursts, chosen by the recipe's probability and the test seed, and is written to the manifest as it happens, so a replay applies the same stressors in the same order. Before any stressor that kills the process, Strata reads the measurements (section 5.7) so nothing is lost.

| ID | Stressor | How | P |
|---|---|---|---|
| FR-ST0 | **Every stressor checks its own effect** | Each one records applied, no effect, or failed. Rotation counts only if the screen in front really changed orientation; large screen only if the app's window is 600dp wide or more; process death only if the process id changed; offline only if the device reports no network; dark mode, font and language only if the app's configuration shows them. "No effect" is information (a portrait-locked screen on a phone), not an error, and the report shows the counts | P1 |
| FR-ST1 | Rotation | Lock auto-rotate, then set the rotation (0, 90, 180, 270), after the burst's Monkey has exited: Monkey resets the rotation to 0 when it ends | P1 |
| FR-ST2 | Large screen | `wm size` + `wm density` to make the device act like a tablet (600dp+). On Android 16+ the system ignores portrait locks there for apps targeting SDK 36+. Counts as applied only when the app's window reports 600dp or more in `mLastReportedConfiguration`. Proven on Android 17: a portrait-locked screen went landscape at 1706dp (item 13). The change is device-wide, so other apps reflow too | P1 |
| FR-ST3 | Process death | Home, `am kill` (or `run-as <pkg> kill` if that has no effect; debuggable builds allow it), then back through the launcher intent so Android restores saved state (**unverified**, items 3 and 14) | P1 |
| FR-ST4 | Don't keep activities | `settings put global always_finish_activities 1`: every activity is destroyed as soon as the user leaves it (**unverified** that it takes effect without restarting the device, item 15; if it needs a restart it moves to P2) | P1 |
| FR-ST5 | Background / foreground | Home, wait, return | P1 |
| FR-ST6 | Dark mode toggle | `cmd uimode night yes/no` | P1 |
| FR-ST7 | Font and display size | `settings put system font_scale` (1.0 – 2.0), `wm density` | P1 |
| FR-ST8 | App language | Through a profile-defined way. `cmd locale set-app-locales` does not switch MyEtisalat, which keeps its own language setting (item 16, proven false on Android 17) | P2 |
| FR-ST9 | Network off / on | `svc wifi` / `svc data` (see FR-S6) | P1 |
| FR-ST10 | Permission revoke | `pm revoke` of a runtime permission that FR-S11 allows (Android kills the app; Strata brings it back, and the journal returns the permission to its exact earlier state) | P1 |
| FR-ST11 | Memory pressure | `am send-trim-memory`. Android 14+ no longer delivers most levels to apps, so the value is low on new devices | P2 |
| FR-ST12 | Battery saver and doze | `settings put global low_power 1`, `dumpsys deviceidle force-idle` | P2 |
| FR-ST13 | Animation scale | 0× and 5× through `settings put global *_animation_scale` | P2 |
| FR-ST14 | Slow or lossy network | Emulator console (`network speed`, `network delay`), emulator only | P2 |
| FR-ST15 | Fold / unfold, split screen | Foldable emulator; multi-window through `am` | P3 |
| FR-ST16 | Low battery, location changes | Emulator console | P3 |

### 5.6 Detectors (what counts as broken)

| ID | Detects | Source | P |
|---|---|---|---|
| FR-DT1 | Java/Kotlin crash | `logcat` `AndroidRuntime` `FATAL EXCEPTION` for the package | P1 |
| FR-DT2 | Native crash | `logcat` `DEBUG` tombstone lines for the package | P1 |
| FR-DT3 | Hang (ANR) | `logcat` `ActivityManager` `ANR in <pkg>`, plus the reason line | P1 |
| FR-DT4 | Process died without a crash line | The process id changed while the app was in front and no stressor killed it | P1 |
| FR-DT5 | Memory leak | LeakCanary lines in `logcat` (debug builds; the app's 3.0-alpha log format is **unverified**, item 8). Analysis finishes seconds to minutes after the leak, so a leak is attached to the run and to "first seen during test N", marked approximate. Strata waits up to a set time at the end of the run for a running analysis | P1 |
| FR-DT6 | StrictMode violation | `logcat` tag `StrictMode`, only if the app enables it | P1 |
| FR-DT7 | HTTP errors and loops | The profile gives patterns for the app's request and response log lines, with named parts: method, address, status and, if the line has it, duration. An endpoint is the method plus the path, with query values dropped and id-like parts replaced. Lines belong to a test by their device time. Reported: 4xx/5xx and failed calls per endpoint (a call the app cancelled itself, `Canceled` or `Socket closed`, is counted and is no finding), and the same endpoint more than N times in M seconds (default 8 in 10 s). MyEtisalat's format is read from its code (section 8.1); its presence in the device log on every variant is **unverified** (item 6) | P1 |
| FR-DT8 | Input escaped the app | FR-S8 (c) | P1 |
| FR-DT9 | Blank screen | A burst-boundary screenshot is one flat colour while the app is in front | P2 |
| FR-DT10 | Thresholds as findings | Slow frames, memory growth and CPU over profile limits become "performance" findings | P2 |

The `logcat` stream is started once per run, from a device timestamp, and followed to its end, so what the app does between two tests is seen too. If the stream dies or the device buffer overruns, Strata restarts it from the last timestamp it saw and notes the gap in the report; when it cannot, no input is sent.

### 5.7 Measurements

Read at burst boundaries, when no input is running. Nothing is polled during a burst.

| ID | Measures | How | P |
|---|---|---|---|
| FR-M1 | Frames | `dumpsys gfxinfo <pkg>`: total frames, janky frames (on Android 12+ the deadline-based `Janky frames` figure; the `(legacy)` figure is kept beside it and never shown as the headline, as on a 120 Hz screen it counted 85% against 0.28%), the frame-time histogram, and the slow-frame causes it counts (missed vsync, high input latency, slow UI thread, slow bitmap uploads, slow draw commands). Reset at test start, read at each burst boundary. The counters restart with the process, so Strata adds up each process life and computes the 50/90/95/99th percentiles from the summed histogram. Covers Compose and Views (output format **unverified** across Android versions, item 18) | P1 |
| FR-M2 | CPU | `utime + stime` from `/proc/<pid>/stat` for every process of the package, read at each burst boundary and summed over process lives. A process that dies mid-burst loses that burst's share, so the figure is reported as "at least". Shown as CPU seconds per test and per 1,000 events (**unverified** across Android versions, item 18) | P1 |
| FR-M3 | Memory | Resident memory (RSS) from `ps` at each burst boundary, for the peak and the trend (cheap). Total PSS from `dumpsys meminfo` at test start and end; it took 0.3 s on Android 17, so a recipe may also read it per burst (other versions **unverified**, item 18) | P1 |
| FR-M4 | Start time | `TotalTime` from `am start -W` for each launch and reopen | P1 |
| FR-M5 | Network | Requests, error rate and loops per endpoint whenever HTTP lines are visible (FR-DT7). Latency (median, 90th percentile, slowest endpoints) only when the app's response line carries a duration: the figure is the app's own, not measured by Strata. If the line has none, the report says "latency not available". MyEtisalat's response line does carry it (section 8.1) | P1 |
| FR-M6 | Context | Build type, version code, backend class, battery temperature at test start and end. The report says numbers compare only on the same device and build type, and that debug builds are slower than release | P1 |
| FR-M7 | Noise flag | A test where LeakCanary dumped the heap, or the device was hot, is flagged: frames and CPU are skewed | P1 |

### 5.8 Evidence

| ID | Requirement | P |
|---|---|---|
| FR-E1 | A screenshot (raw `screencap`, not PNG: 0.4 s against 1.0 s per boundary on Android 17) and the name of the activity in front are taken at every burst boundary and the last two are held in memory. A crash is only seen after it happened, when the screen is already gone, so a finding's evidence is **the last screenshot before it**, plus the app's log lines from 30 s before to 5 s after. What is written to disk follows FR-S7 and FR-S12. | P1 |
| FR-E2 | A UI tree dump (`uiautomator dump`) is taken only when a marker check needs it, after a finding, or before a step that holds a tap in an aimed recipe (`aim: elements`) or its replay, never between a step's script and its run, because it takes a second or more. It shows every text on screen, so it follows the capture policy (FR-S12). | P1 |
| FR-E3 | Screens with `FLAG_SECURE` give black screenshots. Detect that and record "screenshot blocked" instead of keeping a black image (**unverified**, item 20). | P1 |
| FR-E4 | On replay only: screen recording (`screenrecord`, 3-minute segments) and a Perfetto trace. Off by default because they cost CPU. | P2 |

### 5.9 Keep going

| ID | Requirement | P |
|---|---|---|
| FR-K1 | After a crash or hang: record it, force-stop the app (this also clears any system dialog), restore device settings, reopen the screen, and spend the rest of the test's event budget there. | P1 |
| FR-K2 | A test that can't recover (the screen fails to reopen 3 times, or more than 10 recoveries) ends as **aborted** with the reason, and the plan moves to the next test. | P1 |
| FR-K3 | An error inside Strata during a test (a tool printed something unexpected, a command timed out) is recorded as a Strata error on that test, never as an app finding, and the plan goes on. | P1 |
| FR-K4 | Stop on request (Ctrl+C, `strata stop`, the web page's Stop button): finish the current step, restore the device, write the report for what ran, mark the rest "not run"; the run's status is *stopped* (FR-R9). A second request stops at once, still restoring the device. | P1 |
| FR-K5 | Results are written to disk after every burst and every test, so a power cut loses at most the current burst. | P1 |
| FR-K6 | Every test ends in exactly one state: passed, found problems, aborted (with reason), Strata error, or not run (with reason). | P1 |
| FR-K7 | If the device restarts during a run, Strata treats it like a disconnect (FR-D6). When it is back, Strata finishes pending restores from the journal, ends the test that was running as aborted with "device restarted", and goes on with the next test. | P1 |

### 5.10 Findings and replay

| ID | Requirement | P |
|---|---|---|
| FR-F1 | Group findings by signature: crash = exception type + first frame in the app's packages (profile `app_frame_prefixes`); ANR = activity + reason; leak = LeakCanary's own signature; HTTP loop = endpoint. | P1 |
| FR-F2 | Each finding: kind, signature, count, the tests it appeared in, first and last time, position (FR-I2), evidence paths, the manifest of the test that first showed it (FR-F6), and the replay command. | P1 |
| FR-F3 | `strata replay <finding or test>` re-sends what the manifest recorded: the same event lists and the same stressors in the same order, not a fresh draw from the seed, so a changed recipe file or a new Strata version can't alter it. `--until-first` stops at the first finding. Every replay is labelled: **same input** (the recorded lists were sent unchanged); **same input and environment** (also the same build, device model, Android version, screen configuration, backend class and starting state); or **best effort** (something differs, and the report lists what, for example lists rescaled to another screen size). Even the strongest class repeats the input, not the app's data or network timing, so the report also says how many times out of how many a finding came back. | P1 |
| FR-F4 | Mark a finding as known, with a note, so reports show new problems first. | P2 |
| FR-F5 | Shrink: replay with fewer events to find the shortest sequence that still breaks. | P3 |
| FR-F6 | **Replay manifest**, one per test (`manifest.json`): Strata and schema version; app package, version name and code, build type, install time; backend class and evidence; device model, Android version, screen size, density, rotation, font scale, dark mode, language, navigation style; starting state (cold start, snapshot name if one was loaded, logged-in check, target screen and whether it was confirmed); the full recipe as used (not only its name) and the test seed; for each burst its seed, its event-list file and how many events were injected; every stressor with its values, its place in the order and its effect (FR-ST0); every recovery and reopen; and why the test ended. | P1 |
| FR-F7 | **What was tapped.** Each finding names the element under the last taps before it, from the nearest UI dump: its resource id, its text, and how old the dump was. | P2 |
| FR-F8 | **Code context from Codesoul.** When Codesoul is available, a finding adds the source line of its first app frame, the people who changed that file recently, whether it changed since the previous run's build, and, for HTTP findings, the screens and call sites of the endpoint. | P2 |

### 5.11 Reports and statistics

| ID | Requirement | P |
|---|---|---|
| FR-R1 | Each run gets a folder `strata-runs/<YYYY-MM-DD_HH-MM-SS>/` with `events.ndjson` (the live event stream), `results.json`, `report.html`, and one sub-folder per test with its manifest, event lists, logs and evidence. | P1 |
| FR-R2 | `report.html` is one file that opens without the web page running and without internet: summary, per-test statistics, findings with evidence and replay commands, stressors skipped or without effect, Strata errors, and the notes on redaction and captures (FR-S7, FR-S13). | P1 |
| FR-R3 | Summary: device, app version, build type, backend class with its evidence, plan, run status (FR-R9), duration, tests by end state (FR-K6), screens opened but not confirmed, findings by kind. | P1 |
| FR-R4 | Per-test table: screen and whether it was confirmed, recipe, seed, events sent, stressors applied and without effect, recoveries, reopens, findings, janky %, 90th percentile frame, CPU seconds, memory start/peak/end, HTTP requests/errors, launch time, noise flag. | P1 |
| FR-R5 | History across runs (`strata-runs/index.json`). A later run *covers* a finding only if it ran the same screen with the same recipe (same content, not only the same name) to completion, with at least as many events as it took to hit the finding the first time. Each finding is shown as: new; seen before (how often, first and last run); not seen in N covering runs (with the build and device of each); or not covered since a date. Random testing can miss a bug by chance, so no state ever says "fixed". Trends per screen for janky %, CPU and memory are compared only on the same device and build type. | P1 |
| FR-R6 | `results.json` and `events.ndjson` have a documented schema with a version number (draft `strata/1`: [schema.md](schema.md), settled by the prototype). `strata schema` prints it. | P1 |
| FR-R7 | `strata report <run>` rebuilds the HTML from `results.json`. | P1 |
| FR-R8 | Exit code. When several apply, the highest in this order wins: **4** the device could not be put back as it was (journal kept); **2** refused, nothing ran (no device, not debuggable, backend rule, bad plan); **3** not complete: at least one test was not run, was aborted or hit a Strata error (findings may exist too, and are in `results.json`); **1** complete, with findings; **0** complete, every test passed. | P1 |
| FR-R9 | Run status, kept apart from findings: *completed* (every test reached passed, found problems, aborted or Strata error), *stopped* (ended early on request or by a time limit), *interrupted* (Strata could not go on: device lost, logged out, nothing allowed was left to run, Strata itself failed), *refused* (nothing ran). `results.json`, `status` and `wait` give the run status, the tests by end state, the findings and whether the device was restored, so no caller has to rely on the exit code alone. | P1 |
| FR-R10 | Live output on a terminal: one line per burst (events sent, stressors and their effect, memory) and each finding the moment it is seen. Restored from draft 1, where it was FR-R7. | P1 |
| FR-R11 | **Element coverage.** Per screen, how many of the elements seen in its UI dumps received at least one tap ("14 of 22"), and which never did. | P2 |

### 5.12 Command line (people in a terminal, agents, scripts)

| ID | Requirement | P |
|---|---|---|
| FR-C1 | Commands: `doctor`, `devices`, `screens`, `recipes`, `check`, `known`, `run`, `status`, `wait`, `stop`, `findings`, `replay`, `report`, `history`, `restore`, `schema`, `ui`. | P1 |
| FR-C2 | `strata run --screen <id> --recipe <name> [--events N] [--seed S]` for one test; `--screen` and `--recipe` can repeat to make a grid; `strata run --plan <name>` for a plan file. | P1 |
| FR-C3 | `--dry-run` prints what would run: the tests, the recipes this backend class refuses, the stressors that will be skipped on this device and why, and a time estimate with its sum shown (events × pace + bursts × boundary work + opening the screen). | P1 |
| FR-C4 | Every command takes `--json` and then prints only JSON: one object for queries, one event per line for `run`. Human output is the default on a terminal (FR-R10). | P1 |
| FR-C5 | Never ask a question when `--json` or `--yes` is given or the input is not a terminal: a missing acknowledgement (FR-S3, FR-S14) is an error with exit code 2 and a message naming the flag. A missing `--allow-production-taps` is the same error, never a question. The skill file tells agents never to pass `--allow-production-backend`, or `--yes` on a real phone, without the product owner's yes, and never `--allow-production-taps` without the product owner's yes for that run. | P1 |
| FR-C6 | `strata run --detach` starts the run as its own process and prints its run id at once. `status`, `wait` (with `--timeout`) and `stop` take that id. This is how an agent runs a 30-minute plan without holding a command open. | P1 |
| FR-C7 | `strata findings <run> [--kind crash] --json` returns each finding with its stack, evidence paths and replay command, so an agent can go from a run to the code. | P1 |
| FR-C8 | Recipes and plans are JSON files. Built-in recipes: `taps`, `fast`, `restore`, `offline`, `rotate`, `largescreen`, `bigtext`, `locale` (if FR-ST8 holds), `chaos`, and the no-tap `sweep` (FR-I7). Each recipe says whether it is no-tap. A plan can override events and recipe per test. | P1 |
| FR-C9 | An agent skill file ships with Strata (`skills/strata/SKILL.md`): when to use it, the commands, how to read findings. It can be copied into an app repo's `.agents/skills/`. | P1 |
| FR-C10 | An MCP server exposing the same commands as tools. Only if the command line turns out not to be enough for agents. | P3 |
| FR-C11 | `strata check <screen>` (`--here`: the screen in front; `--minutes N`, default 1): one screen, the built-in recipe `check` and a time limit that holds the start and the end of the run too. Taps go to the button tapped least so far, each once before any twice, then the screen is scrolled on; a button that opens another screen costs one Back. One rotation and one process death. The answer is short: ok, broken or not finished, the buttons tapped of those seen, each crash with its exception, line, last button and replay command, and who changed that line, from the git of the app's source (`--repo`, default the current folder; only read, and never stored with a run). All safety rules of `run` hold. | P1 |
| FR-C12 | `strata known <finding> [--run <run>] [--note <text>]` marks a finding as known, by its kind and signature, so in every run; `--forget` takes it back, and without a finding it lists them. `check` names known findings last and counts them neither in its verdict nor in its exit code; `findings` and `history --findings` say which are known. `run` counts them as before. | P1 |
| FR-C13 | `strata check` without a screen, in the app's source folder or with `--repo`: the screens of the catalogue that run what the uncommitted change wrote, from `codesoul check --json`, the nearest first, at most 5, each checked by itself. What is affected and not checked is said with its reason (blocked in the profile, not in the catalogue, more than 5), and so are changed files no screen was found for. Without Codesoul, or with one that has no `--json`, only changed activities themselves are found, and that is said. The exit code is the highest of the checks (4, 2, 3, 1, 0); 0 when there was nothing to check. | P1 |

### 5.13 Web page (people)

Started with `strata ui`; opens in the browser. Served by the Python standard library, one HTML file with plain JavaScript and CSS, no build step and no packages. Journeys and states: [ux.md](ux.md). Look and components: the Strata design system (`design/system/`).

| ID | Requirement | P |
|---|---|---|
| FR-U1 | **Device panel**: the connected device, the app found on it, debuggable or not, the backend class with its evidence, and the `doctor` results with what to fix. | P1 |
| FR-U2 | **New run**: search and tick screens from the catalogue; pick recipes or switch single stressors on and off with their rates; the recipes this backend class allows, with the reason the others are greyed out; events, seed, time limit; the capture mode; the estimated duration; the production-backend acknowledgement when needed, and under it a separate box for taps on that backend (cleared after each run and on a backend change); Start. | P1 |
| FR-U3 | **Live run**: progress per test, the current burst, stressors as they are applied, findings the moment they are seen with the screenshot before them, memory and frames so far, and a Stop button. | P1 |
| FR-U4 | **Report**: the same content as `report.html`, with findings that open to show stack, evidence and a Replay button. | P1 |
| FR-U5 | **History**: past runs, findings marked new / seen before / not seen in covering runs / not covered, and trends per screen. | P1 |
| FR-U6 | Save a selection as a plan file, and load plan files. | P1 |
| FR-U7 | Closing the browser or the page does not stop a run. Opening it again shows the run in progress. | P1 |
| FR-U8 | Compare two runs side by side. | P2 |

## 6. How the parts fit

```
        web page (strata ui)        command line           agent / script
               │  HTTP + live events      │ human output         │ --json
               └──────────────┬───────────┴──────────────────────┘
                              ▼
                     the command layer
                              │ starts
                              ▼
        a run = one process ──► writes strata-runs/<id>/events.ndjson, results.json,
                              │        and per test: manifest.json + event lists
                              ▼
                  the engine: plan → tests → bursts
                              │ every device call, every change through the journal
                              ▼
                   one adb interface ──► device (Monkey injects the event lists)
```

- **One engine, three faces.** The web page and agents do nothing the command line cannot.
- **A run is its own process that writes files.** The web page, `status` and `wait` only read those files. Nothing has to keep running for a run to finish, and there is no background service to install.
- **One event stream.** The console, `--json` and the live web page all show the same events from `events.ndjson`.
- **One adb interface.** Every device call goes through it, with a timeout. Tests swap it for a fake device.
- **One journal.** Nothing changes the device except through it (FR-S4).

## 7. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | **Light**: Python 3.9+, standard library only at runtime, for the engine, the command line and the web page. No npm, no web framework. |
| NFR-2 | **No app changes**, and nothing installed on the device for P1 features: only temporary files in the device's temp folder (event lists, the journal copy), removed at the end. Fastbot in P2 pushes two files only when used. |
| NFR-3 | **Low overhead**: one `logcat` stream is the only continuous process. All other device calls happen at burst boundaries, when no input is running, batched into one device call where possible, so they do not slow the app while it is being measured. Targets: under 5% of the test time in total, and never more than 2 seconds at one boundary (**unverified**, item 19). |
| NFR-4 | **Cross-platform**: macOS, Windows, Linux. No shell-specific syntax; paths through `pathlib`; device output read as UTF-8 (Arabic text in logs). |
| NFR-5 | **Robust**: no single failure stops a plan (section 5.9). A timeout on every `adb` call. Device times, not the computer's clock, for log windows. |
| NFR-6 | **Repeatable**: a test's input and stressor order come from its seed and are saved as it runs (FR-F6), so a replay re-sends them exactly. |
| NFR-7 | **Private**: no network use by Strata except to the device and `127.0.0.1`; results stay local in owner-only folders; text evidence is kept small and redacted on a best-effort basis (FR-S7); captures follow FR-S12; only the shareable report (FR-S13) is meant to leave the computer. |
| NFR-8 | **Testable**: parsers are tested on real recorded device output in `tests/fixtures/`; the run loop is tested against a fake device, including crash, hang, disconnect, restart and logout; the journal is tested by stopping Strata at every step of a change. |
| NFR-9 | **Readable output**: report, web page and console in plain English; every number says what produced it. |
| NFR-10 | **Generic**: nothing about MyEtisalat in the engine; it all sits in `profiles/myetisalat.json`. Codesoul and the app's tag ids are optional sources that fill the profile and enrich findings, never dependencies. |

## 8. Facts this spec stands on

### 8.1 MyEtisalat, read from its code on 2026-12-16

- Flavors: `staging`, `prod`, `huawei`, `ppt`, `mockup`. Only `staging` has its own package (`com.etisalat_testing`); the other four are all `com.etisalat`. No version-name suffix tells them apart.
- Backends, from each flavor's `res/raw/config.json`: `prod`, `ppt` and `huawei` are marked production and point at the production API (`mab.etisalat.com.eg`) and the production payment and shop hosts. `staging` is marked not-production and points at `stg.etisalat.eg` and internal test servers. `mockup` points at an internal mock server. **So three of the five debug variants are production backends.**
- The server address can change after the build: a staging build reads an override saved inside the app (`Utils.setStagingUrl`, and one for the payment address), and Jenkins can pass an address at build time (`BuildConfig.Context`). This is why the backend class comes from the calls actually made (FR-S2).
- HTTP logging: every debug build adds `VerboseLoggingInterceptor` at its fullest level (`BuildConfig.DEBUG` in `LegacyHttpClientSpecs` and `FawryHttpClientSpecs`), logged at info level, which the Xiaomi phone does not drop. Lines: `--> METHOD address protocol`, `<-- status message address (NNNms…)`, and `<-- HTTP FAILED: error` (no address: it is paired with the request before it on the same thread). Headers and bodies are logged too. Calls from web views, Flutter and the image loader do not pass through it.
- Deeplinks enter at `SplashActivity`; the screen id comes from `appScreen=<id>` or the last path segment, looked up case-insensitively in `DeeplinkRegistry.kt`. Eligibility and feature flags can refuse a screen.
- Launching: no activity uses `clearTaskOnLaunch` or `finishOnTaskLaunch`; 223 activities are `singleTask`; `SplashActivity` has no guard against being started again on top of a running task; there are two launcher aliases.
- Many catalogue screens are the same activity (`MainActivity`) with different extras, so the activity name alone cannot confirm them.
- 480 activities are locked to portrait; `targetSdk` is 36.
- Capture: only two screens block it themselves (`SubscribeUsingNewCardActivity`, `CashRoutingFlutterActivity`, through `BaseActivity.disableScreenRecording()`). Every other screen, OTP and balance screens included, can be captured, so the profile's `no_capture_screens` list matters.
- The app holds no permission to place calls or send SMS by itself. It can only open the dialer or the SMS app, which Monkey's guard refuses.
- LeakCanary 3.0-alpha-9 is in debug builds. Chucker is present (Strata does not use it).
- The Xiaomi test phone drops debug-level logs (`log.tag=I`) unless `setprop log.tag.<TAG> D` is set.
- Login needs a phone number and an OTP, so the app must be logged in before a run.
- Tag ids: 99 elements of the Compose Home are tagged with `setTagAndId(...)` (`mvvm/presentation/utils/ComposeExtensions.kt`), which sets `testTagsAsResourceId = true`, so they appear as resource ids in UI dumps (`HomeComposeTagIds.*`, for example `AdminTool.CardList`). Other Compose screens are not tagged yet. Legacy layouts carry about 11,600 `android:id`s.
- Codesoul is indexed for the app repo (`.git/codesoul.db`). The app repo has no rules file and Strata never adds one there: Strata passes its own rules file naming `target: Production` with each call (`profiles/myetisalat/codesoul.rules.yaml`). With it Codesoul answers `deeplink`, `flags`, `strings` (with screens) and `endpoints` (checked 2026-12-16).
- A prod-flavor debug build calls `mab.etisalat.com.eg` (production) and `api.twistmena.com` (music content, to list as neutral) on a cold start; a warm start makes no calls, so the backend class needs a cold start (device check, 2026-12-16).
- Deeplink hosts the app accepts: `app.eand.com.eg`, `app.etisalat.eg`, `app.etisalat.com.eg`, `myeand.go.link` (`Constants.java`); the screen id is read from `appScreen` or `screenId`.

### 8.2 Monkey, read from its source (AOSP `development/cmds/monkey`) on 2026-12-16

- In its random mode it always begins by starting one of the app's launcher activities, the way a tap on the app icon does.
- About one in ten of its drag gestures has no move step, so a "motion" event can be a tap.
- Home and Back sit in the same key group (`SYS_KEYS`); Menu is in another.
- Its script runner (`-f`) starts nothing by itself. It understands `Tap`, `Drag`, `PinchZoom`, `PressAndHold`, `DispatchPress`, `DispatchString`, `UserWait`, `RunCmd`, `LaunchActivity` and `RotateScreen`; the count on the command line is then the number of passes through the script.
- In every mode it installs a guard that refuses other apps' screens, stops at a crash or hang unless told to ignore them, and prints `// CRASH:`, `// NOT RESPONDING:` and `Events injected:`.

## 9. Not yet proven on a device

Everything here was reasoned from documentation or source. The device check (section 10) tries each one on an emulator and on the Xiaomi phone and saves the real output as test fixtures.

| # | Assumption | Needed by | If it turns out false |
|---|---|---|---|
| 1 | Monkey's script runner injects Strata's event lists on Android 8 to 16, with its guard and its stop on crash | FR-I1, I2, I7, S8, F3 | FR-I8: Monkey's random mode, with the weaker replay, no-tap and edge-zone handling listed there |
| 2 | A marker can be written to the device log from inside an event list (`RunCmd`) | FR-I2 | Position from Monkey's injected count and timing only |
| 3 | After a start through the launcher and then a deeplink, a later launcher start only brings the app to the front, and Android restores state after process death | FR-ST3, FR-I8 | Process death becomes "cold start on the screen"; the random-mode fallback cannot hold a screen |
| 4 | `appScreen=<id>` deeplinks open screens through `SplashActivity` when logged in | FR-SC3 | Catalogue entries use explicit activities and extras |
| 5 | The debuggable flag is readable on every device | FR-S1 | `run-as` as the second way to tell |
| 6 | HTTP lines appear in the device log on all five debug variants and on the Xiaomi phone, in the format read from the code | FR-S2, DT7, M5 | Backend stays unknown, so no-tap only; no network statistics |
| 7 | The backend class comes out right for each variant (staging and mockup: test; prod, ppt, huawei: production) | FR-S2, S3 | A variant that is not proven stays unknown |

| 8 | LeakCanary 3.0-alpha's log format, and that its lines are visible | FR-DT5 | Leaks reported only where the lines are visible |
| 9 | Screen-opening lines in the device log, per Android version | FR-S9 | Blocked screens checked only at burst boundaries |
| 10 | Edge-zone sizes can be read from the device | FR-S8 (a) | Fixed safe margins |
| 11 | The status bar can be collapsed and the guard settings read from the shell | FR-S8 (c) | The guard covers fewer settings |
| 12 | Lock-task mode can be started from the shell | FR-S8 (d) | Not used |
| 13 | `wm size` and `wm density` give the app a window of 600dp or more, Android 16+ then ignores the portrait lock, and the effective width can be read | FR-ST2 | Large screen only on tablet and foldable emulators |
| 14 | `am kill` ends the backgrounded app, with `run-as kill` as the second way | FR-ST3 | Process death skipped where neither works |
| 15 | "Don't keep activities" takes effect through `settings` without a restart | FR-ST4 | Moves to P2 |
| 16 | `cmd locale set-app-locales` switches MyEtisalat's language | FR-ST8 | Language moves to P2 |
| 17 | Permission state and flags can be read, and `pm grant` restores them exactly | FR-ST10, S11 | The revoke stressor is limited or moves to P2 |
| 18 | `/proc/<pid>/stat`, `ps` and the `gfxinfo` histogram read the same way on Android 8 to 16 | FR-M1, M2, M3 | Per-version parsers; a figure that can't be read is shown as "not available" |
| 19 | Boundary work fits the budget | NFR-3 | Fewer reads per boundary (a screenshot every other burst) |
| 20 | A black screenshot reliably means capture is blocked | FR-E3 | Use the window's secure flag from `dumpsys` instead |
| 21 | An emulator snapshot can be loaded over adb, and the build check after it works | FR-SC8 | A logged-out run ends as interrupted |
| 22 | The device's temp folder keeps the journal copy across a restart | FR-S5 | Journal on the computer only |
| 23 | A UI dump shows Compose tags as resource ids, and its cost is about a second | FR-SC4, FR-I9, FR-F7, FR-R11 | Markers by text only; dumps less often |
| 24 | Codesoul's answers can be read as JSON by a script | FR-SC10 to FR-SC12, FR-F8 | Strata reads the source files itself (FR-SC2) |

Round 1 (Xiaomi, Android 17, 2026-12-16): items 1, 2, 3, 4, 5, 6, 9, 10, 11, 13, 14, 15, 17, 18, 19 proven; 7 and 20 partial; 8 not proven; 12 and 16 false; 21 and 22 not tested. Details and evidence: [device-check.md](device-check.md).

## 10. Phases and order of work

- **P1, first release**: everything marked P1: journal and safety, engine, command line with JSON, reports and history, web page.
- **P2**: Fastbot, recording and tracing on replay, marking findings as known, thresholds as findings, blank-screen detection, memory pressure, battery/doze, animation scale, slow network, comparing runs.
- **P3**: shrinking, Maestro setup flows, fold and split screen, emulator battery and location, MCP server.

Order of work:

1. The product owner confirms the Intent and the choices in section 11.
2. **Device check.** A throwaway probe, not product code, tries every item in section 9 on an emulator and on the Xiaomi phone, with all five debug variants for items 6 and 7, and saves the real output as test fixtures.
3. This spec is updated with the results. Anything that failed moves or changes, with the owner's yes.
4. The planner writes the test contract.
5. Build: journal and safety first, then the engine, the command line, reports, and the web page last.

## 11. Open questions (with the answer picked for now)

1. Where do run results live? **Picked: `strata-runs/` in the folder you run Strata from**, git-ignored. Alternative: a fixed folder in the home directory.
2. Should a finding fail the exit code even if it was seen before? **Picked: yes** (exit 1). A `--fail-on new` option can come with CI.
3. Default event count per test? **Picked: 1,000.** At one event every 250 ms that is 250 seconds (4 min 10 s) of input; with opening the screen and boundary work, an estimated 5 minutes per test. `--dry-run` shows the sum.
4. Report language? **Picked: English only** for P1.
5. Is the web page in the first release? **Picked: yes, built last**, after the engine and command line pass their tests. The review agreed.
6. **Production and unknown backends: taps only behind a second per-run opt-in (picked by the product owner, 2026-12-19, T-004; it replaces "no-tap recipes only", the review's choice).** Without the opt-in, on `prod`, `ppt` and `huawei` debug builds Strata opens every screen, scrolls it and applies every stressor, but does not tap. With `--allow-production-taps` (or the page's second box), never remembered, tap recipes run there too, at the owner's own risk (real purchases, plan changes, support tickets and shop orders are possible); the profile must list `blocked_screens` and `login_activities`, and typing stays refused.
7. **An unknown backend gets the same rules as production (picked)**, not a refusal to run, which the review suggested. The protection is the same, the taps opt-in included, and a build Strata can't classify still gets the no-tap tests.
8. **Input: Strata writes the event list and Monkey's script runner injects it (picked)**, with Monkey's own random mode as the fallback (FR-I8). See ADR 0004.

## 12. What changed

### 12.1 Answer to the review of draft 2

| Review point | Verdict | What changed | Requirements | How we will know it is done |
|---|---|---|---|---|
| Web page in P1, built last | Agreed, no change | — | 5.13, section 10 | — |
| Production: an acknowledgement alone is not enough | Agreed, and made concrete | "Read-only" is defined as no-tap input, because no recipe built on random taps is read-only. Production is limited to it | FR-S3, FR-I7, FR-C8, FR-U2 | A run with a tap recipe on a production backend is refused with exit code 2 with the backend flag alone; it runs only with the second per-run flag `--allow-production-taps` (owner's choice, 2026-12-19, T-004). The saved event lists of a no-tap run contain no tap |
| Unknown backend: refuse by default | Changed, differently | Unknown gets production rules instead of a refusal (section 12.3) | FR-S2, FR-S3 | With no HTTP lines the class is unknown and only no-tap runs start |
| 1. Recovery journal | Agreed | The read → save → apply → verify → run → restore → verify order; entry dropped only after a verified restore; fixed location and a copy on the device; permissions back to their exact state; a failed restore has its own exit code | FR-S4, S5, S11, K7, R8, NFR-8 | Strata is stopped at every step of a change, the device is restarted and unplugged: the next command puts every value back, and the journal is empty only then. A permission denied before the run is still denied after it |
| 2. Backend detection fails closed | Agreed | Evidence is the hosts really called. Nothing seen, or an unlisted host, is unknown, never test. Watched for the whole run. `doctor` shows the evidence | FR-S2, D8, U1, R3 | No lines → unknown. One production host among test hosts → production. An unlisted host → unknown. Each of the five variants proven on a device (items 6 and 7) |
| 3. Screenshot privacy | Agreed, and widened | The same problem holds for UI tree dumps and for log lines (the app logs full bodies), so: a capture policy, a keep-little rule for logs, private run folders and a shareable report | FR-S7, S12, S13, E1, E2, NFR-7 | A passing test leaves no capture on disk. A listed screen is never captured. `--no-captures` leaves none. Stored HTTP lines hold no header or body. The shareable report holds no image, UI dump or raw log line |
| 4. HTTP latency has no source | Resolved with evidence | The app's own response line carries the time, read in its code. Latency is reported only when the line has it | FR-DT7, M5 | Parser tests on recorded lines. With a pattern that has no duration part, the report says "latency not available" |
| 5. Replay manifest and classes | Agreed | A manifest per test; replay re-sends the recorded lists; three labels. The review's "deterministic" is "same input" here, "environment-matched" is "same input and environment" | FR-F2, F3, F6, I1, I2, NFR-6 | A replay sends the same event lists byte for byte. The report shows the label and what differed |
| 6. History eligibility | Agreed | "Covering run" is defined; four states; never "fixed" | FR-R5, U5 | A finding found under one recipe is not counted as "not seen" by runs of another recipe on the same screen |
| 7. Run status apart from findings; exit-code order | Agreed | Four run statuses; five exit codes with a fixed order; the JSON carries every part | FR-R8, R9, K4 | Findings, then the device is unplugged: status interrupted, exit 3, findings in `results.json`. A failed restore: exit 4 |
| 8. The 1,000-event estimate | Agreed | The sum is shown and marked as an estimate | Section 11 question 3, FR-C3 | `--dry-run` prints the sum |
| 9. Lock-task and large screen need proof on a device | Agreed | Lock-task is used only where proven. Every stressor now checks its own effect; large screen counts only at 600dp or more | FR-S8, ST0, ST2, section 9 | A large-screen step on a device that stays under 600dp is recorded as "no effect" |
| "Opened, not confirmed" must stay visible | Agreed | Shown per test, counted in the summary, carried by findings | FR-SC4, R3, R4 | The report of a run on a single-activity screen without a marker shows it |

### 12.2 Found in my own re-check

- **Draft 2 dropped or weakened six things from draft 1 without saying so.** Restored: the first-run notice on a real phone (FR-S14); live console output (FR-R10); the `locale` recipe (FR-C8); the 5% overhead target (NFR-3); the slow-frame cause counters (FR-M1); "a test that starts on a login screen ends at once" (FR-SC7).
- **Monkey's random mode cannot deliver what the spec promises**, checked in its source (section 8.2): it starts the launcher at every burst, its swipes can be taps, and Back comes only with Home. So Strata now writes the event list itself and Monkey's script runner injects it (FR-I1, ADR 0004). This is what makes exact replay, no-tap input and staying out of the edge zones possible.
- **"Leaves a blocked screen at once" contradicted "nothing is polled during a burst."** It now uses the log stream Strata already reads, and says plainly that it takes up to a second and cannot see routes inside one activity (FR-S9).
- **The backend can change after the build** (a staging build's address override), so the class comes from real calls, not from the package or the build (FR-S2).
- **Three of the five debug variants are production backends** (section 8.1). This is what question 6 in section 11 costs.
- **Only two screens block capture themselves**, so screenshots of OTP and balance screens were possible in draft 2 (FR-S12).
- **A Monkey left running keeps tapping after Strata dies**; recovery now stops it first (FR-S5).
- **A journal kept in the run folder would be lost** when Strata is started from another folder or computer (FR-S5).
- **A one-time permission cannot be given back exactly**, so the revoke stressor never touches one (FR-S11).
- **An emulator snapshot can hold an older build** and would silently swap the app under test (FR-SC8).
- **A stressor that silently does nothing** (rotation on a locked screen) looked like a passed test; each one now checks its effect (FR-ST0).
- **A device restart mid-run** had no rule (FR-K7).

### 12.3 Where draft 3 differs from the review's advice

1. **Unknown backend.** The review said to refuse the run. Draft 3 gives unknown the same rules as production. The protection is identical, and "any debug variant" keeps working on a device where the backend can't be read.
2. **"Read-only recipes."** The review used the term without defining it. With Monkey's random input no recipe is read-only, so the definition here is stricter: no taps at all.
3. **What should come before the test contract.** The review asked for another review round. The 22 items in section 9 can't be settled by reading; they need a device. So the next step is the device check, and the contract follows it.

### 12.4 Nothing was removed

Checked by script: every requirement ID in draft 2 (117) is in draft 3, with 11 added (FR-S11 to FR-S14, FR-I7, FR-I8, FR-ST0, FR-K7, FR-F6, FR-R9, FR-R10). No priority moved. Five rows are narrower than in draft 2, each on purpose:

- FR-S3: production runs fewer recipes (the review's request).
- FR-S9: no longer claims "at once".
- FR-E1, FR-E2: captures are saved only for findings and aborted tests (privacy).
- FR-M5: latency only when the app's log line carries it.
- FR-S8: lock-task mode only where proven.

### 12.6 Draft 4: what the first device check changed

Proven on a Xiaomi with Android 17 ([device-check.md](device-check.md)). Requirement IDs kept; one added.

- FR-SC3: the deeplink template was wrong. The app ignores hosts it doesn't own; screens open with `https://app.eand.com.eg/?appScreen=<id>` sent to `SplashActivity` by name.
- FR-D3: launch the app's own launcher by name; debug builds carry LeakCanary's launcher too, and a generic launch opens the chooser.
- FR-D9 (new): a locked screen silently invalidates a run; check before each test, raise the screen timeout during a run.
- FR-ST8: app language moves from P1 to P2 (the planned fallback): the app ignores Android's per-app language. The only priority change, and the one the spec named in advance.
- FR-ST1: apply rotation after Monkey exits; Monkey resets it.
- FR-ST2: large-screen override proven, read from `mLastReportedConfiguration`.
- FR-S8 (d): lock-task mode does not work from the shell on this device; not used.
- FR-M1: report the deadline-based janky figure; keep the legacy one beside it.
- FR-M3, FR-E1: `meminfo` is cheap enough per burst; screenshots are taken raw.
- Section 8.1: the hosts a prod build calls, and the accepted deeplink hosts.

### 12.7 Draft 5: tag ids and Codesoul

Asked by the product owner ("does tag id could help u?? also theres codesoul tool that see all the code"; "Add to draft 5"). Requirement IDs kept; new IDs added at the end of their groups; nothing removed or moved.

- FR-SC4: markers can be resource ids (Compose tags or XML ids) or texts.
- FR-SC10, FR-SC11, FR-SC12 (P1): a profile builder, flag-aware "screen did not open" reasons, Codesoul as an optional source.
- FR-I9 (P2): tap shield from UI dumps. Production taps only behind the second per-run opt-in (T-004).
- FR-F7, FR-F8 (P2): what was tapped before a finding; code context from Codesoul.
- FR-R11 (P2): element coverage per screen.
- NFR-10, section 8.1, section 9 items 23 and 24.
- Section 9's round-1 summary moved below the table it described (in draft 4 it split the table).
- ADR 0005 records the decision.

### 12.8 Foundation work, 2026-12-21

Asked by the product owner. No requirement removed; these are the points where the code now says more than the table.

- FR-S4: Strata's two temporary files on the device are not journal entries: they have fixed names and every restore removes them. Auto-rotate and the screen's own rotation are journaled at the start of a run, because Monkey changes both each time it ends. What puts a value back is made from the value read just before the change, and an answer that is no value (a phone whose services are restarting) changes nothing. A value is read again for up to 5 s after a change is put back or a radio is switched, because Android answers before a radio has changed.
- FR-S5, FR-D7: the journal, the lock and the consent are kept per phone (`ro.serialno`), so a phone on a cable and on the network is one device. A lost connection is an error, never an empty answer.
- FR-K4: a closed terminal and `kill` stop a run at once, like the second Ctrl-C. Once the device is being put back, no signal interrupts it. `adb` runs in a process group of its own, so Ctrl-C in a terminal reaches Strata alone. A run started with `nohup` goes on when the terminal closes.
- FR-S3: taps at random points never run on a production or unknown backend, also with both flags: only taps aimed at the controls are kept off Pay buttons. All built-in recipes with taps aim them, except `fast`. An aimed tap costs a look at the screen, so those recipes have fewer events.
- FR-S3: a refusal says how the backend was judged, and names a host that is missing in the profile.
- FR-S2: the log is judged as it arrives: a production or unlisted host stops the input at once. It is read without a gap from the cold start to the end of the run, and no step is sent while it is being started again. The cold start ends early (5 s without a new call) once the answer is clear: only test hosts were called, or a host that is not in the profile.
- FR-S7: e-mail addresses, card numbers, numbers of the Emirates and one-time codes are redacted too. Kept UI trees are redacted and stay readable XML. The shareable report names no home folder.
- FR-S12: another app in front (a chat, a mail) is never in the evidence: no picture and no UI tree of it is kept, nor when nobody can say what is in front.
- FR-I9: no tap goes into a confirmation that shows a skip word: a dialog, a sheet, or the biggest group around a Cancel or Close button that has at most 5 buttons. On a screen that shows one, a plain OK, Next or Continue is left out. A screen that taps opened gets none at all, also when the skip word is only a label.
- FR-I9: a button that stands with a price gets no tap, whatever it says: the group of at most 5 buttons around the price, or on a flat page the next button and the last wide one; nor does a plain OK, Next or Continue on a screen with a price. `safe_buttons` in the profile names buttons a price does not matter for; it never lifts a skip word.
- FR-S2, FR-I9: a web view gets no aimed tap, because its calls are not in the log. `safe_web_views` in the profile lists the screens whose web view only talks to a test server. Flutter and image loading are still not seen.
- FR-I9: a tap is aimed at what the screen shows after the last scroll: it never shares a step with a scroll, a pinch or typed text before it. When a look fails, nothing is sent before the screen in front was read again.
- FR-K1, FR-K3: a crash or an ANR that stops Monkey is a finding and the test goes on after a recovery. Monkey says so on its error output, which was not read: such a test ended as an error of Strata.
- FR-K6: a test of taps that could not send a single tap ends as aborted, not as passed.
- FR-M6, FR-M7: the battery temperature and the noise flag reach the report (both were shown, but nothing set them).
- FR-R5: the 5 latest covering runs are named with build and device; the count is of all of them.
- ADR 0006 records the open shell and the single log.

### 12.5 Draft 1 to draft 2, for the record

Asked by the product owner: any debug variant (the "never `com.etisalat`" rule became "debuggable builds only"); a web page for people; JSON, detached runs and a skill file for agents.

Found in review: Monkey can leave the app through the notification shade; a screenshot taken after a crash shows nothing; frame and CPU counters restart with the process; `dumpsys meminfo` is too slow per burst; single-activity screens can't be confirmed by name; random taps can log the app out; leaks are reported late; "fixed" became "not seen"; memory pressure moved to P2. Added then: "don't keep activities", time limits, dry run, one run per device, `logcat` restart, battery temperature and noise flags, web page security.
