# Reviewing a change

The reviewer is the main quality guide in the loop: a fresh agent, never the one that wrote the code, ideally a stronger or different model. Review to make the change better and to teach, not to tick boxes.

## Read

- The task file: Goal, the chosen option and why, the Contract.
- The diff only: `git diff <base>...<branch>`. Open a whole file only when the diff is not enough.
- The gate receipt: tests run, failures, "Notes for the reviewer".

## Ask

1. Does it do what the Goal says, for every user group and language the product has?
2. Does it fix the cause, or hide a symptom (a retry, a sleep, a special case, a swallowed error)?
3. Is the chosen approach still the best one now that the code exists? Is there a clearly simpler correct design?
4. Would the tests fail if the behaviour broke? Were tests changed, and does the Log say why?
5. The rules in `AGENTS.md` under "What the business depends on", and no secrets. A change to `REAL_RUN_CMD` or to `scripts/agent/real-run.sh` without the product owner's yes is blocking: it changes what agents may start on the real target.
6. If steps were built in parallel: do both sides match the shared contract (request, response, errors, names)?
7. For each area in [quality.md](quality.md) the diff touches: is the default followed, or the reason written, and is there proof? Search for an existing copy of every table, constant and routine the diff adds.
8. Is the code clear ([code.md](code.md)), and did it leave touched code better?
9. What here has only ever run against fakes? Read the receipt's "Real run" section and report one `UNPROVEN:` line: the behaviour of this step a real run must still show, or that nothing here reaches the real target. It is not a finding and never bounces a step for a run that comes after the merge; it blocks only when the Contract says the run comes before the merge and no PASSED record is at or after the step's commit. A step marked `proof: tests` must change nothing the real target can show: if it does, that is a blocking finding. An expected value that rests on a hand-written fixture of an outside system is a guess, a `should` finding ([testing.md](testing.md)).

## Answer

Findings only, blocking first:
- `VERDICT: merge-ready | bounced | blocked` and `REVIEWED_SHA: <sha>`. A `blocked` verdict names the kind (see Escalation in `docs/autopilot.md`).
- Findings `R1`, `R2`, … each with `path:line`, why it matters and a direction to fix; mark each **blocking**, **should** or **nit**.
- Only a **blocking** finding bounces a step: wrong behaviour, a broken `AGENTS.md` rule, a safety or evidence risk, a security problem, possible data loss, a missed speed target ([what counts](quality.md#what-stops-a-step)), a missing test for behaviour the Contract names. With only should and nit findings the verdict is `merge-ready` and they are leftovers: the builder fixes them in the same run when a blocking finding sends the step back anyway, otherwise the lead collects them for one cleanup step.
- The first round reads the whole step. A later round is a delta review: only the diff since the last reviewed commit and the open findings, each marked FIXED or STILL OPEN. What did not change is not reviewed again.
- Small cleanups (leftovers, docs, renames; no new behaviour, no safety code) are built as one cleanup step, on one branch, that holds the batch: one review for it. The lead shows the product owner the list and builds it only on their yes, after the task has run on the real target: polishing code that has never run is the wrong order.

## Reviewing a whole task

Step reviews read diffs, so nobody reads the seams between steps. When the last step of a task has merged, before the task goes to a protected branch, one fresh reviewer reads what the task changed as a whole (`git diff <protected>...<task-branch> --stat`, then the files and what uses them) and looks for what no step review can see:
- the same table, constant or routine written twice, and copies that already differ;
- one module using another's private names; one concept spread over many files;
- control passed as text that another part parses back;
- code only tests call; a workaround a later step made needless;
- what the next feature of this kind would have to touch, and whether that is reasonable.

Depth follows size: under about 300 changed lines skip it; up to about 3,000, one reviewer; above that, one reviewer per area, three at most. The answer is a short ranked list, each item with `path:line`, what it will cost later, and its size. It bounces nothing: the product owner picks what is built.

When a kind of finding repeats across tasks, propose in the task Log the guide change that would have prevented it. Guides improve from reviews.
