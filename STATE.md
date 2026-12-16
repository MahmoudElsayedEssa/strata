# State

Where agent work stands. The lead updates this at the end of each session so a fresh session (Claude Code, Codex or Gemini) can continue from here. Keep it under 30 lines. Board: [tasks/README.md](tasks/README.md). Process: [docs/autopilot.md](docs/autopilot.md).

- **Updated:** 2026-12-16 (evening) by Claude Code (Sonnet 5.5), lead (autopilot).
- **Phase:** building P1, test-first. Spec closed for P1 ([docs/spec.md](docs/spec.md) draft 5); design in `design/`; device findings in [docs/device-check.md](docs/device-check.md).
- **Current task:** T-001. Local branch `T-001` has merged (each gated GREEN without --reuse): steps 2, 3, 3d, 3e, 4a to 4c, 6a, 6b, 6c, 6c-2 and from step 5: 5a, 5a-2, 5b, 5c, 5c-2, 5d, 5e, 5f, 5h. `T-001` is not merged into `main` and nothing is pushed: both need the owner's yes.
- **In flight (branches cut from `T-001`; worktrees `.claude/worktrees/`; check the task Log and `git log` first):**
  - 5g (`T-001--s5g` @ 0f60cc1): gated GREEN, in review (tests were written after the code: reviewer told to read them critically).
  - 6d (`T-001--s6d`): failed review 3 times (path redaction in `http.py`); planner round 4 Contract written, builder on round 4. Merge by hand (task file only).
  - Next after those: step 7 (faces: CLI, event stream, reports, web; needs 5 and 6; the planner may split the web page), 4d (waits for D1). Small leftovers are listed in the task Handoff bullet "Step 5 review leftovers" (items a to p): worth one cleanup step before or with step 7.
  - Each step: builder DONE -> `verifier` (gate base `T-001`) -> fresh `reviewer` -> merge into `T-001` only when GREEN, `merge-ready` and SHA = `REVIEWED_SHA`, then `sh scripts/agent/gate.sh T-001` (no --reuse). Merge conflicts are only the task file's Log and Handoff lines: keep both sides (helper in the lead's scratchpad: drop marker lines, keep one Handoff header; never `sed -i -e` on macOS). A step that failed review twice goes to the planner for a Contract, then a builder.
- **Lead to do:** add `loops`, `timed`, `endpoints`, `endpointsNote` to the `metrics.http` line of docs/schema.md after 6d merges (round 3 added no new keys beyond those). T-003 checks T5-1 to T5-6 are copied; also add: Android `date '+%N'` (API 26 and 37), `cmd notification set_dnd` on API 26/27, `pm set-permission-flags` on API 26 to 28.
- **Waiting on people:** T-003 (emulator and a staging or mockup build).
- **Open decisions for the product owner:** D1 (Codesoul has no JSON for its query commands; blocks only step 4d; options in the task file, "Open"); MyEtisalat login and OTP/card screen names and a checkout path (data gap); spec section 11 (taps on a production backend; unknown backend; input mechanism). ADRs 0002 to 0005 are Proposed.

**Known facts**
- Template: agentic-template @ e826bb7 (2026-12-16). Its `guard-bash.sh` had a `case` parse error under macOS `sh` (reviewers, scouts and planners were refused every command); fixed and merged into `T-001` (3b50ee9), `--check` passes. Reviewers can run read-only commands again.
- Probe: `probe/device_check.py <serial> <out>`; `--restore <serial>` puts back a leftover journal (`~/.strata-probe-journal.json`). The phone must be unlocked.
- The MyEtisalat repo is read-only for Strata work (owner, 2026-12-16). Codesoul gets `target: Production` from a rules file kept in Strata, passed per call.
- No migrations in this project.
- Tests that already fail: [docs/known-failures.md](docs/known-failures.md).
