# State

Where agent work stands. The lead updates this at the end of each session so a fresh session (Claude Code, Codex or Gemini) can continue from here. Keep it under 30 lines. Board: [tasks/README.md](tasks/README.md). Process: [docs/autopilot.md](docs/autopilot.md).

- **Updated:** 2026-12-16 by Claude Code (Sonnet 5.5), lead (autopilot).
- **Phase:** building P1, test-first. Spec closed for P1 ([docs/spec.md](docs/spec.md) draft 5); design in `design/`; device findings in [docs/device-check.md](docs/device-check.md).
- **Current task:** T-001. Local branch `T-001` has steps 2, 3, 3d-1, 3d-2, 3e, 4a, 4a-2 (with 3d-4), 3e-2 (with 3d-3), 4b, 4c and 6b merged (gate GREEN without --reuse after each; last merge 99602d4). `T-001` is not merged into `main` and nothing is pushed: both need the owner's yes. T-003 got the manual checks T3-1 to T3-8.
- **In flight (branches cut from `T-001`; worktrees under `.claude/worktrees/`; background agents of the previous session may still be finishing, check the task file Log and `git log` first):**
  - `T-001--s3e2`: MERGED (99602d4) after planner fix. Leftovers R11 to R15 in the task Handoff ("Step 3e-2 review left"); R11 is for 6a. **6a is unblocked.** A planner was asked to write the Contracts for step 5 (check the task file); a builder for 6a was being started.
  - `T-001--s4b`: MERGED (2f3f5bc). Small leftovers (R8 to R11) in the task Handoff ("Step 4b review left").
  - `T-001--s4c`: MERGED (d8c6c93) after one bounce. Small leftovers (R9 to R13) in the task Handoff ("Step 4c review left"). `profiles/myetisalat/profile.json` has no `source` block yet (data gap, below).
  - Each step: builder DONE -> `verifier` (gate base `T-001`) -> fresh `reviewer` -> merge into `T-001` only when GREEN, `merge-ready` and branch SHA = `REVIEWED_SHA`, then `sh scripts/agent/gate.sh T-001` (no --reuse). Merge conflicts are only the task file's Log and Handoff lines: keep both sides. A bounced step goes back to its builder (SendMessage), max 2 rounds, then one rung up.
  - Next after those: 6a (after 3e-2; needs `stream`, `reason()` and `evidence_line(http_tags=)`, both merged or in 3e-2), then 6c and 6d (after 6a), 4d (waits for D1). Step 5 needs 3d, 3e, 4a, 4b. Small leftovers (3d-1 R1 to R3, 6b R1 to R5, 4a-2 R1 to R2) are listed in the task Handoff.
- **Step 5 is planned** (task file, section "Step 5", fd4fd9a): 5a follow-ups (6b R1 to R5, 4b R8 and R11, `AppFacts.last_update_time`), 5b event lists and Monkey script runner, 5c display stressors, 5d app, network and permission stressors, 5e input guard and boundary checks, 5f plan engine and run log, 5g one test burst by burst. Order: 5a, 5b, 5c, 5d in parallel (no shared files); then 5e and 5f in parallel; then 5g. No builder started yet. Lead to do: copy manual checks T5-1 to T5-6 from the task file into `tasks/T-003-*.md`; update `docs/schema.md` (stressor names follow `capabilities.STRESSORS`, new recipe keys, `events.ndjson` additions, `alsoActivities`; also the 6b `metrics` additions in the 3d/6b Handoff).
- **6a** builder (branch `T-001--s6a`, cut from `T-001` @ 614794a) was started at the end of the session: check the task Log and `git log T-001--s6a`; if DONE: `verifier`, fresh `reviewer`, merge (R11 of 3e-2 applies to it: `lines()` read on a daemon thread). 6c and 6d wait for 6a.
- **Waiting on people:** T-003 (emulator and a staging or mockup build).
- **Open decisions for the product owner:** D1 (Codesoul has no JSON for its query commands; blocks only step 4d; options in the task file, "Open"); MyEtisalat login and OTP/card screen names and a checkout path (data gap); spec section 11 (taps on a production backend; unknown backend; input mechanism). ADRs 0002 to 0005 are Proposed.

**Known facts**
- Template: agentic-template @ e826bb7 (2026-12-16). Its `guard-bash.sh` had a `case` parse error under macOS `sh` (reviewers, scouts and planners were refused every command); fixed and merged into `T-001` (3b50ee9), `--check` passes. Reviewers can run read-only commands again.
- Probe: `probe/device_check.py <serial> <out>`; `--restore <serial>` puts back a leftover journal (`~/.strata-probe-journal.json`). The phone must be unlocked.
- The MyEtisalat repo is read-only for Strata work (owner, 2026-12-16). Codesoul gets `target: Production` from a rules file kept in Strata, passed per call.
- No migrations in this project.
- Tests that already fail: [docs/known-failures.md](docs/known-failures.md).
