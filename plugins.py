"""Your own tools: Python files in a folder of yours, outside the app, that the models can use like the built-in ones.

Each `.py` file in the folder defines `TOOLS` (a list of tool definitions, as in the other modules) and
`run(name, args, root)`, which returns the text the model sees (`root` is the workspace folder). They are loaded
when the app opens. Like the skills, they stay yours: they are not part of the app.
"""
import importlib.util
import sys
import traceback
from pathlib import Path

DEFAULT_ROOT = Path.home() / "Documents" / "oMLX Remote Chat" / "Tools"
TOOLS = []      # every tool of every file
_OWNER = {}     # tool name -> module
ERRORS = []     # files that could not be loaded, shown in the log


def load(folder=DEFAULT_ROOT):
    TOOLS.clear(), _OWNER.clear(), ERRORS.clear()
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        return
    sys.path.insert(0, str(folder))   # a tool file may import its own helpers from the same folder
    for f in sorted(folder.glob("*.py")):
        if f.name.startswith(("_", ".")):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"usertool_{f.stem}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for t in getattr(mod, "TOOLS", []):
                name = t["function"]["name"]
                if name not in _OWNER:
                    TOOLS.append(t)
                    _OWNER[name] = mod
        except Exception:   # a broken file must not stop the app
            ERRORS.append(f"{f.name}: {traceback.format_exc(limit=1).strip()}")
    for e in ERRORS:
        print("Tools:", e, file=sys.stderr)


def run(name, args, root):
    mod = _OWNER.get(name)
    if not mod:
        return f"Error: unknown tool {name}"
    try:
        return mod.run(name, args, root)
    except Exception as e:  # shown to the model as the tool result
        return f"Error: {e}"


load()
