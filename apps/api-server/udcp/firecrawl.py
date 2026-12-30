"""Firecrawl (hosted, api.firecrawl.dev) as the second reader for pages webtable cannot read: Markdown for text drawn
by JavaScript, JSON rows for a list that is not a table. Off without FIRECRAWL_API_KEY; every failure returns None and
the caller keeps its own result. Terms, numbers and what leaves the service: ADR-0005 (갱신 2026-12-29).

- Cost (docs.firecrawl.dev/billing): 1 credit a page, +4 for the JSON format. Charged to freetier before the call.
- webtable.fetch has already passed robots.txt and the address policy; sendable() is stricter, because here the
  address itself goes to a third party.
- webBotAuth: Firecrawl names itself to the site, enforces robots.txt for its own agent, keeps no cached copy and does
  not switch to its anti-bot proxies (docs.firecrawl.dev/features/scrape).
"""
import json
import logging
import os
import re
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx

from . import egress, freetier, ratelimit
from .errors import UdcpError
from .redact import redact

log = logging.getLogger("udcp.firecrawl")
URL = "https://api.firecrawl.dev/v2/scrape"
MAX_BODY = 2 * 1024 * 1024
PER_WORKSPACE = 2  # a minute, so one workspace cannot use up everybody's slots
PER_MINUTE = 5  # the free plan allows 10; two fixed windows can meet inside one of its minutes
MAX_FIELDS, FIELD_CHARS, MAX_ROWS = 10, 20, 100
# Answered by paid data providers at 5 to 40+ credits instead of 1 (docs.firecrawl.dev/billing#provider-routed-urls)
PRICED = ("linkedin.com", "instagram.com", "tiktok.com", "x.com", "twitter.com")
_SECRET_NAME = re.compile(r"(?i)key(?!word)|token|secret|pass|pwd|auth|sig|cred|session|sid$|jwt|otp|^code$|^state$"
                          r"|invit|e-?mail|phone|mobile|ticket|rrn|jumin")
# People and one-person pages: UUID, e-mail, Korean phone and resident registration numbers
_PERSONAL = re.compile(r"(?i)[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|[^\s/@?&=]+@[^\s/@?&=]+\.[a-z]{2,}"
                       r"|(?<!\d)(?:\+?82[-. ]?0?|0)(?:1[016-9]|2|[3-6]\d|70)[-. ]?\d{3,4}[-. ]?\d{4}(?!\d)"
                       r"|(?<!\d)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[- ]?[1-8]\d{6}(?!\d)")
# Addresses that act for whoever holds them, by a part of the path
_BEARER_PATH = re.compile(r"(?i)/(?:invit\w*|reset[\w-]*|verif\w*|tokens?|shared?|unsubscribe|hooks?|services|bot\d+[^/]*)(?:/|$)")


def _opaque(v: str, chars: str = "A-Za-z0-9_+=-") -> bool:
    """A long run that mixes letters and digits: an id or a token, never a search word."""
    return any(re.search(r"\d", w) and re.search(r"[A-Za-z]", w) for w in re.findall(f"[{chars}]{{20,}}", v))


def sendable(url: str) -> bool:
    """May this address be told to a third party: https, public even if it is on the egress allowlist, and free of
    anything that looks like a credential, a person or a page made for one person."""
    try:
        u = urlsplit(url)
        host = (u.hostname or "").lower().rstrip(".")
        if u.scheme != "https" or u.username or u.password or f"{host}:{u.port or 443}" in egress.allowlist():
            return False
        if any(host == p or host.endswith("." + p) for p in PRICED) or redact(url) != url:
            return False
        # shortcut: names and shapes, not meaning; a doubtful address is not sent and the built-in reader answers
        if any(_SECRET_NAME.search(k) or _opaque(v) for k, v in parse_qsl(u.query, keep_blank_values=True)):
            return False
        plain = unquote(unquote(url))  # twice: an address passed on inside another one is encoded twice
        if _PERSONAL.search(plain) or _BEARER_PATH.search(unquote(u.path)) or _opaque(unquote(u.path), "A-Za-z0-9"):
            return False
        egress.resolve(url)
        return True
    except (egress.Blocked, OSError, ValueError):
        return False


def _call(body: dict, key: str) -> dict | None:
    raw = bytearray()
    with httpx.stream("POST", URL, headers={"Authorization": f"Bearer {key}"}, json=body, timeout=40) as r:
        if r.status_code != 200:  # 402 no credits, 429 rate, 403 unsupported site, 408 too slow, 5xx
            log.warning("firecrawl answered HTTP %s", r.status_code)
            return None
        for chunk in r.iter_bytes():
            raw += chunk
            if len(raw) > MAX_BODY:
                return None
    return json.loads(raw)


def _records(data, fields: list[str]) -> list[dict]:
    rows = data.get("rows") if isinstance(data, dict) else None
    rows = [{f: str(r[f])[:300] for f in fields if r.get(f) not in (None, "")} for r in rows or [] if isinstance(r, dict)]
    return [r for r in rows if r][:MAX_ROWS]


def scrape(url: str, *, text: bool, fields: list[str] | None = None, tenant=None, allowed=lambda url: False) -> dict | None:
    """{"markdown", "records"} as asked for, or None. The result is untrusted page content, like the page itself.
    allowed: the robots.txt check (webtable.allowed) for an address the page moved to."""
    key = os.environ.get("FIRECRAWL_API_KEY")
    url = url.split("#")[0]
    fields = [f[:FIELD_CHARS] for f in dict.fromkeys(" ".join(f.split()) for f in fields or [])
              if f and redact(f) == f and not _PERSONAL.search(f)][:MAX_FIELDS]
    if not key or not (text or fields) or not sendable(url):
        return None
    formats: list = ["markdown"] if text else []
    if fields:
        row = {"type": "object", "properties": {f: {"type": "string"} for f in fields}}
        formats.append({"type": "json", "prompt": "Extract every list item on the page as one row. Copy values exactly as "
                        "written. Leave out a value the page does not show.",
                        "schema": {"type": "object", "properties": {"rows": {"type": "array", "items": row}}}})
    try:
        if tenant and not ratelimit.take(tenant, "firecrawl", PER_WORKSPACE, 60):
            return None
        if not ratelimit.take("platform", "firecrawl", PER_MINUTE, 60):
            return None
        freetier.charge("firecrawl_credits", 5 if fields else 1, tenant)
        # parsers []: a PDF would otherwise cost one credit per page
        got = _call({"url": url, "formats": formats, "onlyMainContent": True, "webBotAuth": True, "parsers": [],
                     "timeout": 30_000}, key)
        data = (got or {}).get("data") or {}
        meta = data.get("metadata") or {}
        final = str(meta.get("url") or "").split("#")[0]
        if meta.get("statusCode") != 200 or not final:
            return None  # an error page, or an answer that does not say which page it is
        if final != url and (urlsplit(final)[:2] != urlsplit(url)[:2] or not allowed(final)):
            return None  # moved to another site, or to a part of this one that robots.txt closes
        return {"markdown": str(data.get("markdown") or "") if text else "", "records": _records(data.get("json"), fields)}
    except (UdcpError, egress.Blocked, OSError, httpx.HTTPError, ValueError, AttributeError, TypeError) as e:
        log.warning("firecrawl skipped: %s", e.code if isinstance(e, UdcpError) else type(e).__name__)
        return None
