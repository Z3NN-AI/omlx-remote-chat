"""Charts saved as PNG in the workspace: the model gives the numbers, matplotlib draws them.

Uses matplotlib's object API (no pyplot), which is safe outside the main thread.
"""
import datetime as dt
import math
import re
from pathlib import Path

import workspace

TOOLS = [{"type": "function", "function": {
    "name": "create_chart",
    "description": "Draw a bar or line chart from numbers you give, save it as PNG in the workspace (good for "
                   "slides and documents) and show it to the user. Put series with very different scales "
                   "(e.g. cash flow in billions and earnings per share) on the right axis.",
    "parameters": {"type": "object", "properties": {
        "title": {"type": "string"},
        "kind": {"type": "string", "enum": ["bar", "line"], "description": "Default bar."},
        "labels": {"type": "array", "items": {"type": "string"}, "description": "X axis labels, e.g. years."},
        "series": {"type": "array", "description": "One or more series, each with one value per label.", "items": {
            "type": "object", "properties": {
                "name": {"type": "string"},
                "values": {"type": "array", "items": {"type": ["number", "null"]}},
                "axis": {"type": "string", "enum": ["left", "right"],
                         "description": "Default left. Right-axis series are drawn as lines."}},
            "required": ["name", "values"]}},
        "y_label": {"type": "string", "description": "Left axis label, e.g. 'USD billions'."},
        "y_label_right": {"type": "string"},
        "theme": {"type": "string", "enum": ["light", "dark"], "description": "Default light (documents, slides)."},
        "path": {"type": "string", "description": "Where to save it in the workspace. Default charts/<title>.png"}},
        "required": ["title", "labels", "series"]}}}]

COLORS = ["#7c6cf0", "#14b8a6", "#f59e0b", "#ec4899", "#3b82f6", "#22c55e", "#ef4444", "#64748b"]
THEMES = {   # background, text, secondary text, grid
    "dark": ("#0f1115", "#e7e9ee", "#8d95a3", "#272d37"),
    "light": ("#ffffff", "#1f2937", "#6b7280", "#e5e7eb"),
}
MAX_SERIES, MAX_LABELS = 8, 400
plain = lambda s: str(s).replace("$", r"\$")   # "$" is money, not a matplotlib formula


def figure(theme="dark"):
    """A figure and its axes with the theme's colours."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    bg, text, muted, grid = THEMES[theme]
    fig = Figure(figsize=(9, 4.8), dpi=150, facecolor=bg)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(facecolor=bg)
    style(ax, theme)
    ax.grid(axis="y", color=grid, linewidth=.6)
    ax.set_axisbelow(True)
    return fig, ax


def style(ax, theme):
    bg, text, muted, grid = THEMES[theme]
    ax.tick_params(colors=muted, labelsize=8)
    ax.yaxis.label.set_color(muted)
    for side in ax.spines.values():
        side.set_color(grid)


def save(fig, root, rel):
    """Save in the workspace (never over an earlier file) and return (path, root)."""
    root = Path(root or workspace.DEFAULT_ROOT).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    out = workspace._safe(root, rel)
    if out.suffix.lower() != ".png":
        out = out.with_suffix(".png")
    base, n = out, 2
    while out.exists():
        out = base.with_name(f"{base.stem}-{n}.png")
        n += 1
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(out, facecolor=fig.get_facecolor())
    return out, root


def saved(out, root):
    return f"Chart saved to {out.relative_to(root)} (full path: {out}). It is shown to the user in the chat."


def default_name(title):
    words = re.sub(r"[^\w\s-]", "", title.lower()).split()[:8]
    return f"charts/{'-'.join(words) or 'chart'} {dt.datetime.now():%Y-%m-%d %H%M}.png"


def run(root, args):
    title = str(args.get("title") or "").strip()
    labels = [plain(x) for x in args.get("labels") or []]
    series = args.get("series") or []
    kind = args.get("kind") or "bar"
    theme = args.get("theme") if args.get("theme") in THEMES else "light"
    if not title or not labels or not series:
        return "Error: give a title, the labels and at least one series."
    if len(series) > MAX_SERIES or len(labels) > MAX_LABELS:
        return f"Error: at most {MAX_SERIES} series and {MAX_LABELS} labels."
    for s in series:
        vals = s.get("values") if isinstance(s, dict) else None
        if not isinstance(vals, list) or len(vals) != len(labels):
            return f"Error: series '{s.get('name') if isinstance(s, dict) else s}' needs one value per label ({len(labels)})."
        if any(v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v))
               for v in vals):
            return f"Error: series '{s.get('name')}' has values that are not numbers."
    left = [s for s in series if s.get("axis") != "right"]
    right = [s for s in series if s.get("axis") == "right"]
    bg, text, muted, grid = THEMES[theme]
    try:
        fig, ax = figure(theme)
        x = list(range(len(labels)))
        nan = lambda vals: [math.nan if v is None else v for v in vals]
        handles, color = [], iter(COLORS)
        if kind == "bar" and left:
            width = 0.8 / len(left)
            for i, s in enumerate(left):
                pos = [p - 0.4 + width * (i + .5) for p in x]
                handles.append(ax.bar(pos, nan(s["values"]), width * .92, label=plain(s["name"]), color=next(color)))
        else:
            for s in left:
                handles += ax.plot(x, nan(s["values"]), label=plain(s["name"]), color=next(color), linewidth=2,
                                   marker="o" if len(labels) <= 30 else None, markersize=4)
        if right:
            ax2 = ax.twinx()
            style(ax2, theme)
            for s in right:
                handles += ax2.plot(x, nan(s["values"]), label=plain(s["name"]), color=next(color), linewidth=2.2,
                                    marker="o", markersize=5)
            if args.get("y_label_right"):
                ax2.set_ylabel(plain(args["y_label_right"]))
        ax.set_xticks(x, labels)
        if len(labels) > 12:
            fig.autofmt_xdate()
        if kind == "bar":
            ax.axhline(0, color=muted, linewidth=.8)
        if args.get("y_label"):
            ax.set_ylabel(plain(args["y_label"]))
        ax.set_title(plain(title), color=text, fontsize=12, loc="left", pad=12)
        if len(series) > 1:
            ax.legend(handles=handles, frameon=False, labelcolor=text, fontsize=8, loc="best")
        out, root = save(fig, root, args.get("path") or default_name(title))
    except (OSError, ValueError) as e:
        return f"Error: the chart could not be saved ({e})."
    return saved(out, root)
