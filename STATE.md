# State

Where agent work stands. The lead updates this at the end of each session so a fresh session (Claude Code, Codex or Gemini) can continue from here. Keep it under 30 lines. Board: [tasks/README.md](tasks/README.md). Process: [docs/autopilot.md](docs/autopilot.md).

- **Updated:** 2026-12-16 by Claude Code (Sonnet 5.5), lead (autopilot).
- **Phase:** building P1, test-first. Spec closed for P1 ([docs/spec.md](docs/spec.md) draft 5); design in `design/`; device findings in [docs/device-check.md](docs/device-check.md).
- **Current task:** T-001. Local branch `T-001` has steps 2, 3, 3d-1, 3d-2, 3e, 4a, 4a-2 (with 3d-4), 4b and 6b merged (gate GREEN without --reuse after each; last merge 2f3f5bc). `T-001` is not merged into `main` and nothing is pushed: both need the owner's yes. T-003 got the manual checks T3-1 to T3-8.
- **In flight (branches cut from `T-001`; worktrees under `.claude/worktrees/`; background agents of the previous session may still be finishing, check the task file Log and `git log` first):**
  - `T-001--s3e2` @ 8c79f64 (3e-2 with 3d-3, stream cleanup): **BOUNCED round 2 of 2** (blocking: `stop()` can hang while a grandchild holds the pipes; details and fix in the task Handoff, "Step 3e-2 BOUNCED round 2"). Next: one rung up: `planner` writes the exact fix, then a fresh Sonnet builder from that Handoff in the same worktree, verifier, fresh reviewer. **6a waits for it.**
  - `T-001--s4b`: MERGED (2f3f5bc). Small leftovers (R8 to R11) in the task Handoff ("Step 4b review left").
  - `T-001--s4c` @ 257b513 (profile builder, `strata profile build`): **BOUNCED round 1 of 2** (blocking: one unreadable non-registry file stops the whole build; fix list in the task Handoff). Round 2 built at c819291 (52 tests in its own run); a verifier was running (result unknown at hand-over). Next: gate, then a fresh `reviewer` (round 2); merge only when `merge-ready` and SHA = REVIEWED_SHA; conflicts in `tests/test_cli.py` and the task file keep both sides. `profiles/myetisalat/profile.json` has no `source` block yet (data gap, below).
  - Each step: builder DONE -> `verifier` (gate base `T-001`) -> fresh `reviewer` -> merge into `T-001` only when GREEN, `merge-ready` and branch SHA = `REVIEWED_SHA`, then `sh scripts/agent/gate.sh T-001` (no --reuse). Merge conflicts are only the task file's Log and Handoff lines: keep both sides. A bounced step goes back to its builder (SendMessage), max 2 rounds, then one rung up.
  - Next after those: 6a (after 3e-2; needs `stream`, `reason()` and `evidence_line(http_tags=)`, both merged or in 3e-2), then 6c and 6d (after 6a), 4d (waits for D1). Step 5 needs 3d, 3e, 4a, 4b. Small leftovers (3d-1 R1 to R3, 6b R1 to R5, 4a-2 R1 to R2) are listed in the task Handoff.
- **Waiting on people:** T-003 (emulator and a staging or mockup build).
- **Open decisions for the product owner:** D1 (Codesoul has no JSON for its query commands; blocks only step 4d; options in the task file, "Open"); MyEtisalat login and OTP/card screen names and a checkout path (data gap); spec section 11 (taps on a production backend; unknown backend; input mechanism). ADRs 0002 to 0005 are Proposed.

**Known facts**
- Template: agentic-template @ e826bb7 (2026-12-16). Its `guard-bash.sh` had a `case` parse error under macOS `sh` (reviewers, scouts and planners were refused every command); fixed and merged into `T-001` (3b50ee9), `--check` passes. Reviewers can run read-only commands again.
- Probe: `probe/device_check.py <serial> <out>`; `--restore <serial>` puts back a leftover journal (`~/.strata-probe-journal.json`). The phone must be unlocked.
- The MyEtisalat repo is read-only for Strata work (owner, 2026-12-16). Codesoul gets `target: Production` from a rules file kept in Strata, passed per call.
- No migrations in this project.
- Tests that already fail: [docs/known-failures.md](docs/known-failures.md).
