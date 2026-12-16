# Writing tests

A test is the spec of a behaviour. Write it before the code, watch it fail, then make it pass. A test earns its place if it would fail when the behaviour breaks.

## Good tests

- One behaviour per test, and the name says it.
- Real database (an in-memory one is fine) for persistence behaviour: build the tables you need, run the real query.
- Virtual time, no sleeps: pass the clock in.
- Arrange, act, assert. Assert on what a caller can observe (returned data, stored rows, HTTP status), not private internals.
- Cover the edge and failure cases the plan names: empty input, the other tenant, a missing permission, a duplicate, a retry.

## What to avoid

- Recomputing the expected value inside the test without calling production code: it passes whatever the code does.
- Sleeping to order events when a latch or deferred gives an exact signal.
- One giant test with many asserts.
- Mocking everything: mock only real boundaries (an outside API, the clock).

<Replace this line with links to two or three good tests in this repo, and one weak one to learn from.>

## Changing an existing test

Fine when the expected behaviour was wrong or the rule changed: say which in the task Log. Never change a test only to make your code pass, and never delete or disable a failing test to get green: fix the code, or record it in `docs/known-failures.md` with evidence that it failed before your change.
