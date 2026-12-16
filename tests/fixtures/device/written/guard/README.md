# Written guard fixtures

These files were written from the documented format of `settings get`, not recorded; T-003 check T5-5 replaces them with recorded output (and checks the put-back commands on API 26 and 37).

They are the answer to `strata.guard.guard_command()`: `cmd statusbar collapse` prints nothing, then the separator, then one value per line in the order of `GUARD_SETTINGS`.

| File | Device state |
|---|---|
| `guard-before.txt` | Wi-Fi on, mobile data on, airplane off, Bluetooth off, auto-rotate on, brightness 128, do-not-disturb off |
| `guard-wifi-off.txt` | the same with Wi-Fi off |

Front-activity and keyguard fixtures for the boundary tests are in `../screens/`.
