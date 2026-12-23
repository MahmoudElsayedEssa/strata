# How we document

Code, types, tests and git history are the source of truth. A doc earns its place only if it holds something they cannot: a business rule and its reason, a fact about an outside system, a procedure, or a decision. Only safety is enforced by scripts (pushes, protected branches, deploys, secrets, applied migrations); quality is guidance in [guides/](guides/). Agent work is not documentation: it lives at the root in [STATE.md](../STATE.md) and [tasks/](../tasks/README.md).

| Kind | Where | Rule |
|---|---|---|
| Agent contract | [AGENTS.md](../AGENTS.md) | The one instruction file for all agents; `CLAUDE.md` imports it. |
| Where work stands | [STATE.md](../STATE.md) | Under 30 lines; the lead updates it at the end of each session. |
| Work in progress | [tasks/](../tasks/README.md) | One `T-NNN-name.md` per task: brief, Contract, log, handoff. |
| How agents work | [autopilot.md](autopilot.md) | Roles, the loop, routing, escalation, proof, stop rules. |
| How to do the work well | [guides/](guides/) | Quality, planning, testing, code, review, this machine. Real examples from this repo; improve a guide when a review finding repeats. |
| Tests that already fail | [known-failures.md](known-failures.md) | The gate subtracts these. Remove a line when its test is fixed. |
| Decisions | [decisions/](decisions/README.md) | One ADR per decision. Never rewrite an accepted ADR; supersede it. |
| Lessons from running this setup | [LESSONS.md](LESSONS.md) | Why each rule exists. |

Writing rules: every number names the command that produced it; anything not verified is marked **unverified**; plain English, short sentences, absolute dates; docs change in the same commit as the code they describe.
