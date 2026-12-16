# Reviewing a change

The reviewer is the main quality guide in the loop: a fresh agent, never the one that wrote the code, ideally a stronger or different model. Review to make the change better and to teach, not to tick boxes.

## Read

- The task file: Goal, the chosen option and why, the Contract.
- The diff only: `git diff <base>...<branch>`. Open a whole file only when the diff is not enough.
- The gate receipt: tests run, failures, "Notes for the reviewer".

## Ask

1. Does it do what the Goal says, for every tenant and language the product has?
2. Does it fix the cause, or hide a symptom (a retry, a sleep, a special case, a swallowed error)?
3. Is the chosen approach still the best one now that the code exists? Is there a clearly simpler correct design?
4. Would the tests fail if the behaviour broke? Were tests changed, and does the Log say why?
5. The rules in `AGENTS.md` under "What the business depends on", and no secrets.
6. If steps were built in parallel: do both sides match the shared contract (request, response, errors, names)?
7. Is the code clear ([code.md](code.md)), and did it leave touched code better?

## Answer

Findings only, blocking first:
- `VERDICT: merge-ready | bounced | blocked` and `REVIEWED_SHA: <sha>`. A `blocked` verdict names the kind (see Escalation in `docs/autopilot.md`).
- Findings `R1`, `R2`, … each with `path:line`, why it matters and a direction to fix; mark each **blocking**, **should** or **nit**.
- On a second round, check every earlier finding first.

When a kind of finding repeats across tasks, propose in the task Log the guide change that would have prevented it. Guides improve from reviews.
