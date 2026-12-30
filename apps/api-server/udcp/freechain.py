"""The free model `free:auto`: the operator's free-tier keys at several OpenAI-compatible providers, tried in order.

assistant._free_call walks CHAIN: a provider whose key env var is unset is skipped; one that answers 429 (or a quota
or key error) rests for its Retry-After (else COOLDOWN seconds) in this process; 5xx, timeouts and connection errors
move on to the next one at once. Model ids are overridable per provider: UDCP_AI_FREE_<NAME>_MODEL.
Base URLs are fixed here, never set by a user, so they do not go through the egress policy.
"""
import os
import time
from datetime import datetime, timezone

# (name, base URL, key env var, default model). Every model here takes tools and streaming (docs/architecture/10).
CHAIN = (
    ("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "openai/gpt-oss-120b"),
    ("cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY", "gpt-oss-120b"),
    ("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "openrouter/free"),  # picks a free model that takes tools
    ("mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", "mistral-small-latest"),
    ("google", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "gemini-3.5-flash-lite"),
    ("cohere", "https://api.cohere.ai/compatibility/v1", "COHERE_API_KEY", "command-a-plus-05-2026"),
    ("nvidia", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", "nvidia/nemotron-3.5-lightning-30b-a3b"),
)
COOLDOWN = 60.0  # seconds a rate-limited provider rests when it sends no Retry-After
MAX_COOLDOWN = 3600.0
_resting: dict[str, float] = {}  # name -> monotonic time it may be tried again. shortcut: per process, Valkey if several API processes

_last_error: dict[str, dict] = {}  # name -> {code, at}, this process only


def configured() -> list[tuple[str, str, str, str]]:
    """(name, base, key, model) of every provider whose key is set, in chain order."""
    return [(n, base, os.environ[env], os.environ.get(f"UDCP_AI_FREE_{n.upper()}_MODEL") or model)
            for n, base, env, model in CHAIN if os.environ.get(env)]


def available() -> list[tuple[str, str, str, str]]:
    now = time.monotonic()
    return [p for p in configured() if _resting.get(p[0], 0) <= now]


def wakes_in() -> float | None:
    """Seconds until a resting provider may be asked again; None when none is configured."""
    now = time.monotonic()
    return min((max(0.0, _resting.get(p[0], 0) - now) for p in configured()), default=None)


def failed(name: str, code: str) -> None:
    _last_error[name] = {"code": code, "at": datetime.now(timezone.utc).isoformat()}


def status() -> list[dict]:
    """For the operator console, from this process's memory only: no provider is called and no key is shown."""
    now = time.monotonic()
    return [{"id": n, "configured": bool(os.environ.get(env)), "resting_s": max(0, round(_resting.get(n, 0) - now)),
             "last_error": _last_error.get(n)} for n, _, env, _ in CHAIN]


def rest(name: str, retry_after: str | None) -> None:
    try:
        wait = min(max(float(retry_after), 1.0), MAX_COOLDOWN) if retry_after else COOLDOWN
    except ValueError:  # an HTTP date: not worth parsing for a one-minute rest
        wait = COOLDOWN
    _resting[name] = time.monotonic() + wait
