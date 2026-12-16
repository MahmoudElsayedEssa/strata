# DoctorChecks

The result of `strata doctor`, one row per check: ok (circle, pass), warning (triangle, aborted), failure (diamond, found). Every warning and failure has a fix line, usually a command.

- Title says what was checked in plain words; detail says what was found; fix says what to do.
- Failures first, then warnings, then ok rows collapsed under "n checks ok".
