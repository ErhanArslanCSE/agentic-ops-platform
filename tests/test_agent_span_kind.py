"""F11 — one LLM span per completion (no 2x token double-count in Phoenix).

Every completion was recorded as TWO LLM-kind spans with identical token counts: the manual
``llm.chat`` span AND the OpenInference auto ``ChatCompletion`` child, both stamping
``llm.token_count.*`` off the same ``resp.usage``. Phoenix's "Total Tokens" then read exactly 2x.
The fix demotes the manual span to a CHAIN wrapper and stops it stamping ``llm.token_count.*`` —
letting the auto-instrumentation span be the SOLE LLM span. This is a structural guard on the loop
source so a re-introduced LLM-kind manual span (or re-stamped token counts) fails loudly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_LOOP = Path(__file__).resolve().parents[1] / "core" / "agent" / "loop.py"


def test_manual_llm_span_is_a_chain_wrapper_not_a_second_llm_span():
    src = _LOOP.read_text(encoding="utf-8")
    # The manual span wrapping gateway.chat must be a CHAIN, so the auto OpenInference span is the
    # one and only LLM-kind span.
    assert '_OI_KIND, "CHAIN"' in src, "the manual llm.chat span must be demoted to CHAIN kind"
    assert (
        '_OI_KIND, "LLM"' not in src
    ), "no manual LLM-kind span — that double-counted Phoenix Total Tokens (2x)"


def test_manual_span_does_not_stamp_token_counts():
    src = _LOOP.read_text(encoding="utf-8")
    # The token-count attributes belong to the auto LLM span only; the manual span must not STAMP
    # them (it still ACCUMULATES turn totals from resp — but that is not a span attribute). Match the
    # actual set_attribute call so the explanatory comments mentioning llm.token_count don't trip it.
    assert (
        'set_attribute("llm.token_count' not in src
    ), "the manual span must not stamp llm.token_count.* — that is what doubled the rollup"
    # The turn accumulation from the response is retained (for AgentResult/logs).
    assert "turn_total += resp.total_tokens" in src
