"""The source search behind the assistant's web_search tool: Gemini grounding, the free-model router (freellmapi)
and the data.go.kr catalog. Each returns what it found or nothing; every result is untrusted outside text."""
import json
import os
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import egress, webtable
from .errors import UdcpError


def https(u) -> str | None:
    return u if isinstance(u, str) and u.startswith("https://") and len(u) <= 2000 else None


def gemini(query: str, model: str) -> list[dict] | None:
    """Google Search grounding on the operator's Gemini key: sources (title, url) and a short answer. None when the key
    is missing or has no search quota (free keys answer 429), so the caller falls back to the data.go.kr catalog."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    try:
        r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                       headers={"x-goog-api-key": key}, timeout=30, json={
                           "contents": [{"parts": [{"text": f"다음 데이터를 제공하는 공식 출처(기관, API, 데이터 페이지)를 찾아 한 줄씩 요약: {query}"}]}],
                           "tools": [{"google_search": {}}]})
        if r.status_code != 200:
            return None
        c = (r.json().get("candidates") or [{}])[0]
    except (httpx.HTTPError, ValueError):
        return None
    text_ = "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts", []))[:1500]
    hits = [{"title": (g.get("web") or {}).get("title", "")[:150], "url": (g.get("web") or {}).get("uri", "")}
            for g in (c.get("groundingMetadata") or {}).get("groundingChunks", [])[:10]]
    return [{"summary": text_}] + hits if hits else None


# Models on the free router (freellmapi) that each look for sources; one answer is a guess, several agreeing is a lead.
SEARCH_MODELS = [m.strip() for m in os.environ.get("UDCP_AI_SEARCH_MODELS", "auto:smart,auto:fast,auto").split(",") if m.strip()][:4]
_ASK = ("아래 데이터를 실제로 내려받을 수 있는 공식 출처(기관 OpenAPI, 통계 포털, 공공데이터)를 최대 6개 찾아라. "
        'JSON만 답한다: {"sources":[{"name":"","url":"https://...","holds":"무슨 데이터인지 한 줄","needs_key":true,'
        '"key_url":"https://... 키 발급 페이지 또는 빈 문자열"}]}. 모르는 주소는 지어내지 말고 빼라.\n데이터: ')


def _router_ask(model: str, query: str) -> list[dict]:
    base, key = os.environ.get("UDCP_AI_FREELLMAPI_URL", ""), os.environ.get("FREELLMAPI_API_KEY", "")
    try:
        r = httpx.post(base.rstrip("/") + "/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=45,
                       json={"model": model, "messages": [{"role": "user", "content": _ASK + query}]})
        body = r.json()["choices"][0]["message"]["content"] if r.status_code == 200 else ""
        doc = json.loads(body[body.index("{"):body.rindex("}") + 1])
        return [x for x in doc.get("sources", []) if isinstance(x, dict)][:6]
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):  # content: null -> None.index
        return []


def _alive(url: str) -> bool:
    """The page opens from the public internet (egress policy: no private addresses, https only here)."""
    try:
        return egress.get(url, {"User-Agent": "NexusDataBot/1"}, max_body=256 * 1024).status < 400
    except Exception:  # noqa: BLE001 - blocked, timeout or bad URL all mean "not verified"
        return False


def router(query: str) -> list[dict] | None:
    """Each SEARCH_MODELS model proposes sources; merged by URL, counted by how many models named it, and kept only
    if the page really opens. None when the router is not configured. Model output is untrusted: URLs are checked,
    text is cut and goes back to the agent inside <external_data>."""
    if not (os.environ.get("UDCP_AI_FREELLMAPI_URL") and os.environ.get("FREELLMAPI_API_KEY")) or not SEARCH_MODELS:
        return None
    with ThreadPoolExecutor(len(SEARCH_MODELS)) as ex:
        answers = list(ex.map(lambda m: (m, _router_ask(m, query)), SEARCH_MODELS))
    merged: dict[str, dict] = {}
    for model, items in answers:
        for x in items:
            url = https(x.get("url"))
            if not url:
                continue
            k = url.split("#")[0].rstrip("/").lower()
            m = merged.setdefault(k, {"title": str(x.get("name") or "")[:150], "url": url, "summary": str(x.get("holds") or "")[:300],
                                      "needs_key": bool(x.get("needs_key")), "key_url": https(x.get("key_url")), "models": []})
            m["models"].append(model)
    top = sorted(merged.values(), key=lambda m: -len(m["models"]))[:10]
    with ThreadPoolExecutor(8) as ex:
        ok = list(ex.map(lambda m: _alive(m["url"]), top))
    return [m | {"votes": len(m["models"])} for m, good in zip(top, ok, strict=True) if good]


def data_go_kr(query: str) -> list[dict]:
    try:
        return webtable.search_data_go_kr(query)
    except UdcpError:
        return []
