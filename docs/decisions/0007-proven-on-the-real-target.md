# 0007 Proven means it ran on the real target; the lead runs on the mid tier

Status: Accepted
Date: 2026-12-21

## Context

Under 0001, done meant a green gate, and the gate runs tests. A project built a device tool for three days this way: 88 steps, every test green, most device output written by hand. Its first run on the real device failed in ways no test or review had seen ([LESSONS.md](../LESSONS.md), lessons 24 to 27). The setup had no word for the real thing a product runs against, no place to record a run on it, and two rules ("a person blocks a release, not a build", "never stop while a step can run") that told the lead to keep building while that run waited. Reviews read one step's diff, so nobody read the whole. 0001 also says the lead is on the top tier; since lesson 21 it runs on the mid tier and the planner designs.

## Decision

- **Two words, never mixed.** "Tests pass" is what the gate shows. "Proven" is what a run on the real target shows. Each project names that target (`REAL_TARGET`) and, when it has one, a small safe run agents may start themselves (`REAL_RUN_CMD`).
- **Shown, not enforced.** `real-run.sh` records the last real run for the clone; every gate receipt prints it with what changed since. It never changes GREEN or RED. The stop is the product owner's yes at the protected branch, now given with that line and the open Definition of Done boxes in front of them.
- **Early, and bounded.** A task starts with the thinnest slice that runs on the real target. At most 3 merged steps that the target must show may wait for their run; the planner sets fewer by risk. Past the limit the build waits.
- **Recorded or written.** Test data for an outside system is marked as one or the other; a written one is a guess.
- **One whole-task review** when the last step has merged, depth by size, as a ranked list the product owner picks from. Cleanup lists are built only on their yes, after a real run.
- **Blanks are marked.** Every line a project must write is `<FILL: …>`; `setup.sh --check` lists what is left and each session start warns.
- **The lead runs on the mid tier and never designs** (this replaces the "Opus lead" line of 0001; the rest of 0001 stands).

## Consequences

- A project with no reachable real target cannot build far: it stops at the limit and asks. That is the intent.
- The owner becomes the bottleneck when every real run needs their yes; filling in `REAL_RUN_CMD` with a run that is safe by construction removes it.
- Nothing new blocks a build by itself, so nothing new invites a workaround (0001, "enforce safety, guide quality").
- The record lives in the clone, not in git: a fresh clone says "NOT PROVEN" until a run is made or recorded there. The durable record is the task's Progress Log.

## Alternatives considered

- **Make the gate RED without a real run:** agents would learn to record runs to get green, and a device or server that is down would stop all work. Rejected.
- **A real run after every step:** right for a server with a staging copy, far too slow and too dependent on a person for a device. The limit with a lower setting by risk covers both.
- **Trust more tests and stronger models:** the misses passed the strongest model; what was missing was contact with the real thing. Rejected.
