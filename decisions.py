"""Decision models on the oMLX server (POST /v1/decisions).

A decision model does not write text: it answers typed questions about an input (yes/no, one of several options, a
level on a scale) with calibrated probabilities in one pass, in a fraction of a second. Here it answers the same
questions about many items (texts, images, PDF pages, paragraphs of a text file, frames of a video) and saves the
table as CSV. A few items are answered at once; many (a folder of photos, a video) run as a background job, one at a
time, that can be stopped and resumed: items already in the table are never asked again.
"""
import base64
import csv
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

import photos
import workspace

SYNC_MAX = 60            # more items than this (or any video) run as a background job
MAX_ITEMS = 20_000
MAX_ROWS = 40            # rows shown to the model; the CSV has them all
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".tif", ".tiff", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
TEXT_EXT = {".md", ".txt", ".csv"}
SIDES = {"low": 512, "medium": 768, "high": 1024}   # photos and frames are sent as JPEG of at most this side
BIN_DIRS = ["/opt/homebrew/bin", "/usr/local/bin"]   # an app opened from the Finder has a short PATH

# EmbeddingGemma 2 (an embedding model that also reads images) answers zero-shot: the picture is compared with a
# sentence for each option (cosine similarity, then softmax). An option called "other" competes as the closest of
# some everyday scenes; a yes/no statement competes with those scenes too.
EMBED_PREFIX = "task: classification | query: "
EMBED_CONTRAST = 100   # softmax temperature on cosine similarities
OTHER_NAMES = {"other", "otra", "otro", "otras", "otros", "none", "ninguna", "ninguno", "nada", "else", "resto",
               "something else", "otra cosa", "nothing"}
SCENES = ["a photo of food on a plate", "a photo of an animal", "a screenshot of a phone or computer screen",
          "a landscape", "a photo of a building", "a photo of an object", "a photo of a document or text",
          "a photo of a room", "a photo of a car", "a photo of plants or flowers", "a photo of people", "a selfie",
          "a group photo of people posing"]
EMBEDDERS = set()   # ids of the embedding models in use as decision models
_vectors = {}       # (model, sentence) -> unit vector

TOOLS = [{"type": "function", "function": {
    "name": "decide",
    "description": "Answer the same short questions about many items at once with a small decision model on the oMLX "
                   "server: no text is written, each answer comes with its probability, and each item takes a fraction "
                   "of a second. Use it to sort or filter many things before reading them: which of 200 headlines, "
                   "papers or transcript parts matter, which pages of a PDF are the cash-flow statement, the sector of "
                   "a company, which photos show a dog, what people do in each part of a video. Items are texts, or "
                   "workspace files: images, PDFs (one item per page), .md/.txt (one item per paragraph) and videos "
                   "(one frame every few seconds), or a whole folder of photos and videos. The table is saved as CSV "
                   "in decisions/. More than 60 items, or a video, run as a background job: the call returns at once, "
                   "the user sees the progress and gets a notification, and decide_jobs gives the result.",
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
        "files": {"type": "array", "items": {"type": "string"},
                  "description": "Workspace files: images, PDF, .md, .txt, videos."},
        "folder": {"type": "string", "description": "A workspace folder: all its photos and videos, subfolders too."},
        "photos": {"type": "string", "description": "The user's Photos app (iCloud photos too): 'all' for the whole "
                                                  "library, or the name of an album. Use limit to try a few first."},
        "since": {"type": "string", "description": "Photos app: only photos taken from this date on (YYYY-MM-DD)."},
        "until": {"type": "string", "description": "Photos app: only photos taken up to this date (YYYY-MM-DD)."},
        "every_seconds": {"type": "number", "description": "Videos: one frame every this many seconds. Default 5."},
        "detail": {"type": "string", "enum": ["low", "medium", "high"],
                   "description": "Photos and video frames. low: 3 times faster, enough for what is in the picture. "
                                  "medium (default). high: small details such as faces, expressions or text."},
        "limit": {"type": "integer", "description": "Only this many items, e.g. 20 to try it on part of a big "
                                                   "folder. With random, a random sample."},
        "random": {"type": "boolean", "description": "With limit: pick the items at random instead of the first ones."},
        "pages": {"type": "string", "description": "PDF pages, e.g. '1-40'. Default: all."},
        "pdf_as": {"type": "string", "enum": ["auto", "text", "image"],
                   "description": "How the model sees PDF pages. auto (default): the text, or the image when a page "
                                  "has almost no text (scans). image: to judge tables and layout."},
        "name": {"type": "string", "description": "Name of the CSV file. A job with the name of an existing table "
                                                 "only adds the items that are not in it yet (e.g. new photos)."},
        "model": {"type": "string", "description": "Decision model to use, only if the user names one. Default: the "
                  "user's choice, else one already loaded, else d1. EmbeddingGemma (an embedding model) also works: "
                  "then write every option and yes/no statement as a short ENGLISH description of the picture ('a "
                  "person riding a bicycle', 'a photo of a dog', 'a screenshot of a phone screen'); an option called "
                  "'other' covers the rest. It is good at what the picture is about (activity, main subject, kind of "
                  "photo, facial expression), not at small details such as someone far away, and it has no score "
                  "questions."}},
        "required": ["questions"]}}},
    {"type": "function", "function": {
        "name": "decide_jobs",
        "description": "The background decide jobs: their progress, or the result of a finished one (counts and the "
                       "top rows; the CSV has them all). Can also stop or resume a job.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "stop", "resume"], "description": "Default list."},
            "id": {"type": "string", "description": "Job id, for stop and resume (or to see only that job)."}}}}},
]
PHOTO_TOOLS = [{"type": "function", "function": {
    "name": "photos_album",
    "description": "Put in an album of the user's Photos app the photos of a decide table that meet a condition "
                   "(e.g. the photos with a dog). The album is created if it does not exist. Only when the user asks "
                   "for an album: it changes their Photos library (it only adds; it never deletes or edits photos).",
    "parameters": {"type": "object", "properties": {
        "table": {"type": "string", "description": "Name of the decide table (CSV in decisions/), made from the Photos app."},
        "question": {"type": "string", "description": "Name of the question (column) to filter by."},
        "value": {"type": "string", "description": "For a choice question: the option, e.g. 'horse riding'."},
        "min": {"type": "number", "description": "Lowest probability (yes/no or choice) or score. Default 0.5 for "
                                                 "yes/no questions."},
        "album": {"type": "string", "description": "Album title, e.g. 'Dogs'."}},
        "required": ["table", "question", "album"]}}}]
PHOTO_TOOLS.append({"type": "function", "function": {
    "name": "photos_albums",
    "description": "List the albums of the user's Photos app, with how many photos and videos each has.",
    "parameters": {"type": "object", "properties": {}}}})
NAMES = {t["function"]["name"] for t in TOOLS + PHOTO_TOOLS}

JOBS_DIR = None
_client_fn = _notify = None
_jobs, _queue, _lock = {}, [], threading.Lock()
_worker = None


# ---------- entry points ----------
def run(client, root, args, allow_load=True, preferred=None, lang="en", name="decide"):
    if name == "decide_jobs":
        return jobs_tool(args)
    if name == "photos_album":
        return album_tool(_root(root), args)
    if name == "photos_albums":
        try:
            found = photos.albums()
        except RuntimeError as e:
            return f"Error: {e}"
        total = len(photos.list_assets(None, media="all"))
        mine = [a for a in found if not a.get("smart")]
        auto = [a for a in found if a.get("smart")]
        return (f"The library has {total} photos and videos (use photos: 'all').\n"
                f"Albums made by the user: " + (", ".join(f"{a['title']} ({a['count']})" for a in mine) or "none") +
                "\nAlbums made by Photos: " + (", ".join(f"{a['title']} ({a['count']})" for a in auto) or "none"))
    if client is None:
        return "Error: there is no oMLX server configured."
    folder = _root(root)
    try:
        questions = _questions(args.get("questions"))
        specs = _specs(folder, args)
        model = _model(client, allow_load, str(args.get("model") or "").strip() or preferred)
    except (ValueError, OSError) as e:
        return f"Error: {e}"
    if not specs:
        return "Error: give texts, files or a folder to decide about."
    if model in EMBEDDERS and any(q["type"] == "score" for q in questions):
        return f"Error: {model} is an embedding model and has no score questions: use options, or a decision model."
    out = _csv_path(folder, args.get("name"))
    if out.exists() and len(specs) > SYNC_MAX and _first_line(out) != _header(questions):
        return f"Error: {out.relative_to(folder)} already has a table with other questions: choose another name."
    if len(specs) > SYNC_MAX or any(s["kind"] == "video" for s in specs):
        if args.get("random") and args.get("limit"):
            args = {**args, "_only": [x["label"] for x in specs]}
        return start_job(folder, args, questions, model, out, len(specs), allow_load, lang)
    t0, loader, unread = time.time(), Loader(), 0
    loader.plan = specs
    try:
        with _Table(out, questions, fresh=True) as table:
            for spec in specs:
                content, snippet = loader.load(spec)
                if content is None:
                    unread += 1
                    continue
                table.add(spec["label"], snippet, _ask(client, model, questions, content))
    except RuntimeError as e:
        return f"Error: {e}"
    finally:
        loader.close()
    return _summary(model, questions, _read_rows(out, questions), time.time() - t0, out.relative_to(folder), unread)


def _root(root):
    folder = Path(root or workspace.DEFAULT_ROOT).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    return folder.resolve()


def _ask(client, model, questions, content):
    if model in EMBEDDERS:
        return _ask_embedder(client, model, questions, content)
    body = {"model": model, "questions": questions,
            "input": content if isinstance(content, str) else
            [{"role": "user", "content": [{"type": "input_image", "image_url": content["image"]}]}]}
    r = client.post("/v1/decisions", json=body, timeout=300)
    if r.status_code != 200:
        raise RuntimeError(f"the decision model answered {r.status_code}: {r.text[:300]}")
    return _answers(r.json())


def _unit(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _embed(client, model, body):
    r = client.post("/v1/embeddings", json={"model": model, **body}, timeout=300)
    if r.status_code != 200:
        raise RuntimeError(f"the embedding model answered {r.status_code}: {r.text[:300]}")
    return [_unit(d["embedding"]) for d in r.json()["data"]]


def _sentences(client, model, texts):
    missing = [t for t in dict.fromkeys(texts) if (model, t) not in _vectors]
    if missing:
        for t, v in zip(missing, _embed(client, model, {"input": [EMBED_PREFIX + t for t in missing]})):
            _vectors[(model, t)] = v
    return [_vectors[(model, t)] for t in texts]


def _softmax(sims):
    top = max(sims)
    e = [math.exp(EMBED_CONTRAST * (s - top)) for s in sims]
    return [x / sum(e) for x in e]


def _ask_embedder(client, model, questions, content):
    item = {"input": [EMBED_PREFIX + content]} if isinstance(content, str) else {"items": [{"image": content["image"]}]}
    v = _embed(client, model, item)[0]
    scenes = _sentences(client, model, SCENES)
    other = max(_dot(v, s) for s in scenes)
    out = {}
    for q in questions:
        if q["type"] == "choice":
            vecs = _sentences(client, model, q["choices"])
            sims = [other if c.strip().lower() in OTHER_NAMES else _dot(v, e) for c, e in zip(q["choices"], vecs)]
            p = _softmax(sims)
            i = max(range(len(p)), key=p.__getitem__)
            out[q["name"]] = {"value": q["choices"][i], "p": round(p[i], 3)}
        else:   # yes/no: the statement against the everyday scenes that do not mean almost the same
            e = _sentences(client, model, [q["instructions"]])[0]
            rivals = [_dot(v, s) for s in scenes if _dot(e, s) < 0.9]
            p = round(_softmax([_dot(v, e), *rivals])[0], 3)
            out[q["name"]] = {"value": p, "p": p}
    return out


def _is_embedder(m):
    return m.get("engine_type") == "embedding" and str(m.get("config_model_type") or "").startswith("embedding_gemma")


# ---------- items: described first, loaded one by one (a thousand photos do not fit in memory) ----------
def _specs(folder, args):
    specs = [{"label": f"text {i + 1}", "kind": "text", "text": str(t)}
             for i, t in enumerate(args.get("texts") or []) if str(t).strip()]
    files = [workspace._safe(folder, rel) for rel in args.get("files") or []]
    for f in files:
        if not f.is_file():
            raise ValueError(f"'{f.relative_to(folder) if folder in f.parents else f}' is not a file in the workspace")
    if args.get("folder"):
        base = workspace._safe(folder, args["folder"])
        if not base.is_dir():
            raise ValueError(f"'{args['folder']}' is not a folder in the workspace")
        files += sorted(p for p in base.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXT | VIDEO_EXT
                        and not any(x.startswith(".") for x in p.relative_to(base).parts))
    every = max(float(args.get("every_seconds") or 5), 0.5)
    side = SIDES.get(args.get("detail"), SIDES["medium"])
    if args.get("photos"):
        if not photos.available():
            raise ValueError("the Photos helper is not installed (run install.sh with the Xcode command line tools)")
        name = str(args["photos"]).strip()
        try:
            found = photos.list_assets(None if name.lower() in ("all", "todas", "todo") else name,
                                       args.get("since"), args.get("until"))
        except RuntimeError as e:
            raise ValueError(str(e))
        specs += [{"label": f"Photos/{a['file']} · {a['date']} · {a['id'][:8]}", "kind": "photo", "id": a["id"],
                   "side": side} for a in found]
    for f in files:
        ext, name = f.suffix.lower(), str(f.relative_to(folder))
        if ext in IMAGE_EXT:
            specs.append({"label": name, "kind": "image", "file": str(f), "side": side})
        elif ext in VIDEO_EXT:
            secs = _duration(f)
            specs += [{"label": f"{name} @ {_clock(i * every)}", "kind": "video", "file": str(f), "frame": i,
                       "every": every, "side": side} for i in range(max(math.ceil(secs / every), 1))]
        elif ext == ".pdf":
            import pymupdf
            with pymupdf.open(f) as doc:
                specs += [{"label": f"{name} p.{p + 1}", "kind": "pdf", "file": str(f), "page": p,
                           "as": args.get("pdf_as") or "auto"} for p in _pages(args.get("pages"), doc.page_count)]
        elif ext in TEXT_EXT:
            parts = [p.strip() for p in re.split(r"\n\s*\n", f.read_text(errors="replace")) if p.strip()]
            parts = [x for p in parts for x in (p.splitlines() if len(p) > 1500 else [p]) if len(x.strip()) > 15]
            specs += [{"label": f"{name} #{i + 1}", "kind": "text", "text": p} for i, p in enumerate(parts)]
        else:
            raise ValueError(f"'{name}' is not an image, video, PDF or text file")
    if args.get("_only"):   # a random sample already chosen (so a resumed job asks about the same items)
        only = set(args["_only"])
        specs = [x for x in specs if x["label"] in only]
    limit = int(args.get("limit") or 0)
    if 0 < limit < len(specs) and not args.get("_only"):
        if args.get("random"):
            import random
            keep = set(random.sample(range(len(specs)), limit))
            specs = [x for i, x in enumerate(specs) if i in keep]
        else:
            specs = specs[:limit]
    if len(specs) > MAX_ITEMS:
        raise ValueError(f"{len(specs):,} items: the limit is {MAX_ITEMS:,}; give a smaller folder or fewer pages")
    return specs


class Loader:
    """Turns an item into what the model sees: text, or a JPEG as a data URL."""

    PHOTO_BATCH = 30   # photos are exported from the Photos app this many at a time

    def __init__(self):
        self.pdfs, self.frames = {}, {}
        self.plan, self.photo_files, self.photo_dir = [], {}, None

    def load(self, spec):
        kind = spec["kind"]
        if kind == "photo":
            if spec["id"] not in self.photo_files:
                self._export_from(spec)
            f = self.photo_files.get(spec["id"])
            snippet = f"photos:{spec['id']}"   # kept in the table, to make an album from it later
            return ({"image": _data_url(f.read_bytes())}, snippet) if f and f.exists() else (None, snippet)
        if kind == "text":
            return spec["text"][:6000], spec["text"]
        if kind == "image":
            jpg = _jpeg(Path(spec["file"]), spec["side"])
            return ({"image": _data_url(jpg)}, "") if jpg else (None, "")
        if kind == "pdf":
            import pymupdf
            doc = self.pdfs.get(spec["file"]) or self.pdfs.setdefault(spec["file"], pymupdf.open(spec["file"]))
            page = doc[spec["page"]]
            text = page.get_text().strip()
            if spec["as"] == "text" or (spec["as"] == "auto" and len(text) >= 200):
                return text[:6000], text
            return {"image": _data_url(page.get_pixmap(dpi=110).tobytes("png"), "image/png")}, text[:300]
        folder = self.frames.get(spec["file"]) or self._extract(spec)
        frame = Path(folder) / f"{spec['frame'] + 1:06d}.jpg"
        return ({"image": _data_url(frame.read_bytes())}, "") if frame.exists() else (None, "")

    def _export_from(self, spec):
        """Export this photo and the next ones of the plan in one call to the helper (it starts in about a second)."""
        if self.photo_dir is None:
            self.photo_dir = tempfile.mkdtemp(prefix="omlx-photos-")
        ids = [spec["id"]]
        start = next((i for i, s in enumerate(self.plan) if s is spec), len(self.plan))
        ids += [s["id"] for s in self.plan[start + 1:] if s["kind"] == "photo" and s["id"] not in self.photo_files]
        ids = ids[:self.PHOTO_BATCH]
        batch = Path(tempfile.mkdtemp(dir=self.photo_dir))
        photos.export(ids, spec["side"], batch)
        for i, pid in enumerate(ids):
            self.photo_files[pid] = batch / f"{i}.jpg"

    def _extract(self, spec):
        """All the frames of a video at once (much faster than seeking one by one), in a temporary folder."""
        out = tempfile.mkdtemp(prefix="omlx-frames-")
        subprocess.run([_tool("ffmpeg"), "-loglevel", "error", "-i", spec["file"], "-vf",
                        f"fps=1/{spec['every']},scale='min({spec['side']},iw)':-2", "-q:v", "4", f"{out}/%06d.jpg"],
                       check=False, timeout=3600)
        self.frames[spec["file"]] = out
        return out

    def close(self):
        for d in self.pdfs.values():
            d.close()
        for d in [*self.frames.values(), self.photo_dir]:
            if d:
                shutil.rmtree(d, ignore_errors=True)


def _jpeg(f, side):
    """A JPEG of at most `side` pixels (HEIC from the iPhone too), with macOS's sips."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "x.jpg"
        r = subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "80", "-Z", str(side),
                            str(f), "--out", str(out)], capture_output=True, timeout=60)
        return out.read_bytes() if r.returncode == 0 and out.exists() else None


def _data_url(data, mime="image/jpeg"):
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def _tool(name):
    found = shutil.which(name) or next((f"{d}/{name}" for d in BIN_DIRS if Path(f"{d}/{name}").exists()), None)
    if not found:
        raise ValueError(f"{name} is not installed (brew install ffmpeg); it is needed for videos")
    return found


def _duration(f):
    r = subprocess.run([_tool("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True, timeout=60)
    try:
        return float(r.stdout.strip())
    except ValueError:
        raise ValueError(f"'{f.name}' could not be read as a video")


def _clock(secs):
    secs = int(secs)
    return f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}" if secs >= 3600 else f"{secs // 60:02d}:{secs % 60:02d}"


# ---------- the table ----------
def _csv_path(folder, name):
    stem = re.sub(r'[\\/:*?"<>|]+', "-", str(name or "")).strip() or time.strftime("decisions %Y-%m-%d %H%M%S")
    return workspace._safe(folder, f"decisions/{stem}.csv")


def _header(questions):
    head = ["item", "text"]
    for q in questions:
        n = q["name"]
        head += [f"{n} (probability)"] if q["type"] == "predicate" else \
            [n, f"{n} (probability)"] if q["type"] == "choice" else [f"{n} (score)", f"{n} (level)", f"{n} (probability)"]
    return head


class _Table:
    """The CSV, written row by row so that nothing is lost if the work stops."""

    def __init__(self, path, questions, fresh):
        self.path, self.questions, self.fresh = path, questions, fresh

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.fresh or not self.path.exists()
        self.f = self.path.open("w" if new else "a", newline="", encoding="utf-8")
        self.w = csv.writer(self.f)
        if new:
            self.w.writerow(_header(self.questions))
        return self

    def add(self, label, text, ans):
        line = [label, " ".join(str(text).split())[:300]]
        for q in self.questions:
            a = ans.get(q["name"], {})
            line += [a.get("p")] if q["type"] == "predicate" else [a.get("value"), a.get("p")] \
                if q["type"] == "choice" else [a.get("value"), a.get("level"), a.get("p")]
        self.w.writerow(line)
        self.f.flush()

    def __exit__(self, *exc):
        self.f.close()


def _read_rows(path, questions):
    """The table back as (label, text, answers), for the summary."""
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if not rows:
        return []
    col = {h: i for i, h in enumerate(rows[0])}
    num = lambda x: float(x) if x not in ("", None) else None
    out = []
    for r in rows[1:]:
        ans = {}
        for q in questions:
            n = q["name"]
            get = lambda h: r[col[h]] if h in col and col[h] < len(r) else ""
            if q["type"] == "predicate":
                p = num(get(f"{n} (probability)"))
                ans[n] = {"value": p, "p": p}
            elif q["type"] == "choice":
                ans[n] = {"value": get(n), "p": num(get(f"{n} (probability)"))}
            else:
                ans[n] = {"value": num(get(f"{n} (score)")), "level": get(f"{n} (level)"), "p": num(get(f"{n} (probability)"))}
        out.append((r[0], r[1] if len(r) > 1 else "", ans))
    return out


def album_tool(folder, args):
    try:
        path = _csv_path(folder, args.get("table"))
        if not path.exists():
            return f"Error: there is no table {path.relative_to(folder)}."
        with path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        q, value = str(args.get("question") or "").strip(), str(args.get("value") or "").strip()
        head = rows[0].keys() if rows else []
        num = lambda x: float(x) if x not in ("", None) else -1.0
        if q in head:   # a choice question
            low = float(args.get("min") or 0)
            ok = lambda r: r[q].strip().lower() == value.lower() and num(r.get(f"{q} (probability)")) >= low
        elif f"{q} (probability)" in head:   # yes/no
            low = float(args.get("min") if args.get("min") is not None else 0.5)
            ok = lambda r: num(r[f"{q} (probability)"]) >= low
        elif f"{q} (score)" in head:
            low = float(args.get("min") or 0)
            ok = lambda r: num(r[f"{q} (score)"]) >= low
        else:
            return f"Error: the table has no question '{q}'."
        ids = [r["text"][len("photos:"):] for r in rows if r.get("text", "").startswith("photos:") and ok(r)]
        if not ids:
            return "No photos of the Photos app meet that condition in this table (it must be made from the Photos app)."
        d = photos.add_to_album(str(args.get("album") or "").strip(), ids)
        return f"OK: {d['added']} photos added to the album \"{args['album']}\"{' (new album)' if d.get('created') else ''}."
    except (ValueError, RuntimeError, OSError) as e:
        return f"Error: {e}"


# ---------- background jobs ----------
def setup(data_dir, client_fn, notify_fn):
    """Called once by the app: where jobs are kept, how to reach oMLX and how to notify."""
    global JOBS_DIR, _client_fn, _notify
    JOBS_DIR = Path(data_dir) / "decision_jobs"
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    _client_fn, _notify = client_fn, notify_fn
    for f in sorted(JOBS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)[-30:]:
        try:
            job = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if job.get("status") in ("running", "queued"):   # the app was closed while it ran
            job["status"] = "interrupted"
            _save_job(job)
        _jobs[job["id"]] = job


def start_job(folder, args, questions, model, out, total, allow_load, lang):
    if JOBS_DIR is None:
        return "Error: background jobs are not available."
    with _lock:
        if any(j["csv"] == str(out) and j["status"] in ("running", "queued") for j in _jobs.values()):
            return f"Error: a job is already writing {out.relative_to(folder)}."
    job = {"id": uuid.uuid4().hex[:8], "name": out.stem, "csv": str(out), "root": str(folder), "args": args,
           "questions": questions, "model": model, "allow_load": allow_load, "lang": lang, "status": "queued",
           "total": total, "done": 0, "created": time.time(), "updated": time.time()}
    _enqueue(job)
    busy = sum(j["status"] == "running" for j in _jobs.values() if j["id"] != job["id"])
    return (f"Started background job {job['id']} ({model}): {total:,} items → {out.relative_to(folder)}"
            f"{' (it waits for the job that is running)' if busy else ''}. Items already in that table are not asked "
            f"again. The user sees the progress and gets a notification at the end. Do not wait for it: tell the "
            f"user, and use decide_jobs to see the result when they ask.")


def _enqueue(job):
    global _worker
    with _lock:
        job["status"] = "queued"
        _jobs[job["id"]] = job
        _queue.append(job["id"])
        _save_job(job)
        if not (_worker and _worker.is_alive()):
            _worker = threading.Thread(target=_work, daemon=True)
            _worker.start()


def _work():
    while True:
        with _lock:
            if not _queue:
                return
            job = _jobs[_queue.pop(0)]
        if job.get("status") == "queued":
            _run_job(job)


def _run_job(job):
    job.update(status="running", started=time.time(), error=None)
    _save_job(job)
    folder, out = Path(job["root"]), Path(job["csv"])
    questions, loader = job["questions"], Loader()
    try:
        specs = _specs(folder, job["args"])
        done = {r[0] for r in _read_rows(out, questions)} if out.exists() else set()
        if out.exists() and _first_line(out) != _header(questions):
            raise ValueError(f"{out.name} already has a table with other questions: give the job another name")
        todo = [s for s in specs if s["label"] not in done]
        loader.plan = todo
        job.update(total=len(specs), done=len(specs) - len(todo), skipped=len(specs) - len(todo))
        client = _client_fn()
        if client is None:
            raise ValueError("there is no oMLX server configured")
        _model(client, job["allow_load"], job["model"])   # still there, and loaded if it must be
        t0, n = time.time(), 0
        with _Table(out, questions, fresh=False) as table:
            for spec in todo:
                if job.get("_stop"):
                    job["status"] = "stopped"
                    break
                content, snippet = loader.load(spec)
                if content is not None:
                    table.add(spec["label"], snippet, _ask(client, job["model"], questions, content))
                else:
                    job["unread"] = job.get("unread", 0) + 1
                n += 1
                job["done"] += 1
                job["eta"] = round((time.time() - t0) / n * (len(todo) - n))
                if n % 5 == 0:
                    _save_job(job)
        if job["status"] == "running":
            job["status"] = "done"
            job["summary"] = _summary(job["model"], questions, _read_rows(out, questions), time.time() - t0,
                                      out.relative_to(folder), job.get("unread", 0))
    except Exception as e:   # the job must end with a clear state whatever happens
        job.update(status="error", error=str(e))
    finally:
        loader.close()
        job.pop("_stop", None)
        job["updated"] = time.time()
        _save_job(job)
    if _notify and job["status"] in ("done", "error"):
        es = job.get("lang", "en").startswith("es")
        title = ("Clasificación terminada" if es else "Decide job finished") if job["status"] == "done" else \
            ("La clasificación falló" if es else "Decide job failed")
        _notify(title, f"{job['name']}: {job['done']:,}/{job['total']:,}" + (f" · {job['error']}" if job.get("error") else ""))


def _first_line(path):
    with path.open(newline="", encoding="utf-8") as f:
        return next(csv.reader(f), [])


def _save_job(job):
    if JOBS_DIR:
        (JOBS_DIR / f"{job['id']}.json").write_text(json.dumps({k: v for k, v in job.items() if not k.startswith("_")},
                                                               ensure_ascii=False))


def public_jobs():
    """For the progress bar in the window."""
    with _lock:
        recent = sorted(_jobs.values(), key=lambda j: j.get("updated", 0), reverse=True)[:10]
        return [{k: j.get(k) for k in ("id", "name", "status", "done", "total", "eta", "error", "model", "csv")}
                for j in recent]


def stop(job_id):
    job = _jobs.get(job_id)
    if not job:
        return False
    if job["status"] == "running":
        job["_stop"] = True
    elif job["status"] == "queued":
        job["status"] = "stopped"
        _save_job(job)
    return True


def resume(job_id):
    job = _jobs.get(job_id)
    if not job or job["status"] in ("running", "queued"):
        return False
    job["allow_load"] = True   # resumed by the user
    _enqueue(job)
    return True


def dismiss(job_id):
    job = _jobs.pop(job_id, None)
    if job and job["status"] in ("running", "queued"):
        _jobs[job_id] = job
        return False
    if JOBS_DIR:
        (JOBS_DIR / f"{job_id}.json").unlink(missing_ok=True)
    return True


def jobs_tool(args):
    action, jid = args.get("action") or "list", str(args.get("id") or "").strip()
    if action in ("stop", "resume"):
        ok = (stop if action == "stop" else resume)(jid)
        return f"OK: job {jid} {'stopping' if action == 'stop' else 'resumed'}." if ok else \
            f"Error: no job {jid} that can be {'stopped' if action == 'stop' else 'resumed'}."
    jobs = [j for j in sorted(_jobs.values(), key=lambda j: j.get("updated", 0), reverse=True)
            if not jid or j["id"] == jid][:10]
    if not jobs:
        return "There are no decide jobs."
    lines = []
    for j in jobs:
        line = f"- {j['id']} · {j['name']} · {j['status']} · {j.get('done', 0):,}/{j.get('total', 0):,} · {j['model']}"
        if j["status"] == "running" and j.get("eta") is not None:
            line += f" · about {max(1, round(j['eta'] / 60))} min left"
        if j.get("error"):
            line += f" · {j['error']}"
        lines.append(line)
        if j["status"] == "done" and (jid or j is jobs[0]) and j.get("summary"):
            lines.append(j["summary"])
    return "\n".join(lines)


# ---------- questions, model, answers, summary ----------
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


def _model(client, allow_load, wanted=None):
    """The decision model: the one asked for, else one already loaded, else the general d1 one (oMLX loads it,
    making room if needed)."""
    models = client.get("/v1/models/status", timeout=15).json().get("models", [])
    dec = [m for m in models if m.get("engine_type") == "decision"]
    if not dec and not wanted:
        raise ValueError("the oMLX server has no decision model")
    if wanted:
        m = next((m for m in dec + [x for x in models if _is_embedder(x)] if m["id"].lower() == wanted.lower()), None)
        if m and _is_embedder(m):
            EMBEDDERS.add(m["id"])
        if not m:
            raise ValueError(f"'{wanted}' is not a decision model that oMLX can run. These are: "
                             + ", ".join(x["id"] for x in dec + [x for x in models if _is_embedder(x)]))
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


def _summary(model, questions, rows, secs, path, unread=0):
    if unread and not rows:
        return (f"Error: none of the {unread} items could be read (photos the Photos app did not give, files that "
                "could not be opened), so nothing was classified. This says nothing about what they show.")
    lines = [f"{model}: {len(rows)} items in {secs:.1f} s. The whole table is in {path}."]
    if unread:
        lines.append(f"({unread} items could not be read and are not in the table.)")
    for q in questions:
        vals = [r[2].get(q["name"], {}) for r in rows]
        if q["type"] == "choice":
            counts = {}
            for v in vals:
                counts[v.get("value")] = counts.get(v.get("value"), 0) + 1
            lines.append(f"- {q['name']}: " + ", ".join(f"{k} {n}" for k, n in sorted(counts.items(), key=lambda x: -x[1])))
        elif q["type"] == "predicate":
            lines.append(f"- {q['name']}: {sum((v.get('p') or 0) >= 0.5 for v in vals)} of {len(vals)} likely true (p ≥ 0.5)")
        else:
            lines.append(f"- {q['name']}: average {sum(v.get('value') or 0 for v in vals) / max(len(vals), 1):.2f} "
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
