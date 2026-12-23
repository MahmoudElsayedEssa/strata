# Writing code

Existing code is not the standard. Write new code the modern way and leave what you touch better than you found it. A larger cleanup outside your task goes to the task Log as a proposal (files and reason), not into the diff.

- **Let the code say it.** Clear names, small functions and types instead of comments. Keep a comment only for what code cannot say: a link to an outside rule, a license header, a tool suppression. The gate lists added comment lines as a note for the reviewer.
- **Don't swallow errors.** Catch the specific error you can handle, or let it reach the error handler.
- **Types over strings** for new APIs: enums, value classes, not raw strings.
- **Time is an input.** Pass the clock in so tests control it.
- **Small units.** Put new behaviour in a focused file; when you change a large function, extract the part you change.
- **Fail closed** where the product says so: unknown context means disabled, not a default.

In this repo:
- **One way in to the device.** Every device call goes through `strata/adb.py`, with a time limit (`Adb.shell`), never a `subprocess` of your own.
- **One way to write a file.** `files.write_private` in `strata/files.py` writes whole or not at all, readable by the owner only. Do not write a second one.
- **One parser for a log line.** Take a `Line` from `strata/logline.py`; do not match the raw text again.
- **Look a name up once.** Weak example: `control.wait` in `strata/control.py` looks up `latest` on every poll, so it can switch to another run.

## Before you finish

Answer the questions in [review.md](review.md) yourself first.
