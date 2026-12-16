# StatusBadge

The end state of a test, or the state of a run. Each state has its own shape and word, so it reads without colour: passed (circle), found problems (diamond), aborted (triangle), Strata error (square), not run (ring), running (pulsing dot).

- Markup: `<span class="st-status st-status-found"><i class="st-glyph st-glyph-found"></i>Found 2</span>`.
- Colours: `pass`, `found`, `aborted`, `error`, `notrun`, `running` on their `-soft` backgrounds.
- "Found" carries the count. "Aborted" and "Not run" carry the reason on hover and in the detail view.
- `error` is Strata's own failure, never the app's: the app's problems are always `found`.
