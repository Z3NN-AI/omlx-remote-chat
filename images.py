"""Images with Apple's Image Playground (Apple Intelligence), through the Swift helper in helper/.

The model describes the image (in any language the user speaks), Image Playground opens with that
description, the user picks the image they like and it is saved as PNG in the workspace.
"""
import re
import subprocess
import time
from pathlib import Path

import workspace

HELPER = Path(__file__).resolve().parent / "helper" / "build" / "ImageHelper.app"
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic"}
TOOLS = [{"type": "function", "function": {
    "name": "create_image",
    "description": "Create an image with Apple's Image Playground and save it as PNG in the workspace. Image "
                   "Playground opens on the user's screen with your description so they can pick the result, "
                   "so call it only when the user asks for a picture or illustration. Never for cards, tables, "
                   "infographics, charts or anything with figures or text: it draws pictures and invents the "
                   "numbers (use data_card or create_chart for those). Write the description in the user's "
                   "language, short and concrete (who, what, where, style).",
    "parameters": {"type": "object", "properties": {
        "description": {"type": "string", "description": "What the image shows, e.g. 'a cat robbing a bank'."},
        "path": {"type": "string", "description": "Where to save it in the workspace, e.g. 'images/cat.png'. "
                                                  "Default: images/<description>.png"}},
        "required": ["description"]}}}]


def available():
    return HELPER.exists()


def _default_name(desc):
    words = re.sub(r"[^\w\s-]", "", desc.lower()).split()[:6]
    return "images/" + ("-".join(words) or "image") + ".png"


def run(root, args):
    """Open Image Playground and wait until the user picks an image (or closes the window)."""
    if not available():
        return "Error: the image helper is not installed (run install.sh with the Xcode command line tools)."
    desc = str(args.get("description") or "").strip()
    if not desc:
        return "Error: describe the image."
    root = Path(root or workspace.DEFAULT_ROOT).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    try:
        out = workspace._safe(root, args.get("path") or _default_name(desc))
    except ValueError as e:
        return f"Error: {e}"
    if out.suffix.lower() != ".png":
        out = out.with_suffix(".png")
    base, n = out, 2
    while out.exists():  # never overwrite an earlier image
        out = base.with_name(f"{base.stem}-{n}.png")
        n += 1
    status = Path(str(out) + ".status")
    status.unlink(missing_ok=True)
    try:  # -n: a new helper for every image, -W: wait until it closes
        subprocess.run(["open", "-W", "-n", str(HELPER), "--args", desc, str(out)], timeout=900, check=False)
    except subprocess.TimeoutExpired:
        subprocess.run(["pkill", "-f", str(HELPER / "Contents" / "MacOS")], check=False)
        return "Error: nobody picked an image in 15 minutes, so Image Playground was closed."
    for _ in range(20):  # the status file can land a moment after the app quits
        if status.exists():
            break
        time.sleep(0.1)
    result = status.read_text().strip() if status.exists() else "cancelled"
    status.unlink(missing_ok=True)
    if result == "ok" and out.exists():
        return f"OK: image saved to {out.relative_to(root)} (full path: {out}). The user chose it in Image Playground."
    if result == "cancelled":
        return "The user closed Image Playground without choosing an image."
    return f"Error: {result}"
