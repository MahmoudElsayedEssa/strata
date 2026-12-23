# T-NNN <Title>
Status: todo | Owner: <who works on it now> | Branch: <task-branch> | LastUpdated: YYYY-MM-DD | Next: <who does what>

## Goal (1 line)
<what "done" means for the user>

## Intent
- Asked (the product owner's words, copied, not reworded): "<...>"
- Done looks like: <what they will see or be able to do; one line each>
- Guesses: <each as a question with the answer picked, or none; also size, speed target and private data when `AGENTS.md` does not say>
- Riskiest guess about the real target: <what the design assumes about the device, server or outside system without having seen it, and the run that will show it; or: none, and why>
- Confirmed by the product owner: <YYYY-MM-DD | not yet | not needed (on the board before this rule)>

## Definition of Done
- [ ] <measurable outcome>
- [ ] Ran on the real target after the last step that changed behaviour: <what was run, what it showed> (the receipt's Real run line). Or the product owner accepted the gap: "<their words>", <date>.

## Contract
The tests that define done. Write them first; they must fail for the right reason before building starts. Every "Done looks like" line has a test, or a named manual check. Tests prove the Contract; a line the real target must show also names the real run that shows it. Test data that stands for an outside system is marked recorded (from the real thing) or written (by hand: a guess).
- `path/to/<Name>Test` — <what it proves>

Quality (`docs/guides/quality.md`), only the areas this touches:
- <design | growth | failures | security | speed>: <the risk> — <what the builder does> — <the test>

Steps built in parallel share one written contract here, complete before either starts: request body, response body, error body and codes, flags and capability names. A change goes here first, then both sides follow it.

## Constraints
<the rules from AGENTS.md that apply, plus task-specific limits>
- Unproven limit: <3 | 1 when a step touches safety code, money or deletion or rests on an unchecked guess about an outside system>: merged steps marked `proof: real run` (no mark counts as that) that may wait for their run on the real target (`docs/guides/planning.md`).

## Out of scope
<what not to build>

## Current Step (ONE sentence)
<the next exact action>

## Plan (max 7)
Step 1 is the thinnest slice that runs end to end on the real target, unless the task changes nothing the target can show.
- [ ] 1) <step> — files: `…` — gate: `sh scripts/agent/gate.sh <base>` — migration: <none | version reserved by the lead> — proof: <tests | real run> — ready: <now | after step N | waiting on <person>>

## Blockers
- none (or: YYYY-MM-DD `<kind>` — what — owner — since)

## Progress Log (append-only)
- YYYY-MM-DD Step N (<role> (<model>), ~<tool calls> calls): <result>. Receipt: `build/agent-receipt.md` @ <sha>.

## Handoff (READ FIRST if resuming)
- Current Step: <same as above>
- What's done: <3 bullets>
- What's unfinished (exact): `file::symbol` — what remains
- What was tried and failed: <so the next agent does not repeat it>
- Next command: `<single command>`
