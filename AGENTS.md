# Strata agent guide

For every agent: Codex and Copilot read this file, Claude Code through `CLAUDE.md`, Gemini CLI through `.gemini/settings.json`. Keep this text under 4 KB. Read a guide when you need it, not before.

## Start

- Read `STATE.md`, then your task file `tasks/T-NNN-*.md`. Keep its Log current; write a Handoff before you stop.
- Search first, then read only the lines you need.
- **Any code change, also when the request does not mention quality:** read `docs/guides/quality.md` first, cover the areas it touches (design, growth, failures, security, speed) and name them in one closing line. That guide says which gaps stop a step; the rest is advice.
- Also when a request does not say how: a new topic gets a new session; work moves between agents through files, not chat; a change is reviewed by an agent that did not write it; a new task or a request with two readings is restated and confirmed first (`docs/autopilot.md#intent-build-what-was-asked`). Who does what: `docs/autopilot.md#routing-who-does-what`.

## The product

- Strata stress-tests an Android app on one connected emulator or phone with the device's own tools, keeps going when the app breaks, and reports what broke. Spec: [docs/spec.md](docs/spec.md).
- Debuggable builds only. On a production or unknown backend Strata taps only with a second opt-in for that run (`--allow-production-taps`); unknown is never treated as test.
- Every device change goes through the recovery journal (read, save, apply, verify, restore, verify).
- macOS, Windows, Linux; Python 3.9+; devices API 26+.
- One engine, three faces: command line (`--json`), web page (`strata ui`), files in `strata-runs/`.
- Real target: a phone or emulator over `adb`, with a debuggable app open.
- Size to plan for (proposed 2026-12-22, owner to confirm): 1,000 stored runs; 1,000 events a test; a log that never pauses.
- Speed (proposed, owner to confirm): `history` and the web page answer within 1 s at 1,000 runs; device reads only at burst boundaries.
- Private: logs, screens, UI trees and run folders show a logged-in account. Only the person who ran it sees them; phone numbers, emails, cards, codes and tokens never reach a report.
- Repo map: `strata/` tool, `tests/` tests (`tests/fixtures/` recorded device output), `profiles/` per-app settings, `docs/`, `tasks/`.
- Branches: `main` only; agent state lives there (`scripts/agent/config.sh`).

## What the business depends on

- No change to the app under test; Strata works from outside through `adb`.
- One failure, in the app or in Strata, never stops the plan; the report is always written.
- Evidence is kept small and redacted (best effort); captures follow FR-S12. Never call evidence safe to share.
- Measuring must not change what it measures: read at burst boundaries, never polled.
- Standard library only, tests included (`unittest`).

## Only with the product owner's yes in chat

Merging into or committing on a protected branch; pushing; opening a PR; deploying; touching servers, databases or secrets; deleting a folder recursively; running Strata on a production or unknown backend, or with `--yes` on a real phone. Git hooks and the shell guard hold agents to this; after a yes, prefix that one command with `AGENT_ALLOW_PUSH=1`, `AGENT_ALLOW_PROTECTED=1` or `AGENT_ALLOW_DELETE=1`. Secrets never go in code, logs, tests, docs, chat or URLs.

## Guides

| When you are | Read |
|---|---|
| Changing any code | `docs/guides/quality.md` |
| Planning a task or a fix | `docs/guides/planning.md` |
| Writing tests | `docs/guides/testing.md` |
| Writing code | `docs/guides/code.md` |
| Reviewing a change | `docs/guides/review.md` |
| On this machine (shell, build tool, encodings) | `docs/guides/environment.md` |
| Leading: roles, routing, escalation, tokens | `docs/autopilot.md` |

## Done

Run `sh scripts/agent/gate.sh <base-branch>` and quote `build/agent-receipt.md`: tests run, failures, notes for the reviewer. Green tests prove the Contract, not the product: say working or fixed only for what ran on the real target (the receipt's Real run line); otherwise "tests pass, not run for real". (A pipeline builder runs only its own tests: `docs/autopilot.md#who-runs-the-tests`.) Say where the change is: branch, merged or deployed. A UI change also needs screenshots in every supported language.

## Commands

| What | Command |
|---|---|
| Set up a clone | `sh scripts/agent/setup.sh` |
| Gate | `sh scripts/agent/gate.sh <base-branch>` |
| Real run | `sh scripts/agent/real-run.sh` |
| Self-check of the gate | `sh scripts/agent/gate-selftest.sh` |
| Self-check of the shell guard | `sh .claude/hooks/guard-bash.sh --check` |
| Task board | `sh scripts/agent/board.sh` |
| Token usage and estimated cost | `python scripts/agent/usage.py` |
| Archive merged steps | `python3 scripts/agent/archive-task.py tasks/<file> --handoff` |
| Push a protected branch (after a yes) | `AGENT_ALLOW_PUSH=1 sh scripts/agent/push.sh <branch>` |
| Tests (standard library `unittest`, nothing to install) | `python3 -m unittest discover -s tests -t .` |
| Run Strata | `python3 -m strata <command>` |
