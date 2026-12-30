"""Web pages as data (crawling engine): HTML tables become rows, the main text becomes Markdown for the assistant,
robots.txt is honoured, links are listed for the next hop, and the data.go.kr catalog is searchable without a key.
A page this reader finds empty (drawn by JavaScript) may be read once more by Firecrawl (firecrawl.py), if configured.

Every fetch goes through egress (pinned IP, no redirects, size cap). Pages are untrusted data: nothing in them is
executed or followed except same-site links the caller asks for. One user agent names the bot so sites can block it.
"""
import re
import time
from html.parser import HTMLParser
from urllib.parse import quote_plus, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from . import egress, firecrawl
from .errors import UdcpError

UA = "NexusDataBot/1 (data platform; honours robots.txt)"
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"}
MAX_PAGE = 5 * 1024 * 1024
MAX_TABLES, MAX_ROWS, MAX_LINKS = 20, 10_000, 40
MAX_COLS, MAX_CELLS = 200, 200_000  # a tiny page with a huge colspan or one wide row must not fill memory
_ROBOTS: dict[str, tuple[float, object]] = {}  # origin -> (expiry, parser | None = all allowed | network error)
MAX_MARKDOWN, MD_ROWS, MD_CELL = 12_000, 20, 200  # characters of page text, rows shown per table, characters per cell
MD_BYTES = 512 * 1024  # a larger page is read for its tables and links only: Render free has 0.1 CPU for all of it
MENU_LINKS = 15  # links outside the text that the model still sees
NEAR_EMPTY = 200  # a page with less text than this and no table was probably drawn by JavaScript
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


def fetch(url: str, max_body: int = MAX_PAGE) -> bytes:
    if not url.startswith(("https://", "http://")) or len(url) > 2000:
        raise UdcpError("VAL.INVALID_INPUT", "an http(s) URL is required")
    try:
        ok = allowed(url)
        r = egress.get(url, HEADERS, max_body=max_body) if ok else None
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


def _abs(base: str, href: str) -> str:
    """The absolute http(s) address without its fragment, or "" (javascript:, mailto:, malformed)."""
    try:
        full = urljoin(base, href.strip()).split("#")[0]
        return full if urlsplit(full).scheme in ("http", "https") and not re.search(r"[\s<>()]", full) else ""
    except ValueError:
        return ""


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


# Page furniture: these tags, ARIA roles and the id/class names Korean sites use for them (gnb, lnb, snb).
_CHROME = {"nav", "footer", "aside", "header"}
_CHROME_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search"}
_CHROME_NAMES = {"gnb", "lnb", "snb", "nav", "navbar", "sidebar", "breadcrumb", "breadcrumbs", "skipnav", "footer"}
_HIDDEN = {"template", "svg", "iframe", "select", "button", "textarea"}
_BLOCKS = {"p", "div", "section", "article", "main", "ul", "ol", "dl", "dt", "dd", "tr", "td", "th", "table", "figure",
           "figcaption", "blockquote", "pre", "form", "hr", "br", "address", "details", "summary"}
_HEADINGS = {f"h{i}": "#" * i for i in range(1, 7)}


class _Markdown(_Parser):
    """_Parser plus the page text as Markdown. Tables keep _Parser's numbering, so `table.N` above a table here is the
    records_path that ingestion reads. chrome=False keeps menus and footers (a page that is nothing else)."""
    def __init__(self, base: str, chrome: bool = True):
        super().__init__()
        self.base, self.chrome = base, chrome
        self.out: list[str] = []
        self.drop: list | None = None  # [tag, open count]: inside furniture, nothing is written
        self.link: tuple[str, int] | None = None  # (address, where its text starts in out)
        self.shown: set[str] = set()  # addresses already written: a card links its picture and its title
        self.starts: list[list] = []  # open tables: [position in out, tables closed before it, holds another table]
        self.inside = 0  # open <main>/<article>: a <header> there holds the title
        self.regions: dict[str, list[list[int]]] = {"main": [], "article": []}
        self.open: dict[str, list[list[int]]] = {"main": [], "article": []}  # the regions still open, innermost last

    def _furniture(self, tag: str, a: dict) -> bool:
        if tag in _HIDDEN:
            return True
        if not self.chrome or tag in ("html", "body", "main", "article"):
            return False
        if tag == "header":
            return not self.inside
        names = {str(a.get("id") or "").lower(), *str(a.get("class") or "").lower().split()}
        return (tag in _CHROME or a.get("role") in _CHROME_ROLES or a.get("id") == "header"
                or (tag in ("div", "ul", "ol", "section") and bool(names & _CHROME_NAMES)))

    def _end_link(self):
        if not self.link:
            return
        url, at = self.link
        self.link = None
        label = " ".join("".join(self.out[at:]).split())
        if label and url and url not in self.shown and len(url) <= 500:
            self.shown.add(url)
            own = urlsplit(url).netloc == urlsplit(self.base).netloc  # an address of another site is only its label (_own_links)
            self.out[at:] = [f"[{label}]({url})" if own else label]

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.drop:
            self.drop[1] += tag == self.drop[0]
            return
        a = dict(attrs)
        if self._furniture(tag, a):
            self.drop = [tag, 1]
        elif tag == "a":
            self._end_link()
            if a.get("href"):
                self.link = (_abs(self.base, a["href"]), len(self.out))
        elif self.link and (tag in _HEADINGS or tag in _BLOCKS or tag == "li"):
            self.out.append(" ")  # a whole card inside one link stays on one line
        elif tag in _HEADINGS:
            self.out.append(f"\n{_HEADINGS[tag]} ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in _BLOCKS:
            if tag == "table":
                if self.starts:
                    self.starts[-1][2] = True
                self.starts.append([len(self.out), len(self.tables), False])
            elif tag in self.regions:
                self.inside += 1
                self.regions[tag].append([len(self.out), -1])
                self.open[tag].append(self.regions[tag][-1])
            self.out.append("\n")

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if self.drop:
            self.drop[1] -= tag == self.drop[0]
            if self.drop[1] <= 0:
                self.drop = None
            return
        if tag == "a":
            self._end_link()
        elif tag in _HEADINGS or tag in _BLOCKS or tag == "li":
            self.out.append(" " if self.link else "\n")
        if tag == "table" and self.starts:
            at, before, layout = self.starts.pop()
            if not layout and len(self.tables) > before:  # a table around other tables is page layout: keep its text
                if lines := _md_table(len(self.tables) - 1, _rows(self.tables[-1])):
                    self.out[at:] = ["\n", *lines]
                    self.link = None
        elif tag in self.regions:
            self.inside = max(0, self.inside - 1)
            if self.open[tag]:
                self.open[tag].pop()[1] = len(self.out)

    def handle_data(self, data):
        super().handle_data(data)
        if not (self.skip or self.drop or self.in_title):
            self.out.append(re.sub(r"[\s\0]+", " ", data))

    def text(self) -> str:
        """The <main> part, else the only <article>, else everything."""
        self._end_link()
        whole = _tidy(self.out)
        for tag, regions in self.regions.items():
            if len(regions) == 1:
                a, b = regions[0]
                part = _tidy(self.out[a:b if b >= 0 else None])
                if len(part) >= NEAR_EMPTY:
                    return part
        return whole


def _md_table(n: int, rows: list[dict]) -> list[str]:
    if not rows or len(rows[0]) < 2:  # one column is a list or a layout box: its text is already there
        return []

    def line(cells) -> str:
        return "\n| " + " | ".join(str(c)[:MD_CELL].replace("|", "\\|") for c in cells) + " |"
    more = f", 처음 {MD_ROWS}행만" if len(rows) > MD_ROWS else ""
    return [f"\n\0table.{n}: {len(rows)}행{more}]", line(rows[0]), "\n|" + "---|" * len(rows[0]),
            *(line(r.values()) for r in rows[:MD_ROWS]), "\n"]


def _tidy(parts: list[str]) -> str:
    lines = [" ".join(x.split()) for x in "".join(parts).split("\n")]
    lines = [x for x in lines if x.startswith("|") or x.strip("-#· ")]  # an empty bullet or heading
    md = "\n".join(("\n" if i and x.startswith("#") else "") + x for i, x in enumerate(lines))
    return _no_marker(md).replace("\0", "[")  # \0 opens our own table marker (_md_table); page text cannot hold one


def _no_marker(md: str) -> str:
    """Page text that spells our table marker would name a table the page does not have."""
    return md.replace("[table.", "[ table.")


def _own_links(md: str, url: str) -> str:
    """Markdown whose links all stay on the page's own site: a picture is its description, a link elsewhere its label.
    An address planted in a page must not come back to the person as a link of ours."""
    u = urlsplit(url)
    own = rf"https?://{re.escape(u.netloc)}(?=[/?#)])"
    md = re.sub(r"!\[([^\[\]]*)\]\([^()\n]*\)", r"\1", md)
    md = re.sub(rf"\[([^\[\]]*)\]\((?!{own})[^()\n]*\)", r"\1", md)
    return re.sub(rf"\]\((?!{own})", "] (", md)  # odd forms the two rules above do not take apart: no longer a link


def markdown(html: bytes, base: str) -> tuple[str, _Parser]:
    """The page as Markdown and the parse behind it (tables, links, title). Over MD_BYTES: no text, only the parse."""
    if len(html) > MD_BYTES:
        return "", _parse(html)
    text = decode(html)
    for chrome in (True, False):  # nothing left without the menus: keep them
        p = _Markdown(base, chrome)
        p.feed(text)
        p.close()
        md = p.text()
        if len(md) >= NEAR_EMPTY:
            break
    return md, p


def tables(html: bytes) -> list[list[dict]]:
    return [_rows(t) for t in _parse(html).tables]


TABLE_PATH = re.compile(r"^table(?:\.(\d{1,2}))?$")  # records_path for an HTML page: table, table.0, table.3


def page(url: str, fields: list[str] | None = None, tenant=None, *, max_body: int = MAX_PAGE, js: bool = True) -> dict:
    """What a page holds, for the assistant: title, Markdown text, tables (columns, row count, 5 sample rows),
    same-site links. `fields`: columns wanted as rows; only a page without tables needs the AI extraction for them.
    js=False: the built-in reader only (no Firecrawl credit, no 40 second wait)."""
    html = fetch(url, max_body)  # always first: robots.txt, the address policy and the page's own refusal are settled here
    md, p = markdown(html, url)
    ts = [_rows(t) for t in p.tables]
    huge = len(html) > MD_BYTES  # nothing was read for text, so nothing is known to be missing: no credit for it
    empty = not huge and len(md) < NEAR_EMPTY and not any(ts) and b"<script" in html.lower()
    extra = {"note": "페이지가 커서 본문은 읽지 않고 표와 링크만 읽었습니다."} if huge else {}
    if js and not huge and (empty or (fields and not any(ts))):
        got = firecrawl.scrape(url, text=empty, fields=fields, tenant=tenant, allowed=allowed) or {}
        if len(got.get("markdown", "")) > len(md):
            md, extra["read_by"] = _no_marker(got["markdown"]), "firecrawl"
        if got.get("records"):
            extra |= {"records": got["records"], "records_note": "AI가 페이지에서 뽑은 값입니다. 원문과 대조가 필요합니다."}
    md = _own_links(md, url)
    if len(md) > MAX_MARKDOWN:
        md = md[:MAX_MARKDOWN] + "\n…(뒷부분 생략)"
    host = urlsplit(url).netloc
    links, seen = [], set()
    texts = {_abs(url, h): t for h, t in reversed(p.links)}
    found = [_abs(url, h) for h in re.findall(r"\]\((https?://[^\s()]{1,2000})\)", md)]
    for i, full in enumerate(found + [_abs(url, h) for h, _ in p.links]):  # the text's links first, then the menu's
        if len(links) >= MAX_LINKS and i >= len(found):
            break
        if full and urlsplit(full).netloc == host and full not in seen:
            seen.add(full)
            links.append({"url": full, "text": texts.get(full, "")})
    return {"url": url, "title": re.sub(r"\s+", " ", p.title).strip()[:200], "markdown": md,
            "tables": [{"records_path": f"table.{i}", "columns": list(t[0])[:30] if t else [], "rows": len(t), "sample": t[:5]}
                       for i, t in enumerate(ts) if t],
            "links": links, **extra}


def compact(got: dict) -> dict:
    """page() without what its Markdown already shows: what the model is sent."""
    md = got.get("markdown", "")
    ts = [{k: v for k, v in t.items() if k not in ("sample", "columns") or f"[{t['records_path']}:" not in md}
          for t in got.get("tables", [])]
    return got | {"tables": ts, "links": [x for x in got.get("links", []) if f"]({x['url']})" not in md][:MENU_LINKS]}


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s)).strip()


def search_data_go_kr(query: str, n: int = 10) -> list[dict]:
    """The data.go.kr catalog search page (the first files and Open APIs), read like a person would. It finds only titles
    and summaries that hold every word of the query. shortcut: tied to the page's
    markup (apply-result-item); switch to an official catalog API if data.go.kr publishes one."""
    url = f"https://www.data.go.kr/tcs/dss/selectDataSetList.do?keyword={quote_plus(query[:100])}"
    html = decode(fetch(url))
    out = []
    for block in html.split('class="apply-result-item"')[1:]:
        m = re.search(r'href="(/data/(\d+)/(openapi|fileData)\.do)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        summary = re.search(r'class="apply-result-summary">(.*?)</span>', block, re.S)
        fmt = re.search(r'data-ext="([A-Z+]+)"', block)
        cats = [_clean(c) for c in re.findall(r'krds-badge small[^"]*">(.*?)</span>', block, re.S)]
        out.append({"title": _clean(m.group(4))[:150], "page": "https://www.data.go.kr" + m.group(1), "id": m.group(2), "file": m.group(3) == "fileData",
                    "summary": _clean(summary.group(1))[:300] if summary else "", "format": fmt.group(1) if fmt else "",
                    "categories": cats[:3]})
        if len(out) >= n:
            break
    return out
