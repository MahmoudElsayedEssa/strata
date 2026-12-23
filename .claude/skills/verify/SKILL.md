---
name: verify
description: Prove a change before calling it done - run scripts/agent/gate.sh against a base branch, read the receipt, and check it backs every claim. Arguments - "<base-branch>". Use before saying done, fixed or passing, and before review or merge.
---

1. `sh scripts/agent/gate.sh <base-branch> --reuse` (the base you were given; never a guess). `--reuse` returns at once when `build/agent-receipt.md` is GREEN for this same committed tree and base commit; otherwise it runs the gate.
2. Note `git rev-parse HEAD`. Read `build/agent-receipt.md`: RESULT, test counts, NEW FAILURE and FLAKY lines, notes for the reviewer.
3. Check the receipt's `tree:` stamp equals `sh scripts/agent/tree-hash.sh`; if not, files changed after the gate: run it again without `--reuse`.
4. Every claim you make (done, fixed, passing, N tests) must be backed by a line in the receipt. Quote it.
5. If the receipt ran no tests for a change that touches code, say so; that is not proof.
6. GREEN means the tests pass. Say working, fixed or proven for behaviour the real target must show only when the receipt's "Real run" line is PASSED at or after this change; otherwise say "tests pass, not run for real" and what a real run must show.
