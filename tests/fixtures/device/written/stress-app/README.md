# Written device output for the app, network and permission stressors

These files were written from the documented format of each command, not recorded; T-003 replaces them with recorded output.

| File | Command the code sends |
|---|---|
| `dumpsys-package-permissions.txt` | `dumpsys package com.etisalat` (the part with the permissions) |
| `connectivity-none.txt` | `dumpsys connectivity \| grep -m1 -E 'Active default network'` with no network |
| `connectivity-wifi.txt` | the same command while a network is up |
