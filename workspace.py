"""File tools for the model, confined to a workspace folder.

The model cannot read or write outside that folder, and deleting moves items to the macOS Trash.
"""
import shutil
from pathlib import Path

DEFAULT_ROOT = Path.home() / "Documents" / "oMLX Remote Chat" / "Workspace"
MAX_READ = 100_000
MAX_LIST = 400
MAX_FOLDER = 25   # a subfolder with more items is listed in one line


def _fn(name, description, props, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": required}}}


_PATH = {"type": "string", "description": "Path relative to the workspace folder, e.g. 'gambas/neocaridina.md'."}
TOOLS = [
    _fn("list_files", "List the folders and files in the workspace (or in a subfolder), with sizes.",
        {"path": {"type": "string", "description": "Subfolder to list. Default: the workspace root."}}, []),
    _fn("read_file", "Read a file from the workspace: text (Markdown, txt, csv, json…) or a PDF (as text, page by page).",
        {"path": _PATH}, ["path"]),
    _fn("write_file", "Create or overwrite a text file in the workspace. Missing parent folders are created "
        "automatically. Always write the complete file content. To copy a file that exists, use copy_path "
        "instead of writing it again.",
        {"path": _PATH, "content": {"type": "string", "description": "Full content of the file."}}, ["path", "content"]),
    _fn("edit_file", "Change part of a text file of the workspace without writing it all again: 'old_text' (copied "
        "exactly from the file, with enough around it to appear only once) is replaced by 'new_text'. For a small "
        "fix in a long file (an HTML page, a document), use this instead of write_file.",
        {"path": _PATH, "old_text": {"type": "string", "description": "The exact text to replace; it must appear "
                                                                     "once in the file."},
         "new_text": {"type": "string", "description": "The text to put in its place (empty to delete it)."}},
        ["path", "old_text", "new_text"]),
    _fn("append_to_file", "Append text to the end of a file in the workspace (creates it if missing).",
        {"path": _PATH, "content": {"type": "string", "description": "Text to append."}}, ["path", "content"]),
    _fn("create_folder", "Create a folder (and any missing parent folders) in the workspace.", {"path": _PATH}, ["path"]),
    _fn("copy_path", "Copy a file or folder of the workspace exactly as it is (e.g. a transcript into another folder). "
        "If the destination is a folder that exists, the copy goes inside it with the same name.",
        {"source": _PATH, "destination": _PATH}, ["source", "destination"]),
    _fn("move_path", "Move or rename a file or folder inside the workspace.",
        {"source": _PATH, "destination": _PATH}, ["source", "destination"]),
    _fn("delete_path", "Move a file or folder of the workspace to the macOS Trash (recoverable).", {"path": _PATH}, ["path"]),
]
NAMES = {t["function"]["name"] for t in TOOLS}


def _safe(root, rel):
    rel = (rel or ".").strip()
    p = Path(rel).expanduser()
    p = (p if p.is_absolute() else root / p).resolve()
    if p != root and root not in p.parents:
        raise ValueError(f"'{rel}' is outside the workspace folder")
    return p


def _rel(root, p):
    return str(p.relative_to(root)) if p != root else "."


def _size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _trash(p):
    from Foundation import NSFileManager, NSURL
    ok, _, err = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
        NSURL.fileURLWithPath_(str(p)), None, None)
    if not ok:
        raise OSError(str(err))


def pdf_text(p):
    """A PDF as Markdown, with the page number before each page (to cite it)."""
    import pymupdf4llm
    pages = pymupdf4llm.to_markdown(str(p), page_chunks=True, show_progress=False, ignore_images=True)
    text = "\n\n".join(f"--- page {x.get('metadata', {}).get('page', i + 1)} ---\n{x.get('text', '')}"
                       for i, x in enumerate(pages))
    if len(text.strip()) < 50 * max(len(pages), 1):   # under ~50 characters a page
        text += "\n\n(Almost no text: it may be a scanned PDF, made of images.)"
    return text


def fetch_pdf(root, url):
    """A PDF from the web (web fetch only reads pages): saved in descargas/ and returned as text."""
    import re
    from urllib.parse import unquote, urlsplit

    import httpx
    folder = Path(root or DEFAULT_ROOT).expanduser().resolve()
    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(20.0, read=120.0),
                      headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
                                             "(KHTML, like Gecko) Version/18.0 Safari/605.1.15"}) as c:
        r = c.get(url)
    if r.status_code != 200:
        return f"Error: the web server returned HTTP {r.status_code}."
    if not r.content.startswith(b"%PDF"):
        return "Error: the address did not give a PDF file."
    if len(r.content) > 60 * 1024 * 1024:
        return "Error: the PDF is larger than 60 MB."
    name = re.sub(r"[^\w.\- ]+", "_", unquote(Path(urlsplit(url).path).name))[:120] or "documento.pdf"
    if not name.lower().endswith(".pdf"):   # e.g. ".../ver?t=<id>" for every document of a site: one file per address
        import hashlib
        name += "-" + hashlib.sha1(url.encode()).hexdigest()[:8] + ".pdf"
    out = _safe(folder, f"descargas/{name}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(r.content)
    text = pdf_text(out)
    head = f"PDF from {url}, saved as {_rel(folder, out)} (read more of it with read_file).\n\n"
    return head + (text if len(text) <= MAX_READ else text[:MAX_READ] + f"\n… (truncated: {len(text)} characters in total)")


def run(root, name, args):
    """Run a tool and return the text the model will see."""
    root = Path(root or DEFAULT_ROOT).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    try:
        if name == "list_files":
            base = _safe(root, args.get("path"))
            if not base.is_dir():
                return f"Error: '{_rel(root, base)}' is not a folder"
            lines, folded = [], []
            for p in sorted(base.rglob("*")):
                if any(part.startswith(".") for part in p.relative_to(root).parts):
                    continue
                if any(f in p.parents for f in folded):
                    continue
                if p.is_dir() and p != base:   # a big folder in one line: its contents only when asked for
                    n = sum(1 for _ in p.iterdir())
                    if n > MAX_FOLDER:
                        folded.append(p)
                        lines.append(f"{_rel(root, p)}/  ({n} items: list_files with this path to see them)")
                        continue
                if len(lines) >= MAX_LIST:
                    lines.append("… (list truncated)")
                    break
                lines.append(f"{_rel(root, p)}/" if p.is_dir() else f"{_rel(root, p)}  ({_size(p.stat().st_size)})")
            return "\n".join(lines) or "(empty folder)"
        if name == "read_file":
            p = _safe(root, args["path"])
            text = pdf_text(p) if p.suffix.lower() == ".pdf" else p.read_text(encoding="utf-8", errors="replace")
            return text if len(text) <= MAX_READ else text[:MAX_READ] + f"\n… (truncated: {len(text)} characters in total)"
        if name in ("write_file", "append_to_file"):
            p = _safe(root, args["path"])
            p.parent.mkdir(parents=True, exist_ok=True)
            content = args.get("content", "")
            if name == "append_to_file" and p.is_file() and p.stat().st_size and not content.startswith("\n"):
                with p.open("rb") as f:   # models often leave out the last line break: rows came out glued together
                    f.seek(-1, 2)
                    if f.read(1) != b"\n":
                        content = "\n" + content
            with p.open("a" if name == "append_to_file" else "w", encoding="utf-8") as f:
                f.write(content)
            return f"OK: {'appended to' if name == 'append_to_file' else 'saved'} {_rel(root, p)} ({len(content)} characters)"
        if name == "edit_file":
            p = _safe(root, args["path"])
            if not p.is_file():
                return f"Error: '{_rel(root, p)}' is not a file"
            text, old = p.read_text(encoding="utf-8"), args.get("old_text") or ""
            n = text.count(old) if old else 0
            if n != 1:
                return (f"Error: 'old_text' appears {n} times in {_rel(root, p)}; it must appear exactly once. "
                        + ("Copy it exactly from the file (read_file)." if n == 0 else "Include more text around it."))
            p.write_text(text.replace(old, args.get("new_text") or ""), encoding="utf-8")
            return f"OK: edited {_rel(root, p)}"
        if name == "create_folder":
            p = _safe(root, args["path"])
            p.mkdir(parents=True, exist_ok=True)
            return f"OK: created folder {_rel(root, p)}/"
        if name == "copy_path":
            src, dst = _safe(root, args["source"]), _safe(root, args["destination"])
            if not src.exists():
                return f"Error: '{_rel(root, src)}' does not exist"
            if src == root:
                return "Error: the workspace folder itself cannot be copied"
            if dst.is_dir():
                dst = dst / src.name
            if dst.exists():
                return f"Error: '{_rel(root, dst)}' already exists; choose another name or delete it first"
            if src.is_dir() and (dst == src or src in dst.parents):
                return "Error: a folder cannot be copied inside itself"
            dst.parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if src.is_dir() else shutil.copy2)(str(src), str(dst))
            return f"OK: copied {_rel(root, src)} → {_rel(root, dst)}"
        if name == "move_path":
            src, dst = _safe(root, args["source"]), _safe(root, args["destination"])
            if src == root:
                return "Error: the workspace folder itself cannot be moved"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            return f"OK: {_rel(root, src)} → {_rel(root, dst)}"
        if name == "delete_path":
            p = _safe(root, args["path"])
            if p == root:
                return "Error: the workspace folder itself cannot be deleted"
            _trash(p)
            return f"OK: {_rel(root, p)} moved to the Trash"
        return f"Error: unknown tool {name}"
    except (OSError, ValueError, KeyError) as e:
        return f"Error: {e}"
