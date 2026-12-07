"""Skills, Claude-style: each skill is a folder with a SKILL.md file.

SKILL.md starts with a small front matter block followed by the instructions:

    ---
    name: research-note
    description: When to use this skill (the model reads this to decide).
    ---
    Step-by-step instructions...

The model only sees the list of names and descriptions; it loads a skill's full
instructions with `load_skill` when a task matches. Other files in the skill folder
(templates, examples) can be read with `read_skill_file`.
"""
import re
import shutil
from pathlib import Path

import workspace

DEFAULT_ROOT = Path.home() / "Documents" / "oMLX Remote Chat" / "Skills"
EXAMPLES = Path(__file__).resolve().parent / "examples" / "skills"


def _fn(name, description, props, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": required}}}


_NAME = {"type": "string", "description": "Skill name, as listed in the system prompt."}
TOOLS = [
    _fn("load_skill", "Load the full instructions of a skill. Call it before doing a task that matches the "
        "skill's description, then follow the instructions.", {"name": _NAME}, ["name"]),
    _fn("read_skill_file", "Read an extra file (template, example, reference) that belongs to a skill.",
        {"name": _NAME, "path": {"type": "string", "description": "File path inside the skill folder."}},
        ["name", "path"]),
    _fn("create_skill", "Create or update a skill so a way of working can be reused later. Use it when the user "
        "asks to save or remember a procedure as a skill.",
        {"name": {"type": "string", "description": "Short name in kebab-case, e.g. 'shrimp-species-sheet'."},
         "description": {"type": "string", "description": "One or two sentences: what the skill does and when "
                                                          "to use it."},
         "instructions": {"type": "string", "description": "Full Markdown instructions to follow."}},
        ["name", "description", "instructions"]),
]
NAMES = {t["function"]["name"] for t in TOOLS}


def slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return s[:60] or "skill"


def _root(root):
    root = Path(root or DEFAULT_ROOT).expanduser()
    if not root.exists():
        root.mkdir(parents=True)
        if EXAMPLES.is_dir():  # first run: copy the example skills
            for ex in EXAMPLES.iterdir():
                if ex.is_dir():
                    shutil.copytree(ex, root / ex.name)
    return root.resolve()


def parse(text):
    """Split SKILL.md into (front matter dict, body)."""
    meta, body = {}, text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = v.strip().strip('"').strip("'")
        body = m.group(2)
    return meta, body.strip()


def list_skills(root):
    root = _root(root)
    out = []
    for f in sorted(root.glob("*/SKILL.md")):
        meta, body = parse(f.read_text(encoding="utf-8", errors="replace"))
        out.append({"name": meta.get("name") or f.parent.name, "folder": f.parent.name,
                    "description": meta.get("description", ""), "body": body,
                    "files": sorted(str(p.relative_to(f.parent)) for p in f.parent.rglob("*")
                                    if p.is_file() and p.name != "SKILL.md" and not p.name.startswith("."))})
    return out


def _find(root, name):
    for s in list_skills(root):
        if name in (s["name"], s["folder"]) or slug(name) == slug(s["name"]):
            return s
    return None


def save(root, name, description, body, original=None):
    """Create or update a skill. `original` (old folder name) allows renaming."""
    root = _root(root)
    folder = root / slug(name)
    if original and original != folder.name and (root / original).is_dir():
        if folder.exists():
            raise ValueError(f"A skill called '{folder.name}' already exists")
        (root / original).rename(folder)
    folder.mkdir(parents=True, exist_ok=True)
    description = " ".join(description.split())
    (folder / "SKILL.md").write_text(f"---\nname: {name.strip()}\ndescription: {description}\n---\n\n{body.strip()}\n",
                                     encoding="utf-8")
    return folder.name


def delete(root, folder):
    root = _root(root)
    p = (root / folder).resolve()
    if p == root or root not in p.parents or not p.is_dir():
        raise ValueError("Unknown skill")
    workspace._trash(p)


def run(root, name, args):
    """Run a skill tool and return the text the model will see."""
    try:
        if name == "load_skill":
            s = _find(root, args.get("name", ""))
            if not s:
                return f"Error: no skill called '{args.get('name')}'. Available: " + \
                       ", ".join(x["name"] for x in list_skills(root))
            extra = ("\n\nFiles in this skill (read them with read_skill_file): " + ", ".join(s["files"])) \
                if s["files"] else ""
            return f"# Skill: {s['name']}\n\n{s['body']}{extra}"
        if name == "read_skill_file":
            s = _find(root, args.get("name", ""))
            if not s:
                return f"Error: no skill called '{args.get('name')}'"
            return workspace.run(_root(root) / s["folder"], "read_file", {"path": args.get("path", "")})
        if name == "create_skill":
            folder = save(root, args["name"], args.get("description", ""), args.get("instructions", ""))
            return f"OK: skill '{folder}' saved"
        return f"Error: unknown tool {name}"
    except (OSError, ValueError, KeyError) as e:
        return f"Error: {e}"
