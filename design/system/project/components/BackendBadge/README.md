# BackendBadge

Where the app's calls go (FR-S2). Always in the top bar, the New run summary, the Live header and the report header.

- `test`: solid blue outline. Every recipe allowed.
- `production`: hazard stripes on yellow with the word PRODUCTION. No-tap recipes only. It is the loudest element on any page that shows it, on purpose.
- `unknown`: dashed amber outline. Treated exactly like production.
- Markup: `<span class="st-backend st-backend-production"><span>Production</span></span>`. Hovering or clicking opens the evidence (hosts seen, first call time).
