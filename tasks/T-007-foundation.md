# T-007 Foundation: fix what the audit found
Status: contract | Owner: lead | Branch: `T-007` (from `main` at cdafd40) | LastUpdated: 2026-12-21 | Next: the planner writes the Contracts of steps 1 and 2; then a Sonnet lead builds them

## Goal (1 line)
Strata's safety gaps are closed, every table and routine exists once, and the slow paths are fast, so the next feature is easy to add and safe to run on a phone.

## Intent
- Asked (the product owner's words, copied, not reworded):
  - "I want you to think of this project as its technical owner. Your responsibility is to make this software exceptionally well-engineered and establish the best possible foundation for its future."
  - "Critically evaluate the entire codebase, architecture, and engineering decisions. Don't assume that what already exists is good enough."
  - "Pay special attention to performance. Find bottlenecks, eliminate unnecessary overhead, and optimize every critical path. Aim for dramatic performance improvements, even 100x where realistically achievable, without sacrificing correctness or maintainability."
  - "Remove dead code, unused abstractions, unnecessary layers, redundant implementations"
  - "Don't overengineer, introduce complexity without a reason, or settle for temporary fixes."
  - "i want to know why the app build weak does our agentic setup is the issue or what? leaks in instractions? requirements? or chossing wrong models?"
- Done looks like:
  - DL1: The audit is written with ranked findings and the answer to "why weak" (done: `docs/audit-2026-12-21.md`).
  - DL2: No tap can land on a confirm dialog that shows a money or account word; a lost `adb` connection is an error, never an empty answer; a run stopped by a closed terminal still restores the device and writes its report; redaction covers emails, UAE numbers, cards and one-time codes; kept trees are valid XML. (steps 1, 2)
  - DL3: Restore, the replay command, the stressor table, the finding kinds, the safe file write and the result of a test each exist once; control between the observer and the burst loop is a value, not a sentence. (steps 3, 4)
  - DL4: `strata history --findings` and the page answer in under 0.1 s at 1,000 runs; a command starts in about 0.1 s; the test suite runs in about 20 s. Each with before and after numbers. (step 5)
  - DL5: A small real run on the Xiaomi (2 screens x 100 events, owner's yes) shows the per-step and per-burst time before and after the device-side changes. (step 6)
  - DL6: The process rules that let this happen are changed. (step 7)
- Guesses: none open; the audit base, audit-first and scope were confirmed.
- Confirmed by the product owner: 2026-12-21 ("Yes, go ahead") for the audit. The fix steps below wait for their word.

## Definition of Done
- [ ] Every DL above has its tests, or its named manual check, written in the Contract before building.
- [ ] Gate GREEN on `T-007` after each merge; steps 1 and 2 get a hard review (they decide where input goes and whether the device is put back).
- [ ] Standard library only; no change to the app under test; every device change through the journal.
- [ ] A real run on the Xiaomi before the merge into `main` (owner's yes for the run and for the merge).
- [ ] The task closes with "you asked, you got, not done".

## Contract
Not written. The planner writes it per step once the owner names the steps (findings and file:line evidence are in the audit, sections 1 to 3).

## Constraints
Standard library only, tests included. Python 3.9+, three operating systems. Measuring is read at burst boundaries, never polled. Safety parts (backend detection, journal, observer, replay) change only with a hard review. Phone runs, merging into `main`, pushing and recursive deletes need the owner's yes. Step 6 D1 changes how the journal verifies the dump and script files: the owner's yes before it is planned.

## Out of scope
New features. A rewrite. Async. The persistent Monkey (audit D5) beyond a spike. The MyEtisalat app. Windows-only checks nobody can run here.

## Current Step (ONE sentence)
The planner writes the Contracts of steps 1 and 2 (owner's yes 2026-12-21); steps 3 to 7 wait for the owner's word.

## Plan (max 7)
- [ ] 1) Tap safety: confirm dialogs, skip-list coverage (audit S1, S7) — files: `strata/elements.py`, `strata/bursts.py`, `tests/test_elements.py`, `tests/test_bursts.py` — gate: `sh scripts/agent/gate.sh T-007` — migration: none — ready: now; planner, hard review.
- [ ] 2) Device and data safety: `adb` failure is an error (S2), SIGTERM/SIGHUP and the second Ctrl-C (S3), redaction gaps and valid XML (S4, S5, S6), quoted and checked activity names (S8), lock by device id (S9) — files: `strata/adb.py`, `strata/journal.py`, `strata/control.py`, `strata/engine.py`, `strata/redact.py`, `strata/evidence.py`, `strata/screens.py`, `strata/profile.py`, `strata/lock.py` and their tests — ready: with step 1 (no shared file); planner, hard review. May be split in two by the planner.
- [ ] 3) One of each, small: one restore (A2), one replay command (A4), one stressor table and one kinds table sent to the page (A3), one writer, reader and ids module, public shared names, dead code out (A6) — ready: after step 2.
- [ ] 4) One of each, core: the `Cut` value and the written hook list (A1), one result type (A5), a public status read on the observer for the tests (A8) — ready: after step 3; hard review (observer). Then, only if the owner wants it now: aiming and following out of the burst object (A7).
- [ ] 5) Host speed: P1 to P6 with before and after numbers — ready: after step 3 (touches `history.py`, `runfolder.py`, `redact.py`, `cli.py`).
- [ ] 6) Device speed: D2, D3, D4, then D1 with the owner's yes; a small Xiaomi run before and after — ready: after step 4; needs the phone.
- [ ] 7) Process: the eight changes in audit section 4 written into `AGENTS.md`, `docs/autopilot.md`, the guides and the agent files — ready: now (no code); the owner's yes per rule, since these are the owner's rules.

## Blockers
- 2026-12-21 `needs-decision` — steps 3 to 7: which start, and when — product owner — since 2026-12-21. Steps 1 and 2 are not blocked.

## Progress Log (append-only)
- 2026-12-21 Audit (lead (Fable 5.2), with 5 read-only auditors: 3 Opus, 1 Sonnet for dead code, 1 Opus for the build record): written to `docs/audit-2026-12-21.md`. Reproduced by the lead: S1 (dialog `OK` offered), S4 (4 of 5 samples not redacted), S6 (5 kept trees invalid XML, run 2026-12-19_19-49-06), P1 (5.2 s at 1,000 runs), the full suite (1,952 tests, 30 s, OK on `T-006` at bb3598e). No gate run, no code changed, nothing on a device.

- 2026-12-21 Lead: the owner said yes to steps 1 and 2 through the planner. Correction: `T-006` is already on `main` (`git log main..T-006` is empty; `main` = `T-006` + cdafd40, and `origin/main` is at cdafd40), so no merge was needed; `STATE.md` is stale on both points (it says T-006 is on a branch and nothing is pushed). Branch `T-007` created from `main`.

## Handoff (READ FIRST if resuming)
- Current Step: Contracts for steps 1 and 2 (planner), then build them (Sonnet lead).
- What's done: the audit; this task file; nothing built.
- What's unfinished (exact): every step of the Plan.
- What was tried and failed: nothing.
- Scratch (may be gone after a reboot): `/private/tmp/claude-502/s/576128966460/scratchpad/` holds `h2.py` (S1 and S4), `xmlcheck.py` (S6), `perf/bench_readers.py` (P1, P3) and the auditors' prototypes for P1 and P4.
- The main checkout holds uncommitted copies of this file, the audit and the README row (for the owner to read); they are committed on `T-007`. Before merging `T-007` into `main`, remove the untracked copies there or git refuses the merge.
- Next command: `sh scripts/agent/board.sh`
