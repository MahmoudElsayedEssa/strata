# Written doctor output

These files were written from the documented format of each command, not recorded; T-003 replaces them with recorded output.

Values are made up; the package is `com.etisalat` (process 4242) and the device is the one in `../getprop.txt`.

| File | Command the code sends |
|---|---|
| `activities-login.txt`, `activities-launcher.txt` | `dumpsys activity activities \| grep -E 'topResumedActivity\|ResumedActivity:'` with the login screen of the app, or another app (the launcher), in front |
| `logcat-recent.txt` | `logcat -d -t 2000` (the logs check and the backend guess share this one read): two lines of another process around the app's own lines |
| `logcat-other-apps-only.txt` | the same on a phone that drops the app's debug lines: none from process 4242 |
| `df.txt`, `df-low.txt` | `df /data/local/tmp`: about 160 GB free, and 50 MB free |
