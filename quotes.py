"""Stock and index quotes in one line, for small models (Apple's on-device model has a tiny context).

Data from Yahoo Finance's public endpoints (no key): search by name, then the daily closes.
"""
import datetime as dt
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


def _symbol(client, name):
    r = client.get("https://query2.finance.yahoo.com/v1/finance/search",
                   params={"q": name, "quotesCount": 6, "newsCount": 0})
    r.raise_for_status()
    found = [x for x in r.json().get("quotes", []) if x.get("symbol") and x.get("quoteType") in KIND_ORDER]
    if not found:
        return None
    return min(found, key=lambda x: KIND_ORDER[x["quoteType"]])["symbol"]


def run(args):
    name = str(args.get("name") or "").strip()
    if not name:
        return "Error: give the name of an index or a company."
    try:
        with httpx.Client(headers=HEADERS, timeout=15) as client:
            sym = _symbol(client, name)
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
