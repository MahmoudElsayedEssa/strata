# Written guard fixtures

These files were written from the documented format of `settings get`, not recorded; T-003 check T5-5 replaces them with recorded output (and checks the put-back commands on API 26 and 37).

They are the answer to `strata.guard.guard_command()`: `cmd statusbar collapse` prints nothing, then the separator, then one value per line in the order of `GUARD_SETTINGS`.

| File | Device state |
|---|---|
| `guard-before.txt` | Wi-Fi on, mobile data on, airplane off, Bluetooth off, auto-rotate on, brightness 128, do-not-disturb off |
| `guard-wifi-off.txt` | the same with Wi-Fi off |

Front-activity and keyguard fixtures for the boundary tests are in `../screens/`.

Known false alarms (best effort): `svc wifi|data|bluetooth` and `cmd connectivity airplane-mode` answer before the radio has finished, so the guard waits `SETTLE_S` (1 s) before the read-back; a slow radio can still show the old value and give `putBack` False although the put-back took later. The guard then keeps the baseline and holds the value it saw: while the setting reads that value nothing is sent or reported; if the put-back took late the setting reads the baseline again and the hold ends without a report; another value is a new escape. When airplane mode is not confirmed back, Wi-Fi, mobile data and Bluetooth are not judged until a check finds airplane mode back. Turning airplane mode on or off also changes Wi-Fi and Bluetooth: airplane mode is put back first and the other settings are read again before they are judged.
