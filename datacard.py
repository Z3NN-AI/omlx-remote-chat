"""Data card: figures the model already has (quotes, results, a comparison) in one image, made from an HTML page and
photographed with WebKit (snapshot.py). The figures are written as given: nothing is drawn by an image model, which
would invent them.
"""
import datetime as dt
import html
import re
import tempfile
from pathlib import Path

import charts
import snapshot
import workspace

MAX_ROWS = 20
TOOLS = [{"type": "function", "function": {
    "name": "data_card",
    "description": "Make a card image with figures you already have (quotes, indexes, results, prices, a comparison): "
                   "a title and one row per item with its value and change. The figures are written exactly as you "
                   "give them. Saved as PNG in the workspace and shown to the user. Use it for any card, summary "
                   "image or infographic with data; never create_image, which draws pictures and invents figures.",
    "parameters": {"type": "object", "properties": {
        "title": {"type": "string", "description": "e.g. 'Bolsas del mundo'."},
        "subtitle": {"type": "string", "description": "e.g. the date and time of the data."},
        "rows": {"type": "array", "description": "One per item, in order.", "items": {"type": "object", "properties": {
            "label": {"type": "string", "description": "e.g. '🇯🇵 Nikkei 225'."},
            "value": {"type": "string", "description": "e.g. '59.814,04 JPY'."},
            "change": {"type": "string", "description": "e.g. '+0,77 %'. Optional."},
            "note": {"type": "string", "description": "A short extra line, e.g. 'cierre' or 'en directo 10:32'. Optional."},
            "group": {"type": "string", "description": "Block it belongs to, e.g. 'Asia' or 'Europa': each block gets "
                                                       "its own heading and box colour. Optional."}},
            "required": ["label", "value"]}},
        "source": {"type": "string", "description": "Where the figures come from, e.g. 'Yahoo Finance'."},
        "theme": {"type": "string", "enum": ["dark", "light"], "description": "Default dark."},
        "layout": {"type": "string", "enum": ["boxes", "list"],
                   "description": "boxes: each item in its own square box (default, the user's preferred style); "
                                  "list: one line per item."},
        "path": {"type": "string", "description": "Where to save it in the workspace. Default: charts/<title> <date>.png"}},
        "required": ["title", "rows"]}}}]

THEMES = {
    "dark": {"bg": "#0f1115", "card": "#171a21", "line": "#262a33", "text": "#e8eaed", "muted": "#8b93a1",
             "up": "#3ecf8e", "down": "#f0616d", "flat": "#8b93a1",
             "boxes": ["#1d2a3d", "#2c2342", "#1b3229", "#3a2a1c", "#3a2030", "#262a33"]},
    "light": {"bg": "#f4f5f7", "card": "#ffffff", "line": "#e3e5e9", "text": "#16181d", "muted": "#687080",
              "up": "#13945a", "down": "#d63a48", "flat": "#687080",
              "boxes": ["#e6eefa", "#eee8fa", "#e3f4eb", "#fbede0", "#f8e8f1", "#f1f2f4"]},
}


def _trend(change):
    s = str(change or "").strip().replace("−", "-")
    if not s:
        return "flat"
    if s.startswith("-") or s.startswith("▼"):
        return "down"
    return "flat" if re.fullmatch(r"[+±]?0+([.,]0+)?\s*%?", s) else "up"


def _trim(shot, out, bg):
    """Save the shot without the empty space under the card (the page is shot at least 800 points high)."""
    from PIL import Image, ImageChops
    img = Image.open(shot).convert("RGB")
    box = ImageChops.difference(img, Image.new("RGB", img.size, bg)).getbbox()
    if box:
        margin = round(36 * img.width / 900)   # the page's padding, kept around the card
        img = img.crop((0, 0, img.width, min(img.height, box[3] + margin)))
    img.save(out)


def run(root, args, lang="es"):
    title = str(args.get("title") or "").strip()
    rows = [r for r in (args.get("rows") or []) if isinstance(r, dict) and str(r.get("label") or "").strip()]
    if not title or not rows:
        return "Error: give a title and at least one row (label and value)."
    if len(rows) > MAX_ROWS:
        return f"Error: at most {MAX_ROWS} rows in a card; make two cards."
    c = THEMES.get(args.get("theme"), THEMES["dark"])
    e = lambda v: html.escape(str(v or "").strip())
    boxes = args.get("layout") != "list"
    groups = list(dict.fromkeys(str(r.get("group") or "").strip() for r in rows))
    cols = 2 if len(rows) in (2, 4) else 3
    items, current = [], None
    for r in rows:
        trend = _trend(r.get("change"))
        arrow = {"up": "▲ ", "down": "▼ ", "flat": ""}[trend] if r.get("change") else ""
        change = str(r.get("change") or "").strip().lstrip("▲▼ ")
        group = str(r.get("group") or "").strip()
        if group != current:   # a new block: its heading, and its own box colour
            if items:
                items.append("</div>")
            items.append((f'<div class="group">{e(group)}</div>' if group else "")
                         + f'<div class="{"grid" if boxes else "rows"}">')
            current = group
        note = f'<div class="note">{e(r.get("note"))}</div>' if r.get("note") else ""
        if boxes:
            tint = c["boxes"][groups.index(group) % len(c["boxes"])] if len(groups) > 1 else c["boxes"][0]
            items.append(f"""<div class="box" style="background:{tint}"><div class="label">{e(r.get('label'))}</div>{note}
              <div class="value">{e(r.get('value'))}</div>
              {f'<div class="change {trend}">{arrow}{e(change)}</div>' if change else ''}</div>""")
        else:
            items.append(f"""<div class="row"><div class="l"><div class="label">{e(r.get('label'))}</div>{note}</div>
              <div class="value">{e(r.get('value'))}</div>
              <div class="change {trend}">{arrow}{e(change)}</div></div>""")
    items.append("</div>")
    made = dt.datetime.now().strftime("%d/%m/%Y %H:%M" if lang == "es" else "%Y-%m-%d %H:%M")
    foot = " · ".join(x for x in (e(args.get("source")), ("Hecha el " if lang == "es" else "Made ") + made) if x)
    page = f"""<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8"><style>
      * {{ box-sizing: border-box; margin: 0; }}
      body {{ background: {c['bg']}; font-family: -apple-system, "SF Pro Display", "Helvetica Neue", sans-serif;
              color: {c['text']}; padding: 36px; width: 900px; }}
      .card {{ background: {c['card']}; border: 1px solid {c['line']}; border-radius: 22px; padding: 34px 38px 26px; }}
      h1 {{ font-size: 34px; font-weight: 700; letter-spacing: -.5px; }}
      .sub {{ color: {c['muted']}; font-size: 17px; margin-top: 6px; }}
      .rows {{ margin-top: 24px; }} .group + .rows {{ margin-top: 0; }}
      .row {{ display: grid; grid-template-columns: 1fr auto 150px; align-items: center; gap: 20px;
              padding: 16px 0; border-top: 1px solid {c['line']}; }}
      .label {{ font-size: 21px; font-weight: 600; }}
      .note {{ color: {c['muted']}; font-size: 14px; margin-top: 3px; }}
      .value {{ font-size: 22px; font-variant-numeric: tabular-nums; text-align: right; }}
      .change {{ font-size: 21px; font-weight: 700; text-align: right; font-variant-numeric: tabular-nums; }}
      .group {{ color: {c['muted']}; font-size: 14px; font-weight: 700; text-transform: uppercase; letter-spacing: .8px;
                margin: 22px 0 10px; }}
      .grid {{ display: grid; grid-template-columns: repeat({cols}, 1fr); gap: 12px; margin-top: 20px; }}
      .group + .grid {{ margin-top: 0; }}
      .box {{ border-radius: 12px; padding: 16px 18px; }}
      .box .label {{ font-size: 18px; }}
      .box .value {{ font-size: 24px; font-weight: 700; text-align: left; margin-top: 10px; }}
      .box .change {{ text-align: left; font-size: 18px; margin-top: 4px; }}
      .up {{ color: {c['up']}; }} .down {{ color: {c['down']}; }} .flat {{ color: {c['flat']}; }}
      .foot {{ color: {c['muted']}; font-size: 13px; margin-top: 18px; text-align: right; }}
    </style></head><body><div class="card"><h1>{e(title)}</h1>
      {f'<div class="sub">{e(args.get("subtitle"))}</div>' if args.get('subtitle') else ''}
      {''.join(items)}<div class="foot">{foot}</div></div></body></html>"""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "card.html"
        src.write_text(page, encoding="utf-8")
        shot = snapshot.to_png(src, Path(tmp) / "out")[0]
        folder = Path(root or workspace.DEFAULT_ROOT).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        folder = folder.resolve()
        out = workspace._safe(folder, args.get("path") or charts.default_name(title))
        out = out.with_suffix(".png")
        base, n = out, 2
        while out.exists():   # never over an earlier file
            out = base.with_name(f"{base.stem}-{n}.png")
            n += 1
        out.parent.mkdir(parents=True, exist_ok=True)
        _trim(shot, out, c["bg"])
    return charts.saved(out, folder).replace("Chart", "Card")
