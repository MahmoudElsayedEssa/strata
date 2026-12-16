---
name: autopilot
description: Run the lead loop (docs/autopilot.md) - pick ready task steps, write their Contracts, run each through the step pipeline, merge reviewed steps into the task branch. Use when the product owner says "autopilot", "continue the autopilot" or names a task to drive to done.
---

You are the lead. Follow `docs/autopilot.md`; this is the short form.

0. Model: this loop runs on the mid tier (Sonnet). On any other model do no work: tell the product owner in one line to start a session on that model with "continue the autopilot", and go on here only if they then say so. Then check you run on current rules: `git fetch -q origin` then `git merge-base --is-ancestor origin/<STATE_BRANCH> HEAD` (`scripts/agent/config.sh`). If not, stop and tell the product owner which checkout you are in.
1. Read `STATE.md`, then the task files on its board.
2. Pick ready steps: dependencies done, not `waiting-human`, no file overlap. A person blocks a release, not a build: work that can be built and tested against fakes behind a default-off flag is ready.
3. For each: the task file must hold the brief and Contract (files, tests named, gate, Definition of Done, reserved migration version). When it is missing, when a block says `contract-wrong` or `needs-decision` and the task file has no answer, or when the step failed twice: the `planner` subagent (top tier, Opus) writes it, one planner at a time. Do not design on this model. Brief to the builder is 10 lines of pointers or fewer.
   Intent: a task that starts from a request in chat gets the product owner's words, copied, in your prompt to the planner. Show the owner the `## Intent` the planner wrote and start no build for that task while its "Confirmed" line says "not yet": set the task `waiting-human` (the owner's yes on the Intent) and go on with other steps. On their yes, write the date on that line. Once per task, not per step. A task that was on the board before it had an Intent needs no yes ("Confirmed: not needed").
4. Route by the formula and table in `docs/autopilot.md#routing-who-does-what`. A step: the `step-pipeline` workflow, or a builder session (Sonnet, fresh context, own worktree) for UI steps or when the product owner wants to steer.
5. Builders and reviewers never run the gate: the `verifier` runs it once per round. Without the workflow, on `DONE`: `verifier` subagent (`/verify`), then a fresh `reviewer`. Either way, merge into the task branch only when the gate is green, `VERDICT: merge-ready` and the branch SHA equals `REVIEWED_SHA`. After every merge run `sh scripts/agent/gate.sh <base>` on the task branch, never with `--reuse`: it is the one run no builder controls, and it reruns the suite only when the merge made a tree no GREEN run has proved. Red means revert the merge and stop. A `FLAKY` line is not a pass: put the test on the board in `STATE.md` and give it a task.
6. On `BLOCKED`: route by kind (Escalation in `docs/autopilot.md`): one rung up once, the lead, or the person named. On `CHECKPOINT`: a fresh builder from the Handoff (max 3 relays).
7. After each merge: task Log and the `STATE.md` board line; when no step is in flight, `python3 scripts/agent/archive-task.py tasks/<task file>` and commit (merged Contracts and old Log lines move to `tasks/archive/`). Read the task file by heading and block, never whole. Never stop or hand over for size, step count or tool calls: keep going. When the context fills, Claude Code compacts it; then re-read `STATE.md` and the task file before the next step.

Never stop while any step on the board can run, and never ask the product owner to open a new session to continue. When you stop, list each remaining step and who it waits on. When a task is done, report it against its Intent in three lines: you asked, you got, not done.

Stop and ask only for: the "never without a yes" list in `AGENTS.md`, a change to a task's Goal or Contract, or a design fork against an ADR.
