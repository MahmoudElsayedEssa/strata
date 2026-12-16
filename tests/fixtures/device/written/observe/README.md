# Written observer log lines

These files were written from the documented format of the app's HTTP log (`logcat -v threadtime`, OkHttp's logging interceptor), not recorded; T-003 replaces them with recorded output. Every value is made up.

| File | What it holds |
|---|---|
| `http.txt` | lines 1 and 2: the app's (pid 31687) own request and response to a test host; lines 3 and 4: another app (pid 777) calling a production host and getting a 500; line 5: the app's own request to a production host |
