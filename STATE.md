# State

Where agent work stands. The lead updates this at the end of each session so a fresh session (Claude Code, Codex or Gemini) can continue from here. Keep it under 30 lines. Board: [tasks/README.md](tasks/README.md). Process: [docs/autopilot.md](docs/autopilot.md).

- **Updated:** 2026-12-16 (evening) by Claude Code (Sonnet 5.5), lead (autopilot).
- **Phase:** building P1, test-first. Spec closed for P1 ([docs/spec.md](docs/spec.md) draft 5); design in `design/`; device findings in [docs/device-check.md](docs/device-check.md).
- **Current task:** T-001. `T-001` has merged (each gated GREEN without --reuse): steps 2 to 6, and from step 7: 7a to 7l, 7u to 7y, 7z1 to 7z12 (the cleanup steps, all merged; 7z10, 7z8, 7z4 took 2 to 3 rounds) and 7m-1 (options, tests, dry run). `T-001` is not merged into `main` and nothing is pushed: both need the owner's yes.
- **Step 7 in flight:** 7m-2 (the run; builder in `.claude/worktrees/s7m2`) and 7n-1 (blocked screen mid-burst; round 2 building after a hard safety review: the log watcher must fail closed; `.claude/worktrees/s7n1`). Then: 7m-3 (end of run, stops), 7n-2 (leak wait), 7o (launch/detach; needs 7z2, merged), 7p (CLI), 7q (skill), 7r (web server), 7s and 7t (web page), and a planner-written 7z13 (review leftovers (al) and (am) in the task Handoff bullet "Step 5 review leftovers").
  - Each step: builder DONE -> `verifier` (gate base `T-001`) -> fresh `reviewer` -> merge into `T-001` only when GREEN + merge-ready + SHA = REVIEWED_SHA, then `sh scripts/agent/gate.sh T-001` (no --reuse). Conflicts are only the task file Log/Handoff: keep both sides (helper script in the lead's scratchpad drops marker lines and keeps one Handoff header; never `sed -i -e` on macOS). A step that failed review twice goes to the planner for a Contract, then a builder (the lead skipped the planner for steps whose findings were fully specified mechanical fixes: 7l, 7k, 7i, 7y round 3). Safety steps (backend host detection, journal, observer, replay) get a hard review: they decide whether Strata may tap.
  - Open for the owner (none blocks): O1 page languages (English only), O2 `wait` timeout exit code (3), O3 exit code for a run-log write failure; D1 (4d); spec section 11; MyEtisalat data gaps (login_activities, no_capture_screens, blocked_screens).
- **Lead to do:** docs/schema.md for step 7 (list at the end of the Step 7 section) after the steps merge; docs/spec.md FR-C8 note (the owner's file: ask). T-003 checks T5-1 to T5-9 and T7-1 to T7-17 are copied.
- **Waiting on people:** T-003 (emulator and a staging or mockup build).
- **Open decisions for the product owner:** D1 (Codesoul has no JSON for its query commands; blocks only step 4d; options in the task file, "Open"); MyEtisalat login and OTP/card screen names and a checkout path (data gap); spec section 11 (taps on a production backend; unknown backend; input mechanism). ADRs 0002 to 0005 are Proposed.

**Known facts**
- Template: agentic-template @ e826bb7 (2026-12-16). Its `guard-bash.sh` had a `case` parse error under macOS `sh` (reviewers, scouts and planners were refused every command); fixed and merged into `T-001` (3b50ee9), `--check` passes. Reviewers can run read-only commands again.
- Probe: `probe/device_check.py <serial> <out>`; `--restore <serial>` puts back a leftover journal (`~/.strata-probe-journal.json`). The phone must be unlocked.
- The MyEtisalat repo is read-only for Strata work (owner, 2026-12-16). Codesoul gets `target: Production` from a rules file kept in Strata, passed per call.
- No migrations in this project.
- Tests that already fail: [docs/known-failures.md](docs/known-failures.md).
