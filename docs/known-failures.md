# Known failures

Tests that already fail on the base branch, so the gate does not blame a change for them. One line each, `- <TestClass> | <test name>`, with the date and the evidence that it failed before the change. Remove a line when its test is fixed. Never add a test here to get a change green.

<!-- - ExampleTest | example behaviour works   (2026-01-01, fails on main @ abc1234) -->
