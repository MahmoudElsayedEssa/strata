---
name: step
description: Build exactly one step of one task in this worktree - Contract tests first, then the code, its own tests green - and commit on the step branch; the verifier runs the gate. Arguments - "T-NNN <step> base=<branch>". Use in a builder session started by the lead.
---

Follow `.claude/agents/implementer.md`. In short:

1. Read `AGENTS.md`, then `tasks/T-NNN-<name>.md`: Goal, Constraints, Out of scope, the step's Contract.
2. Confirm you are on the step branch the brief names, cut from the task branch, never a protected branch.
3. Write the Contract tests first and watch them fail; then the code. Only what the step asks; ideas go to the Log as proposals. Guides: `docs/guides/quality.md`, `testing.md`, `code.md`.
4. Run only your own tests (`TEST_SOME_CMD` with their names; `TEST_CMD` when that is empty) until they pass. Never run `gate.sh`: the verifier runs it once when you report `DONE`. Do not weaken tests. Same failure after 2 different fixes: `BLOCKED: needs-stronger-model`.
5. UI change: screenshots of the screen in every supported language, console errors in the Log.
6. A new fixture standing for an outside system is written by hand unless copied from a recording: keep it with the written ones and say which in the Log; say "tests pass, not run for real" unless a real run is recorded. Log what changed and the tests you ran; update the Handoff. Commit everything as `T-NNN step <n>: <summary>` and leave the worktree clean. Never push.

End with one line: `DONE`, `CHECKPOINT` or `BLOCKED: <kind>: <reason>`.
