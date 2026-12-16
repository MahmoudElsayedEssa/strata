# Button

Starts, stops and confirms things. One `primary` (ink fill) per view, for the action the place is for: "Start run" on New run, "Restore now" in the restore banner. `stop` only for stopping a run. Secondary actions use the default; toolbar actions use `quiet`.

- Markup: `<button class="st-btn st-btn-primary">Start run</button>`; variants `st-btn-quiet`, `st-btn-stop`; size `st-btn-sm`.
- Labels are verbs in sentence case: "Start run", "Replay", "Copy command". Never "OK" or "Submit".
- A disabled button always has the reason next to it (a hint line or a callout), never only greyed out.
