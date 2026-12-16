# Written detector log lines

These files were written from the documented format of each log source (`logcat -v threadtime`), not recorded; T-003 replaces them with recorded output. Every value is made up.

| File | Source | What it holds |
|---|---|---|
| `crash.txt` | `AndroidRuntime` | `FATAL EXCEPTION: main`, `Process: com.etisalat, PID: 31687`, an exception with a `Caused by:` and tab-indented frames, then the system's "has died" line |
| `native-crash.txt` | `DEBUG` (tombstone) | `*** *** ***` header, `Build fingerprint`, `pid: ... >>> com.etisalat <<<`, `signal 11 (SIGSEGV)`, `backtrace:` with a system library frame first and the app's library second |
| `anr.txt` | `ActivityManager` | `ANR in com.etisalat (...)`, `PID:`, `Reason:`, `Parent:`, `Load:`, CPU lines (one of them for another app) |
| `strictmode.txt` | `StrictMode` | one disk-read violation with its frames, then an unrelated line |
| `leakcanary.txt` | `LeakCanary` 2.x text | `Dumping the heap because ...`, `HEAP ANALYSIS RESULT`, `1 APPLICATION LEAKS`, then the leak in LeakCanary's own order: `<n> bytes retained by leaking objects`, `Signature: <hex>`, the trace (`┬───` to `╰→`, with `~~~` under the likely cause); then `1 LIBRARY LEAKS` with a second leak that must not be reported; the 3.0-alpha format is unverified (spec item 8) |
