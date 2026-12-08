"""Stock and index quotes and history from Yahoo Finance (no key).

stock_quote answers in one line, for small models (Apple's on-device model has a tiny context).
stock_history uses the yfinance library and can draw a chart, saved as PNG in the workspace.
"""
import datetime as dt
import re
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

import workspace

TOOLS = [{"type": "function", "function": {
    "name": "stock_quote",
    "description": "Latest price of a stock market index or a share: last close (or live price), change and date.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Index or company, e.g. 'Nikkei 225', 'KOSPI', 'DAX', 'Apple'."}},
        "required": ["name"]}}}]

HISTORY_TOOLS = [{"type": "function", "function": {
    "name": "stock_history",
    "description": "Closing prices of a stock market index or a share over a period: start, end, change, highest and "
                   "lowest close, and a short table. With chart=true it also draws a line chart, saves it as PNG in "
                   "the workspace and shows it to the user.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Index or company, e.g. 'Nikkei 225', 'KOSPI', 'Apple'."},
        "period": {"type": "string", "enum": ["5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max"],
                   "description": "How far back. Default 1mo."},
        "chart": {"type": "boolean", "description": "Draw a chart too. Default false."}},
        "required": ["name"]}}}]
# one close per day up to a year, then per week, then per month
PERIODS = {"5d": "1d", "1mo": "1d", "3mo": "1d", "6mo": "1d", "1y": "1d", "2y": "1wk", "5y": "1wk", "10y": "1mo", "max": "1mo"}
MAX_ROWS = 24   # rows of the table given to the model

HEADERS = {"User-Agent": "Mozilla/5.0"}
KIND_ORDER = {"INDEX": 0, "EQUITY": 1, "ETF": 2}   # "DAX" is also an ETF: prefer the index

# The main index of each market, also by country (English and Spanish). Yahoo's search gets some of them wrong:
# "Shanghai" finds a Hong Kong share, "Shanghai Composite" the total return index, "Bovespa" an ETF.
MAIN_INDEXES = {
    "^N225": "nikkei, nikkei 225, japan, japon",
    "000001.SS": "shanghai, shanghai composite, sse, sse composite, china",
    "399001.SZ": "shenzhen, shenzhen component",
    "000300.SS": "csi 300",
    "^KS11": "kospi, korea, south korea, corea, corea sur",
    "^HSI": "hang seng, hong kong",
    "^TWII": "taiex, taiwan, taiwan weighted",
    "^STI": "sti, straits times, singapore, singapur",
    "^NSEI": "nifty, nifty 50, india",
    "^BSESN": "sensex",
    "^AXJO": "asx 200, australia",
    "^GDAXI": "dax, germany, alemania",
    "^IBEX": "ibex, ibex 35, spain, espana",
    "^FCHI": "cac, cac 40, france, francia",
    "^FTSE": "ftse, ftse 100, uk, united kingdom, reino unido",
    "FTSEMIB.MI": "ftse mib, italy, italia",
    "^STOXX50E": "euro stoxx 50, eurostoxx 50, eurozone, eurozona",
    "^AEX": "aex, netherlands, paises bajos, holanda",
    "^SSMI": "smi, switzerland, suiza",
    "PSI20.LS": "psi, psi 20, portugal",
    "^OMX": "omx stockholm 30, omxs30, sweden, suecia",
    "^BFX": "bel 20, belgium, belgica",
    "^ATX": "atx, austria",
    "XU100.IS": "bist 100, turkey, turquia",
    "WIG.WA": "wig",
    "WIG20.WA": "wig20, wig 20, poland, polonia",
    "^GSPC": "s&p 500, sp 500, s&p, united states, usa, us, estados unidos, eeuu, ee uu",
    "^DJI": "dow, dow jones, dow jones industrial average",
    "^IXIC": "nasdaq, nasdaq composite",
    "^NDX": "nasdaq 100",
    "^BVSP": "bovespa, ibovespa, brazil, brasil",
    "^MXX": "ipc, ipc mexico, mexico",
    "^MERV": "merval, argentina",
    "^GSPTSE": "tsx, s&p tsx, canada",
}
FILLER = {"index", "indice", "the", "bolsa", "de", "del", "la", "stock", "market", "exchange", "of"}


def _norm(name):
    """'Índice Nikkei 225 (Japan)' -> 'nikkei 225'"""
    s = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    s = re.sub(r"\(.*?\)", " ", s)
    return " ".join(w for w in re.sub(r"[^a-z0-9&]+", " ", s).split() if w not in FILLER)


ALIASES = {alias: sym for sym, names in MAIN_INDEXES.items() for alias in names.split(", ")}


def _symbol(client, name):
    r = client.get("https://query2.finance.yahoo.com/v1/finance/search",
                   params={"q": name, "quotesCount": 6, "newsCount": 0})
    r.raise_for_status()
    found = [x for x in r.json().get("quotes", []) if x.get("symbol") and x.get("quoteType") in KIND_ORDER]
    if not found:
        return None
    q = name.strip().upper()
    # indexes first; among them, the one whose symbol is exactly the name ("WIG" is WIG.WA, not WIG20.WA)
    return min(found, key=lambda x: (KIND_ORDER[x["quoteType"]],
                                     x["symbol"].lstrip("^").split(".")[0].upper() != q))["symbol"]


def _resolve(client, name):
    return ALIASES.get(_norm(name)) or _symbol(client, name)


def run(name, root, args):
    if name == "stock_history":
        return history(root, args)
    return quote(args)


def quote(args):
    name = str(args.get("name") or "").strip()
    if not name:
        return "Error: give the name of an index or a company."
    try:
        with httpx.Client(headers=HEADERS, timeout=15) as client:
            sym = _resolve(client, name)
            if not sym:
                return f"Error: no index or share found for '{name}'."
            r = client.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                           params={"range": "5d", "interval": "1d"})
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
        return f"Error: the quote service did not answer ({e})."
    m = res["meta"]
    closes = [c for c in res["indicators"]["quote"][0].get("close") or [] if c is not None]
    price = m.get("regularMarketPrice") or (closes[-1] if closes else None)
    if price is None:
        return f"Error: no price for {sym}."
    tz = ZoneInfo(m.get("exchangeTimezoneName") or "UTC")
    when = dt.datetime.fromtimestamp(m.get("regularMarketTime") or 0, tz)
    period = (m.get("currentTradingPeriod") or {}).get("regular") or {}
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    is_open = period.get("start", 0) <= now < period.get("end", 0)
    # previous close: the close before the last day in the data
    prev = closes[-2] if len(closes) >= 2 else m.get("chartPreviousClose")
    change = f", {price - prev:+,.2f} ({(price - prev) / prev * 100:+.2f}%) vs previous close {prev:,.2f}" if prev else ""
    state = "MARKET OPEN, live price, not a close yet" if is_open else "Close"
    return (f"{m.get('longName') or m.get('shortName') or sym} ({sym}), {state}, {when:%Y-%m-%d %H:%M} {tz.key} time: "
            f"{price:,.2f} {m.get('currency') or ''}{change}.")


def history(root, args):
    name = str(args.get("name") or "").strip()
    period = str(args.get("period") or "1mo")
    if not name:
        return "Error: give the name of an index or a company."
    if period not in PERIODS:
        return f"Error: period must be one of {', '.join(PERIODS)}."
    try:
        with httpx.Client(headers=HEADERS, timeout=15) as client:
            sym = _resolve(client, name)
    except httpx.HTTPError as e:
        return f"Error: the quote service did not answer ({e})."
    if not sym:
        return f"Error: no index or share found for '{name}'."
    import yfinance as yf   # heavy (pandas): only when it is used
    try:
        t = yf.Ticker(sym)
        h = t.history(period=period, interval=PERIODS[period], auto_adjust=False)
        meta = t.history_metadata or {}
    except Exception as e:  # yfinance raises many kinds of errors
        return f"Error: no history for {sym} ({e})."
    closes = h["Close"].dropna() if "Close" in h else []
    if len(closes) < 2:
        return f"Error: no history for {sym} over {period}."
    title = meta.get("longName") or meta.get("shortName") or sym
    cur = meta.get("currency") or ""
    fmt = "%Y-%m" if PERIODS[period] == "1mo" else "%Y-%m-%d"
    day = lambda ts: ts.strftime(fmt)
    first, last = closes.iloc[0], closes.iloc[-1]
    step = -(-len(closes) // MAX_ROWS)   # ceil
    rows = closes.iloc[::-1][::step][::-1]   # always keep the last close
    every = {"1d": "daily", "1wk": "weekly", "1mo": "monthly"}[PERIODS[period]]
    out = [f"{title} ({sym}), {period}, {every} closes in {cur}:",
           f"From {first:,.2f} ({day(closes.index[0])}) to {last:,.2f} ({day(closes.index[-1])}): "
           f"{last - first:+,.2f} ({(last - first) / first * 100:+.2f}%).",
           f"Highest close {closes.max():,.2f} ({day(closes.idxmax())}), lowest {closes.min():,.2f} ({day(closes.idxmin())}).",
           "" if step == 1 else f"Table: one close out of every {step}.",
           *[f"{day(ts)}: {v:,.2f}" for ts, v in rows.items()]]
    if args.get("chart"):
        try:
            out.append(_chart(root, sym, title, cur, period, closes))
        except (OSError, ValueError) as e:
            out.append(f"Error: the chart could not be saved ({e}).")
    return "\n".join(x for x in out if x)


def _chart(root, sym, title, cur, period, closes):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure   # no pyplot: safe outside the main thread
    root = Path(root or workspace.DEFAULT_ROOT).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H%M")
    out = workspace._safe(root, f"charts/{re.sub(r'[^A-Za-z0-9.-]+', '', sym) or 'chart'} {period} {stamp}.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig = Figure(figsize=(8, 4), dpi=150, facecolor="#0f1115")
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(facecolor="#0f1115")
    ax.plot(closes.index, closes.values, color="#8b7bff", linewidth=1.8)
    ax.fill_between(closes.index, closes.values, closes.min(), color="#8b7bff", alpha=.12)
    ax.set_title(f"{title} · {period}", color="#e7e9ee", fontsize=11, loc="left")
    ax.set_ylabel(cur, color="#8d95a3")
    ax.tick_params(colors="#8d95a3", labelsize=8)
    ax.grid(color="#272d37", linewidth=.6)
    for side in ax.spines.values():
        side.set_color("#272d37")
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out, facecolor=fig.get_facecolor())
    return f"Chart saved to {out.relative_to(root)} (full path: {out}). It is shown to the user in the chat."
