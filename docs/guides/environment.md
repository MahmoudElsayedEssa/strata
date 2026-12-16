# This machine

Learned from real runs. Add a line when something bites twice; an `environment` blocker always ends with a line here.

- **Shell:** zsh on macOS. On Windows the Bash tool is Git Bash: pass Windows programs `cygpath -m` paths; PowerShell 5.1 has no `&&`.
- **Line endings:** `.sh` files are LF (`.gitattributes`). Edit with tools that keep the newline style.
- **Build tool:** one build process per worktree at a time. Never stop shared daemons (`gradlew --stop` kills every worktree's builds on the machine; the shell guard refuses it); use an isolated run such as `--no-daemon`. Output goes to a log in `build/`; read only the failures.
- **Scratch output** (logs, screenshots, pids) goes in `build/`, never the repo root.
- **Long runs:** check free disk first; append progress to the task Log after each batch so a restart can continue.
- **Python:** 3.9+ (this Mac: `/usr/local/bin/python3` 3.9.13; there is no `python` command, so scripts and docs say `python3`). Tests use the standard library's `unittest`: nothing to install.
- **adb:** from PATH, else `$ANDROID_HOME/platform-tools`. One Strata run per device at a time.
