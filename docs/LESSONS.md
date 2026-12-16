# Lessons: why each rule exists

Learned building this setup on a real product (a multi-site business application with a server and a web client, November to December 2026). Each lesson names what happened and the rule it produced. Add yours at the bottom.

## Setup

1. **Enforcement breeds workarounds.** Hooks that blocked on style (comments, whitespace, root files) made agents spend turns satisfying the hook and occasionally bypass it. Rule: enforce only safety; everything else is a reviewer note. ([ADR 0001](decisions/0001-agent-setup.md))
2. **One instruction file.** Separate files per tool (CLAUDE.md, GEMINI.md, copilot instructions) contradicted each other within weeks. Rule: `AGENTS.md` is the contract; the rest import it.
3. **Docs only for what code cannot say.** Agent scratch in `docs/` buried the real knowledge. Rule: agent work lives in `STATE.md` and `tasks/`; `docs/` keeps rules, outside-system facts, procedures and decisions.

## Running the loop

4. **A stale checkout runs old rules.** An autopilot started from a checkout on an old branch read old skills, wrote the board on the wrong branch and stopped early. Rule: the lead runs from a branch containing `STATE_BRANCH`; the SessionStart hook warns otherwise.
5. **A person blocks a release, not a build.** A plan put every step behind a vendor-admin spike, so the whole task idled for days. Rule: build against fakes behind a default-off flag while the person's check waits; only that one step is `waiting-human`.
6. **Never stop while a step can run.** The lead stopped with ready steps on the board. Rule: before stopping, list every step and why it cannot start.
7. **Half a contract is no contract.** Two builders, in parallel, built a server and a client from a contract that named the endpoint but not the error body or the capability key (two spellings of the same key). Both were green; together they did not work. Rule: parallel steps share a written contract with request, response, error body, codes and every name.
8. **A gate that skips is a gate that lies.** The gate capped selected tests at 60 and silently ran none above it, so a large step went green untested. Rule: over the cap, run the full suite; a receipt with no tests for a code change is not proof.
9. **Shared daemons are shared.** A builder ran `gradlew --stop` to fix its own build and killed the lead's full test run in another worktree. Rule: the guard refuses it; use isolated runs.
10. **Escalate by kind, one rung, once.** Stuck agents either looped on the same fix or stopped the run. Rule: `BLOCKED: <kind>: <reason>`; `needs-stronger-model` goes one model up from the Handoff, once; a person-only block parks one step and the rest continue. Never lower the bar to get unstuck.

## Cost

11. **Cache makes size, not count, the cost.** Measured with `usage.py`: 97-98% of input tokens were cache reads, and each Sonnet builder call carried about 200k cached tokens. Long sessions are what cost. Rules: builders start fresh, briefs are pointers, the lead hands over after about 60 calls.
12. **Haiku was underused.** Opus did lookups a Haiku scout does for a fraction of the cost. Rule: the routing table in `autopilot.md`; the Progress Log names the model per step so routing can be checked.

## Tools

13. **Sessions start only on the user's turn.** In Claude Code desktop a lead woken by an event cannot start a new session; it can only propose one. Rule: start builders on the user's turn, or run them as workflow agents.
14. **Windows.** Git Bash path conversion, CRLF and Python's console encoding each broke a run once. Rule: [guides/environment.md](guides/environment.md), one line per bite.

## Tests, intent and long runs

15. **Three agents ran the full suite.** The builder looped on the gate, the verifier repeated it, and one step took over two hours with about 11 minutes of model time. Rule: one owner for test runs. The builder runs only its own tests, the verifier runs the gate once per round, the reviewer runs nothing. A shell guard enforces it by agent type. ([autopilot.md](autopilot.md#who-runs-the-tests))
16. **Two suites at once took twice as long each.** Parallel worktrees started full runs together, and timing tests failed by chance. Rule: one gate tests at a time across all worktrees (the test lock); a gate that waits too long stops RED, never GREEN.
17. **A flaky test was handled as a failure.** One test that failed in the full run and passed alone turned three rounds red, and each round paid for a fix. Rule: a test that passes when rerun alone is `FLAKY`: not a failure, not a pass. The lead puts it on the board and gives it a task; the reviewer blocks when the diff could cause it.
18. **A green gate proved the Contract, not what the owner wanted.** A step met every test and still was not what the product owner asked for. Rule: the task's `## Intent` keeps their words, the owner says yes to it before building, the reviewer reports an `INTENT:` line, and a task closes with "you asked, you got, not done".
19. **A recursive delete followed links.** Removing a build folder with `rd /s` wiped 13 sibling worktrees. Rule: the guard refuses recursive deletes; after the product owner's yes, prefix `AGENT_ALLOW_DELETE=1`; use the build tool's own clean or `git worktree remove`.
20. **Self-checks nobody runs go stale.** The push script's test used fakes that no longer matched the script after it changed, and nothing ran it, so it failed unnoticed. Rule: a self-check is run by the gate or listed in one place (`AGENTS.md`, Commands).
21. **The lead cost more than all builders together.** A lead on the top-tier model ran hundreds of calls with a huge context, and every agent that finished woke it again. Rule: the lead runs on the mid tier and never designs; the `planner` (top tier) writes Contracts; past 250k tokens per call a hook refused to start another build, and the lead wrote `STATE.md` and handed over. (Removed 2026-12-16 by the owner: the lead kept stopping mid-run; it now keeps going and relies on compaction.)
