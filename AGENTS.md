# Strata agent guide

For every agent: Codex and Copilot read this file, Claude Code through `CLAUDE.md`, Gemini CLI through `.gemini/settings.json`. Keep it under 4 KB. Read a guide below when your work needs it, not before.

## Start

- Read `STATE.md`, then your task file `tasks/T-NNN-*.md`. Keep its Log current and write a Handoff before you stop.
- Search before reading: find the place, then read only the lines you need. A lookup that needs many reads goes to a cheap scout.
- Spend context where it buys something, also when a request does not say how: a new topic gets a new session; work moves between agents through files (Contract, Handoff, receipt), not chat; a change is reviewed by an agent that did not write it; a new task or a request with two readings is restated and confirmed before work starts (`docs/autopilot.md#intent-build-what-was-asked`). The formula: `docs/autopilot.md#routing-who-does-what`.

## The product

- Strata stress-tests an Android app on one connected emulator or phone with the device's own tools, keeps going when the app breaks, and reports what broke. Spec: [docs/spec.md](docs/spec.md).
- Debuggable builds only. On a production or unknown backend Strata taps only with a second opt-in for that run (`--allow-production-taps`); unknown is never treated as test.
- Every device change goes through the recovery journal (read, save, apply, verify, restore, verify).
- macOS, Windows, Linux; Python 3.9+; devices API 26+.
- One engine, three faces: command line (`--json`), web page (`strata ui`), files in `strata-runs/`.
- Repo map: `strata/` tool, `tests/` tests (`tests/fixtures/` recorded device output), `profiles/` per-app settings, `docs/`, `tasks/`.
- Branches: `main` only; agent state lives there (`scripts/agent/config.sh`).

## What the business depends on

- No change to the app under test; Strata works from outside through `adb`.
- One failure, in the app or in Strata, never stops the plan; the report is always written.
- Evidence is kept small and redacted (best effort); captures follow FR-S12. Never call evidence safe to share.
- Measuring must not change what it measures: read at burst boundaries, never polled.
- Standard library only, tests included (`unittest`).

## Only with the product owner's yes in chat

Merging into or committing on a protected branch; pushing; opening a PR; deploying; touching servers, databases or secrets; deleting a folder recursively (one such delete wiped sibling worktrees); running Strata on a production or unknown backend, or with `--yes` on a real phone. Git hooks and the Claude shell guard hold agents to this; after a yes, prefix that one command with `AGENT_ALLOW_PUSH=1`, `AGENT_ALLOW_PROTECTED=1` or `AGENT_ALLOW_DELETE=1`. Secrets never go in code, logs, tests, docs, chat or URLs.

## Guides

| When you are | Read |
|---|---|
| Planning a task or a fix | `docs/guides/planning.md` |
| Writing tests | `docs/guides/testing.md` |
| Writing code | `docs/guides/code.md` |
| Reviewing a change | `docs/guides/review.md` |
| On this machine (shell, build tool, encodings) | `docs/guides/environment.md` |
| Leading: roles, routing, escalation, tokens | `docs/autopilot.md` |

## Done

Run `sh scripts/agent/gate.sh <base-branch>` and quote `build/agent-receipt.md`: tests run, failures, notes for the reviewer. (A builder in the step pipeline does not: it runs only its own tests and the verifier runs the gate, `docs/autopilot.md#who-runs-the-tests`.) Say where the change is: branch, merged or deployed. A UI change also needs screenshots in every supported language.

## Commands

| What | Command |
|---|---|
| Set up a clone (git guards) | `sh scripts/agent/setup.sh` |
| Gate | `sh scripts/agent/gate.sh <base-branch>` |
| Self-check of the gate | `sh scripts/agent/gate-selftest.sh` |
| Self-check of the shell guard | `sh .claude/hooks/guard-bash.sh --check` |
| Task board | `sh scripts/agent/board.sh` |
| Token usage and estimated cost by model, session and step | `python scripts/agent/usage.py` |
| Push a protected branch (after a yes) | `AGENT_ALLOW_PUSH=1 sh scripts/agent/push.sh <branch>` |
| Tests (standard library `unittest`, nothing to install) | `python3 -m unittest discover -s tests -t .` |
| Run Strata | `python3 -m strata <command>` |
