# Tasks

One file per task: `T-NNN-short-name.md`, from [TEMPLATE.md](TEMPLATE.md). The file is the brief, the Contract, the log and the handoff, so any agent can continue it cold. Done tasks stay as the record.

Status: `todo` → `contract` (lead writes the Contract) → `building` → `review` → `done`; or `waiting-human` (names who; also set until the product owner confirms the task's Intent), `blocked` (names the kind and owner).

| Task | What | Status | Next |
|---|---|---|---|
| T-001 ([T-001-strata-p1.md](T-001-strata-p1.md)) | Strata first release (P1) | building | Steps 2 and 3 merged into branch `T-001`; next 3d (review follow-ups), then 4 and 6 |
| T-002 ([T-002-ui-design.md](T-002-ui-design.md)) | UI and UX design | done | — |
| T-003 ([T-003-device-check-round-2.md](T-003-device-check-round-2.md)) | Device check, round 2 | waiting-human | Emulator and a staging or mockup build |
| T-004 ([T-004-taps-on-production.md](T-004-taps-on-production.md)) | Taps on a production backend (second per-run opt-in) | building | Step 1 (lead), then 2a |
| T-007 ([T-007-foundation.md](T-007-foundation.md)) | Foundation: fix what the 2026-12-21 audit found | contract | The planner writes the Contracts of steps 1 and 2 |

`sh scripts/agent/board.sh` lists every task file with its status and days since it changed; keep this table in step with it.
