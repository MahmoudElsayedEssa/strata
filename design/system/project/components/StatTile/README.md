# StatTile

One measured figure with its label, unit, comparison and caveats (FR-M, FR-R4).

- Value in `metric` (mono, tabular); unit in `small` after it.
- Delta compares with the same screen and recipe on the same device and build type; `worse` in found colour, `better` in pass colour, both with a word, never an arrow alone.
- A noise flag (heap dump, hot device) shows as an amber note with the reason. A figure that can't be read shows "not available" with the reason, never 0.
