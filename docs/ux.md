# Strata UX map

Status: draft 1, 2026-12-16. Playable prototype: https://claude.ai/artifact/TAGfczcdGBbVjvjCvSM62r (source `design/prototype/`). Covers the web page (`strata ui`) and the parts of the command line people read. Requirement IDs point into [spec.md](spec.md). Visual design: the Strata design system (`design/system/`).

## Principles

1. **The device is the subject.** Every screen shows which device and which build Strata is acting on, and what class of backend it reaches. Nobody should start a run without seeing that.
2. **Danger is never quiet.** A production backend, a device not put back, and an interrupted run are shown with a word and a mark, not by colour alone, and stay visible until resolved.
3. **Numbers say where they came from.** Every figure has its unit, its source on hover, and a note when it is skewed (noise flag) or partial ("at least").
4. **Findings first, statistics second.** A report opens on what broke; the numbers are one click away.
5. **Every problem has a next step.** A finding has a replay command, a doctor check has a fix, a refused recipe says why.
6. **Nothing the command line can't do.** Every button maps to a command, and the page shows that command on request (agents and people learn the same tool).

## Navigation

One page with a top bar and five places:

| Place | Purpose | Spec |
|---|---|---|
| **Device** | What is connected, which app, debuggable, backend class and its evidence, doctor checks, pending restores | FR-D, FR-S2, FR-S5, FR-U1 |
| **New run** | Pick screens, recipes or single stressors, events, seed, limits, capture mode; see the estimate and what is refused | FR-C2, FR-C3, FR-S3, FR-U2 |
| **Live** | The run in progress | FR-U3, FR-R10 |
| **Runs** | Past runs; open one as a report | FR-U4, FR-R |
| **Findings** | Every finding across runs with history states | FR-R5, FR-U5 |

The top bar always shows: device chip (model · API · emulator/phone), app chip (package · version · build), backend badge, and a live-run chip when a run is going (click → Live).

## Journeys

### J1. First run on a new device
1. Open `strata ui` → **Device**. Doctor runs; each check is ok, warning or failure with the fix.
2. Backend shows *unknown* until the app makes calls. "Open the app" button launches it and watches the first calls; the badge settles to *test*, *production* or stays *unknown* with the evidence list.
3. On a real phone, the first-run notice lists the settings Strata will change and put back (FR-S14). Accept once.
4. → **New run**.

### J2. Start a run
1. **New run**: search screens; tick some, or "Whole app". Each screen row shows whether it can be confirmed (marker) or only opened.
2. Pick recipes (cards) or open "Custom" to toggle single stressors with rates. Recipes the backend class refuses are greyed with the reason; on production only no-tap recipes are selectable.
3. Events, seed (random by default, editable), time limit, capture mode (normal / none).
4. Right column: the plan as a list of tests, the estimate with its sum, skipped stressors on this device and why, and "Show command" (the exact `strata run …`).
5. Production or unknown backend: an acknowledgement checkbox appears above Start; Start stays disabled until ticked.
6. Start → **Live**.

### J3. Watch a run
- Header: run status, test N of M, elapsed and estimate, Stop.
- Current test: screen, recipe, the burst timeline (one band per burst; stressor marks; finding marks), live memory and frames.
- Findings feed: each new finding slides in with its kind, signature and the screenshot before it.
- Plan list: every test with its end state as it finishes.
- Stop asks once ("Finish current step and put the device back"), a second press stops at once.
- Closing the page does not stop the run (FR-U7).

### J4. Read a report
- Summary band: run status, device, app, backend, duration, tests by end state, findings by kind.
- Findings first: cards grouped by kind, new before seen.
- Tests table: one row per test with the statistics; expand a row for its burst timeline, stressor effects, recoveries.
- Notes: redaction and capture notes, skipped stressors, Strata errors.
- Actions: Replay (per finding or test), Download shareable report, Open folder.

### J5. Investigate and replay a finding
1. Finding card → detail: stack (redacted), last screenshot before it or "capture withheld", log lines, position (burst and event), manifest summary, history (new / seen / not seen in N covering runs).
2. Replay: options "until first finding", record (P2), trace (P2); the replay class is shown before starting (same input / same input and environment / best effort, with what differs).
3. Copy the replay command, or the `findings --json` command for an agent.

### J6. Recover a device
- Any screen: a banner "Device not restored: 3 changes waiting" when the journal has entries for the connected device. Action: Restore now (= `strata restore`), with the list of changes and their original values.

## States every screen must handle

| State | Where | Shown as |
|---|---|---|
| No device | All | Device place shows how to connect; New run disabled with the reason |
| Several devices | All | Device picker in the top bar; nothing runs until one is chosen |
| App not installed / not debuggable | Device, New run | Failure check with the reason; Start disabled |
| Backend unknown | Top bar, New run | Dashed badge; no-tap only; acknowledgement |
| Backend production | Top bar, New run, Live, Report | Hazard badge; no-tap only; acknowledgement; report header |
| Real phone, first run | New run | First-run notice (FR-S14) |
| Device busy (another run) | New run | "A run is going on this device" + link to it |
| Pending restore | All | Banner with Restore now (J6) |
| Run stopped / interrupted / refused | Live, Report | Status badge with reason; partial results kept |
| Device disconnected mid-run | Live | Waiting countdown (60 s), then interrupted |
| Logged out mid-run | Live | Notice; snapshot reload or interrupted |
| Screen opened, not confirmed | New run, Live, Report | Outline mark "not confirmed" next to the screen |
| Capture withheld / blocked / off | Finding | Placeholder with the reason, never a black image |
| Noise flag | Report, stat tiles | Marker on the figure with the reason |
| Latency not available | Report | "latency not available" in place of the figure |
| Empty history | Runs, Findings | Empty state with "Start a run" |

## Content rules

- Sentence case everywhere. Verbs on buttons: "Start run", "Stop", "Replay", "Restore now".
- Plain words over jargon: "Screen did not open" not "SCREEN_NOT_FOUND"; the machine name goes in a mono detail line under it.
- Numbers: tabular figures, units always (ms, s, MB, %), "≥" for "at least".
- Ids, seeds, packages, commands, stack lines: mono.
- Never "fixed". Never "safe to share" about evidence.
- No emoji. Glyphs from the design system only.
