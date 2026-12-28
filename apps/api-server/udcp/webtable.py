"""Web pages as data (crawling engine): HTML tables become rows, robots.txt is honoured, links are listed for the
next hop, and the data.go.kr catalog is searchable without a key.

Every fetch goes through egress (pinned IP, no redirects, size cap). Pages are untrusted data: nothing in them is
executed or followed except same-site links the caller asks for. One user agent names the bot so sites can block it.
"""
import re
import time
from html.parser import HTMLParser
from urllib.parse import quote_plus, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from . import egress
from .errors import UdcpError

UA = "NexusDataBot/1 (data platform; honours robots.txt)"
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"}
MAX_PAGE = 5 * 1024 * 1024
MAX_TABLES, MAX_ROWS, MAX_LINKS = 20, 10_000, 40
MAX_COLS, MAX_CELLS = 200, 200_000  # a tiny page with a huge colspan or one wide row must not fill memory
_ROBOTS: dict[str, tuple[float, object]] = {}  # origin -> (expiry, parser | None = all allowed | network error)
ROBOTS_TTL, ROBOTS_FAIL_TTL = 3600, 60  # a failed fetch is retried after a minute, not kept for an hour


def decode(body: bytes) -> str:
    """UTF-8, else the page's declared charset, else CP949 (older Korean public sites)."""
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        m = re.search(rb'charset=["\']?([A-Za-z0-9_-]+)', body[:4096])
        for enc in ([m.group(1).decode()] if m else []) + ["cp949"]:
            try:
                return body.decode(enc)
            except (LookupError, UnicodeDecodeError):
                continue
        return body.decode("utf-8", "replace")


def allowed(url: str) -> bool:
    """robots.txt for our user agent (RFC 9309): 4xx = no rules, 5xx = do not crawl. One redirect on the same host is
    followed (http -> https, a moved file). Unreachable is a network error (NET code), not "robots disallow"."""
    u = urlsplit(url)
    origin = f"{u.scheme}://{u.netloc}"
    hit = _ROBOTS.get(origin)
    if not hit or hit[0] < time.time():
        if len(_ROBOTS) >= 1000:  # any user can name new sites: keep the cache bounded
            _ROBOTS.clear()
        try:
            r = egress.get(origin + "/robots.txt", {"User-Agent": UA}, max_body=512 * 1024)
            if r.status in (301, 302, 303, 307, 308):
                to = urljoin(origin + "/robots.txt", r.headers.get("location", ""))
                if urlsplit(to).scheme in ("http", "https") and urlsplit(to).hostname == u.hostname:
                    r = egress.get(to, {"User-Agent": UA}, max_body=512 * 1024)
            status, text = r.status, decode(r.body)
        except egress.Blocked:
            raise
        except Exception as e:  # noqa: BLE001 - DNS, refused, TLS, timeout: told as what it is, for a minute
            _ROBOTS[origin] = (time.time() + ROBOTS_FAIL_TTL, e)
            raise
        if 400 <= status < 500:
            parser = None
        else:
            parser = RobotFileParser()
            parser.parse(text.splitlines() if status == 200 else ["User-agent: *", "Disallow: /"])
        hit = _ROBOTS[origin] = (time.time() + ROBOTS_TTL, parser)
    if isinstance(hit[1], Exception):
        raise hit[1].with_traceback(None)
    return hit[1] is None or hit[1].can_fetch(UA, url)


def fetch(url: str) -> bytes:
    if not url.startswith(("https://", "http://")) or len(url) > 2000:
        raise UdcpError("VAL.INVALID_INPUT", "an http(s) URL is required")
    try:
        ok = allowed(url)
        r = egress.get(url, HEADERS, max_body=MAX_PAGE) if ok else None
    except Exception as e:  # noqa: BLE001 - blocked address, DNS, TLS, timeout: one catalog code, not a 500
        raise UdcpError(egress.classify_exc(e)[1], type(e).__name__) from None
    if r is None:
        raise UdcpError("DATA.ROBOTS_DISALLOWED", "robots.txt disallows this page")
    if r.status != 200:
        raise UdcpError("NET.UNEXPECTED_RESPONSE", f"HTTP {r.status}")
    return r.body


class _Parser(HTMLParser):
    """Tables (nested ones each on their own), the title and links. Script and style text is dropped."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[tuple[list[str], bool]]] = []  # rows of (cells, all cells were <th>)
        self.stack: list[list] = []  # open tables
        self.row: list[str] | None = None
        self.row_th = True
        self.cell: list[str] | None = None
        self.span = 1
        self.title, self.links, self.skip, self.in_title, self.a = "", [], 0, False, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag == "table":
            self.stack.append([])
        elif tag == "tr" and self.stack:
            self.row, self.row_th = [], True
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
            self.row_th &= tag == "th"
            span = str(a.get("colspan") or "1")
            self.span = max(1, min(int(span), 50)) if span.isdigit() else 1
        elif tag == "a" and a.get("href"):
            self.a = [a["href"], []]
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self.in_title = False
        elif tag in ("td", "th") and self.cell is not None and self.row is not None:
            text = re.sub(r"\s+", " ", "".join(self.cell)).strip()
            self.row.extend([text] * min(self.span, MAX_COLS - len(self.row)))  # spanned cell repeats, row capped at MAX_COLS
            self.cell = None
        elif tag == "tr" and self.row is not None and self.stack:
            if self.row:
                self.stack[-1].append((self.row, self.row_th))
            self.row = None
        elif tag == "table" and self.stack:
            t = self.stack.pop()
            if t and len(self.tables) < MAX_TABLES:
                self.tables.append(t)
        elif tag == "a" and self.a:
            if len(self.links) < 500:
                self.links.append((self.a[0], re.sub(r"\s+", " ", "".join(self.a[1])).strip()[:120]))
            self.a = None

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_title:
            self.title += data
        if self.cell is not None:
            self.cell.append(data)
        if self.a:
            self.a[1].append(data)


def _parse(html: bytes) -> _Parser:
    p = _Parser()
    p.feed(decode(html))
    p.close()
    return p


def _rows(table: list[tuple[list[str], bool]]) -> list[dict]:
    """The first row is the header when it is all <th>, or when more rows follow; names are made unique; short rows
    are padded, long ones cut."""
    if not table:
        return []
    head, body = (table[0][0], table[1:]) if table[0][1] or len(table) > 1 else ([], table)
    width = min(max(len(r) for r, _ in table), MAX_COLS)
    names, seen = [], {}
    for i in range(width):
        n = (head[i] if i < len(head) else "") or f"열{i + 1}"
        seen[n] = seen.get(n, 0) + 1
        names.append(n if seen[n] == 1 else f"{n}_{seen[n]}")
    out = []
    for cells, _ in body[:min(MAX_ROWS, MAX_CELLS // max(width, 1))]:
        cells = (cells + [""] * width)[:width]
        if any(cells):
            out.append(dict(zip(names, cells)))
    return out


def tables(html: bytes) -> list[list[dict]]:
    return [_rows(t) for t in _parse(html).tables]


TABLE_PATH = re.compile(r"^table(?:\.(\d{1,2}))?$")  # records_path for an HTML page: table, table.0, table.3


def page(url: str) -> dict:
    """What a page holds, for the assistant: title, tables (columns, row count, 5 sample rows), same-site links."""
    p = _parse(fetch(url))
    host = urlsplit(url).netloc
    links, seen = [], set()
    for href, text in p.links:
        full = urljoin(url, href).split("#")[0]
        if urlsplit(full).netloc == host and full.startswith(("https://", "http://")) and full not in seen:
            seen.add(full)
            links.append({"url": full, "text": text})
        if len(links) >= MAX_LINKS:
            break
    ts = [_rows(t) for t in p.tables]
    return {"url": url, "title": re.sub(r"\s+", " ", p.title).strip()[:200],
            "tables": [{"records_path": f"table.{i}", "columns": list(t[0])[:30] if t else [], "rows": len(t), "sample": t[:5]}
                       for i, t in enumerate(ts) if t],
            "links": links}


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s)).strip()


def search_data_go_kr(query: str, n: int = 10) -> list[dict]:
    """The data.go.kr catalog search page (Open API datasets), read like a person would. shortcut: tied to the page's
    markup (apply-result-item); switch to an official catalog API if data.go.kr publishes one."""
    url = f"https://www.data.go.kr/tcs/dss/selectDataSetList.do?dType=API&keyword={quote_plus(query[:100])}"
    html = decode(fetch(url))
    out = []
    for block in html.split('class="apply-result-item"')[1:]:
        m = re.search(r'href="(/data/(\d+)/openapi\.do)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        summary = re.search(r'class="apply-result-summary">(.*?)</span>', block, re.S)
        fmt = re.search(r'data-ext="([A-Z+]+)"', block)
        cats = [_clean(c) for c in re.findall(r'krds-badge small[^"]*">(.*?)</span>', block, re.S)]
        out.append({"title": _clean(m.group(3))[:150], "page": "https://www.data.go.kr" + m.group(1), "id": m.group(2),
                    "summary": _clean(summary.group(1))[:300] if summary else "", "format": fmt.group(1) if fmt else "",
                    "categories": cats[:3]})
        if len(out) >= n:
            break
    return out
