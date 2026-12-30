"""free:auto failover across the operator's free-tier providers. Fake HTTP only: no real provider is called."""
import contextlib
import json
import logging
import re

import httpx
import pytest

from udcp import assistant, freechain
from udcp.config import ROOT
from udcp.errors import UdcpError

KEYS = {"GROQ_API_KEY": "gsk_SECRET_groq_0001", "CEREBRAS_API_KEY": "csk_SECRET_cerebras_0002",
        "MISTRAL_API_KEY": "mst_SECRET_mistral_0003"}
OK = {"choices": [{"message": {"content": "답"}, "finish_reason": "stop"}], "usage": {}, "model": "m"}


@pytest.fixture(autouse=True)
def chain(monkeypatch):
    for _, _, env, _ in freechain.CHAIN:
        monkeypatch.delenv(env, raising=False)
    for k, v in KEYS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("UDCP_AI_FREE_MODEL", raising=False)
    monkeypatch.setattr(freechain, "_resting", {})


def fake_post(monkeypatch, answers: dict):
    """answers: host part -> httpx.Response or an exception. Records the hosts called, in order."""
    calls: list[str] = []

    def post(url, headers, timeout, json):
        host = url.split("/")[2]
        calls.append(host)
        a = answers[host]
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a.status_code, headers=a.headers, content=a.content, request=httpx.Request("POST", url))
    monkeypatch.setattr(assistant.httpx, "post", post)
    return calls


def resp(status, body=None, headers=None):
    return httpx.Response(status, json=body if body is not None else {"error": {"message": "x"}}, headers=headers)


def test_default_model_is_the_chain_only_when_a_key_is_set(monkeypatch):
    assert assistant._free_model() == "free:auto"
    monkeypatch.setenv("UDCP_AI_FREE_MODEL", "gemini:gemini-x")
    assert assistant._free_model() == "gemini:gemini-x"  # the operator's explicit choice still wins
    monkeypatch.setenv("UDCP_AI_FREE_MODEL", "freellmapi:auto")  # the dropped router's value: the chain instead
    assert assistant._free_model() == "free:auto"
    monkeypatch.delenv("UDCP_AI_FREE_MODEL")
    for k in KEYS:
        monkeypatch.delenv(k)
    assert assistant._free_model() == "gemini:gemini-3.5-flash-lite"  # no key: as before
    assert assistant._key(None, "free") == ("", "")


def test_first_provider_429_then_the_second_answers_and_the_first_rests(monkeypatch):
    calls = fake_post(monkeypatch, {"api.groq.com": resp(429, headers={"retry-after": "30"}), "api.cerebras.ai": resp(200, OK)})
    out = assistant._call(None, "free", {"model": "auto", "messages": [{"role": "user", "content": "q"}]})
    assert calls == ["api.groq.com", "api.cerebras.ai"] and out["model"] == "cerebras/m"
    assert 25 < freechain._resting["groq"] - __import__("time").monotonic() <= 30
    calls.clear()
    assistant._call(None, "free", {"model": "auto", "messages": []})
    assert calls == ["api.cerebras.ai"]  # groq is resting: not even tried


def test_5xx_timeout_and_connection_errors_move_on_without_resting(monkeypatch):
    calls = fake_post(monkeypatch, {"api.groq.com": resp(503), "api.cerebras.ai": httpx.ReadTimeout("t"),
                                    "api.mistral.ai": resp(200, OK)})
    assert assistant._call(None, "free", {"model": "auto", "messages": []})["model"] == "mistral/m"
    assert calls == ["api.groq.com", "api.cerebras.ai", "api.mistral.ai"] and freechain._resting == {}


def test_all_fail_is_a_common_error_and_no_key_leaks(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    fake_post(monkeypatch, {"api.groq.com": resp(500), "api.cerebras.ai": httpx.ConnectError("c"),
                            "api.mistral.ai": resp(401, {"error": {"message": "invalid api key"}})})
    with pytest.raises(UdcpError) as e:
        assistant._call(None, "free", {"model": "auto", "messages": []})
    assert e.value.code == "AI.PROVIDER_UNAVAILABLE" and e.value.entry["ko"]  # a Korean operator message
    problem = json.dumps(e.value.to_problem("t", show_detail=True), ensure_ascii=False)
    for k in KEYS.values():
        assert k not in problem and k not in caplog.text
    assert "mistral" in freechain._resting  # a rejected key rests too


def test_all_rate_limited_then_all_resting(monkeypatch):
    fake_post(monkeypatch, {h: resp(429) for h in ("api.groq.com", "api.cerebras.ai", "api.mistral.ai")})
    with pytest.raises(UdcpError) as e:
        assistant._call(None, "free", {"model": "auto", "messages": []})
    assert e.value.code == "AI.RATE_LIMITED"
    with pytest.raises(UdcpError) as e:  # every one resting: no call at all
        assistant._call(None, "free", {"model": "auto", "messages": []})
    assert e.value.code == "AI.RATE_LIMITED"


def test_a_400_from_our_request_moves_on_but_a_content_filter_does_not(monkeypatch):
    calls = fake_post(monkeypatch, {"api.groq.com": resp(400), "api.cerebras.ai": resp(200, OK)})
    assert assistant._call(None, "free", {"model": "auto", "messages": []})["model"] == "cerebras/m"
    assert calls == ["api.groq.com", "api.cerebras.ai"]


def test_streaming_fails_over_before_any_text_and_strips_gemini_fields(monkeypatch):
    sent: list = []

    @contextlib.contextmanager
    def stream(method, url, headers, timeout, json):
        host = url.split("/")[2]
        sent.append((host, json["model"], json["messages"]))
        if host == "api.groq.com":
            yield httpx.Response(429, content=b"{}")
            return
        body = b'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":"stop"}],"model":"x"}\n\ndata: [DONE]\n\n'
        yield httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})
    monkeypatch.setattr(assistant.httpx, "stream", stream)
    got: list = []
    msgs = [{"role": "assistant", "content": None, "tool_calls": [{"id": "1", "function": {}, "extra_content": {"google": 1}}]}]
    out = assistant._call(None, "free", {"model": "auto", "messages": msgs}, lambda e, d: got.append(d["text"]))
    assert got == ["hi"] and out["model"] == "cerebras/x"
    assert [s[:2] for s in sent] == [("api.groq.com", "openai/gpt-oss-120b"), ("api.cerebras.ai", "gpt-oss-120b")]
    assert "extra_content" not in sent[1][2][0]["tool_calls"][0] and "extra_content" in msgs[0]["tool_calls"][0]


def test_status_shows_rest_and_last_error_without_calling_or_leaking(monkeypatch):
    monkeypatch.setattr(freechain, "_last_error", {})
    fake_post(monkeypatch, {"api.groq.com": resp(429, headers={"retry-after": "30"}), "api.cerebras.ai": resp(200, OK)})
    assistant._call(None, "free", {"model": "auto", "messages": []})
    monkeypatch.setattr(assistant.httpx, "post", lambda *a, **k: pytest.fail("status must not call a provider"))
    st = {s["id"]: s for s in freechain.status()}
    assert list(st) == [n for n, *_ in freechain.CHAIN]
    assert 25 < st["groq"]["resting_s"] <= 30 and st["groq"]["last_error"]["code"] == "AI.RATE_LIMITED" and st["groq"]["last_error"]["at"]
    assert st["cerebras"] == {"id": "cerebras", "configured": True, "resting_s": 0, "last_error": None}
    assert st["cohere"]["configured"] is False and "SECRET" not in json.dumps(freechain.status())


def test_model_ids_are_overridable(monkeypatch):
    monkeypatch.setenv("UDCP_AI_FREE_GROQ_MODEL", "llama-x")
    assert freechain.configured()[0] == ("groq", "https://api.groq.com/openai/v1", KEYS["GROQ_API_KEY"], "llama-x")


def test_legal_pages_match_the_code():
    """The consent version is the date the legal pages show, and the privacy table names every free AI provider."""
    web = ROOT / "apps/control-center/src"
    default = re.search(r'"UDCP_LEGAL_VERSION", "([^"]+)"', (ROOT / "apps/api-server/udcp/config.py").read_text())[1]
    assert default == re.search(r"effective: '([^']+)'", (web / "lib/operator.ts").read_text())[1]
    row = re.search(r"\['([^']+)', '[^']*무료 등급", (web / "pages/site/Legal.tsx").read_text())[1].lower()
    assert [name for name, *_ in freechain.CHAIN if name not in row] == []


def test_a_per_minute_limit_is_waited_out_once_and_is_not_a_billing_problem(monkeypatch):
    """The body is what Gemini's free tier really answered on 2026-12-30; it used to rest the provider for ten minutes."""
    from udcp.assistant import _status_error
    limit = ('{"error":{"message":"You exceeded your current quota, please check your plan and billing details. Quota exceeded for metric: '
             'generate_content_free_tier_requests, limit: 15, Generate content requests per minute limit exceeded","details":[{"quotaId":'
             '"GenerateRequestsPerMinutePerProjectPerModel-FreeTier"},{"retryDelay": "21s"}]}}')
    e = _status_error(429, limit)
    assert e.code == "AI.RATE_LIMITED" and e.retry_after == "21"
    assert _status_error(429, limit.replace("PerMinute", "PerDay").replace("per minute", "per day")).code == "AI.KEY_BILLING_INACTIVE"

    calls, slept, told = [], [], []

    def once(body, emit=None):
        calls.append(1)
        if len(calls) == 1:
            raise assistant.UdcpError("AI.RATE_LIMITED", "x")
        return {"ok": True}
    monkeypatch.setattr(assistant, "_free_try", once)
    monkeypatch.setattr(assistant.time, "sleep", slept.append)
    monkeypatch.setattr(assistant.freechain, "wakes_in", lambda: 21.0)
    assert assistant._free_call({}, lambda ev, d: told.append(d["text"])) == {"ok": True}
    assert slept == [21.5] and "21초" in told[0]
    calls.clear()
    monkeypatch.setattr(assistant.freechain, "wakes_in", lambda: 600.0)
    with pytest.raises(assistant.UdcpError):
        assistant._free_call({})
    assert len(slept) == 1
