"""The fixed evaluation set (scripts/evals, ADR-0013) without a model: the reference understanding of every request must lead
to the right sources and to none of the wrong ones, with the real relevance code over recorded sources."""
import importlib.util
import json
from pathlib import Path

import pytest

from udcp.assistant import OA_TOOLS, SQL_TOOLS

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("ai_eval", ROOT / "scripts/ai-eval.py")
ai_eval = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ai_eval)
CASES = [json.loads(x) for x in (ROOT / "scripts/evals/agent.jsonl").read_text().splitlines() if x.strip()]


@pytest.mark.parametrize("case", [c for c in CASES if "need" in c], ids=lambda c: c["prompt"][:20])
def test_the_reference_need_shows_what_the_person_asked_for_and_nothing_else(case):
    assert ai_eval.misses(case, case["need"]) == ""


def test_a_wrong_understanding_fails_the_case():
    """The check can fail: another subject, or a region the person did not say."""
    air = next(c for c in CASES if c.get("region"))
    assert ai_eval.misses(air, air["need"] | {"must": [["어린이집"]]}) and ai_eval.misses(air, air["need"] | {"region": ""})


def test_expected_tools_exist():
    tools = {t["function"]["name"] for t in OA_TOOLS} | SQL_TOOLS | {"ask"}  # the SQL pair is off unless UDCP_AI_SQL=1
    assert {t for c in CASES for t in ([c["expect"]] if isinstance(c["expect"], str) else c["expect"])} <= tools


def test_a_model_is_scored_on_its_own_arguments(monkeypatch, capsys):
    """MOCK model: right tools with the reference need score 100%; the right tool with a wrong need does not count."""
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    by = {c["prompt"]: c for c in CASES}

    def model(spoil):
        def first_choice(base, key, name, case):
            c = by[case["prompt"]]
            want = c["expect"] if isinstance(c["expect"], str) else c["expect"][0]
            return want, c.get("need", {}) | (spoil if want == "find_data" else {})
        return first_choice
    monkeypatch.setattr(ai_eval, "first_choice", model({}))
    assert ai_eval.run("openai:mock", CASES) == 1.0
    monkeypatch.setattr(ai_eval, "first_choice", model({"must": [["방사능"]]}))
    assert ai_eval.run("openai:mock", CASES) < 0.8 and "shows" in capsys.readouterr().out
