"""Earnings card: a company's latest quarterly results in one 16:9 image, like the ones shown on market streams.

A header (logo, name, fiscal quarter, price) and 2 rows of 3 boxes: revenue, net income, EPS against the
analysts' estimate, free cash flow, gross margin and debt, each compared with the same quarter a year before.
Data from Yahoo Finance (yfinance); the logo is the company website's icon.
"""
import datetime as dt
import io
import math
from urllib.parse import urlparse

import httpx

import charts
import quotes

TOOLS = [{"type": "function", "function": {
    "name": "earnings_card",
    "description": "Make an image with a company's latest quarterly results, like the ones shown on market streams: "
                   "revenue, net income, EPS against the analysts' estimate, free cash flow, gross margin and debt, "
                   "each with its change against the same quarter a year before. Saved as PNG in the workspace and "
                   "shown to the user; it also returns the figures as text.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Company or its ticker, e.g. 'Apple', 'ITX.MC'."},
        "theme": {"type": "string", "enum": ["dark", "light"], "description": "Default dark."}},
        "required": ["name"]}}}]

TEXT = {
    "es": {"revenue": "Ingresos", "net": "Beneficio neto", "eps": "BPA", "fcf": "Flujo de caja libre",
           "margin": "Margen bruto", "debt": "Deuda total", "yoy": "vs mismo trimestre de {y}",
           "beat": "supera la estimación ({est})", "miss": "por debajo de la estimación ({est})",
           "quarter": "Resultados T{q} fiscal {fy}", "closed": "trimestre cerrado el {d}",
           "price": "Cotización", "cap": "Capitalización", "source": "Datos: Yahoo Finance · {d}",
           "pp": "{v} pp", "na": "sin datos"},
    "en": {"revenue": "Revenue", "net": "Net income", "eps": "EPS", "fcf": "Free cash flow",
           "margin": "Gross margin", "debt": "Total debt", "yoy": "vs same quarter of {y}",
           "beat": "beats the estimate ({est})", "miss": "below the estimate ({est})",
           "quarter": "Fiscal Q{q} {fy} results", "closed": "quarter ended {d}",
           "price": "Price", "cap": "Market cap", "source": "Data: Yahoo Finance · {d}",
           "pp": "{v} pp", "na": "no data"},
}
SYMBOLS = {"USD": "$", "EUR": "€", "JPY": "¥", "GBP": "£", "CNY": "¥", "KRW": "₩", "INR": "₹", "CHF": "CHF "}
GREEN, RED = "#22c55e", "#ef4444"
FONTS = ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"]


def _num(v, decimals, lang):
    s = f"{v:,.{decimals}f}"
    return s.translate(str.maketrans(",.", ".,")) if lang == "es" else s


def _money(v, cur, lang, small=False):
    sym = SYMBOLS.get(cur, f"{cur} ")
    sign, a = ("-" if v < 0 else ""), abs(v)
    if small:   # per share
        return f"{sign}{_num(a, 2, lang)} {sym}".strip() if lang == "es" else f"{sign}{sym}{_num(a, 2, lang)}"
    units = [(1e12, "billones", "T"), (1e9, "mil M", "B"), (1e6, "M", "M"), (1, "", "")]
    div, es, en = next(u for u in units if a >= u[0] or u[0] == 1)
    n = _num(a / div, 1, lang)
    return f"{sign}{n} {es} {sym}".replace("  ", " ").strip() if lang == "es" else f"{sign}{sym}{n}{en}"


def _pct(v, lang, sign=True):
    s = _num(v, 1, lang)
    s = f"+{s}" if sign and v > 0 else s
    return f"{s} %" if lang == "es" else f"{s}%"


def _fiscal(end, fy_end_month):
    """(quarter, fiscal year) of a quarter that ends on `end`."""
    months = (end.month - fy_end_month) % 12
    if months == 0:
        return 4, end.year
    return months // 3, end.year + (1 if end.month > fy_end_month else 0)


def _logo(website):
    host = urlparse(website or "").hostname
    if not host:
        return None
    try:
        r = httpx.get("https://www.google.com/s2/favicons", params={"domain": host, "sz": 128},
                      follow_redirects=True, timeout=8)
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/png"):
            return None
        from matplotlib.image import imread
        return imread(io.BytesIO(r.content), format="png")
    except (httpx.HTTPError, ValueError, OSError):
        return None


def _data(sym):
    import yfinance as yf
    t = yf.Ticker(sym)
    inc, cash, bal = t.quarterly_income_stmt, t.quarterly_cashflow, t.quarterly_balance_sheet
    info = t.info or {}
    try:
        eps = t.earnings_history
    except Exception:  # not every company has estimates
        eps = None
    return t, inc, cash, bal, info, eps


def _row(df, names):
    for n in names:
        if n in df.index:
            return df.loc[n]
    return None


def _val(series, date):
    if series is None or date not in series.index:
        return None
    v = series[date]
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v)


def run(root, args, lang="es"):
    lang = lang if lang in TEXT else "en"
    T = TEXT[lang]
    name = str(args.get("name") or "").strip()
    theme = args.get("theme") if args.get("theme") in charts.THEMES else "dark"
    if not name:
        return "Error: give the name of a company."
    try:
        with httpx.Client(headers=quotes.HEADERS, timeout=15) as client:
            syms = quotes.candidates(client, name, kinds=("EQUITY",))
    except httpx.HTTPError as e:
        return f"Error: the quote service did not answer ({e})."
    if not syms:
        return f"Error: no company found for '{name}'."
    for sym in syms[:4]:   # some listings (other exchanges) have no figures: try the next one
        try:
            t, inc, cash, bal, info, eps = _data(sym)
        except Exception:  # yfinance raises many kinds of errors
            continue
        if inc is not None and not inc.empty:
            break
    else:
        return f"Error: Yahoo Finance has no quarterly results for {', '.join(syms[:4])}."
    dates = sorted(inc.columns, reverse=True)
    now = dates[0]
    ago = next((d for d in dates if abs((now - d).days - 365) < 25), None)   # same quarter a year before
    cur = info.get("financialCurrency") or info.get("currency") or ""
    quote_cur = info.get("currency") or cur   # EPS estimates and the price are in the trading currency

    rev = _row(inc, ["Total Revenue", "Operating Revenue"])
    gross = _row(inc, ["Gross Profit"])
    net = _row(inc, ["Net Income", "Net Income Common Stockholders"])
    fcf = _row(cash, ["Free Cash Flow"]) if cash is not None else None
    debt = _row(bal, ["Total Debt"]) if bal is not None else None

    def change(series, good_when_up=True):
        a, b = _val(series, now), _val(series, ago) if ago is not None else None
        if a is None:
            return None, None, None
        if b in (None, 0):
            return a, None, None
        pct = (a - b) / abs(b) * 100
        return a, pct, GREEN if (pct >= 0) == good_when_up else RED

    boxes = []
    for key, series, up in [("revenue", rev, True), ("net", net, True)]:
        a, pct, color = change(series, up)
        boxes.append((T[key], _money(a, cur, lang) if a is not None else T["na"], pct, color))
    # EPS: the reported one against the analysts' estimate for the same quarter
    eps_box = (T["eps"], T["na"], None, None, None)
    if eps is not None and not eps.empty:
        near = [(abs((w.to_pydatetime().date() - now.date()).days), w) for w in eps.index]   # the same quarter
        days, when = min(near, key=lambda x: x[0])
        e = eps.loc[when]
        if days < 45 and e.get("epsActual") == e.get("epsActual"):
            act, est = float(e["epsActual"]), e.get("epsEstimate")
            note = None
            if est == est and est:
                surprise = (act - est) / abs(est) * 100
                note = (T["beat"] if surprise >= 0 else T["miss"]).format(est=_money(est, quote_cur, lang, small=True))
                eps_box = (T["eps"], _money(act, quote_cur, lang, small=True), surprise, GREEN if surprise >= 0 else RED, note)
            else:
                eps_box = (T["eps"], _money(act, quote_cur, lang, small=True), None, None, None)
    boxes.append(eps_box)
    a, pct, color = change(fcf, True)
    boxes.append((T["fcf"], _money(a, cur, lang) if a is not None else T["na"], pct, color))
    # gross margin: change in percentage points
    m_now = m_ago = None
    if rev is not None and gross is not None:
        r0, g0 = _val(rev, now), _val(gross, now)
        m_now = g0 / r0 * 100 if r0 and g0 is not None else None
        if ago is not None:
            r1, g1 = _val(rev, ago), _val(gross, ago)
            m_ago = g1 / r1 * 100 if r1 and g1 is not None else None
    if m_now is not None:
        diff = m_now - m_ago if m_ago is not None else None
        boxes.append((T["margin"], _pct(m_now, lang, sign=False), diff, None if diff is None else GREEN if diff >= 0 else RED, "pp"))
    else:
        boxes.append((T["margin"], T["na"], None, None))
    a, pct, color = change(debt, False)   # less debt is good
    boxes.append((T["debt"], _money(a, cur, lang) if a is not None else T["na"], pct, color))

    fy_end = info.get("lastFiscalYearEnd")
    fy_month = dt.datetime.fromtimestamp(fy_end, dt.timezone.utc).month if fy_end else 12
    q, fy = _fiscal(now, fy_month)
    fmt_date = lambda d: d.strftime("%d/%m/%Y") if lang == "es" else d.strftime("%b %d, %Y")
    title = info.get("longName") or info.get("shortName") or sym
    subtitle = f"{T['quarter'].format(q=q, fy=fy)} · {T['closed'].format(d=fmt_date(now))}"
    yoy = T["yoy"].format(y=ago.year) if ago is not None else ""
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    cap = info.get("marketCap")
    right = " · ".join(x for x in [
        f"{T['price']} {_money(price, quote_cur, lang, small=True)}" if price else "",
        f"{T['cap']} {_money(cap, quote_cur, lang)}" if cap else ""] if x)

    try:
        out, folder = _draw(root, sym, title, subtitle, right, boxes, yoy, theme, lang, _logo(info.get("website")),
                            T["source"].format(d=fmt_date(dt.date.today())))
    except (OSError, ValueError) as e:
        return f"Error: the card could not be saved ({e})."
    lines = [f"{title} ({sym}), {subtitle}, {cur}:"]
    for b in boxes:
        label, value, pct, _color, *rest = b + (None,) * (5 - len(b))
        note = rest[0] if rest else None
        if pct is None:
            lines.append(f"- {label}: {value}")
        elif note == "pp":
            lines.append(f"- {label}: {value} ({_num(pct, 1, lang)} pp {yoy})")
        elif note:
            lines.append(f"- {label}: {value}, {note} ({_pct(pct, lang)})")
        else:
            lines.append(f"- {label}: {value} ({_pct(pct, lang)} {yoy})")
    return "\n".join(lines) + "\n" + charts.saved(out, folder).replace("Chart", "Card")


def _draw(root, sym, title, subtitle, right, boxes, yoy, theme, lang, logo, source):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.patches import Circle, FancyBboxPatch
    bg, text, muted, grid = charts.THEMES[theme]
    card = "#171b22" if theme == "dark" else "#f6f7f9"
    W, H = 1600, 900
    fig = Figure(figsize=(16, 9), dpi=100, facecolor=bg)
    FigureCanvasAgg(fig)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")
    font = {"family": FONTS, "parse_math": False}   # "$" is money here, not a formula

    # header
    x0 = 70
    if logo is not None:
        ax.add_patch(Circle((x0 + 45, 790), 48, facecolor="#ffffff", edgecolor=grid, linewidth=1.5, zorder=1))
        img = ax.imshow(logo, extent=(x0 + 13, x0 + 77, 758, 822), zorder=2)
        img.set_clip_path(Circle((x0 + 45, 790), 46, transform=ax.transData))
        tx = x0 + 120
    else:
        ax.add_patch(Circle((x0 + 45, 790), 48, color=charts.COLORS[0]))
        ax.text(x0 + 45, 790, sym.split(".")[0][:4], ha="center", va="center", color="#ffffff", fontsize=20,
                fontweight="bold", **font)
        tx = x0 + 120
    ax.text(tx, 808, f"{title}", color=text, fontsize=34, fontweight="bold", va="center", **font)
    ax.text(tx, 760, f"{sym} · {subtitle}", color=muted, fontsize=17, va="center", **font)
    if right:
        ax.text(W - 70, 808, right, color=muted, fontsize=15, ha="right", va="center", **font)

    # 2 rows of 3 boxes
    bw, bh, gap = 460, 290, 30
    left = (W - 3 * bw - 2 * gap) / 2
    for i, b in enumerate(boxes[:6]):
        label, value, pct, color, *rest = b + (None,) * (5 - len(b))
        note = rest[0] if rest else None
        col, row = i % 3, i // 3
        x = left + col * (bw + gap)
        y = 380 - row * (bh + gap)
        ax.add_patch(FancyBboxPatch((x, y), bw, bh, boxstyle="round,pad=0,rounding_size=22",
                                    facecolor=card, edgecolor=grid, linewidth=1.2))
        ax.text(x + 34, y + bh - 50, label.upper(), color=muted, fontsize=15, fontweight="bold", **font)
        if pct is None and color is None and not any(ch.isdigit() for ch in value):   # "no data"
            ax.text(x + 34, y + bh - 125, value, color=muted, fontsize=26, **font)
        else:
            ax.text(x + 34, y + bh - 135, value, color=text, fontsize=44, fontweight="bold", **font)
        if pct is not None:
            arrow = "▲" if pct >= 0 else "▼"
            if note == "pp":
                change = f"{arrow} {_pp(pct, lang)}"
                sub = yoy
            elif note:
                change = f"{arrow} {_pct(pct, lang)}"
                sub = note
            else:
                change = f"{arrow} {_pct(pct, lang)}"
                sub = yoy
            ax.text(x + 34, y + 78, change, color=color, fontsize=26, fontweight="bold", **font)
            ax.text(x + 34, y + 36, sub, color=muted, fontsize=14, **font)
    ax.text(W - 70, 28, source, color=muted, fontsize=12, ha="right", **font)
    name = f"charts/{sym} {'resultados' if lang == 'es' else 'results'} {dt.datetime.now():%Y-%m-%d %H%M}.png"
    return charts.save(fig, root, name)


def _pp(v, lang):
    s = _num(v, 1, lang)
    return f"{'+' if v > 0 else ''}{s} pp"
