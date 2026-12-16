# T-003 Device check, round 2
Status: waiting-human | Owner: product owner (emulator and build) | Branch: main | LastUpdated: 2026-12-16 | Next: an emulator and a staging or mockup debug build

## Goal (1 line)
Settle the spec section 9 items round 1 could not: 7 (other variants' backend class), 8 (a real LeakCanary line), 20 (a FLAG_SECURE screen), 21 (emulator snapshot), 22 (journal copy after a reboot), 23 (Compose tags in UI dumps), 24 (Codesoul answers as JSON).

## Intent
- Asked: "we want. to close the specs and the expolration to start developing in Strata" (round 2 does not block building).
- Confirmed by the product owner: 2026-12-16

## Contract
Run `probe/device_check.py` on an emulator and with a staging or mockup build; update docs/device-check.md and spec section 9.

## Blockers
- 2026-12-16 `needs-person` — emulator (none on this Mac) and a staging or mockup debug build; a reboot OK for item 22 — product owner — since 2026-12-16
