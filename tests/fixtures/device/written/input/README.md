# Written input output

Written from Monkey's source and from the format of `dumpsys window`, not recorded; T-003 replaces them with recorded output (checks T5-2 and T5-3). Every value is made up.

- `monkey-crash.txt`: `monkey -f` output with a crash of the app (`// CRASH:` and `// Short Msg:`), then `Events injected`.
- `monkey-anr.txt`: output with `// NOT RESPONDING:`, `ANR in` and `Reason:`.
- `monkey-other-app-crash.txt`: a crash of a process outside the package under test; the run itself finished.
- `window-rotated.txt`: the answer to `events.AREA_COMMAND` after a rotation by 90 degrees (size, then `---strata---`, then the window lines).
