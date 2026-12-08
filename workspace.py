"""File tools for the model, confined to a workspace folder.

The model cannot read or write outside that folder, and deleting moves items to the macOS Trash.
"""
import shutil
from pathlib import Path

DEFAULT_ROOT = Path.home() / "Documents" / "oMLX Remote Chat" / "Workspace"
MAX_READ = 100_000
MAX_LIST = 400


def _fn(name, description, props, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": required}}}


_PATH = {"type": "string", "description": "Path relative to the workspace folder, e.g. 'gambas/neocaridina.md'."}
TOOLS = [
    _fn("list_files", "List the folders and files in the workspace (or in a subfolder), with sizes.",
        {"path": {"type": "string", "description": "Subfolder to list. Default: the workspace root."}}, []),
    _fn("read_file", "Read a text file (Markdown, txt, csv, json…) from the workspace.", {"path": _PATH}, ["path"]),
    _fn("write_file", "Create or overwrite a text file in the workspace. Missing parent folders are created "
        "automatically. Always write the complete file content. To copy a file that exists, use copy_path "
        "instead of writing it again.",
        {"path": _PATH, "content": {"type": "string", "description": "Full content of the file."}}, ["path", "content"]),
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
            lines = []
            for p in sorted(base.rglob("*")):
                if any(part.startswith(".") for part in p.relative_to(root).parts):
                    continue
                if len(lines) >= MAX_LIST:
                    lines.append("… (list truncated)")
                    break
                lines.append(f"{_rel(root, p)}/" if p.is_dir() else f"{_rel(root, p)}  ({_size(p.stat().st_size)})")
            return "\n".join(lines) or "(empty folder)"
        if name == "read_file":
            p = _safe(root, args["path"])
            text = p.read_text(encoding="utf-8", errors="replace")
            return text if len(text) <= MAX_READ else text[:MAX_READ] + f"\n… (truncated: {len(text)} characters in total)"
        if name in ("write_file", "append_to_file"):
            p = _safe(root, args["path"])
            p.parent.mkdir(parents=True, exist_ok=True)
            content = args.get("content", "")
            with p.open("a" if name == "append_to_file" else "w", encoding="utf-8") as f:
                f.write(content)
            return f"OK: {'appended to' if name == 'append_to_file' else 'saved'} {_rel(root, p)} ({len(content)} characters)"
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
