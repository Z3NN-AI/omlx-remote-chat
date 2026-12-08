"""Decision models on the oMLX server (POST /v1/decisions).

A decision model does not write text: it answers typed questions about an input (yes/no, one of several options, a
level on a scale) with calibrated probabilities in one pass, in a fraction of a second. Here it answers the same
questions about many items (texts, images, PDF pages, paragraphs of a text file) and saves the table as CSV.
"""
import base64
import csv
import re
import time
from pathlib import Path

import workspace

MAX_ITEMS = 400
MAX_ROWS = 40            # rows shown to the model; the CSV has them all
IMAGE_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
TEXT_EXT = {".md", ".txt", ".csv"}

TOOLS = [{"type": "function", "function": {
    "name": "decide",
    "description": "Answer the same short questions about many items at once with a small decision model on the oMLX "
                   "server: no text is written, each answer comes with its probability, and each item takes a fraction "
                   "of a second. Use it to sort or filter many things before reading them: which of 200 headlines, "
                   "papers or transcript parts matter, which pages of a PDF are the cash-flow statement, the sector of "
                   "a company, the tone of each paragraph. Items are texts, or workspace files: images, PDFs (one item "
                   "per page) and .md/.txt (one item per paragraph). The whole table is saved as CSV in decisions/.",
    "parameters": {"type": "object", "properties": {
        "questions": {"type": "array", "description": "1–8 questions, each about one thing. Without options it is "
                                                     "a yes/no question.",
                      "items": {"type": "object", "properties": {
                          "name": {"type": "string", "description": "Short column name, e.g. 'sector'."},
                          "type": {"type": "string", "enum": ["predicate", "choice", "score"],
                                   "description": "predicate (default): probability that a statement is true. choice: one of "
                                                  "the options (give every possible option, with 'other' if needed). "
                                                  "score: a level on a scale."},
                          "instructions": {"type": "string", "description": "The question or statement."},
                          "options": {"type": "array", "items": {"type": "string"},
                                      "description": "choice: the options. score: the levels, lowest first."}},
                          "required": ["name", "instructions"]}},
        "texts": {"type": "array", "items": {"type": "string"}, "description": "Items given as text."},
        "files": {"type": "array", "items": {"type": "string"}, "description": "Workspace files: images, PDF, .md, .txt."},
        "pages": {"type": "string", "description": "PDF pages, e.g. '1-40'. Default: all (up to 400 items)."},
        "pdf_as": {"type": "string", "enum": ["auto", "text", "image"],
                   "description": "How the model sees PDF pages. auto (default): the text, or the image when a page "
                                  "has almost no text (scans). image: to judge tables and layout."},
        "name": {"type": "string", "description": "Name of the CSV file."},
        "model": {"type": "string", "description": "Decision model to use, only if the user names one. Default: the "
                                                  "user's choice, else one already loaded, else d1."}},
        "required": ["questions"]}}}]


def run(client, root, args, allow_load=True, preferred=None):
    if client is None:
        return "Error: there is no oMLX server configured."
    folder = Path(root or workspace.DEFAULT_ROOT).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    folder = folder.resolve()
    try:
        questions = _questions(args.get("questions"))
        items = _items(folder, args)
        model = _model(client, allow_load, str(args.get("model") or "").strip() or preferred)
    except (ValueError, OSError) as e:
        return f"Error: {e}"
    if not items:
        return "Error: give texts or files to decide about."
    rows, t0 = [], time.time()
    for label, content in items:
        body = {"model": model, "questions": questions,
                "input": content if isinstance(content, str) else
                [{"role": "user", "content": [{"type": "input_image", "image_url": content[0]}]}]}
        r = client.post("/v1/decisions", json=body, timeout=300)
        if r.status_code != 200:
            return f"Error from the decision model ({r.status_code}): {r.text[:300]}"
        rows.append((label, content if isinstance(content, str) else content[1], _answers(r.json())))
    csv_path = _save(folder, args.get("name"), questions, rows)
    return _summary(model, questions, rows, time.time() - t0, csv_path.relative_to(folder))


def _questions(qs):
    if not qs or not isinstance(qs, list):
        raise ValueError("give at least one question")
    out = []
    for q in qs[:8]:
        opts = [str(o) for o in q.get("options") or q.get("choices") or q.get("levels") or []]
        kind = q.get("type") or ("choice" if opts else "predicate")   # some models leave the type out
        item = {"type": kind, "name": str(q.get("name") or "").strip(), "instructions": str(q.get("instructions") or "").strip()}
        if kind == "choice":
            item["choices"] = opts
        elif kind == "score":
            item["levels"] = opts
        elif kind != "predicate":
            raise ValueError(f"question type '{kind}' does not exist: use predicate, choice or score")
        if kind != "predicate" and len(opts) < 2:
            raise ValueError(f"question '{item['name']}' needs at least two options")
        out.append(item)
    return out


def _pages(spec, count):
    if not spec:
        return range(count)
    pages = set()
    for part in str(spec).replace(" ", "").split(","):
        a, _, b = part.partition("-")
        lo, hi = int(a or 1), int(b or (a if not _ else count))
        pages.update(range(max(lo, 1) - 1, min(hi, count)))
    return sorted(pages)


def _items(folder, args):
    items = [(f"text {i + 1}", str(t)) for i, t in enumerate(args.get("texts") or []) if str(t).strip()]
    for rel in args.get("files") or []:
        f = workspace._safe(folder, rel)
        if not f.is_file():
            raise ValueError(f"'{rel}' is not a file in the workspace")
        ext, name = f.suffix.lower(), f.relative_to(folder)
        if ext in IMAGE_EXT:
            items.append((str(name), (f"data:{IMAGE_EXT[ext]};base64,{base64.b64encode(f.read_bytes()).decode()}", "")))
        elif ext == ".pdf":
            import pymupdf
            with pymupdf.open(f) as doc:
                for p in _pages(args.get("pages"), doc.page_count):
                    if len(items) >= MAX_ITEMS:
                        break
                    page = doc[p]
                    text = page.get_text().strip()
                    how = args.get("pdf_as") or "auto"
                    if how == "text" or (how == "auto" and len(text) >= 200):
                        items.append((f"{name} p.{p + 1}", text[:6000]))
                    else:
                        png = page.get_pixmap(dpi=110).tobytes("png")
                        items.append((f"{name} p.{p + 1}", (f"data:image/png;base64,{base64.b64encode(png).decode()}", text[:300])))
        elif ext in TEXT_EXT:
            parts = [p.strip() for p in re.split(r"\n\s*\n", f.read_text(errors="replace")) if p.strip()]
            parts = [x for p in parts for x in (p.splitlines() if len(p) > 1500 else [p]) if len(x.strip()) > 15]
            items += [(f"{name} #{i + 1}", p) for i, p in enumerate(parts)]
        else:
            raise ValueError(f"'{rel}' is not an image, PDF or text file")
    if len(items) > MAX_ITEMS:
        raise ValueError(f"{len(items)} items: the limit is {MAX_ITEMS} per call; split the work or give pages")
    return items


def _model(client, allow_load, wanted=None):
    """The decision model: the one asked for, else one already loaded, else the general d1 one (oMLX loads it,
    making room if needed)."""
    models = client.get("/v1/models/status", timeout=15).json().get("models", [])
    dec = [m for m in models if m.get("engine_type") == "decision"]
    if not dec:
        raise ValueError("the oMLX server has no decision model")
    if wanted:
        m = next((m for m in dec if m["id"].lower() == wanted.lower()), None)
        if not m:
            raise ValueError(f"'{wanted}' is not a decision model that oMLX can run. These are: "
                             + ", ".join(x["id"] for x in dec))
        if not m.get("loaded") and not allow_load:
            raise ValueError(f"{m['id']} is not loaded, and scheduled tasks never load models; load it in Models")
        return m["id"]
    loaded = [m for m in dec if m.get("loaded")]
    if loaded:
        return loaded[0]["id"]
    if not allow_load:
        raise ValueError("no decision model is loaded, and scheduled tasks never load models; load one in Models")
    general = sorted((m for m in dec if m["id"].lower().startswith("d1")), key=lambda m: m.get("estimated_size") or 0)
    return (general or dec)[0]["id"]


def _answers(data):
    out = {}
    for a in data.get("answers") or []:
        name = a.get("name")
        if a.get("type") == "predicate":
            out[name] = {"value": round(a.get("probability", 0), 3), "p": round(a.get("probability", 0), 3)}
        elif a.get("type") == "choice":
            p = next((x["probability"] for x in a.get("probabilities", []) if x.get("value") == a.get("choice")), None)
            out[name] = {"value": a.get("choice"), "p": round(p, 3) if p is not None else None}
        else:
            best = max(a.get("probabilities") or [{}], key=lambda x: x.get("probability", 0))
            out[name] = {"value": round(a.get("score", 0), 2), "level": best.get("label"), "p": round(best.get("probability", 0), 3)}
    return out


def _save(folder, name, questions, rows):
    stem = re.sub(r'[\\/:*?"<>|]+', "-", str(name or "")).strip() or time.strftime("decisions %Y-%m-%d %H%M%S")
    out = workspace._safe(folder, f"decisions/{stem}.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    head = ["item", "text"]
    for q in questions:
        n = q["name"]
        head += [f"{n} (probability)"] if q["type"] == "predicate" else \
            [n, f"{n} (probability)"] if q["type"] == "choice" else [f"{n} (score)", f"{n} (level)", f"{n} (probability)"]
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(head)
        for label, text, ans in rows:
            line = [label, " ".join(str(text).split())[:300]]
            for q in questions:
                a = ans.get(q["name"], {})
                line += [a.get("p")] if q["type"] == "predicate" else [a.get("value"), a.get("p")] \
                    if q["type"] == "choice" else [a.get("value"), a.get("level"), a.get("p")]
            w.writerow(line)
    return out


def _summary(model, questions, rows, secs, path):
    lines = [f"{model}: {len(rows)} items in {secs:.1f} s. The whole table is in {path}."]
    for q in questions:
        vals = [r[2].get(q["name"], {}) for r in rows]
        if q["type"] == "choice":
            counts = {}
            for v in vals:
                counts[v.get("value")] = counts.get(v.get("value"), 0) + 1
            lines.append(f"- {q['name']}: " + ", ".join(f"{k} {n}" for k, n in sorted(counts.items(), key=lambda x: -x[1])))
        elif q["type"] == "predicate":
            lines.append(f"- {q['name']}: {sum(v.get('p', 0) >= 0.5 for v in vals)} of {len(vals)} likely true (p ≥ 0.5)")
        else:
            lines.append(f"- {q['name']}: average {sum(v.get('value', 0) for v in vals) / max(len(vals), 1):.2f} "
                         f"on 0–{len(q['levels']) - 1}")
    first = questions[0]
    key = (lambda r: r[2].get(first["name"], {}).get("p") or 0) if first["type"] != "score" else \
        (lambda r: r[2].get(first["name"], {}).get("value") or 0)
    shown = sorted(rows, key=key, reverse=True) if len(rows) > 1 else rows
    lines.append(f"\nItems{' sorted by ' + first['name'] if len(rows) > 1 else ''}"
                 f"{f' (first {MAX_ROWS})' if len(rows) > MAX_ROWS else ''}:")
    for label, text, ans in shown[:MAX_ROWS]:
        parts = []
        for q in questions:
            a = ans.get(q["name"], {})
            parts.append(f"{q['name']} {a.get('p')}" if q["type"] == "predicate" else
                         f"{q['name']} {a.get('value')} ({a.get('p')})" if q["type"] == "choice" else
                         f"{q['name']} {a.get('value')} ({a.get('level')})")
        snippet = " ".join(str(text).split())[:90]
        lines.append(f"- {label}: {'; '.join(parts)}{f' | {snippet}' if snippet else ''}")
    return "\n".join(lines)
