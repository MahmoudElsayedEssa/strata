# Autopilot: lead, builders, gate, review

How agent work runs here. One lead (on the mid tier) routes work to the cheapest agent that does it well, has the contract written before anyone builds, merges only what a fresh reviewer passed on a green gate, and calls nothing proven that has not run on the real target. Start it with `/autopilot`. Why each rule exists: [LESSONS.md](LESSONS.md).

## Roles

| Role | Who | Model | Does | Never |
|---|---|---|---|---|
| Lead | the main session, started on the mid tier | Sonnet | Reads `STATE.md` and task files, sends planning to the `planner`, reserves migration versions, starts builders, merges reviewed steps into the task branch | Writes code for builder steps; writes Contracts or chooses designs itself; anything on the "never" list without a yes |
| `planner` | subagent | Opus | Plans a task or step into the task file: Intent, brief, Contract with the tests named, Definition of Done, reserved migration version; answers a `contract-wrong` or `needs-decision` block the task file covers; re-plans a step that failed twice | Writes code; runs tests |
| `scout` | subagent | Haiku | Read-only lookups with evidence | Edits, state-changing commands |
| `implementer` | `step-pipeline` workflow agent; own session for UI steps or steering; own worktree | Sonnet | One step: plans its details from the Contract, writes the tests and the code, runs only its own tests, commits on the step branch | Runs `gate.sh` or the whole suite; protected branches, secrets, servers, other tasks |
| `verifier` | subagent | Haiku | Runs `gate.sh` once per round, the only run of the suite in the pipeline (`--reuse` skips it when the receipt already proves the tree); reports the step's commit, `ALL GREEN` or `N FAILED`, every new failure and flaky test | Fixes anything; runs the gate twice in a round |
| `reviewer` | subagent, fresh | Opus | Reviews the step diff against the Intent too: `VERDICT`, `REVIEWED_SHA`, `INTENT`, `R#` findings; reads a whole task once, when its last step has merged | Reviews code it wrote; edits; runs tests |

## Routing: who does what

**The formula.** Cost = context sent per call x calls x model price. Most input comes from the prompt cache, but every call still pays for the whole context again: a session twice as long costs up to four times as much. A subagent never saves tokens; it starts cold and re-reads what it needs. It saves money in three cases only: a cheaper model does the bulk of the work, a big read stays out of a long context, or the work must not share a context (review). Anything else stays in the session that has it. Every session routes by this table, also when a request does not say how, and names the route in one line.

| Work | Goes to | Model | What comes back |
|---|---|---|---|
| A question, one file, a fix of a few tool calls | the session you are in, no subagent | that session's | the answer |
| Find code, who changed X, is commit Y on Z: any lookup needing several reads | `scout` | Haiku | the answer with `path:line` or SHA |
| Plan a task, choose between designs, a step that failed twice | `planner` subagent, or a short top-tier session with the product owner | Opus | an Intent and a Contract in the task file |
| Run the loop: pick steps, start the pipeline, merge, write the Log and the board | the lead, in a session started on the mid tier | Sonnet | merged steps and a current `STATE.md` |
| A step with a written Contract | `step-pipeline` workflow; a builder session only for UI steps or when the product owner wants to steer | Sonnet | outcome, SHA, failures, findings |
| Mechanical edits across many files | workflow agent or builder, low effort | Sonnet | diff + receipt |
| Run a step's gate | `verifier`, once per round and nobody else: `gate.sh <base> --reuse` skips the run only when the receipt already proves this committed tree at this base commit | Haiku | failures and flaky tests only + receipt path |
| Review a step, a commit range or someone's commits | a fresh `reviewer`, never the writer, never inside a long session; it runs nothing | Opus | verdict + findings |
| Run the product on its real target | the lead, `sh scripts/agent/real-run.sh`, when `REAL_RUN_CMD` is set; otherwise the product owner, and the lead records it | | the receipt's Real run line |
| Read a whole task when its last step has merged | one fresh `reviewer`, depth by size (`docs/guides/review.md`) | Opus | a ranked list for the product owner |
| Stuck one rung down | see Escalation | one rung up | the same output, from a stronger model |
| A new topic | a new session | what the work needs | |
| A second opinion or another vendor's build | Codex or Gemini CLI on the step branch, same `AGENTS.md` and gate | theirs | commit + receipt |

Each Progress Log line says who did the work and on which model; `python scripts/agent/usage.py` shows whether the routing saves tokens.

- **Hand off by file, not by conversation.** The Contract, the Handoff and the receipt carry the work between agents. Briefs are pointers: 10 lines or fewer (task file, step, base, branch, migration version, "report DONE/CHECKPOINT/BLOCKED").
- **Plan on the top tier, build on the mid tier, never both in one context.** The loop runs on the mid tier: `/autopilot` stops on another model unless the product owner says to go on, and planning goes to the `planner`. Building in a top-tier lead's context pays that price on a big context for every call.
- **Never switch model mid-session.** The prompt cache is per model, so a switch rewrites the whole context at the new model's price. Start a session on the model the work needs.
- **New topic, new session.** A new topic starts fresh. The `context-size` hook (`.claude/hooks/context-size.sh`) reports a context past 200k tokens per call; it never blocks. The autopilot lead hands over for size (owner, 2026-12-17; before that it never stopped, and three lead sessions averaged 421k tokens per call): after 10 merged steps in one session, or once the hook has reported, it finishes the merge it is on, starts no new step, updates `STATE.md` and the task Handoff, and stops with one line: continue with `/autopilot` in a new session. Steps still running keep running; the next lead picks them up from `STATE.md`.
- **Name the role, or the model.** A `general-purpose` subagent runs on the session's own model and grows as big as a session. Use the role from the table; when none fits, give a cheaper model and one bounded area.
- **The lead does not babysit.** Every agent or job that finishes wakes the lead, and every wake re-sends its whole context. Steps run through the workflow, one wake per step; no forks.

## The loop

```
 read STATE.md + task files
        │
 pick ready steps ─► planner writes Intent + Contract in the task file
        │
 builder per step (Sonnet, own worktree, branch <task>--s<n>)
        │
   CHECKPOINT ─► fresh builder from the Handoff (max 3 relays)
   BLOCKED    ─► route by kind (Escalation)
   DONE       ─► verifier: gate, once ─► reviewer (fresh)
                     │ red (max 3 fixes)         │ bounced (max 2 rounds)
                     └─► back to the builder ◄───┘
                                                 │ merge-ready, SHA == REVIEWED_SHA
                                                 │ == the verifier's SHA
                         merge into the task branch, gate there,
                         update task Log + STATE.md ─► back to the top
```

1. **Pick.** A step is ready when its dependencies are done and it is not `waiting-human`. Work may run ahead of the real check, but only so far: count the merged steps marked `proof: real run` that have not run on the real target since they merged; at the task's unproven limit (3, or 1 by risk) no further such step is ready, also when the run waits on a person; and none is ready until step 1 has PASSED on the real target ([planning.md](guides/planning.md), [Proof before DONE](#proof-before-done)). Steps marked `proof: tests` are not counted and may go on. At most 2 builders at once, and only with no file overlap.
2. **Intent and Contract first.** The planner writes both in the task file before any builder starts; the owner's yes on the Intent comes first ([Intent](#intent-build-what-was-asked)). The Contract has: test names, files, gate, reserved migration version. Steps built in parallel share one written contract covering request, response, error body and codes, and every flag or capability name. Half a contract makes two builders build two halves that do not meet.
3. **Build.** One `step-pipeline` run per step (a builder session only for UI steps or when the product owner wants to steer), in its own worktree, on `<task-branch>--s<n>` cut from the task branch.
4. **Check.** On `DONE`: the verifier runs the gate once and compares the receipt with the claims ([Who runs the tests](#who-runs-the-tests)). Only when all green does a fresh reviewer read `git diff <task-branch>...<step-branch>`. Only a blocking finding bounces a step (wrong behaviour, a broken rule of `AGENTS.md`, a safety or evidence risk, a security problem, possible data loss, a missed speed target, a missing test for behaviour the Contract names); the findings go back to the same builder, and the next round is a delta review: the diff since the last reviewed commit and every open `R#`, not the whole step again. Two rounds at most, in the workflow and by hand: a step still bounced goes to the planner for the exact fix, then through the workflow once more with `reviewedSha` and `findings` (one fix run, one delta review); if that bounces too, the step is `BLOCKED: needs-decision` for the lead. An outcome `review-inconsistent` (a merge-ready verdict that lists a blocking finding) is not merged: the lead reads the findings and treats the step as bounced. Never a third full review.
5. **Merge.** Only when the gate is green, the verdict is `merge-ready` and `git rev-parse <step-branch>` equals `REVIEWED_SHA` and the commit the verifier reported. The workflow checks all three, not the builder's own word. Merge into the task branch, run the gate there, update the Log and `STATE.md`.
6. **Never stop while a step can run.** A step past the unproven limit cannot: the real run comes first. Before stopping, list every step of every task on the board and why it cannot start. Stop only when each waits on a person or a running builder, or at a hand-over for size ("New topic, new session" under Routing); the final message names each person and what they owe.

**Where the lead runs.** Agent state, skills and guides live on `STATE_BRANCH`. The lead works in a checkout whose branch contains it (the SessionStart hook warns when it does not); otherwise it runs old rules and writes the board on the wrong branch.

## Escalation: when an agent is stuck

Every agent ends with one status line. A blocker always names its kind, so the lead routes it without re-reading the work:

`BLOCKED: <kind>: <one line>`, plus what was tried and the evidence.

| Kind | Means | Who takes it next |
|---|---|---|
| `needs-stronger-model` | Understood but beyond this agent: two different fixes failed, a design choice inside the step, a lookup Haiku cannot back with evidence | One rung up, once: Haiku → Sonnet, Sonnet → Opus, from the Handoff |
| `needs-decision` | Two valid paths and the Contract does not choose | The lead if the task file covers it; otherwise the product owner |
| `needs-person` | Only a person can act: an admin, a vendor, credentials, a yes | The person named; the step is `waiting-human`, other steps go on |
| `contract-wrong` | The Contract contradicts the code or itself | The lead fixes the Contract, then the step resumes |
| `environment` | Tooling, not code: build tool, disk, a test or a scan finding outside the step's diff | The lead fixes it and adds a line to `docs/guides/environment.md`; never worked around inside the step |

- **One rung, once.** Opus blocked on the same step goes to the product owner with both attempts summarised.
- **The stronger model starts from the Handoff,** not from the weaker model's chat.
- **Never escalate by lowering the bar:** no weakened test, no skipped check, no flag to hide a failure.
- **Log every escalation** with the kind and the models, and list open blockers in the task's `## Blockers` with owner and date.
- The `step-pipeline` workflow does the first rung by itself: one Opus rescue for a `needs-stronger-model` block or a gate still red after three fixes.

## Intent: build what was asked

A green gate proves the code does what the Contract says. It does not prove the Contract says what the product owner wanted. Three checks close that gap:

| When | Who | What |
|---|---|---|
| A request arrives | the session talking to the product owner | One line: how it reads the request. A new task, or a request with two readings, gets the full restatement (`/in-your-own-words`) and waits for a yes. |
| A task is planned | `planner`, then the lead | The task file's `## Intent` keeps the owner's words, copied, with what done looks like and the planner's guesses. Every "Done looks like" line gets a test in the Contract. The lead shows the Intent to the owner and sets the task `waiting-human` until their yes. |
| A step is reviewed | `reviewer` | Reads the diff against the Intent, not only the Contract, and reports `INTENT: matches`, `differs: <how>`, `unconfirmed` or `none in the task file`. A step that meets its Contract but not the Intent is `BLOCKED: contract-wrong`; an Intent still waiting for the owner's yes is `BLOCKED: needs-person`. The workflow result carries both as `intent` and `kind`. |

When a task's last step has merged, the lead does three things in this order: the real run; one whole-task review by a fresh reviewer, whose ranked list goes to the product owner ([review.md](guides/review.md)); then three lines: you asked, you got, not done. When the real run found what the tests missed, a fourth line says what it was and which fixture, test or rule now catches it earlier; one that would repeat becomes a line in [LESSONS.md](LESSONS.md). Tests follow the same split: the planner names them and what each proves, the builder writes them first and watches them fail, the reviewer checks that none was weakened.

## Proof before DONE

A step is merge-ready only with a GREEN receipt from `sh scripts/agent/gate.sh <base>` in `build/agent-receipt.md`, written by the verifier's run: changed files, tests run with counts, new failures (not in `known-failures.md`), and a `tree:` stamp of the whole working tree. `gate.sh <base> --reuse` keeps a GREEN receipt only when the worktree is clean and the receipt is for the same tree and the same base commit. The gate on the task branch after a merge never uses `--reuse`: it is the one run no builder controls. A receipt that ran no tests for a code change is not proof. Style findings are "Notes for the reviewer", not failures.

**Green tests are not proof that the product works.** The gate proves the code does what the Contract says. Only a run on the real target (`REAL_TARGET` in `scripts/agent/config.sh`) proves the product, and every receipt says under "Real run" when that last happened and what changed since. That line never changes GREEN or RED; it is there so nobody mistakes one for the other. For behaviour the real target must show, nobody writes working, fixed or proven without it: with tests only, the words are "tests pass, not run for real".

| When | What |
|---|---|
| A task starts | Step 1 is the thinnest slice that runs end to end on the real target ([planning.md](guides/planning.md)). |
| While it is built | At most the task's unproven limit of `proof: real run` steps wait for their run. The lead starts `sh scripts/agent/real-run.sh` itself when `REAL_RUN_CMD` is set ([Standing permissions](#standing-permissions)), in a clean checkout of the task branch, in the background, and waits for it to end (a foreground call is cut off at its timeout and records nothing); otherwise it asks the product owner and records their run with `--record`. |
| It goes to a protected branch | Only with a real run after its last behaviour change and every Definition of Done box ticked, or with the product owner's words that they accept the gap, written in the task file. The lead quotes the Real run line and every open box when it asks for that yes. |

**UI changes:** screenshots in every supported language plus console errors in the Log.

## Who runs the tests

One owner for each kind of run, so the suite runs once per round and never by accident.

| Who | Runs | Never |
|---|---|---|
| `implementer` | its own tests: `TEST_SOME_CMD <names>`, or `TEST_CMD` only when `TEST_SOME_CMD` is empty (`scripts/agent/config.sh`) | `gate.sh`; the whole suite when `TEST_SOME_CMD` is set |
| `verifier` | `gate.sh <base> --reuse`, once per round, in the background, waiting for the exit line | a second run in the same round |
| `reviewer`, `scout`, `planner` | nothing: they read `build/agent-receipt.md` | tests, `gate.sh` |
| Lead | `gate.sh` on the task branch after a merge | the gate inside a step worktree |

The builder writes the Contract tests first, commits, and leaves a clean worktree. Sent back, it fixes every gate or review item in one run. A failure outside its step's diff is `BLOCKED: environment`, not its to fix. The verifier's wait can be long: the gate may first wait its turn up to 30 minutes, so the wait call is repeated at most 5 times, then `BLOCKED: environment: gate did not finish`.

Why: three agents each ran the full suite, and one step took over two hours ([LESSONS.md](LESSONS.md)). The shell guard refuses the "Never" column by agent type. A builder session started with `/step` carries no agent type, so there it is a rule, not a block.

What the gate does:
- **Flaky tests.** A test that fails in the run and passes when rerun alone is `FLAKY`. It is not a failure and not a pass. The lead puts it on the board in `STATE.md` and gives it a task. The reviewer blocks when the diff could cause it.
- **The same tree is tested once.** A GREEN result is remembered by tree hash, shared by all worktrees, so a merge that adds nothing new is not tested again.
- **A run that did not finish is RED.** A crashed test run can leave results that look green.
- **One gate tests at a time** across all worktrees (`scripts/agent/test-lock.sh`, wait limit `GATE_LOCK_WAIT_SECS`), because two suites at once take twice as long each. Builders still run their own tests in parallel.
- **Self-check:** `sh scripts/agent/gate-selftest.sh`.

## The autonomy contract

On "autopilot" the lead runs without asking. It decides: step done or not (from the receipt and the verdict), retries, relays, review rounds, escalations, which ready step to start, cleaning up its own merged worktrees. It stops and asks only for: the "never" list; a change to a task's Goal or Contract; a design fork against an ADR; the gate red on the task branch after a merge (revert that merge first); the unproven limit reached when it may not start the real run itself. Before calling something missing, it reads `STATE.md`, the task Log, `docs/decisions/` and `git log --all --since="7 days ago"`.

## One home for agent state

`STATE.md`, `tasks/` and the guides live on `STATE_BRANCH`; only the lead edits `STATE.md`. Step branches do not edit it; the lead copies the board line.

## Long runs survive interruptions

Usage limits, sleep and full disks end sessions. Every long job appends results to the task Log after each batch; check free disk first; one build process per worktree; never stop shared build daemons (`gradlew --stop` kills every worktree's builds; use an isolated run).

## Never without an explicit yes in chat

Merging into or committing on a protected branch; pushing; opening a PR; deploying; servers, databases, secrets; deleting a folder recursively (`rm -r`, `rd /s`, `Remove-Item -Recurse`): one such delete of a build folder followed links and wiped sibling worktrees. After a yes, prefix that one command with `AGENT_ALLOW_PUSH=1`, `AGENT_ALLOW_PROTECTED=1` or `AGENT_ALLOW_DELETE=1`. Push a protected branch only with `scripts/agent/push.sh`, which refuses without a green receipt for that exact tree.

**What holds this, and how well.** The Claude shell guard (`.claude/hooks/guard-bash.sh`) is a speed bump that catches mistakes: an agent could type the `AGENT_ALLOW_*` prefix itself. The real stop is the `pre-push` git hook, plus the rule that the prefix follows the product owner's yes. The git hooks exist only after `sh scripts/agent/setup.sh`: run it once in every clone.

## Keeping cost down

- Builders are sessions or workflow agents with fresh context, never forks of the lead. Routing rules: see the formula above.
- Build output goes to a log in `build/`; agents read only the failures.
- Review in full once per step. Should and nit findings of a merge-ready step are leftovers: the lead keeps them in the task Handoff and builds them as one cleanup step, on one branch, that holds the batch (about five items or 400 changed lines): one review for it, built only on the product owner's yes to the list and after the task has run on the real target. Never batch a step that adds behaviour or touches safety code (backend detection, journal, observer, replay, redaction): each gets its own full review.
- Update `STATE.md` and the task Log after every merge, so a hand-over for size ("New topic, new session" under Routing) or a compaction loses nothing.
- Keep the task file small: it is read on every step. After a merge, when no step is in flight, the lead runs `python3 scripts/agent/archive-task.py tasks/<task file> --handoff` (add `--block '<heading>'` for a group heading whose steps are all merged; `--handoff` also moves the Handoff reports of merged steps; an entry that says something is left, open or for the lead, or that names a step still open, stays) and commits the result: the Contracts and older Log lines of merged steps move to `tasks/archive/`. Nobody reads a task file whole: search its headings, then read the step's block and the Handoff. A Handoff item that is done is deleted, not kept for reference.
- A brief for a verifier or reviewer names the step branch (`T-001--s7m2`), one step branch per run, so `usage.py` can tie the run to its step.
- Measure: `python scripts/agent/usage.py`. When most input tokens are cache reads (`usage.py` shows the share), cost is the size of each call; long sessions and Opus doing long reads are what to cut.

## Standing permissions

Granted by the product owner, with the date. Add a line when more is granted.
- Local commits on task and step branches inside agent worktrees.
- The real run in `REAL_RUN_CMD` (`scripts/agent/config.sh`), exactly as written there, and only when it is the same on `STATE_BRANCH` (the script checks): the product owner grants it by filling that line in, within the bounds written in the comment of that line in `config.sh` (safe by construction). Any other run on the real target needs a yes each time, and a change to that line needs a new yes.
