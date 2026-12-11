"""Announcements of a Spanish listed company at the CNMV (the market regulator), with their exact links.

The CNMV pages are mostly menu: read with fetch_url they are cut before the list, and models then guess the long
document links and land on an error page. This tool reads the lists here and gives dates, titles and links;
the model opens the one it needs with fetch_url (a PDF is read by the app).
"""
import datetime as dt
import html
import re
import unicodedata

import httpx

TOOLS = [{"type": "function", "function": {
    "name": "cnmv_documents",
    "description": "Official announcements of a Spanish listed company at the CNMV (dividends, results, "
                   "acquisitions, inside information…), newest first: date, type, title and the exact link to each "
                   "PDF. Open a document with fetch_url and its exact link. Use it instead of opening cnmv.es pages.",
    "parameters": {"type": "object", "properties": {
        "nif": {"type": "string", "description": "The company's NIF (Spanish tax number), e.g. 'A28294726' for "
                                                 "Enagás. If you do not know it, find it with web_search."},
        "search": {"type": "string", "description": "Only announcements whose title has this word, "
                                                    "e.g. 'dividendo'. Optional."},
        "since_year": {"type": "integer", "description": "Go back to this year. Default: last year. "
                                                         "Before 2020 it is slower."}},
        "required": ["nif"]}}}]

BASE = "https://www.cnmv.es/portal"
LISTS = [   # (kind, url, first year it covers)
    ("Otra información relevante", BASE + "/otra-informacion-relevante/resultado-oir.aspx?nif={nif}&lang=es&page={page}", 2020),
    ("Información privilegiada", BASE + "/informacion-privilegiada/resultado-ip.aspx?nif={nif}&lang=es&page={page}", 2020),
    ("Hecho relevante", BASE + "/hr/resultadobusquedahr.aspx?nif={nif}&division=1&lang=es&page={page}", 0),
]
MAX_PAGES = 25   # 10 announcements a page
MAX_LINES = 40


def _plain(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _fold(s):
    return unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()


def _items(page):
    """(date, type, title, link) of each announcement on a list page, and the company name."""
    name = re.search(r'class="tit-small">([^<]+)<', page)
    out = []
    for chunk in re.split(r'id="[^"]*liFechaRegistro"', page)[1:]:
        date = re.search(r">\s*(\d\d/\d\d/\d{4})", chunk)
        link = re.search(r'href="([^"]*verdocumento/ver\?[^"]+)"[^>]*>(.*?)</a>', chunk, re.S)
        if not (date and link):
            continue
        kind = re.search(r'descripcionSubtituloCabecera"[^>]*>(.*?)</span>', chunk, re.S)
        out.append((dt.datetime.strptime(date.group(1), "%d/%m/%Y").date(), _plain(kind.group(1)) if kind else "",
                    _plain(link.group(2)), html.unescape(link.group(1))))
    return out, _plain(name.group(1)) if name else ""


def run(args):
    nif = re.sub(r"[^A-Z0-9]", "", str(args.get("nif") or "").upper())
    if not re.fullmatch(r"[A-Z]\d{7}[A-Z0-9]", nif):
        return "Error: give the company's NIF, a letter and 8 characters, e.g. A28294726."
    words = _fold(str(args.get("search") or "")).split()
    year = dt.date.today().year
    try:
        since = int(args.get("since_year") or year - 1)
    except (TypeError, ValueError):
        since = year - 1
    found, seen, company, errors = [], set(), "", []
    with httpx.Client(headers={"User-Agent": "Mozilla/5.0"}, timeout=30, follow_redirects=True) as client:
        for form in (nif, f"{nif[0]}-{nif[1:]}"):   # the CNMV files some companies as A-28294726
            try:
                if _items(client.get(LISTS[0][1].format(nif=form, page=0)).text)[1]:
                    nif = form
                    break
            except httpx.HTTPError:
                pass
        for kind, url, first in LISTS:
            if since >= 2020 and first == 0:   # the old list (until 2020) only when asked for older years
                continue
            for page in range(MAX_PAGES):
                try:
                    r = client.get(url.format(nif=nif, page=page))
                except httpx.HTTPError as e:
                    errors.append(f"{kind}: {e}")
                    break
                items, name = _items(r.text)
                company = company or name
                for d, sub, title, link in items:
                    if link not in seen and d.year >= since and all(w in _fold(f"{sub} {title}") for w in words):
                        found.append((d, sub or kind, title, link))
                        seen.add(link)
                if not items or items[-1][0].year < since or not re.search(rf"[?&;]page={page + 1}\b", r.text):
                    break
    if not company and not found:
        return f"Error: the CNMV has no announcements for NIF {nif}. Check the NIF." + (f" ({'; '.join(errors)})" if errors else "")
    found.sort(key=lambda x: x[0], reverse=True)
    what = f" with '{args.get('search')}' in the title" if words else ""
    head = f"{company or nif} (NIF {nif}): {len(found)} CNMV announcements since {since}{what}, newest first."
    if len(found) > MAX_LINES:
        head += f" Showing the {MAX_LINES} newest: use search or since_year to narrow."
    lines = [f"- {d:%d/%m/%Y} · {sub} · {title} · {link}" for d, sub, title, link in found[:MAX_LINES]]
    return "\n".join([head, *lines, "Open one with fetch_url and its exact link (a PDF)."])
