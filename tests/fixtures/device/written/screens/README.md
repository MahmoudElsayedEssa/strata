# Written screen-opening output

These files were written from the documented format of each command, not recorded; T-003 replaces them with recorded output.

Values are made up; the package is `com.etisalat` and the build is the one in `../dumpsys-package-com.etisalat.txt`.

| File | Command the code sends |
|---|---|
| `am-start-ok.txt` | `am start -W ...` (the part with `TotalTime`) |
| `am-start-error.txt` | `am start -W ...` for a class that does not exist |
| `activities-home.txt`, `activities-usage.txt`, `activities-main.txt`, `activities-pin.txt` | `dumpsys activity activities \| grep -E 'topResumedActivity\|ResumedActivity:'` with that activity in front |
| `window-unlocked.txt`, `window-locked.txt` | `dumpsys window \| grep -E 'mKeyguardShowing\|isKeyguardShowing'` |
| `ui-dump-card-list.xml` | `cat /data/local/tmp/strata-ui.xml` after `uiautomator dump`, a screen with resource id `AdminTool.CardList` and Arabic text |
| `ui-dump-home.xml` | the same for a screen without a marker |
