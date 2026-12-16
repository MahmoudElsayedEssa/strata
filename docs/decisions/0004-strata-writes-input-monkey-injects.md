# 0004 Strata writes the input; Monkey's script runner injects it

Status: Proposed (needs the device check, spec section 9 item 1)
Date: 2026-12-16

## Context
Spec drafts 1 and 2 ran Monkey in its own random mode with a seed per burst. Reading Monkey's source (AOSP `development/cmds/monkey`, 2026-12-16) showed that this mode cannot deliver three things the spec promises:

- **Exact replay.** Strata would not know which events were sent, only the seed, and the order for a seed may differ between Android versions.
- **No-tap input** for production backends. About one in ten of Monkey's drag gestures has no move step, so a "motion" event can be a tap. No mix of its percentages is tap-free.
- **Staying inside the app's content.** Its touches land anywhere, including the status bar and the gesture strips, and Back sits in the same key group as Home.

It also starts one of the app's launcher activities at the beginning of every run, which may throw a screen-targeted burst back to Home.

The same source shows a script runner (`monkey -f`) that starts nothing by itself, understands `Tap`, `Drag`, `PinchZoom`, `PressAndHold`, `DispatchPress`, `DispatchString`, `UserWait` and `RunCmd`, and keeps Monkey's guard against other apps, its stop at a crash or hang, and its `Events injected:` line.

## Decision
- Strata generates each burst's event list from the burst seed: event type mix and pace from the recipe, coordinates sized to the device and kept out of the system's edge zones.
- The list is saved in the test folder before it is sent, pushed to the device's temp folder, and injected by `monkey -f`.
- No-tap input is a list with only long vertical scrolls and Back.
- Replay re-sends the saved lists.

## Consequences
- Strata still writes no injection engine: Monkey injects, guards and watches for crashes.
- Strata owns a small event generator (types, mix, coordinates), which is new code to test.
- A temporary script file per burst sits on the device and is removed through the journal.
- Typed text and exact Back presses become possible, which Monkey's random mode cannot do.
- If the script runner turns out unreliable on the target devices, the fallback is Monkey's random mode with the limits listed in FR-I8, and that needs the owner's yes.

## Alternatives considered
- **Monkey's random mode** (drafts 1 and 2): the limits above.
- **One `input tap` command per event from the computer**: each call starts a process on the device, about two events per second at best.
- **Monkey's network mode (`--port`)**: instant control from the computer, but event timing then depends on the cable, and it adds a port forward and a client.
- **A UI Automator test app**: precise, but it means installing an app on the device, which breaks "nothing installed".
- **Fastbot now**: still planned for P2; it is a second input, not a replacement for a recorded, replayable list.
