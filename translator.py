"""Document translation (PDF/EPUB in, PDF and/or EPUB out) with a model served by oMLX.

Pipeline: extract Markdown with images (pymupdf4llm) -> split into chunks -> translate each
chunk with the model (with quality checks and retries) -> build a PDF (pymupdf.Story) and/or
an EPUB (zip).
"""
import hashlib
import html
import json
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html.entities import name2codepoint
from pathlib import Path

import markdown
import pymupdf
import pymupdf4llm

CHUNK_CHARS = 4000      # size of each chunk sent to the model
WORKERS = 3             # chunks translated in parallel (oMLX batches them)
OUT_DIR = Path.home() / "Downloads"
JOBS = {}
_client_fn = None
TR_DIR = None   # each job keeps its source and every translated chunk here, so it can resume after a restart

PROMPT = (
    "You are a professional translator. Translate the Markdown text sent by the user into {lang}.\n"
    "Rules:\n"
    "- Return ONLY the translation: no comments, notes, explanations or introductory sentences.\n"
    "- Translate all of the text, without summarising or leaving anything out.\n"
    "- Keep the Markdown formatting exactly: headings (#), lists, tables, bold, italics and links.\n"
    "- Leave [[IMG n]] markers, URLs, code, formulas and numbers untouched.\n"
    "- If a passage is already in {lang}, leave it as it is."
)
STRICT = ("\n\nIMPORTANT: write only in {lang}. Do not mix in other languages, do not use Chinese, Japanese "
          "or Korean characters, and do not skip any sentence.")

LANG_CODES = {
    "castellano": "es", "español": "es", "espanol": "es", "spanish": "es", "inglés": "en", "ingles": "en",
    "english": "en", "francés": "fr", "frances": "fr", "french": "fr", "alemán": "de", "aleman": "de",
    "german": "de", "italiano": "it", "italian": "it", "portugués": "pt", "portugues": "pt", "portuguese": "pt",
    "catalán": "ca", "catalan": "ca", "gallego": "gl", "euskera": "eu", "neerlandés": "nl", "holandés": "nl",
    "ruso": "ru", "chino": "zh", "japonés": "ja", "japones": "ja", "coreano": "ko", "árabe": "ar", "arabe": "ar",
    "dutch": "nl", "russian": "ru", "chinese": "zh", "japanese": "ja", "korean": "ko", "arabic": "ar",
    "galician": "gl", "basque": "eu", "polish": "pl", "polaco": "pl", "swedish": "sv", "sueco": "sv",
    "turkish": "tr", "turco": "tr", "greek": "el", "griego": "el", "hindi": "hi", "ukrainian": "uk", "ucraniano": "uk",
}
TOC_TITLE = {"es": "Índice", "en": "Contents", "fr": "Table des matières", "de": "Inhalt", "it": "Indice",
             "pt": "Índice", "ca": "Índex", "gl": "Índice", "nl": "Inhoud"}

CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")

PDF_CSS = """
body { font-family: serif; font-size: 11pt; line-height: 1.45; text-align: justify; }
h1 { font-size: 19pt; margin: 14pt 0 8pt 0; text-align: left; }
h2 { font-size: 15pt; margin: 12pt 0 6pt 0; text-align: left; }
h3, h4, h5, h6 { font-size: 12.5pt; margin: 10pt 0 5pt 0; text-align: left; }
p { margin: 0 0 7pt 0; }
li { margin: 0 0 3pt 0; }
table { border-collapse: collapse; margin: 6pt 0; }
th, td { border: 0.5pt solid #888888; padding: 3pt; font-size: 9.5pt; text-align: left; }
code, pre { font-family: monospace; font-size: 9pt; }
blockquote { margin-left: 18pt; color: #444444; }
img { width: 100%; }
"""

EPUB_CSS = """body { font-family: serif; line-height: 1.5; margin: 0 4%; }
h1, h2, h3 { line-height: 1.25; }
img { max-width: 100%; }
table { border-collapse: collapse; } th, td { border: 1px solid #999; padding: .25em .4em; }
pre { white-space: pre-wrap; font-size: .85em; }
"""


class Cancelled(Exception):
    pass


def lang_code(lang):
    return LANG_CODES.get(lang.strip().lower(), "und")


def split_chunks(text, size=CHUNK_CHARS):
    out, cur = [], ""
    for p in re.split(r"\n{2,}", text):
        p = p.strip()
        if not p:
            continue
        while len(p) > size:  # huge paragraph: cut at a sentence boundary
            cut = p.rfind(". ", 0, size)
            cut = cut + 1 if cut > size // 2 else size
            if cur:
                out.append(cur)
                cur = ""
            out.append(p[:cut])
            p = p[cut:].lstrip()
        if cur and len(cur) + len(p) + 2 > size:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        out.append(cur)
    return out


def unique_path(path):
    n = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


def to_xhtml(body):
    """python-markdown HTML -> valid XHTML for EPUB (or None if it cannot be fixed)."""
    body = re.sub(r"<(br|hr|img)([^>]*?)\s*/?>", r"<\1\2 />", body)
    body = re.sub(r"&(\w+);", lambda m: m.group(0) if m.group(1) in ("amp", "lt", "gt", "quot", "apos")
                  else f"&#{name2codepoint[m.group(1)]};" if m.group(1) in name2codepoint else f"&amp;{m.group(1)};", body)
    try:
        ET.fromstring(f"<div>{body}</div>")
        return body
    except ET.ParseError:
        return None


class Job:
    def __init__(self, data, name, lang, fmt, model, extra, client, job_id=None):
        self.id = job_id or uuid.uuid4().hex[:10]
        self.data, self.name, self.lang, self.fmt = data, name, lang.strip(), fmt
        self.model, self.extra, self.client = model, extra, client
        self.status, self.phase, self.error = "running", "reading", None
        self.pages = 0
        self.done = self.total = 0
        self.outputs = []
        self.warnings = []
        self.cancel = False
        self.lock = threading.Lock()
        self.started = time.time()
        self.finished = None

    def info(self):
        return {"id": self.id, "name": self.name, "lang": self.lang, "fmt": self.fmt, "model": self.model,
                "status": self.status, "phase": self.phase, "pages": self.pages, "error": self.error, "done": self.done,
                "total": self.total, "warnings": sorted(self.warnings, key=lambda w: w["chunk"]), "outputs": [str(p) for p in self.outputs], "started": self.started,
                "elapsed": (self.finished or time.time()) - self.started}

    # ---------- kept on disk ----------
    @property
    def dir(self):
        return TR_DIR / self.id if TR_DIR else None

    def save_meta(self):
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)
            meta = {**self.info(), "extra": self.extra, "finished": self.finished}
            (self.dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False))

    def chunk_file(self, idx):
        return self.dir / "chunks" / f"{idx:05d}.json" if self.dir else None

    def run(self):
        tmp = Path(tempfile.mkdtemp(prefix="omlx-trad-"))
        if self.dir and self.data is not None and not (self.dir / "source").exists():
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "source").write_bytes(self.data)
        if self.data is None and self.dir and (self.dir / "source").exists():   # resumed
            self.data = (self.dir / "source").read_bytes()
        self.save_meta()
        try:
            self.work(tmp)
            self.status, self.phase = "done", "done"
        except Cancelled:
            self.status, self.phase = "cancelled", "cancelled"
        except Exception as e:  # shown to the user in the UI
            self.status, self.phase, self.error = "error", "error", str(e)
        finally:
            self.finished = time.time()
            self.data = None
            shutil.rmtree(tmp, ignore_errors=True)
            if self.dir and self.status in ("done", "cancelled"):   # the chunks are no longer needed
                shutil.rmtree(self.dir / "chunks", ignore_errors=True)
                (self.dir / "source").unlink(missing_ok=True)
            self.save_meta()

    # ---------- pasos ----------
    def work(self, tmp):
        ext = Path(self.name).suffix.lower().lstrip(".") or "pdf"
        doc = pymupdf.open(stream=self.data, filetype=ext)
        title = ((doc.metadata or {}).get("title") or "").strip() or Path(self.name).stem
        img_dir = tmp / "img"
        img_dir.mkdir()
        self.pages = doc.page_count
        self.phase = "extracting"
        pages = pymupdf4llm.to_markdown(doc, page_chunks=True, write_images=True, image_path=str(img_dir),
                                        image_format="png", show_progress=False)
        text = "\n\n".join(p["text"] for p in pages)
        # Text found inside figures is not translated (it is part of the image).
        text = re.sub(r"<!-- Start of picture text -->.*?<!-- End of picture text -->", "", text, flags=re.S)
        # Images are replaced by markers so the model never touches their paths.
        images = []

        def keep_image(m):
            src = Path(m.group(1))
            if not src.is_file():
                return ""
            images.append(f"img{len(images) + 1:03d}{src.suffix}")
            src.rename(img_dir / images[-1])
            return f"[[IMG {len(images)}]]"
        text = re.sub(r"!\[[^\]]*\]\(([^)]+)\)", keep_image, text)
        if len(re.sub(r"\[\[IMG \d+\]\]|\s", "", text)) < 20:
            raise RuntimeError("No text was found in the document.")

        chunks = split_chunks(text)
        self.total = len(chunks)
        self.phase = "translating"
        results = [None] * len(chunks)
        self.done, self.warnings = 0, []
        for i, c in enumerate(chunks):   # chunks translated before the app was closed
            saved = self.chunk_file(i)
            if saved and saved.exists():
                d = json.loads(saved.read_text())
                if d.get("src") == hashlib.sha1(c.encode()).hexdigest():
                    results[i] = d["out"]
                    self.done += 1
                    if d.get("issue"):
                        self.warnings.append({"chunk": i + 1, "issue": d["issue"]})
        self.save_meta()
        with ThreadPoolExecutor(WORKERS) as ex:
            futures = {ex.submit(self.translate_saved, c, i): i for i, c in enumerate(chunks) if results[i] is None}
            try:
                for fut in futures:
                    results[futures[fut]] = fut.result()
            except BaseException:
                self.cancel = True
                ex.shutdown(cancel_futures=True)
                raise
        translated = "\n\n".join(results)

        def put_image(m):
            n = int(m.group(1))
            return f"\n\n![](img/{images[n - 1]})\n\n" if 0 < n <= len(images) else ""
        translated = re.sub(r"\[\[\s*IMG\s+(\d+)\s*\]\]", put_image, translated)

        self.phase = "building"
        stem = f"{Path(self.name).stem} ({self.lang})"
        if self.fmt in ("pdf", "both"):
            self.outputs.append(self.make_pdf(translated, title, tmp, unique_path(OUT_DIR / f"{stem}.pdf")))
        if self.fmt in ("epub", "both"):
            self.outputs.append(self.make_epub(translated, title, tmp, unique_path(OUT_DIR / f"{stem}.epub")))

    def ask(self, text, strict):
        """One request to the model. Returns (translation, was_cut_by_length)."""
        system = PROMPT.format(lang=self.lang)
        if strict:
            system += STRICT.format(lang=self.lang)
        body = {"model": self.model, "stream": False, "max_tokens": 8192, "temperature": 0.1 if strict else 0.2,
                "repetition_penalty": 1.0,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}], **self.extra}
        r = self.client.post("/v1/chat/completions", json=body, timeout=900)
        if r.status_code != 200:
            raise RuntimeError(f"oMLX answered {r.status_code}: {r.text[:300]}")
        choice = r.json()["choices"][0]
        out = (choice["message"].get("content") or "").strip()
        out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
        out = re.sub(r"^```(?:markdown|md)?\s*\n(.*)\n```$", r"\1", out, flags=re.S)
        return out, choice.get("finish_reason") == "length"

    def problem(self, src, out):
        """Detect typical failures of local models when translating."""
        cjk_target = lang_code(self.lang) in ("zh", "ja", "ko")
        if not out:
            return "empty"
        if not cjk_target and CJK.search(out) and not CJK.search(src):
            return "cjk"
        letters = lambda t: len(re.sub(r"\[\[IMG \d+\]\]|\W", "", t))
        if not cjk_target and letters(src) > 300 and letters(out) < 0.45 * letters(src):
            return "short"
        return None

    def translate_saved(self, text, idx):
        """Translate a chunk and keep it on disk at once."""
        n_warn = len(self.warnings)
        out = self.translate(text, idx)
        f = self.chunk_file(idx)
        if f:
            f.parent.mkdir(parents=True, exist_ok=True)
            issue = next((w["issue"] for w in self.warnings[n_warn:] if w["chunk"] == idx + 1), None)
            f.write_text(json.dumps({"src": hashlib.sha1(text.encode()).hexdigest(), "out": out, "issue": issue},
                                    ensure_ascii=False))
        if self.done % 3 == 0:
            self.save_meta()
        return out

    def translate(self, text, idx, depth=0):
        out, issue = "", None
        for attempt in range(3):  # first a normal try; if it fails, two stricter retries
            if self.cancel:
                raise Cancelled
            out, truncated = self.ask(text, strict=attempt > 0)
            if truncated and depth < 3 and len(text) > 400:
                # The translation did not fit in one response: split the chunk in two.
                parts = [self.translate(h, idx, depth + 1) for h in split_chunks(text, len(text) // 2 + 1)]
                with self.lock:
                    self.done -= len(parts) - 1
                return "\n\n".join(parts)
            issue = self.problem(text, out)
            if not issue:
                break
        if issue:
            with self.lock:
                self.warnings.append({"chunk": idx + 1, "issue": issue})
        with self.lock:
            self.done += 1
        return out

    def make_pdf(self, md_text, title, tmp, path):
        body = markdown.markdown(md_text, extensions=["tables", "sane_lists"])
        html_doc = f"<h1>{html.escape(title)}</h1>{body}" if not md_text.lstrip().startswith("# ") else body
        story = pymupdf.Story(html=html_doc, user_css=PDF_CSS, archive=pymupdf.Archive(str(tmp)))
        page = pymupdf.paper_rect("a4")
        area = page + (56, 56, -56, -62)
        raw = tmp / "out.pdf"
        writer = pymupdf.DocumentWriter(str(raw))
        more = True
        while more:
            dev = writer.begin_page(page)
            more, _ = story.place(area)
            story.draw(dev)
            writer.end_page()
        writer.close()
        doc = pymupdf.open(str(raw))
        doc.set_metadata({"title": f"{title} ({self.lang})", "creator": "Agents Workbench"})
        for i, p in enumerate(doc, 1):  # page numbers
            p.insert_text((page.width / 2 - 6, page.height - 30), str(i), fontsize=9, color=(0.4, 0.4, 0.4))
        doc.save(str(path), garbage=3, deflate=True)
        return path

    def make_epub(self, md_text, title, tmp, path):
        code = lang_code(self.lang)
        # Chapters: split at # and ## headings; very short pieces are merged.
        sections = []
        for part in re.split(r"(?m)^(?=#{1,2} )", md_text):
            if sections and len(sections[-1]) < 1500:
                sections[-1] += "\n\n" + part
            elif part.strip():
                sections.append(part)
        chapters = []
        for i, sec in enumerate(sections, 1):
            m = re.search(r"(?m)^#{1,3} +(.+)$", sec)
            ch_title = re.sub(r"[*_`#]", "", m.group(1)).strip() if m else str(i)
            body = to_xhtml(markdown.markdown(sec, extensions=["tables", "sane_lists"]))
            if body is None:
                body = "".join(f"<p>{html.escape(p)}</p>" for p in re.split(r"\n{2,}", sec) if p.strip())
            chapters.append((f"cap{i:03d}.xhtml", ch_title[:120], body))
        images = sorted({src for _, _, b in chapters for src in re.findall(r'src="img/([^"]+)"', b)})

        def page(t, body):
            return (f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                    f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
                    f'xml:lang="{code}" lang="{code}"><head><meta charset="utf-8"/><title>{html.escape(t)}</title>'
                    f'<link rel="stylesheet" type="text/css" href="style.css"/></head><body>{body}</body></html>')
        uid = f"urn:uuid:{uuid.uuid4()}"
        full_title = html.escape(f"{title} ({self.lang})")
        manifest = "\n".join(
            [f'<item id="c{i}" href="{f}" media-type="application/xhtml+xml"/>' for i, (f, _, _) in enumerate(chapters)]
            + [f'<item id="i{i}" href="img/{n}" media-type="image/png"/>' for i, n in enumerate(images)])
        spine = "\n".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
        opf = f'''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid" xml:lang="{code}">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="uid">{uid}</dc:identifier><dc:title>{full_title}</dc:title><dc:language>{code}</dc:language>
<meta property="dcterms:modified">{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}</meta>
</metadata>
<manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
<item id="css" href="style.css" media-type="text/css"/>
{manifest}
</manifest>
<spine toc="ncx">
{spine}
</spine>
</package>'''
        nav_items = "".join(f'<li><a href="{f}">{html.escape(t)}</a></li>' for f, t, _ in chapters)
        toc = TOC_TITLE.get(code, "Contents")
        nav = page(toc, f'<nav epub:type="toc" id="toc"><h1>{toc}</h1><ol>{nav_items}</ol></nav>')
        ncx_points = "".join(
            f'<navPoint id="n{i}" playOrder="{i + 1}"><navLabel><text>{html.escape(t)}</text></navLabel>'
            f'<content src="{f}"/></navPoint>' for i, (f, t, _) in enumerate(chapters))
        ncx = (f'<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" '
               f'version="2005-1"><head><meta name="dtb:uid" content="{uid}"/></head>'
               f'<docTitle><text>{full_title}</text></docTitle><navMap>{ncx_points}</navMap></ncx>')
        container = ('<?xml version="1.0" encoding="utf-8"?>\n<container version="1.0" '
                     'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                     '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                     '</rootfiles></container>')
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
            for name, content in [("content.opf", opf), ("nav.xhtml", nav), ("toc.ncx", ncx), ("style.css", EPUB_CSS)]:
                z.writestr(f"OEBPS/{name}", content, compress_type=zipfile.ZIP_DEFLATED)
            for f, t, body in chapters:
                z.writestr(f"OEBPS/{f}", page(t, body), compress_type=zipfile.ZIP_DEFLATED)
            for n in images:
                z.write(tmp / "img" / n, f"OEBPS/img/{n}", compress_type=zipfile.ZIP_DEFLATED)
        return path


def start(data, name, lang, fmt, model, extra, client):
    job = Job(data, name, lang, fmt, model, extra, client)
    JOBS[job.id] = job
    threading.Thread(target=job.run, daemon=True).start()
    return job


def setup(data_dir, client_fn):
    """Load the jobs of earlier sessions: those that were running when the app closed can resume."""
    global TR_DIR, _client_fn
    TR_DIR = Path(data_dir) / "translations"
    TR_DIR.mkdir(parents=True, exist_ok=True)
    _client_fn = client_fn
    metas = []
    for d in TR_DIR.iterdir():
        try:
            metas.append(json.loads((d / "meta.json").read_text()))
        except (OSError, ValueError):
            shutil.rmtree(d, ignore_errors=True)
    metas.sort(key=lambda m: m.get("started", 0))
    for m in metas[:-20]:   # keep the last 20
        shutil.rmtree(TR_DIR / m["id"], ignore_errors=True)
    for m in metas[-20:]:
        job = Job(None, m["name"], m["lang"], m["fmt"], m["model"], m.get("extra") or {}, None, job_id=m["id"])
        job.status, job.phase, job.error = m["status"], m.get("phase") or m["status"], m.get("error")
        job.pages, job.done, job.total = m.get("pages", 0), m.get("done", 0), m.get("total", 0)
        job.warnings, job.outputs = m.get("warnings") or [], [Path(p) for p in m.get("outputs") or [] if Path(p).exists()]
        job.started, job.finished = m.get("started", time.time()), m.get("finished")
        if job.status == "running":   # the app was closed while it translated
            job.status, job.phase = "interrupted", "interrupted"
            job.finished = job.finished or time.time()
        if job.status in ("interrupted", "error") and not (job.dir / "source").exists():
            job.status, job.phase = "error", "error"
            job.error = job.error or "the source file is gone"
        JOBS[job.id] = job


def resume(job_id):
    job = JOBS.get(job_id)
    if not job or job.status not in ("interrupted", "error") or not (job.dir and (job.dir / "source").exists()):
        return None
    client = _client_fn() if _client_fn else None
    if client is None:
        raise RuntimeError("not configured")
    job.client, job.cancel, job.error = client, False, None
    job.status, job.phase, job.started, job.finished = "running", "reading", time.time(), None
    threading.Thread(target=job.run, daemon=True).start()
    return job


def outputs():
    return {str(p) for j in JOBS.values() for p in j.outputs}
