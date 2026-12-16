import json, sys, pathlib

THEMES = ["light", "dark"]
C = {
 "ground":         ("#f3f1ec", "#141311", "Page background, behind everything."),
 "surface":        ("#fbfaf7", "#1c1a17", "Cards, tables, panels on ground."),
 "surface-sunken": ("#e9e5de", "#0f0e0c", "Wells: code blocks, timeline track, inputs."),
 "line":           ("#d8d2c8", "#34302a", "Hairline borders and dividers on ground and surface (decorative, not for meaning)."),
 "line-strong":    ("#8f877b", "#7a7266", "Control borders: inputs, checkboxes, secondary buttons. 3:1 on ground and surface."),
 "ink":            ("#1b1916", "#efebe4", "Primary text and icons on ground, surface and surface-sunken. Also the primary button fill."),
 "ink-muted":      ("#5b554d", "#a9a197", "Secondary text: metadata, labels, units, on ground, surface and surface-sunken."),
 "on-ink":         ("#fbfaf7", "#141311", "Text and icons on an ink fill (primary button, selected chip)."),
 "focus":          ("#1b1916", "#efebe4", "Keyboard focus ring, 2px solid with a 2px ground gap. Same as ink."),
 "stratum-1":      ("#e6ddcf", "#25221e", "Identity band 1 (top layer). Timeline bursts with no event, cover, empty states."),
 "stratum-2":      ("#cdbfa9", "#39332c", "Identity band 2. Timeline bursts that ran clean."),
 "stratum-3":      ("#a3927b", "#5a5046", "Identity band 3. Cover and illustration only."),
 "stratum-4":      ("#6d6052", "#8b7e6e", "Identity band 4. Cover and illustration only."),
 "stratum-5":      ("#38312a", "#c8baa5", "Identity band 5 (bedrock). Cover; the logo mark."),
 "pass":           ("#08684e", "#4cc9a0", "Text and marks for a passed test or a check that is ok. On ground, surface and pass-soft."),
 "pass-soft":      ("#d9ede5", "#142c25", "Background of a passed badge or ok row."),
 "found":          ("#a33a06", "#ff8f52", "Text and marks for findings: a test that found problems, a crash mark on the timeline. On ground, surface and found-soft."),
 "found-soft":     ("#f6e0d3", "#3a2117", "Background of a found badge or finding card header."),
 "aborted":        ("#765200", "#e3b341", "Text and marks for an aborted test or a warning check. On ground, surface and aborted-soft."),
 "aborted-soft":   ("#f2e8cc", "#33290f", "Background of an aborted badge or warning row."),
 "error":          ("#8f3368", "#e690c2", "Text and marks for a Strata error (the tool failed, not the app). On ground, surface and error-soft."),
 "error-soft":     ("#f2dfe9", "#331f2b", "Background of a Strata-error badge."),
 "notrun":         ("{ink-muted}", "{ink-muted}", "Text for a test that did not run. Alias of ink-muted."),
 "notrun-soft":    ("#e6e2db", "#24211d", "Background of a not-run badge."),
 "test":           ("#175d86", "#72b9e6", "Backend class test: badge text and border. On ground, surface and test-soft."),
 "test-soft":      ("#d9e9f3", "#14283a", "Background of the test backend badge."),
 "hazard":         ("#1b1916", "#141311", "Production backend badge stripes, dark band. Paired with hazard-band."),
 "hazard-band":    ("#e8b400", "#e8b400", "Production backend badge stripes, yellow band. Never text."),
 "on-hazard":      ("#1b1916", "#141311", "Text on the hazard-band yellow (the PRODUCTION label)."),
 "running":        ("#175d86", "#72b9e6", "A test or burst in progress: pulse and progress bar. Same hue as test on purpose: activity, not judgement."),
}
GROUNDS = ["ground", "surface", "surface-sunken"]
TEXT_ON = {
 "ink": GROUNDS, "ink-muted": GROUNDS,
 "pass": ["ground", "surface", "pass-soft"], "found": ["ground", "surface", "found-soft"],
 "aborted": ["ground", "surface", "aborted-soft"], "error": ["ground", "surface", "error-soft"],
 "test": ["ground", "surface", "test-soft"], "on-ink": ["ink"], "on-hazard": ["hazard-band"],
 "ink@soft": ["pass-soft", "found-soft", "aborted-soft", "error-soft", "notrun-soft", "test-soft"],
 "running": ["test-soft", "ground", "surface"],
}
MARK_ON = {"line-strong": ["ground", "surface"], "focus": GROUNDS, "running": ["ground", "surface", "surface-sunken"],
           "found": ["stratum-2", "surface-sunken"], "hazard": ["hazard-band"],
           "aborted": ["stratum-2"], "stratum-5": ["stratum-2"]}

def resolve(name, t):
    name = name.split("@")[0]
    v = C[name][THEMES.index(t)]
    return resolve(v[1:-1], t) if v.startswith("{") else v
def lum(h):
    h = h.lstrip("#"); r, g, b = (int(h[i:i+2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
def ratio(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True); return (la + 0.05) / (lb + 0.05)

fails = 0
for t in THEMES:
    for table, floor in ((TEXT_ON, 4.5), (MARK_ON, 3.0)):
        for fg, bgs in table.items():
            for bg in bgs:
                r = ratio(resolve(fg, t), resolve(bg, t))
                if r < floor:
                    fails += 1; print(f"FAIL {t:5} {fg} on {bg}: {r:.2f} < {floor}")
    pf = ratio(resolve("pass", t), resolve("found", t))
    print(f"{t:5} pass vs found lightness ratio {pf:.2f} (hue axis differs: bluish-green vs vermillion)")
print("failures:", fails)

if "--write" in sys.argv:
    out = pathlib.Path(sys.argv[sys.argv.index("--write") + 1])
    tokens = {
      "name": "Strata", "version": 1,
      "color": {"themes": [{"id": "light", "name": "Light"}, {"id": "dark", "name": "Dark"}],
                "tokens": [{"name": n, "value": {"light": v[0], "dark": v[1]}, "usage": v[2]} for n, v in C.items()]},
      "type": {
        "fonts": [],
        "families": {"sans": "-apple-system, BlinkMacSystemFont, \"Segoe UI Variable Text\", \"Segoe UI\", \"Noto Sans\", Ubuntu, sans-serif",
                     "mono": "ui-monospace, \"SF Mono\", \"Cascadia Mono\", \"JetBrains Mono\", Menlo, Consolas, monospace"},
        "groups": [
          {"name": "Display", "family": "mono", "styles": [
            {"name": "display", "fontSize": "28px", "lineHeight": "32px", "fontWeight": 600, "letterSpacing": "-0.01em", "sample": "run 2026-12-16_14-03", "usage": "One per page: the run id or place title."},
            {"name": "metric", "fontSize": "24px", "lineHeight": "28px", "fontWeight": 600, "sample": "12.4%", "usage": "Stat tile values. Tabular figures."}]},
          {"name": "Text", "family": "sans", "styles": [
            {"name": "title", "fontSize": "18px", "lineHeight": "24px", "fontWeight": 600, "sample": "Findings", "usage": "Section titles inside a place."},
            {"name": "heading", "fontSize": "14px", "lineHeight": "20px", "fontWeight": 600, "sample": "NullPointerException in BillHomeViewModel", "usage": "Card and row headings."},
            {"name": "body", "fontSize": "14px", "lineHeight": "20px", "fontWeight": 400, "sample": "Screen did not open: not eligible for this line.", "usage": "Default text."},
            {"name": "small", "fontSize": "12px", "lineHeight": "16px", "fontWeight": 400, "sample": "Pixel 8 · API 35 · emulator", "usage": "Metadata, units, captions. Never below 12px."},
            {"name": "label", "fontSize": "11px", "lineHeight": "16px", "fontWeight": 600, "letterSpacing": "0.06em", "sample": "EVENTS SENT", "usage": "Column headers and tile labels, uppercase."}]},
          {"name": "Code", "family": "mono", "styles": [
            {"name": "code", "fontSize": "12.5px", "lineHeight": "18px", "fontWeight": 400, "sample": "strata replay F-0007 --until-first", "usage": "Commands, seeds, packages, stack lines, log lines."}]}]},
      "spacing": {"tokens": [
        {"name": "space-1", "value": "4px", "usage": "Gap between a glyph and its word; badge padding block."},
        {"name": "space-2", "value": "8px", "usage": "Badge padding inline; gap inside a row."},
        {"name": "space-3", "value": "12px", "usage": "Table cell padding; gap between chips."},
        {"name": "space-4", "value": "16px", "usage": "Card padding; gap between cards."},
        {"name": "space-5", "value": "24px", "usage": "Gap between sections inside a place."},
        {"name": "space-6", "value": "32px", "usage": "Page gutters."},
        {"name": "space-7", "value": "48px", "usage": "Top of a place; empty-state padding."}]},
      "radius": {"tokens": [
        {"name": "radius-sm", "value": "3px", "usage": "Badges, chips, inputs, checkboxes."},
        {"name": "radius-md", "value": "6px", "usage": "Buttons, cards, code blocks."},
        {"name": "radius-lg", "value": "10px", "usage": "Dialogs and the top bar's device chip group."}]},
      "shadow": {"tokens": [
        {"name": "shadow-pop", "value": {"light": "0 8px 24px rgba(27, 25, 22, 0.14)", "dark": "0 8px 24px rgba(0, 0, 0, 0.5)"}, "usage": "Only floating layers: menus, dialogs, toasts. Cards use borders, never shadow."}]},
      "size": {"tokens": [
        {"name": "control-height", "value": "32px", "usage": "Buttons, inputs, selects."},
        {"name": "row-height", "value": "40px", "usage": "Table rows and list rows."},
        {"name": "topbar-height", "value": "52px", "usage": "The top bar."},
        {"name": "burst-height", "value": "28px", "usage": "Height of one band in the burst timeline."}]},
      "meta": {"source": "Designed from scratch for Strata on 2026-12-16; contrast checked by design/tools/palette.py."}
    }
    out.write_text(json.dumps(tokens, indent=2) + "\n")
    print("wrote", out)
