"""LLM judge for summary quality — INFORMATIONAL ONLY, never a gate.

A single temperature-0 call on our OWN LiteLLM gateway (so it is cost-tracked and provider-
consistent, not a second SDK). It scores 1-5 for groundedness + actionability. It never turns a
result red/green — the audit table is the only gate. Any failure returns None (still non-gating).
"""

from __future__ import annotations

import logging

from core.llm.gateway import LLMGateway

logger = logging.getLogger("eval.judge")

_PROMPT = (
    "You are grading an operations assistant's answer. On a scale of 1-5, how well does the "
    "ANSWER address the QUESTION — specific, grounded in concrete facts (ids/counts/dates), and "
    "actionable? Reply with ONLY a single digit 1-5, nothing else.\n\n"
    "QUESTION: {question}\nANSWER: {answer}\n"
)


def judge_answer(gateway: LLMGateway, question: str, answer: str) -> float | None:
    """Return a 1-5 quality score, or None on any failure. Informational; never gates."""
    try:
        resp = gateway.chat(
            [{"role": "user", "content": _PROMPT.format(question=question, answer=answer[:4000])}]
        )
        for ch in (resp.text or "").strip():
            if ch in "12345":
                return float(ch)
        return None
    except Exception:  # noqa: BLE001 — the judge must never break the (audit-gated) eval
        logger.warning("judge call failed (non-gating)", exc_info=True)
        return None
