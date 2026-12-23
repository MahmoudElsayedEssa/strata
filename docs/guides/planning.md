# Planning a task or a fix

A good plan is most of a good change. Plan in the task file before writing code, so the next agent, the reviewer and the product owner can see the thinking.

## Understand first

- **For a bug, find the cause, not the place it shows.** Reproduce it with a failing test, then trace it: the file's history, who changed it, the commit that broke it. Write the cause in the plan with evidence (`path:line`, a commit, a log line). A fix without a known cause usually moves the bug.
- **For a feature, find what already exists:** the routes, screens, jobs and rules around the area.
- **Check other sessions' work** before calling something missing: `STATE.md`, the task board, `docs/decisions/`, `git log --all --since="7 days ago"`.

## Compare options

Write two or three real approaches, a few lines each: what changes, what it costs, what could go wrong, how it fits the rules in `AGENTS.md`. Choose and say why. Prefer the approach that fixes the cause, fits how the code is meant to work, keeps the isolation and safety rules, and stays easy to change. That is rarely the smallest diff, and never something built "for later". If two are close, take the simpler.

## Order the steps

- **Prove the riskiest guess on the real target first.** The first step is the thinnest slice that runs end to end where the product really runs (a walking skeleton): one input, one path, one result you can see. Everything after it is built on something that has run. A task that changes nothing the real target can show (pure logic, docs) says so and skips it.
- **A guess about an outside system is not a fact.** How a device, an API, a browser or another team's service behaves is checked by a real run or a recording before a design rests on it. Write the guess and its check in the task's Intent. Showing that a mechanism exists (the command answers) does not show the outcome (the product does the right thing with it).
- **Work may run ahead of the real check, but only so far.** Mark each step `proof: tests` (it changes nothing the real target can show) or `proof: real run`; a step with no mark counts as `real run`. The unproven limit is 3: at most 3 merged `real run` steps may wait for their run. It is 1 for a task with any step that touches safety code, money or deletion, or that rests on an unchecked guess about an outside system; such a step runs for real before anything is built on it. No other values. No later `real run` step is ready until step 1 (the walking skeleton) has PASSED on the real target; `proof: tests` steps may go on. Past the limit the build waits for the run, also when the run waits on a person. A step is proven when a PASSED record's commit contains its merge and no later run on that branch failed (`scripts/agent/real-run.sh --status`).
- Mark only the step that truly needs a person as `waiting-human`, never the whole task; steps marked `proof: tests` go on.
- **A question that decides whether the product owner can use the result at all** (their only environment, their only device, the one flow they need) is not a guess to pick: ask it before planning.
- Steps built in parallel get one shared contract before either starts: request, response, error body and codes, flag and capability names. Missing one field is how two correct halves fail to meet.

## Define done as tests and a real run

Tests prove the code does what the Contract says. A real run proves the product works. Neither stands in for the other: for each "Done looks like" line the real target must show, name the real run that shows it.

List the behaviours that prove the task is done as test names in the Contract, before building. Write those tests first and watch them fail for the right reason (a wrong result, not a compile error). If building shows a test expected the wrong thing, change it and say why in the Log. See [testing.md](testing.md).

## Write it down

In the task file: Goal, Options, Choice and why, Contract, Files, Risks, Out of scope. A decision that outlives the task becomes an ADR in `docs/decisions/`.
