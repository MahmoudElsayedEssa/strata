# T-002 UI and UX design
Status: done | Owner: none | Branch: main | LastUpdated: 2026-12-16 | Next: none; the web page is built in T-001 step 7 from this design

## Goal (1 line)
Strata's whole UI and UX are designed and agreed before any UI code: journeys and states, a design system, and a playable prototype whose sample data becomes the engine's test data.

## Intent
- Asked (the product owner's words, copied, not reworded):
  - "good, i want to work with TDD"
  - "and also lets design the design. system of the web and all the UI/UX first"
  - "Own neutral identity"
  - "Looks good, continue"
  - "Looks good" (on the prototype)
- Done looks like:
  - Every journey and state of the web page is mapped (docs/ux.md).
  - A design system with its own neutral identity: tokens for light and dark, state colours with shapes and words, components with previews and guidelines.
  - A playable prototype of every place, with realistic fake runs, that the owner can click through.
  - The result and event formats in the spec are updated from what the prototype needed.
- Guesses: design first, build last (the web page is still built after the engine and command line, spec section 10); no web fonts so reports open offline; light is the first theme.
- Confirmed by the product owner: 2026-12-16

## Definition of Done
- [x] docs/ux.md covers every place, journey and state, and the owner agrees.
- [x] The design system is published, passes contrast in both themes (`python3 design/tools/palette.py`), and the owner agrees with its look.
- [x] The prototype covers Device, New run, Live, Runs (report) and Findings, including the production, unknown, interrupted and not-restored states.
- [x] The prototype's sample data is saved as JSON fixtures, and spec FR-R6 names the schema they follow.

## Contract
Design work: checked by the owner's review, not by tests. Its fixtures become test inputs for T-001.

## Constraints
- Plain CSS and JavaScript, no framework, no web fonts (NFR-1).
- Neutral identity, not e& branding (owner, 2026-12-16).
- Every state shown with a shape and a word, never colour alone.

## Out of scope
- Building the real web page (T-001 step 7).

## Current Step (ONE sentence)
None: done.

## Plan (max 7)
- [x] 1) UX map — files: `docs/ux.md`
- [x] 2) Design system — files: `design/system/project/`, `design/tools/` — published as an artifact (link in STATE.md)
- [x] 3) Playable prototype of every place with fake runs — files: `design/prototype/` — published (link in STATE.md)
- [x] 4) Fixtures and schema — files: `design/prototype/fixtures/`, `design/prototype/make_fixtures.py`, `docs/schema.md`

## Blockers
- none

## Progress Log (append-only)
- 2026-12-16 Steps 1-2 (lead (Opus)): UX map written; design system built (30 colour tokens in two themes, 8 type styles, 20 components with previews and guidelines, cover); contrast checked by script, 0 failures; rendered in both themes and two visual faults fixed (nav wrap, hazard callout stripe); published.

- 2026-12-16 Steps 3-4 (lead (Opus)): owner approved the look ("Looks good, continue"). Prototype built as plain HTML on the design system CSS (not the canvas type, because the real web page will be plain HTML), with 5 switchable device situations, 4 sample runs and a simulated live run; checked in the browser at 1400px and 420px in light and dark; three faults fixed (wrong run id for the live situation, top bar and header disagreeing on the test number, default list margin). Sample data generated from the real DeeplinkRegistry.kt (315 unique screens, not 327); schema draft written to docs/schema.md.
- 2026-12-16 Done: owner approved the prototype ("Looks good").

## Handoff (READ FIRST if resuming)
- Current Step: owner reviews the design system.
- What's done: docs/ux.md; design/system/project (source of the published system); design/tools/palette.py (tokens and contrast), gallery.py (local preview of every component in both themes).
- What's unfinished (exact): the owner's review of the prototype; per-test manifest and event-list shapes wait for the device check.
- What was tried and failed: publishing straight from the repo folder is refused (not shared with the session); publish from a copy in the scratchpad.
- Next command: `python3 design/tools/gallery.py <out.html>` to preview locally.
