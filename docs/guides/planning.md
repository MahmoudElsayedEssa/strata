# Planning a task or a fix

A good plan is most of a good change. Plan in the task file before writing code, so the next agent, the reviewer and the product owner can see the thinking.

## Understand first

- **For a bug, find the cause, not the place it shows.** Reproduce it with a failing test, then trace it: the file's history, who changed it, the commit that broke it. Write the cause in the plan with evidence (`path:line`, a commit, a log line). A fix without a known cause usually moves the bug.
- **For a feature, find what already exists:** the routes, screens, jobs and rules around the area.
- **Check other sessions' work** before calling something missing: `STATE.md`, the task board, `docs/decisions/`, `git log --all --since="7 days ago"`.

## Compare options

Write two or three real approaches, a few lines each: what changes, what it costs, what could go wrong, how it fits the rules in `AGENTS.md`. Choose and say why. Prefer the approach that fixes the cause, fits how the code is meant to work, keeps the isolation and safety rules, and stays easy to change. That is rarely the smallest diff, and never something built "for later". If two are close, take the simpler.

## Order the steps

- Riskiest unknown first, but let it gate the *release*, not the build. Steps that can be built and tested against fakes behind a default-off flag run in parallel with a check that waits on a person (an admin, a vendor, the product owner).
- Mark only the step that truly needs the person as `waiting-human`, never the whole task.
- Steps built in parallel get one shared contract before either starts: request, response, error body and codes, flag and capability names. Missing one field is how two correct halves fail to meet.

## Define done as tests

List the behaviours that prove the task is done as test names in the Contract, before building. Write those tests first and watch them fail for the right reason (a wrong result, not a compile error). If building shows a test expected the wrong thing, change it and say why in the Log. See [testing.md](testing.md).

## Write it down

In the task file: Goal, Options, Choice and why, Contract, Files, Risks, Out of scope. A decision that outlives the task becomes an ADR in `docs/decisions/`.
