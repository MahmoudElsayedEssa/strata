# Strata

Stress-test an Android app from the outside, on one connected emulator or phone. Strata drives the tools already on every device (Monkey, `am`, `wm`, `settings`, `svc`, `dumpsys`, `logcat`): it opens a screen, taps and scrolls it, applies layers of stress (rotation, process death, no network, a large font), keeps going when the app breaks, and reports what broke with a stack, evidence and a command that replays it.

It changes nothing in the app and installs nothing on the device. It needs Python 3.9+, `adb`, and a debuggable build that is already logged in.

## Use it

Put `bin/` on your `PATH`, then from any folder:

```bash
strata doctor
```

```bash
strata check MyUsage
```

```bash
strata run --screen MyUsage --recipe taps --events 100
```

```bash
strata ui
```

`doctor` says what is missing. `check` is for while you build: about a minute for a screen (`--here`: the one on the phone now; without a name, started in the app's source folder: the ones your uncommitted change affects), each button once, a rotation, a restart, and a short answer; started in the app's source folder it also says who changed the line that crashed, and `strata known F-0001` leaves out what you know already. `run` prints each finding as it is seen and writes `strata-runs/<time>/report.html`, `ui` opens the same thing as a page. `strata <command> --help` lists the options; every command takes `--json`. Agents: [skills/strata/SKILL.md](skills/strata/SKILL.md).

Everything about one app is a profile, `profiles/<app>/`: its packages, its hosts, its screens. Strata taps freely only where the profile proves the backend is a test backend.

**What it does to your phone.** It changes settings while it runs (it asks first) and puts them back, also after a crash, Ctrl-C, a closed terminal or a pulled cable; `strata restore` finishes what could not be put back. A run folder can show a logged-in account: it is private, and `strata report <run> --shareable` makes a copy without pictures or raw log lines.

## Work on it

Only the standard library, tests included. All tests, in parallel:

```bash
python3 scripts/test.py
```

| Where | What |
|---|---|
| `strata/adb.py`, `journal.py`, `lock.py` | the one way to the device; every change is journaled and put back |
| `strata/engine.py` → `bursts.py` → `aim.py`, `coverage.py`, `monkey.py` | the plan, one test burst by burst, what may be tapped, what was not tapped yet, the input |
| `strata/logstream.py` → `observe.py` → `detectors.py`, `http.py`, `backend.py` | the device's log, followed once per run: findings, evidence, and what must stop the input |
| `strata/stressors.py` | the table of stressors: a new one is one entry |
| `strata/cli.py`, `web.py`, `runner.py` | the command line, the page, and the run both start |
| `strata/check.py`, `changed.py`, `blame.py`, `known.py` | the short check of one screen, which screens a change affects, who changed a line, what is known already |
| `tests/simulator/` | a phone in your shell: `tests/test_e2e.py` runs the real program against it |

The specification is [docs/spec.md](docs/spec.md), the files a run writes are in [docs/schema.md](docs/schema.md), decisions are in [docs/decisions/](docs/decisions/README.md). The agent setup of this repo is described in [AGENTS.md](AGENTS.md).
