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
PER_MINUTE = 5  # the free plan allows 10; two fixed windows can meet inside one of its minutes
MAX_FIELDS, MAX_ROWS = 20, 100
# Answered by paid data providers at 5 to 40+ credits instead of 1 (docs.firecrawl.dev/billing#provider-routed-urls)
PRICED = ("linkedin.com", "instagram.com", "tiktok.com", "x.com", "twitter.com")
_SECRET_NAME = re.compile(r"(?i)key(?!word)|token|secret|pass|pwd|auth|sig|cred|session|sid$|jwt|otp|^code$|^state$")


def _opaque(v: str, chars: str = "A-Za-z0-9_+=-") -> bool:
    """A long run that mixes letters and digits: an id or a token, never a search word."""
    return any(re.search(r"\d", w) and re.search(r"[A-Za-z]", w) for w in re.findall(f"[{chars}]{{20,}}", v))


def sendable(url: str) -> bool:
    """May this address be told to a third party: https, public even if it is on the egress allowlist, and free of
    anything that looks like a credential."""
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
        if _opaque(unquote(u.path), "A-Za-z0-9"):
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


def scrape(url: str, *, text: bool, fields: list[str] | None = None, tenant=None) -> dict | None:
    """{"markdown", "records"} as asked for, or None. The result is untrusted page content, like the page itself."""
    key = os.environ.get("FIRECRAWL_API_KEY")
    url = url.split("#")[0]
    fields = [f for f in dict.fromkeys(" ".join(f.split())[:40] for f in fields or []) if f and redact(f) == f][:MAX_FIELDS]
    if not key or not (text or fields) or not sendable(url):
        return None
    formats: list = ["markdown"] if text else []
    if fields:
        row = {"type": "object", "properties": {f: {"type": "string"} for f in fields}}
        formats.append({"type": "json", "prompt": "Extract every list item on the page as one row. Copy values exactly as "
                        "written. Leave out a value the page does not show.",
                        "schema": {"type": "object", "properties": {"rows": {"type": "array", "items": row}}}})
    try:
        if not ratelimit.take("platform", "firecrawl", PER_MINUTE, 60):
            return None
        freetier.charge("firecrawl_credits", 5 if fields else 1, tenant)
        # parsers []: a PDF would otherwise cost one credit per page
        got = _call({"url": url, "formats": formats, "onlyMainContent": True, "webBotAuth": True, "parsers": [],
                     "timeout": 30_000}, key)
        data = (got or {}).get("data") or {}
        meta = data.get("metadata") or {}
        if meta.get("statusCode") != 200 or urlsplit(meta.get("url") or url).hostname != urlsplit(url).hostname:
            return None  # an error page, or a redirect to a site whose robots.txt we have not read
        return {"markdown": str(data.get("markdown") or "") if text else "", "records": _records(data.get("json"), fields)}
    except (UdcpError, httpx.HTTPError, ValueError, AttributeError, TypeError) as e:
        log.warning("firecrawl skipped: %s", e.code if isinstance(e, UdcpError) else type(e).__name__)
        return None
