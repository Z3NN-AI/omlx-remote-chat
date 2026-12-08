"""Stock and index quotes in one line, for small models (Apple's on-device model has a tiny context).

Data from Yahoo Finance's public endpoints (no key): search by name, then the daily closes.
"""
import datetime as dt
import re
import unicodedata
from zoneinfo import ZoneInfo

import httpx

TOOLS = [{"type": "function", "function": {
    "name": "stock_quote",
    "description": "Latest price of a stock market index or a share: last close (or live price), change and date.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Index or company, e.g. 'Nikkei 225', 'KOSPI', 'DAX', 'Apple'."}},
        "required": ["name"]}}}]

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


def run(args):
    name = str(args.get("name") or "").strip()
    if not name:
        return "Error: give the name of an index or a company."
    try:
        with httpx.Client(headers=HEADERS, timeout=15) as client:
            sym = ALIASES.get(_norm(name)) or _symbol(client, name)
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
