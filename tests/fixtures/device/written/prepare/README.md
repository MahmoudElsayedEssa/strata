# Written preparation output

`env.txt` was written from the documented format of the commands in `prepare.ENV_COMMAND`, not recorded; T-003 replaces it with recorded output. The values are made up: font scale 1.15, dark mode auto, language en-US, gesture navigation, rotation 90, device time 2026-12-16T17:08:48.

| Part (split by `---strata---`) | Command |
|---|---|
| 1 | `settings get system font_scale` |
| 2 | `cmd uimode night` |
| 3 | `getprop persist.sys.locale` |
| 4 | `settings get secure navigation_mode` |
| 5 | `dumpsys window \| grep -m1 mCurrentRotation` |
| 6 | `date '+%Y-%m-%dT%H:%M:%S'` |
