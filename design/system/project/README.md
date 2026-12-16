Strata is a tool for Android developers and QA that stress-tests an app on a connected device and reports what broke. It is used for long, careful work: reading a report, chasing a crash, deciding whether a build is safe. The interface is quiet, dense and exact, and it stays out of the way of the evidence. Its one image is the cut through rock: tests are layers, bursts are bands within them.

## Voice and content

- Write in plain English, sentence case, short sentences. Address the person as "you" only in help text; status lines are impersonal ("Screen did not open").
- Lead with what happened, then the reason, then the fix: "Screen did not open. Not eligible for this line. Try a postpaid line."
- Put the machine value in mono under the plain words: "Screen did not open" over `SCREEN_NOT_FOUND`.
- Buttons are verbs: "Start run", "Stop", "Replay", "Restore now", "Copy command". Never "OK", "Submit", "Go".
- Numbers always carry units (ms, s, MB, %), use tabular figures, and say when they are partial: "≥ 41.7 s".
- Never write "fixed" about a finding (say "not seen in 3 covering runs"). Never call evidence "safe to share" (say "shareable report").
- No emoji, no exclamation marks, no celebration on a clean run: "Passed" is enough.

## Colour

- The ground is `ground`; cards, tables and panels are `surface` with a `line` border; wells (code, timeline track, inputs) are `surface-sunken`.
- Text is `ink`; secondary text is `ink-muted`. Both read on `ground`, `surface` and `surface-sunken` in both themes. Never put text in `line`, `line-strong` or a stratum colour.
- The identity is the stone scale `stratum-1` (top) to `stratum-5` (bedrock). Use it for the RunStrata view, the logo mark, empty states and the cover. It never carries a state.
- States have one colour each, always with a shape and a word:
  - `pass` (circle) for passed tests and ok checks.
  - `found` (diamond) for findings and failed checks.
  - `aborted` (triangle) for aborted tests and warnings.
  - `error` (square) for Strata's own failures.
  - `notrun` (ring) for tests that did not run.
  - `running` (pulsing dot) for work in progress.
  - Badges use the state colour on its `-soft` background.
- Backends: `test` is a blue outline on `test-soft`. Production is the hazard pattern: `hazard` stripes on `hazard-band` with `on-hazard` text. Unknown is a dashed `aborted` outline. Production and unknown are the loudest things on any page; nothing else may use the hazard colours.
- The primary button and selected controls are `ink` with `on-ink` text. There is no brand accent hue: emphasis comes from ink weight, not colour.
- `pass` and `found` differ in hue (bluish green against vermillion, the Okabe & Ito pair), not in lightness. That is why every state also has its own glyph shape and word: never show a state by colour alone.
- Light is the first theme; dark mirrors it, with the stone scale inverted (`stratum-1` darkest) so layers still read top to bottom.

## Type

- Two families from the system, no web fonts, so reports open offline: `sans` (the platform UI face) for words, `mono` for anything a machine wrote or a person might copy: ids, seeds, packages, commands, stack lines, figures.
- Styles: `display` (mono, one per page: the run id or place title), `title` for sections, `heading` for card and row headings, `body` by default, `small` for metadata (never below 12px), `label` for uppercase column headers and tile labels, `code` for commands and logs, `metric` (mono, tabular) for stat values.

## Space, shape and depth

- 4px grid: `space-1` to `space-7`. Card padding `space-4`, section gaps `space-5`, page gutters `space-6`.
- Small radii: `radius-sm` for badges, chips, inputs; `radius-md` for buttons and cards; `radius-lg` for dialogs.
- Borders, not shadows. `shadow-pop` only for menus, dialogs and toasts.
- Controls are `control-height` (32px); table rows `row-height` (40px); the top bar `topbar-height`.
- Focus: a 2px solid `focus` outline with a 2px offset on every interactive element, in both themes.

## Layout

- One top bar (`TopBar`) with the five places: Device, New run, Live, Runs, Findings. Device, app and backend are always visible in it.
- A place is one column of sections at most 1200px wide; New run and a finding's detail use two columns (choices left, summary right).
- Reports open on findings, then the tests table, then notes. Statistics are one click away, never first.
- The `RestoreBanner` sits under the top bar on every place while a device has changes waiting.

## Motion

- Motion only shows that something is happening or just arrived: the `running` pulse, a new finding sliding into the feed (150ms), a row expanding (120ms). No motion on a finished report.
- Everything respects `prefers-reduced-motion`: pulses stop, slides become instant.

## Iconography

- No icon font or icon set. State glyphs are CSS shapes (`st-glyph-*`): circle, diamond, triangle, square, ring, dashed square. They are coloured with `currentColor`.
- The mark is four stone bars of unequal length (`st-topbar-mark`), stratum-2 to stratum-5.
- Where a symbol is needed beyond the glyphs, use a word.

## Components

All styles live in `components/bundle.css` with the `st-` prefix and read only the tokens. Strata's web page is plain HTML and JavaScript: copy `tokens.css` and `bundle.css` into the page, then use the markup shown in each component's preview. There is no script bundle.
