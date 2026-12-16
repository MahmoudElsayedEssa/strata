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
- Only a **blocking** finding bounces a step: wrong behaviour, a broken `AGENTS.md` rule, a safety or evidence risk, a missing test for behaviour the Contract names. With only should and nit findings the verdict is `merge-ready` and they are leftovers: the builder fixes them in the same run when a blocking finding sends the step back anyway, otherwise the lead collects them for one cleanup step.
- The first round reads the whole step. A later round is a delta review: only the diff since the last reviewed commit and the open findings, each marked FIXED or STILL OPEN. What did not change is not reviewed again.
- Small cleanups (leftovers, docs, renames; no new behaviour, no safety code) are built as one cleanup step, on one branch, that holds the batch: one review for it.

When a kind of finding repeats across tasks, propose in the task Log the guide change that would have prevented it. Guides improve from reviews.
