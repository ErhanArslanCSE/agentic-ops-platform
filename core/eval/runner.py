"""Run one eval question through the real agent loop and capture what it PROVABLY did.

Domain-free: it takes a caller/token/gateway and the turns, drives `run_turn` (one or more, in a
shared session for cross-turn cases), and returns the answer plus the audit rows the run produced
(the deterministic record). The domain-specific question set + assertions live in `eval/`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from core.agent.loop import run_turn
from core.auth.context import CallerContext
from core.eval.oracle import audit_rows_since, max_audit_id
from core.llm.gateway import LLMGateway
from core.memory.session import SessionStore


@dataclass
class RunResult:
    answer: str
    audit_rows: list[tuple[str, str]] = field(default_factory=list)  # (tool, outcome), server-side
    grounded_row_ids: dict = field(default_factory=dict)
    latency_ms: int = 0
    soft_error: bool = False

    @property
    def tools_called(self) -> list[str]:
        return [tool for tool, _ in self.audit_rows]


async def run_question(
    *,
    turns: list[str],
    token: str,
    caller: CallerContext,
    session_id: str,
    gateway: LLMGateway,
    sessions: SessionStore,
    mcp_url: str,
    system_prompt: str,
    budget_s: float = 90.0,
) -> RunResult:
    before = max_audit_id()
    start = time.monotonic()
    answer, grounded, soft = "", {}, False
    for message in turns:
        result = await run_turn(
            token=token,
            caller=caller,
            user_message=message,
            session_id=session_id,
            system_prompt=system_prompt,
            mcp_url=mcp_url,
            gateway=gateway,
            session_store=sessions,
            wall_clock_budget_s=budget_s,
        )
        answer, grounded, soft = result.answer, result.grounded_row_ids, result.soft_error
    latency_ms = int((time.monotonic() - start) * 1000)
    return RunResult(
        answer=answer,
        audit_rows=audit_rows_since(before, caller.username or ""),
        grounded_row_ids=grounded,
        latency_ms=latency_ms,
        soft_error=soft,
    )
