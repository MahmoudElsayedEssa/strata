# State

Where agent work stands. The lead updates this at the end of each session so a fresh session (Claude Code, Codex or Gemini) can continue from here. Keep it under 30 lines. Board: [tasks/README.md](tasks/README.md). Process: [docs/autopilot.md](docs/autopilot.md).

- **Updated:** 2026-12-16 (evening) by Claude Code (Sonnet 5.5), lead (autopilot).
- **Phase:** building P1, test-first. Spec closed for P1 ([docs/spec.md](docs/spec.md) draft 5); design in `design/`; device findings in [docs/device-check.md](docs/device-check.md).
- **Current task:** T-001. Local branch `T-001` has merged (each gated GREEN without --reuse): steps 2, 3, 3d, 3e, 4a to 4c, all of 5 (5a to 5h) and 6 (6a to 6d). `T-001` is not merged into `main` and nothing is pushed: both need the owner's yes.
- **Step 7 (faces) is planned** (task file, section "Step 7", c7eb046): 7a to 7t, about 270 tests. Waves: 1 = 7a 7b 7c 7d 7f 7g 7h; 2 = 7e 7i 7j 7k 7l; 3 = 7m 7n 7o; 4 = 7p 7q 7r; 5 = 7s; 6 = 7t (web page). Wave 1 builders started (branches `T-001--s7a` ... `T-001--s7h`, worktrees `.claude/worktrees/s7x`). Then per step: verifier (gate base `T-001`), fresh reviewer, merge only when GREEN + merge-ready + SHA = REVIEWED_SHA, then `gate.sh T-001`.
  - Open for the owner (none blocks): O1 page languages (English only for now), O2 `wait` timeout exit code (3), O3 exit 3 for a run-log write failure; D1 (4d); spec section 11; MyEtisalat data gaps.
  - Process: conflicts only in the task file Log/Handoff (keep both; the lead's helper drops marker lines and keeps one Handoff header; never `sed -i -e` on macOS). A step that failed review twice goes to the planner for a Contract, then a builder. Small review leftovers are in the task Handoff bullet "Step 5 review leftovers" (a to r): 7a and 7b cover m to q; r (5g) and j (events public cost, markerEvery 0) are not planned: give them to a small step.
- **Lead to do:** docs/schema.md for step 7 (list at the end of the Step 7 section) after the steps merge; docs/spec.md FR-C8 note (the owner's file: ask). T-003 checks T5-1 to T5-9 and T7-1 to T7-17 are copied.
- **Waiting on people:** T-003 (emulator and a staging or mockup build).
- **Open decisions for the product owner:** D1 (Codesoul has no JSON for its query commands; blocks only step 4d; options in the task file, "Open"); MyEtisalat login and OTP/card screen names and a checkout path (data gap); spec section 11 (taps on a production backend; unknown backend; input mechanism). ADRs 0002 to 0005 are Proposed.

**Known facts**
- Template: agentic-template @ e826bb7 (2026-12-16). Its `guard-bash.sh` had a `case` parse error under macOS `sh` (reviewers, scouts and planners were refused every command); fixed and merged into `T-001` (3b50ee9), `--check` passes. Reviewers can run read-only commands again.
- Probe: `probe/device_check.py <serial> <out>`; `--restore <serial>` puts back a leftover journal (`~/.strata-probe-journal.json`). The phone must be unlocked.
- The MyEtisalat repo is read-only for Strata work (owner, 2026-12-16). Codesoul gets `target: Production` from a rules file kept in Strata, passed per call.
- No migrations in this project.
- Tests that already fail: [docs/known-failures.md](docs/known-failures.md).
