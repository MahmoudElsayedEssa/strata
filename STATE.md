# State

Where agent work stands. The lead updates this at the end of each session so a fresh session (Claude Code, Codex or Gemini) can continue from here. Keep it under 30 lines. Board: [tasks/README.md](tasks/README.md). Process: [docs/autopilot.md](docs/autopilot.md).

- **Updated:** 2026-12-16 (evening) by Claude Code (Sonnet 5.5), lead (autopilot).
- **Phase:** building P1, test-first. Spec closed for P1 ([docs/spec.md](docs/spec.md) draft 5); design in `design/`; device findings in [docs/device-check.md](docs/device-check.md).
- **Current task:** T-001. Local branch `T-001` has merged (each gated GREEN without --reuse): steps 2, 3, 3d, 3e, 4a to 4c, 6a, 6b, and from step 5: 5a, 5a-2, 5b, 5c, 5c-2, 5d, 5h (last merge: 6a at 38cc591). `T-001` is not merged into `main` and nothing is pushed: both need the owner's yes.
- **In flight (branches cut from `T-001`; worktrees `.claude/worktrees/`; check the task Log and `git log` first):**
  - 5e (`T-001--s5e` @ 25ba1d9): round 2 built and gated GREEN, in review.
  - 5f (`T-001--s5f`): bounced (run-log write failure skipped the final restore, R1 to R7); a builder is fixing round 2. Merge it conflict-wise by hand (task file only).
  - 6c (evidence, findings, manifest; `T-001--s6c`) and 6d (HTTP; `T-001--s6d`): builders started at f786b2a.
  - 5g (one test, burst by burst) waits for 5e and 5f. Then 4d (waits for D1), 7.
  - Each step: builder DONE -> `verifier` (gate base `T-001`) -> fresh `reviewer` -> merge into `T-001` only when GREEN, `merge-ready` and SHA = `REVIEWED_SHA`, then `sh scripts/agent/gate.sh T-001` (no --reuse). Merge conflicts are only the task file's Log and Handoff lines: keep both sides (helper: keep lines, one Handoff header). A bounced step goes to a fresh builder with the findings, max 2 rounds, then one rung up.
  - Review leftovers for the 5e, 5f, 5g builders are in the task Handoff bullet "Step 5 review leftovers" (items a to n): read them before 5g and 6a-2. Small open items: 5h review (measure double count of `(pid, None)` ticks), 6a (docstring, `pids=`, redact phone pattern).
- **Lead to do:** after 5g merges, T-003 checks T5-1 to T5-6 are already copied; docs/schema.md is updated for step 5 and 6b. 6c updates schema.md "Not settled yet".
- **Waiting on people:** T-003 (emulator and a staging or mockup build).
- **Open decisions for the product owner:** D1 (Codesoul has no JSON for its query commands; blocks only step 4d; options in the task file, "Open"); MyEtisalat login and OTP/card screen names and a checkout path (data gap); spec section 11 (taps on a production backend; unknown backend; input mechanism). ADRs 0002 to 0005 are Proposed.

**Known facts**
- Template: agentic-template @ e826bb7 (2026-12-16). Its `guard-bash.sh` had a `case` parse error under macOS `sh` (reviewers, scouts and planners were refused every command); fixed and merged into `T-001` (3b50ee9), `--check` passes. Reviewers can run read-only commands again.
- Probe: `probe/device_check.py <serial> <out>`; `--restore <serial>` puts back a leftover journal (`~/.strata-probe-journal.json`). The phone must be unlocked.
- The MyEtisalat repo is read-only for Strata work (owner, 2026-12-16). Codesoul gets `target: Production` from a rules file kept in Strata, passed per call.
- No migrations in this project.
- Tests that already fail: [docs/known-failures.md](docs/known-failures.md).
