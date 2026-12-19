# 0005 Tag ids and Codesoul are optional knowledge sources

Status: Proposed
Date: 2026-12-16

## Context
Strata can only confirm a screen inside a single activity, avoid dangerous buttons, or point a finding at code if it knows something about the app beyond its package name. Two sources exist for MyEtisalat: the app's own ids (99 Compose Home elements tagged with `testTagsAsResourceId`, about 11,600 XML `android:id`s), and Codesoul, the owner's code-knowledge tool, which answers screen, deeplink, flag, string and endpoint questions about the app repo. Strata must stay generic and light (ADR 0002, NFR-1, NFR-10).

## Decision
- Ids and texts become **markers** for confirming screens and **blocked elements** for the tap shield, read from UI dumps at burst boundaries.
- A **profile builder** turns what is known about the app's code into its profile, which a person reviews. Codesoul is its first source when installed; reading the source files with the profile's patterns is the fallback.
- Strata calls Codesoul as a separate command and reads its answers; it never imports it, ships it or needs it to run.
- Findings may carry code context from Codesoul (source line, recent authors, changed since the last build).

## Consequences
- Every Codesoul-backed feature has a no-Codesoul path with less detail; tests cover both.
- Codesoul answers depend on its rules naming the right branch (`Production` for MyEtisalat); `doctor` checks it.
- The tap shield costs a UI dump (about a second) every few bursts, so it is a recipe setting, not always on.
- Production may tap only behind a second per-run opt-in (T-004, owner, 2026-12-19); the shield lowers risk, it never makes taps safe.

## Alternatives considered
- **Make Codesoul required**: richer by default, but breaks "generic and light" and ties Strata to one repo layout.
- **Copy Codesoul's extractors into Strata**: duplicated logic that drifts.
- **Fastbot's widget block list only (P2)**: still planned as an input, but it cannot use the app's own tags or Arabic texts from a profile.
