# T-NNN <Title>
Status: todo | Owner: <who works on it now> | Branch: <task-branch> | LastUpdated: YYYY-MM-DD | Next: <who does what>

## Goal (1 line)
<what "done" means for the user>

## Intent
- Asked (the product owner's words, copied, not reworded): "<...>"
- Done looks like: <what they will see or be able to do; one line each>
- Guesses: <each as a question with the answer picked, or none>
- Confirmed by the product owner: <YYYY-MM-DD | not yet | not needed (on the board before this rule)>

## Definition of Done
- [ ] <measurable outcome>

## Contract
The tests that define done. Write them first; they must fail for the right reason before building starts. Every "Done looks like" line has a test, or a named manual check.
- `path/to/<Name>Test` — <what it proves>

Steps built in parallel share one written contract here, complete before either starts: request body, response body, error body and codes, flags and capability names. A change goes here first, then both sides follow it.

## Constraints
<the rules from AGENTS.md that apply, plus task-specific limits>

## Out of scope
<what not to build>

## Current Step (ONE sentence)
<the next exact action>

## Plan (max 7)
- [ ] 1) <step> — files: `…` — gate: `sh scripts/agent/gate.sh <base>` — migration: <none | version reserved by the lead> — ready: <now | after step N | waiting on <person> (release only?)>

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
