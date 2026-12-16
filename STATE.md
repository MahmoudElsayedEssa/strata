# State

Where agent work stands. The lead updates this at the end of each session so a fresh session (Claude Code, Codex or Gemini) can continue from here. Keep it under 30 lines. Board: [tasks/README.md](tasks/README.md). Process: [docs/autopilot.md](docs/autopilot.md).

- **Updated:** 2026-12-16 by Claude Code (Sonnet 5.5), lead (autopilot).
- **Phase:** building P1, test-first. Spec closed for P1 ([docs/spec.md](docs/spec.md) draft 5); design in `design/`; device findings in [docs/device-check.md](docs/device-check.md).
- **Current task:** T-001, wave 1 of the step 3d/3e/4/6 Contracts is in flight (list below). Steps 2 and 3 are merged into the local branch `T-001` (gate GREEN, 113 tests; guard fix merged). `T-001` is not merged into `main` and nothing is pushed: both need the owner's yes.
- **In flight (autopilot, 2026-12-16, T-001 wave 1; step branches cut from `T-001`, worktrees under `.claude/worktrees/`):**
  - `T-001--s3e`: MERGED (b21cb21), gate on `T-001` GREEN, 120 tests. Follow-up 3e-2 (stream cleanup, task Handoff) is not built; **6a waits for it**.
  - `T-001--s3d1` @ d4a14ff: **BOUNCED** (two leak regressions in `redact.py`: JWT after `%3D`/`%22`/hyphen, unquoted value cut at a backslash). Fix list is in the task Handoff ("Step 3d-1 BOUNCED"). Next: send it back to the builder, then verifier and reviewer.
  - `T-001--s3d2`: MERGED (3aa3994), gate on `T-001` GREEN, 132 tests. Small leftovers in the task Handoff ("Step 3d-2 review left").
  - `T-001--s4a`: MERGED (cd0b6f8), gate on `T-001` GREEN, 158 tests. Small leftovers in the task Handoff ("Step 4a review left"). 4b and 4c are now unblocked as to 4a (4b still needs nothing else but 3e, which is merged).
  - `T-001--s6b` @ 3774fa7: **BOUNCED** (CPU is counted from process start, not per test). Fix list in the task Handoff ("Step 6b BOUNCED"). Next: send it back to the builder, then verifier and reviewer.
  - Each step: builder DONE -> `verifier` (gate base `T-001`) -> fresh `reviewer` -> merge into `T-001` only when GREEN, `merge-ready` and branch SHA = `REVIEWED_SHA`, then `sh scripts/agent/gate.sh T-001` (no --reuse). Merge conflicts are only the task file's Log and Handoff lines: keep both sides. A bounced step goes back to its builder (SendMessage), max 2 rounds, then one rung up.
  - Next: 3e-2; then 4b (after 3e), 6a (after 3d-1 and 3e-2), 4c (after 4a), 6c and 6d (after 6a). Order and file table: task file, section "Steps 3d, 3e, 4 and 6". Copy manual checks T3-1 to T3-8 from there into `tasks/T-003-*.md` (not done yet). The lead session was near 250k tokens; continue in a fresh session ("continue the autopilot").
- **Waiting on people:** T-003 (emulator and a staging or mockup build).
- **Open decisions for the product owner:** D1 (Codesoul has no JSON for its query commands; blocks only step 4d; options in the task file, "Open"); MyEtisalat login and OTP/card screen names and a checkout path (data gap); spec section 11 (taps on a production backend; unknown backend; input mechanism). ADRs 0002 to 0005 are Proposed.

**Known facts**
- Template: agentic-template @ e826bb7 (2026-12-16). Its `guard-bash.sh` had a `case` parse error under macOS `sh` (reviewers, scouts and planners were refused every command); fixed and merged into `T-001` (3b50ee9), `--check` passes. Reviewers can run read-only commands again.
- Probe: `probe/device_check.py <serial> <out>`; `--restore <serial>` puts back a leftover journal (`~/.strata-probe-journal.json`). The phone must be unlocked.
- The MyEtisalat repo is read-only for Strata work (owner, 2026-12-16). Codesoul gets `target: Production` from a rules file kept in Strata, passed per call.
- No migrations in this project.
- Tests that already fail: [docs/known-failures.md](docs/known-failures.md).
