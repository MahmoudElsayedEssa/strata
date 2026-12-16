import pathlib, re, sys
root = pathlib.Path(__file__).resolve().parent.parent / "system/project"
target = pathlib.Path(sys.argv[1])
css = (root / "tokens.css").read_text() + "\n" + (root / "components/bundle.css").read_text()
cards = []
for d in sorted((root / "components").iterdir()):
    p = d / "preview.html"
    if not p.exists():
        continue
    html = p.read_text()
    body = re.search(r"<body>\n?(.*)\n?</body>", html, re.S).group(1)
    style = re.search(r"<style>(.*?)</style>", html, re.S)
    cards.append((d.name, body, style.group(1) if style else ""))
out = ["<!doctype html><html><head><meta charset='utf-8'><title>Strata gallery</title><style>", css,
       ".pane{flex:1;min-width:0;background:var(--ground);color:var(--ink);padding:16px} .card{border:1px dashed var(--line-strong);margin:0 0 16px} .card>h6{margin:0;padding:2px 6px;font:600 11px/16px var(--font-mono);color:var(--ink-muted)} .wrap{display:flex} .cover-box{position:relative;width:960px;height:288px}",
       "</style></head><body style='margin:0'><div class='wrap'>"]
for theme in ("light", "dark"):
    out.append(f"<div class='pane' data-theme='{theme}'>")
    for name, body, scoped in cards:
        inner = f"<div class='cover-box'><style>{scoped}</style>{body}</div>" if name == "Cover" else body
        out.append(f"<div class='card' id='{name}-{theme}'><h6>{name} · {theme}</h6>{inner}</div>")
    out.append("</div>")
out.append("</div></body></html>")
target.write_text("\n".join(out))
print(target, len(cards), "cards")
