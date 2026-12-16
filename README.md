# Strata

Stress-test an Android app from the outside. Strata drives the tools already on every device (Monkey, `am`, `wm`, `settings`, `svc`, `dumpsys`, `logcat`) against one connected emulator or phone. It applies layers of stress to a screen, keeps going when the app breaks, and reports what broke with statistics and a replay command for each problem.

- What it does and why: [docs/spec.md](docs/spec.md)
- Status: requirements, no code yet ([STATE.md](STATE.md))
- Needs: Python 3.9+, `adb`, a debuggable build of the app, already logged in.
- Use it from a local web page (`strata ui`) or the command line; agents use the command line with `--json`.

## Working on Strata

This repo uses the agentic template: agents read [AGENTS.md](AGENTS.md), work is tracked in [tasks/](tasks/README.md), and a step is done only with a green receipt from `sh scripts/agent/gate.sh main`.

One-time setup per clone:

```bash
sh scripts/agent/setup.sh
python3 -m unittest discover -s tests -t .
```
