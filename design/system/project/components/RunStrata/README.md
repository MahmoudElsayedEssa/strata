# RunStrata

Strata's signature view: each test is a layer, each burst a band in it, so a whole run reads like a cut through rock. Used live (one layer growing) and in reports (all layers).

- Band colours: `stratum-2` a clean burst, `stratum-1` a burst that sent no events, outlined a burst not yet run, `running` the current one.
- A dark cap (`stratum-5`) on top: a stressor was applied before that burst. Hover shows which and its effect.
- A `found` diamond: a finding in that burst. A small amber dot: input escaped. Hatched: a recovery (the app was restarted).
- The right column holds the test's status badge. Always show the legend once per view.
