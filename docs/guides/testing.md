# Writing tests

A test is the spec of a behaviour. Write it before the code, watch it fail, then make it pass. A test earns its place if it would fail when the behaviour breaks.

## Good tests

- One behaviour per test, and the name says it.
- The real thing where it is cheap: a real database (an in-memory one is fine) for persistence behaviour, a real parser, a real file. A fake only at a true boundary.
- Virtual time, no sleeps: pass the clock in.
- Arrange, act, assert. Assert on what a caller can observe (returned data, stored rows, HTTP status), not private internals.
- Cover the edge and failure cases the plan names: empty input, another user's data, a missing permission, a duplicate, a retry.

## What to avoid

- Recomputing the expected value inside the test without calling production code: it passes whatever the code does.
- Sleeping to order events when a latch or deferred gives an exact signal.
- One giant test with many asserts.
- Mocking everything: mock only real boundaries (an outside API, the clock).

Good ones to copy: `tests/test_journal.py` (one behaviour per name, the order of save and change, restore that cannot be confirmed) and `tests/test_e2e.py` (the real program against the simulated phone in `tests/simulator/`). A weak one: `tests/test_web_page.py` cuts named pieces out of `app.js` as text, so renaming a function breaks the test and not the page.

## Recorded or written

Test data that stands for an outside system (device output, an API answer, a file another program writes) is either **recorded** from the real thing or **written** by hand. Keep the two apart (a folder or a name) and say which one each Contract test uses. A written one is a guess about the outside system: fine for a shape the real thing is known to produce, never the only proof of how it behaves. Take an expected value from what the recording shows, not from what the design hopes. When a real run shows something no fixture holds, record it and add the test.

## Changing an existing test

Fine when the expected behaviour was wrong or the rule changed: say which in the task Log. Never change a test only to make your code pass, and never delete or disable a failing test to get green: fix the code, or record it in `docs/known-failures.md` with evidence that it failed before your change.
