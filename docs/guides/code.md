# Writing code

Existing code is not the standard. Write new code the modern way and leave what you touch better than you found it. A larger cleanup outside your task goes to the task Log as a proposal (files and reason), not into the diff.

- **Let the code say it.** Clear names, small functions and types instead of comments. Keep a comment only for what code cannot say: a link to an outside rule, a license header, a tool suppression. The gate lists added comment lines as a note for the reviewer.
- **Don't swallow errors.** Catch the specific error you can handle, or let it reach the error handler.
- **Types over strings** for new APIs: enums, value classes, not raw strings.
- **Time is an input.** Pass the clock in so tests control it.
- **Small units.** Put new behaviour in a focused file; when you change a large function, extract the part you change.
- **Fail closed** where the product says so: unknown context means disabled, not a default.

<Add the stack's own rules here with `path:line` examples from this repo: one good example and one weak one per rule. Real examples teach agents far better than abstract rules.>

## Before you finish

Answer the questions in [review.md](review.md) yourself first.
