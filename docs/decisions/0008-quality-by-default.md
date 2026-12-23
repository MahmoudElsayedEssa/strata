# 0008 Quality by default: one guide for five areas, three things that stop a step

Status: Accepted
Date: 2026-12-22

## Context

A project built with this setup passed its tests and every step review, and an audit still found private data in reports, failures read as empty answers, work that grew with every stored run, and routines copied and drifted apart. Nothing in the setup asked about growth or speed, and little about security and failures ([LESSONS.md](../LESSONS.md), lessons 28 to 30). The product owner wants this covered without having to ask.

## Decision

- **One guide,** [quality.md](../guides/quality.md), for design, growth, failures, security and speed. Planner, builder, reviewer and plain sessions use the same file; `AGENTS.md` sends every code change there. Only the areas a change touches count.
- **List first, then read.** For anything that runs or filters data, the list of ways it can end, or of what it must stop, is written before the code is read.
- **Three things more stop a step:** a security problem, possible data loss, a missed speed target. The rest is advice. The list stands in four files; `gate-selftest.sh` checks that all four hold the shared part of it.
- **The owner is asked once:** expected size, speed targets and private data are `<FILL: …>` lines in `AGENTS.md`. While one is empty, the planner proposes a value among the Intent's guesses.
- **Proof before prompt text:** `SCAN_CMD` and `SPEED_CMD` run in the gate when set; when not, the receipt says NOT RUN. The scan runs on every gate run, also for a tree whose tests are remembered, and its output stays out of the receipt. Tests count work at N and 10N, not seconds.
- **Smaller sessions:** the size warning comes at 150k tokens per call, and any session hands over at 200k. The refusal to start a build stays at 250k. In Strata the warning stays at 200k and nothing is refused (owner, 2026-12-17).

## Evidence

One run per case, so a direction and not a measurement. The guide's author knew the defects; the reviewers were not told of them. No version found all four: the final one never ran on the growth and design steps.

| Step (known defect) | Old reviewer | First version | Final version ("list first") |
|---|---|---|---|
| 3c (security: private data not masked) | missed; related leaks as `should` | missed; related leaks blocked | named, blocking |
| 7j (failures: a closed terminal or `kill` ends the run) | missed | missed | named, `should` |
| 7e (growth: every finding against every run) | missed | named, `should` | **not run** |
| 7r (design: a second copy of restore) | named, nit | named, `should` | **not run** |
| 7v (picked as having no known defect) | passed | passed | bounced, for a real gap the other two listed as `should` |

- **The final text was written because of two of these misses.** "List first" was added after the first version missed 3c and 7j, and was then tried on those same two steps. That shows it can work there, not that it finds defects it was not written around.
- **The final version also lost something.** In 7j the first version blocked on a real bug (`wait latest` looks up the newest run on every poll, so it can switch runs). The final version did not name it. One review does not find everything, and two runs differ.
- A defect listed as `should` would not have stopped its step by itself.
- Cost: the five reviews cost $3.74 with the old version and $3.83 with the first. The three steps the final version ran on cost $1.68, against $1.71 with the old one.
- The files the reviewers followed (`quality.md`, `review.md`, `reviewer.md`) are as in the final trial; later review fixes changed the gate, `AGENTS.md`, `autopilot.md`, the builder and the verifier.
- A small page built from a one-line request: the old setup already gave paging, indexes and the check for another shop's data. The new one added a test that work does not grow, a stated size and speed target, and the risks in the Contract. The code was nearly the same. One step through the pipeline cost $0.87 instead of $0.81, and 217 s of agent time instead of 169 s. This ran on the first version.
- Not tried: the final version on 7e and 7r, or on any defect the guide was not written around; a real `SCAN_CMD` or `SPEED_CMD`, a missed speed target, and the smaller sessions.

## Alternatives considered

- **A hook or a gate that blocks on quality:** agents work around it (lesson 1). Rejected.
- **A separate security or speed reviewer:** one more agent on every step, and reviews already cost more than builds. Rejected.
- **Blocking on every quality finding:** more rounds for advice. Rejected.
