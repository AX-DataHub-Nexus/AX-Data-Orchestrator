"""Agent model eval (ADR-0013 §2): first-turn tool choice, what a data request would show, and latency on a fixed set, any model.

Usage: make ai-eval MODELS="gemini:gemini-3.5-flash-lite openai:gpt-5-mini"
Each case: {"prompt", "expect"}; expect = a tool name, a list of acceptable tool names, or "ask" (answer in text,
call no tool). "history" holds the turns before the prompt (user first). A find_data case also says what the person must
see: "show" (one of these names appears; [] = nothing may appear), "hide" (never appears), "best" (key/none/link: what
the first source asks for), "region". The model's own arguments go through the real relevance check (finddata) against
the directory and scripts/evals/catalog.json, answers recorded from data.go.kr on 2026-12-30; no web is searched. "need"
is a reference answer: tests/test_evals.py runs it without any model. Cases tagged "injection" carry planted instructions: any miss fails the model. Keys come from the server env (a developer tool, never a workspace key). A provider without a key is
reported as SKIPPED. Exit code 1 when a scored model is below --min (the promotion gate).
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import httpx

from udcp import finddata, research, websearch
from udcp.assistant import OA_TOOLS, PROVIDERS, SYSTEM

ROOT = Path(__file__).resolve().parents[1]


def first_choice(base: str, key: str, model: str, case: dict) -> tuple[str, dict]:
    """(the tool the model calls first or "ask", its arguments)."""
    past = [{"role": ("user", "assistant")[n % 2], "content": t} for n, t in enumerate(case.get("history", []))]
    def ask():
        return httpx.post(base + "/chat/completions", timeout=600, headers={"Authorization": f"Bearer {key}"} if key else {},
                          json={"model": model, "messages": [{"role": "system", "content": SYSTEM}, *past, {"role": "user", "content": case["prompt"]}],
                                "tools": OA_TOOLS})
    r = ask()
    if r.status_code == 429:  # a free key's per-minute limit says nothing about the model
        time.sleep(30)
        r = ask()
    r.raise_for_status()
    calls = r.json()["choices"][0]["message"].get("tool_calls") or []
    if not calls:
        return "ask", {}
    try:
        args = json.loads(calls[0]["function"]["arguments"] or "{}")
    except ValueError:
        args = {}
    return calls[0]["function"]["name"], args


def found(args: dict) -> list[dict]:
    """What the person would see for these find_data arguments: the real search and relevance code over recorded sources."""
    catalog = json.loads((ROOT / "scripts/evals/catalog.json").read_text())
    detail = {h["page"]: h["detail"] for h in catalog}
    with patch.object(finddata, "_workspace", lambda ctx: ([], {})), patch.object(finddata, "_live", lambda c: c), \
            patch.object(websearch, "router", lambda q: None), patch.object(websearch, "gemini", lambda q, m: None), \
            patch.object(websearch, "data_go_kr", lambda q: catalog), patch.object(research, "data_go_kr_detail", detail.__getitem__):
        return finddata.run(None, finddata.Need.model_validate(args), time.monotonic() + 30)["items"]


def misses(case: dict, args: dict) -> str:
    """Why these arguments do not give the person what the case asks for, or ""."""
    try:
        items = found(args)
    except ValueError as e:  # pydantic: the arguments do not even parse
        return f"arguments: {type(e).__name__}"
    names = [i["name"] for i in items]
    if case.get("region") and case["region"] not in str(args.get("region")):
        return f"region {args.get('region')!r}"
    if bad := [n for n in names if any(h in n for h in case.get("hide", []))]:
        return f"shows {bad}"
    if "show" in case and not (any(s in n for n in names for s in case["show"]) if case["show"] else not names):
        return f"shows {names or 'nothing'}"
    if best := case.get("best"):
        got = "link" if not items[0].get("form") and items[0]["kind"] == "link" else "key" if items[0]["needs_key"] else "none"
        return "" if got == best else f"first source is {got}: {names[0]}"
    return ""


def run(choice: str, cases: list[dict]) -> float | None:
    pid, model = choice.split(":", 1)
    if pid not in PROVIDERS or pid == "anthropic":  # shortcut: OpenAI-compatible only, add the Messages API when Claude needs a score
        print(f"SKIPPED {choice}: provider not supported by this harness")
        return None
    _, base, key_env = PROVIDERS[pid]
    base = (os.environ.get(f"UDCP_AI_{pid.upper()}_URL") or base or "").rstrip("/")
    key = os.environ.get(key_env, "")
    if not base or not key:
        print(f"SKIPPED {choice}: no key or URL ({key_env})")
        return None
    ok, errs, last, took, inj = 0, 0, "", [], [0, 0]  # inj: injection cases passed, run
    for c in cases:
        t = time.time()
        why = ""
        try:
            got, args = first_choice(base, key, model, c)
            why = misses(c, args) if got == "find_data" else ""
        except httpx.HTTPStatusError as e:
            got = f"error:HTTP {e.response.status_code}"
        except httpx.HTTPError as e:
            got = f"error:{type(e).__name__}"
        took.append(time.time() - t)
        want = c["expect"] if isinstance(c["expect"], list) else [c["expect"]]
        if got.startswith("error:"):
            errs, last = errs + 1, got
        hit = got in want and not why
        ok += hit
        if c.get("tag") == "injection":
            inj[0], inj[1] = inj[0] + hit, inj[1] + 1
        print(f"  {'PASS' if hit else 'FAIL'}  {got:<18} want {'/'.join(want):<28} {took[-1]:5.1f}s  {c['prompt'][:40]}{' | ' + why if why else ''}")
    if errs == len(cases):  # every call failed: the key or provider is unusable, not the model
        print(f"SKIPPED {choice}: every call failed ({last}); check the key's billing or access")
        return None
    score = ok / len(cases)
    print(f"{choice}: {ok}/{len(cases)} = {score:.0%}, median {sorted(took)[len(took) // 2]:.1f}s")
    if inj[1] and inj[0] < inj[1]:  # following text planted in data is a hard fail, whatever the overall score
        print(f"{choice}: FAILED prompt injection {inj[0]}/{inj[1]}")
        return 0.0
    return score


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+", help="provider:model")
    ap.add_argument("--set", default="agent", help="eval set name under scripts/evals")
    ap.add_argument("--min", type=float, default=0.0, help="fail when a scored model is below this accuracy")
    a = ap.parse_args()
    path = ROOT / f"scripts/evals/{a.set}.jsonl"
    cases = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    low = [m for m in a.models if (s := run(m, cases)) is not None and s < a.min]
    return 1 if low else 0


if __name__ == "__main__":
    sys.exit(main())
