# 0006 One open `adb shell`, one log stream per run

Status: Proposed
Date: 2026-12-21

## Context
Strata started an `adb` process for every device command: 14 for one aimed step, 10 of them housekeeping for two temporary files. An answer cut short by a lost connection looked like an empty answer, so the journal could save "" as a setting's original value. The device log was opened again for every test, with code to hand the position over between tests, and was looked at from a second thread every 0.2 s while Monkey ran.

## Decision
- `Adb.shell` keeps an `adb shell -T` open and frames each command with a begin and an end mark. No end mark is `DeviceLost`, never an empty text. A shell that ended while idle is opened again, because its command was never begun.
- Strata's temporary files have fixed names. They are not journaled: `restore` always removes them.
- The log is followed once, from where the cold start stopped reading to the end of the run, and started again by itself from the last line when it dies. Each line is judged when it arrives (does it have to stop the input?) and read again at the burst boundary (what does it say about the test?).

## Consequences
- The cost of a device command is the command itself. The host's share fell from about 13 ms to 0.2 ms.
- A call to a production host stops the input at once, not at the end of the burst, and is also seen between two tests.
- A command must not read its standard input or end the shell (`exit`); the framing gives it an empty input.
- `tests/simulator/` runs the same shell text in a local shell, because a fake that compares strings cannot check it.

## Alternatives considered
- **Joining commands by hand** into one `adb shell` per step: as fast, but every caller would have to split its answers.
- **The exit status and stderr of `adb`** to notice a lost device: `adb shell` passes on the status of the remote command (a `grep` without a match exits 1), and the messages differ by version.
- **A program on the device** (as `scrcpy` has): faster still, but it breaks "nothing installed on the device".
