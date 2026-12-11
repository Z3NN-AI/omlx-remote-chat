"""Stock and index quotes and history from Yahoo Finance (no key).

stock_quote answers in one line, for small models (Apple's on-device model has a tiny context).
stock_history uses the yfinance library and can draw a chart, saved as PNG in the workspace.
"""
import datetime as dt
import re
import unicodedata
from zoneinfo import ZoneInfo

import httpx

import charts
import cnmv

TOOLS = [{"type": "function", "function": {
    "name": "stock_quote",
    "description": "Latest price of a stock market index, a share, an exchange rate, gold or silver: last close (or live price), "
                   "change and date.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Index, company or currency pair, e.g. 'Nikkei 225', 'KOSPI', 'DAX', "
                                                  "'Apple', 'EUR/PLN', 'gold', 'silver'."}},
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
HISTORY_TOOLS.append({"type": "function", "function": {
    "name": "company_financials",
    "description": "A company's figures from its financial statements, yearly (last 4-5 years) or quarterly: revenue, "
                   "profits, EBITDA, cash flow, free cash flow, buybacks, dividends, cash, debt, equity, shares and "
                   "earnings per share, plus market cap and P/E now. Values in millions.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Company or its ticker for a given exchange, e.g. 'Google', "
                                                  "'Toyota', 'ITX.MC' (Inditex in Madrid)."},
        "period": {"type": "string", "enum": ["yearly", "quarterly"], "description": "Default yearly."}},
        "required": ["name"]}}})
HISTORY_TOOLS += cnmv.TOOLS   # official announcements of Spanish companies
# one close per day up to a year, then per week, then per month
PERIODS = {"5d": "1d", "1mo": "1d", "3mo": "1d", "6mo": "1d", "1y": "1d", "2y": "1wk", "5y": "1wk", "10y": "1mo", "max": "1mo"}
MAX_ROWS = 24   # rows of the table given to the model

HEADERS = {"User-Agent": "Mozilla/5.0"}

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
# Gold and silver: Yahoo's search gives shares and ETFs ("oro" an ETF, "gold" a company), never the metal. These are the
# COMEX futures, the usual reference price, in US dollars per troy ounce.
METALS = {"GC=F": "gold, oro, xau, gold price, precio oro", "SI=F": "silver, plata, xag, silver price, precio plata"}
METAL_ALIASES = {alias: sym for sym, names in METALS.items() for alias in [*names.split(", "), sym.lower()]}
FILLER = {"index", "indice", "the", "bolsa", "de", "del", "la", "stock", "market", "exchange", "of"}


def _norm(name):
    """'Índice Nikkei 225 (Japan)' -> 'nikkei 225'"""
    s = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    s = re.sub(r"\(.*?\)", " ", s)
    return " ".join(w for w in re.sub(r"[^a-z0-9&]+", " ", s).split() if w not in FILLER)


ALIASES = {alias: sym for sym, names in MAIN_INDEXES.items() for alias in names.split(", ")}

# Spanish companies by their usual name: Yahoo's search misses some Madrid listings ("Inditex" gives Milan,
# Mexico or Frankfurt, never ITX.MC) and the user follows the Spanish market.
SPAIN = {
    "ACS.MC": "acs", "ACX.MC": "acerinox", "BBVA.MC": "bbva, banco bilbao vizcaya, banco bilbao vizcaya argentaria",
    "BKT.MC": "bankinter", "ANA.MC": "acciona", "CABK.MC": "caixabank, caixa bank", "ENG.MC": "enagas",
    "NTGY.MC": "naturgy, gas natural", "GRF.MC": "grifols", "FER.MC": "ferrovial",
    "RED.MC": "redeia, red electrica, red electrica espana", "ITX.MC": "inditex, zara, industria diseno textil",
    "REP.MC": "repsol", "IBE.MC": "iberdrola", "IDR.MC": "indra", "MAP.MC": "mapfre", "TEF.MC": "telefonica",
    "SCYR.MC": "sacyr", "SAB.MC": "sabadell, banco sabadell", "SAN.MC": "santander, banco santander",
    "COL.MC": "colonial, inmobiliaria colonial", "IAG.MC": "iag, international airlines group", "ELE.MC": "endesa",
    "AMS.MC": "amadeus", "ROVI.MC": "rovi, laboratorios rovi", "SLR.MC": "solaria", "FDR.MC": "fluidra",
    "MTS.MC": "arcelormittal, arcelor mittal", "MRL.MC": "merlin, merlin properties", "LOG.MC": "logista",
    "AENA.MC": "aena", "CLNX.MC": "cellnex", "UNI.MC": "unicaja, unicaja banco", "ANE.MC": "acciona energia",
    "PUIG.MC": "puig", "SAI.MC": "substrate ai, substrate artificial intelligence", "ALNT.MC": "alantra",
    "EAT.MC": "amrest", "ATRY.MC": "atrys, atrys health", "ADX.MC": "audax, audax renovables", "AZK.MC": "azkoyen",
    "CBAV.MC": "clinica baviera, baviera", "BKY.MC": "berkeley energia", "CASH.MC": "prosegur cash",
    "OLE.MC": "deoleo", "DOM.MC": "dominion, global dominion", "ENER.MC": "ecoener",
    "EDR.MC": "edreams, edreams odigeo", "ENC.MC": "ence", "EZE.MC": "ezentis", "GEST.MC": "gestamp",
    "IZER.MC": "izertis", "LGT.MC": "lingotes, lingotes especiales", "NTH.MC": "naturhouse",
    "NXT.MC": "nextil, nueva expresion textil", "NEA.MC": "nicolas correa", "ORY.MC": "oryzon",
    "PRM.MC": "prim", "PSG.MC": "prosegur", "RJF.MC": "reig jofre", "GSJ.MC": "grupo san jose, san jose",
    "TLGO.MC": "talgo", "TSK.MC": "tsk", "TUB.MC": "tubacex", "VOC.MC": "vocento", "EBRO.MC": "ebro, ebro foods",
    "CAF.MC": "caf", "CIE.MC": "cie, cie automotive", "FAE.MC": "faes, faes farma", "VIS.MC": "viscofan",
    "ALM.MC": "almirall", "VID.MC": "vidrala", "GRE.MC": "grenergy",
    "PHM.MC": "pharma mar, pharmamar", "LDA.MC": "linea directa, linea directa aseguradora", "MEL.MC": "melia",
    "TRE.MC": "tecnicas reunidas", "A3M.MC": "atresmedia", "ENO.MC": "elecnor",
    "R4.MC": "renta 4", "MVC.MC": "metrovacesa", "HOME.MC": "neinor, neinor homes", "OHLA.MC": "ohla",
    "MCM.MC": "miquel y costas", "IBG.MC": "iberpapel",
}
SPAIN_ALIASES = {alias: sym for sym, names in SPAIN.items() for alias in names.split(", ")}
# Secondary listings of companies quoted elsewhere: German regional exchanges, Tradegate, Mexico, Aequitas NEO, OTC
SECONDARY = {"HAM", "HAN", "MUN", "STU", "FRA", "DUS", "BER", "TLO", "MEX", "NEO", "PNK", "OQX"}


def _symbol(client, name, kinds=("INDEX", "EQUITY", "ETF")):
    found = candidates(client, name, kinds)
    return found[0] if found else None


def candidates(client, name, kinds=("INDEX", "EQUITY", "ETF")):
    """Symbols for a name, best first."""
    r = client.get("https://query2.finance.yahoo.com/v1/finance/search",
                   params={"q": name, "quotesCount": 8, "newsCount": 0})
    r.raise_for_status()
    found = [x for x in r.json().get("quotes", []) if x.get("symbol") and x.get("quoteType") in kinds]
    q = name.strip().upper()

    def rank(item):
        i, x = item
        sym = x["symbol"].upper()
        exact = q in (sym, sym.lstrip("^").split(".")[0])   # "WIG" is WIG.WA, "ITX.MC" is ITX.MC
        secondary = "CDR" in (x.get("shortname") or "").upper() or x.get("exchange") in SECONDARY   # receipts, OTC…
        return (not exact, x["quoteType"] == "ETF", secondary, not sym.endswith(".MC"), i)   # Madrid, then Yahoo's order
    return [x["symbol"] for _, x in sorted(enumerate(found), key=rank)]


CURRENCIES = {"EUR", "USD", "GBP", "JPY", "CHF", "CNY", "PLN", "SEK", "NOK", "DKK", "CZK", "HUF", "RON", "BGN", "TRY",
              "CAD", "AUD", "NZD", "MXN", "BRL", "INR", "KRW", "HKD", "SGD", "ZAR", "ILS"}


def _pair(name):
    """'EUR/PLN', 'EURPLN' or 'EURPLN=X' -> Yahoo's 'EURPLN=X' (its search finds certificates, not the rate)."""
    import re
    m = re.fullmatch(r"\s*([A-Za-z]{3})\s*[/ -]?\s*([A-Za-z]{3})(?:=X)?\s*", name or "")
    if m and m.group(1).upper() in CURRENCIES and m.group(2).upper() in CURRENCIES:
        return f"{m.group(1).upper()}{m.group(2).upper()}=X"
    return None


def _resolve(client, name, kinds=("INDEX", "EQUITY", "ETF")):
    return (_pair(name) or METAL_ALIASES.get(name.strip().lower()) or METAL_ALIASES.get(_norm(name))
            or (ALIASES.get(_norm(name)) if "INDEX" in kinds else None)
            or (SPAIN_ALIASES.get(_norm(name)) if "EQUITY" in kinds else None) or _symbol(client, name, kinds))


def run(name, root, args):
    if name == "stock_history":
        return history(root, args)
    if name == "company_financials":
        return financials(args)
    if name == "cnmv_documents":
        return cnmv.run(args)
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
            f"{price:,.2f} {m.get('currency') or ''}{' per troy ounce' if sym in METALS else ''}{change}.")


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
    fig, ax = charts.figure("dark")
    ax.plot(closes.index, closes.values, color="#8b7bff", linewidth=1.8)
    ax.fill_between(closes.index, closes.values, closes.min(), color="#8b7bff", alpha=.12)
    ax.set_title(f"{title} · {period}", color="#e7e9ee", fontsize=11, loc="left")
    ax.set_ylabel(cur)
    ax.grid(axis="x", color="#272d37", linewidth=.6)
    fig.autofmt_xdate()
    name = f"charts/{re.sub(r'[^A-Za-z0-9.-]+', '', sym) or 'chart'} {period} {dt.datetime.now():%Y-%m-%d %H%M}.png"
    return charts.saved(*charts.save(fig, root, name))


# Company figures: rows of yfinance's statements (first name found wins), in millions.
FIN_ROWS = [
    ("Revenue", "income", ["Total Revenue", "Operating Revenue"]),
    ("Gross profit", "income", ["Gross Profit"]),
    ("Operating income", "income", ["Operating Income"]),
    ("EBITDA", "income", ["EBITDA", "Normalized EBITDA"]),
    ("Net income", "income", ["Net Income", "Net Income Common Stockholders"]),
    ("Operating cash flow", "cash", ["Operating Cash Flow"]),
    ("Capital expenditure", "cash", ["Capital Expenditure"]),
    ("Free cash flow", "cash", ["Free Cash Flow"]),
    ("Share buybacks", "cash", ["Repurchase Of Capital Stock"]),
    ("Dividends paid", "cash", ["Cash Dividends Paid", "Common Stock Dividend Paid"]),
    ("Cash and equivalents", "balance", ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"]),
    ("Total debt", "balance", ["Total Debt"]),
    ("Shareholders' equity", "balance", ["Stockholders Equity", "Common Stock Equity"]),
    ("Shares outstanding", "balance", ["Ordinary Shares Number", "Share Issued"]),
]


def financials(args):
    name = str(args.get("name") or "").strip()
    quarterly = args.get("period") == "quarterly"
    if not name:
        return "Error: give the name of a company."
    try:
        with httpx.Client(headers=HEADERS, timeout=15) as client:
            syms = candidates(client, name, kinds=("EQUITY",))
    except httpx.HTTPError as e:
        return f"Error: the quote service did not answer ({e})."
    if not syms:
        return f"Error: no company found for '{name}'."
    import yfinance as yf
    q = "quarterly_" if quarterly else ""
    for sym in syms[:4]:   # some listings (other exchanges) have no statements: try the next one
        try:
            t = yf.Ticker(sym)
            sheets = {"income": getattr(t, f"{q}income_stmt"), "cash": getattr(t, f"{q}cashflow"),
                      "balance": getattr(t, f"{q}balance_sheet")}
        except Exception:  # yfinance raises many kinds of errors
            continue
        if not sheets["income"].empty:
            break
    else:
        return f"Error: Yahoo Finance has no financial statements for {', '.join(syms[:4])}."
    try:
        info = t.info or {}
    except Exception:
        info = {}
    dates = sorted({c for df in sheets.values() for c in df.columns}, reverse=True)[:5 if not quarterly else 6]
    if not dates:
        return f"Error: Yahoo Finance has no financial statements for {sym} (indexes and funds have none)."

    def row(kind, names):
        df = sheets[kind]
        for n in names:
            if n in df.index:
                return {d: df.at[n, d] for d in df.columns}
        return None
    rows = []
    for label, kind, names in FIN_ROWS:
        r = row(kind, names)
        if r:
            rows.append((label, r))
    got = dict(rows)
    ni, sh = got.get("Net income"), got.get("Shares outstanding")
    if ni and sh:   # Yahoo gives no yearly EPS: approximate it
        rows.append(("EPS (approx.: net income / shares)", {d: ni[d] / sh[d] for d in ni if d in sh and sh[d]}))

    dates = [d for d in dates if any(r.get(d) == r.get(d) and r.get(d) is not None for _, r in rows)]   # drop empty periods

    def cell(label, v):
        if v is None or v != v:   # missing or NaN
            return "–"
        if label.startswith("EPS"):
            return f"{v:,.2f}"
        return f"{v / 1e6:,.0f}"
    cur = info.get("financialCurrency") or info.get("currency") or ""
    head = "Period ends: " + " | ".join(d.strftime("%Y-%m-%d") for d in dates)
    out = [f"{info.get('longName') or sym} ({sym}), {'quarterly' if quarterly else 'yearly'} figures in {cur} "
           "millions (EPS and per-share values in units), newest first. Source: Yahoo Finance.", head]
    out += [f"{label}: " + " | ".join(cell(label, r.get(d)) for d in dates) for label, r in rows]
    extra = [f"{k}: {fmt(info[key])}" for k, key, fmt in [
        ("Market cap (millions)", "marketCap", lambda v: f"{v / 1e6:,.0f}"),
        ("Trailing P/E", "trailingPE", lambda v: f"{v:.2f}"),
        ("Trailing 12-month EPS", "trailingEps", lambda v: f"{v:.2f}"),
        ("Dividend yield %", "dividendYield", lambda v: f"{v:.2f}"),
        ("Sector", "sector", str)] if info.get(key) is not None]
    if extra:
        out.append("Now: " + "; ".join(extra) + ".")
    return "\n".join(out)
