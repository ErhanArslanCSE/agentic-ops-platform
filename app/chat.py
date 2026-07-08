"""Shared chat handler backing both `/chat` (JSON, Bearer) and `/ui/chat` (HTML, cookie).

One code path, two representations. Identity is always a validated `CallerContext` (never a
request body); the raw token is forwarded to the MCP so the tool boundary re-validates it and
enforces RBAC itself. A hard `asyncio.wait_for` ceiling means a hung provider returns a clean
soft-error, never a hung page.
"""

from __future__ import annotations

import asyncio
import importlib.resources
import os
import time
from functools import lru_cache

from opentelemetry import trace as otel_trace
from opentelemetry.trace import Status, StatusCode

from app.presenter import build_components
from core.agent.loop import run_turn
from core.auth.context import CallerContext
from core.llm.gateway import LLMGateway
from core.memory.session import SessionStore

MCP_URL = os.environ.get("MCP_URL", "http://mcp:8001/mcp")
PROVIDER = os.environ.get("LLM_PROVIDER", "cloud")
_tracer = otel_trace.get_tracer("app.chat")

# The turn's wall-clock budget (inside run_turn) and the outer hard backstop at this layer.
_TURN_BUDGET_S = 45.0
_HARD_CEILING_S = 55.0
_UNAVAILABLE = "Sorry — the assistant is unavailable right now. Please try again."


@lru_cache
def _gateway() -> LLMGateway:
    return LLMGateway()


@lru_cache
def _sessions() -> SessionStore:
    return SessionStore()


@lru_cache
def _system_prompt() -> str:
    return (
        importlib.resources.files(f"domains.{os.environ['DOMAIN']}.prompts")
        .joinpath("system.md")
        .read_text(encoding="utf-8")
    )


async def run_chat(caller: CallerContext, token: str, message: str, session_id: str) -> dict:
    """Run one agent turn for `caller`. Returns the response dict the API and UI both render.
    Raises `SessionOwnershipError` (from the store) up to the caller for a 403 + audit."""
    start = time.monotonic()
    role = sorted(caller.roles)[0] if caller.roles else ""
    # One AGENT span per turn so Phoenix renders a single coherent trace — the LLM + tool spans
    # from run_turn nest under it, not scattered root spans. Input/output are scrubbed on export.
    with _tracer.start_as_current_span("agent.turn") as root:
        root.set_attribute("openinference.span.kind", "AGENT")
        root.set_attribute("input.value", message)
        root.set_attribute("input.mime_type", "text/plain")
        root.set_attribute("caller.role", role)
        root.set_attribute("llm.provider", PROVIDER)
        try:
            result = await asyncio.wait_for(
                run_turn(
                    token=token,
                    caller=caller,
                    user_message=message,
                    session_id=session_id,
                    system_prompt=_system_prompt(),
                    mcp_url=MCP_URL,
                    gateway=_gateway(),
                    session_store=_sessions(),
                    wall_clock_budget_s=_TURN_BUDGET_S,
                ),
                timeout=_HARD_CEILING_S,
            )
        except asyncio.TimeoutError:
            # Hard backstop above run_turn's own budget — never hang the page.
            root.set_status(Status(StatusCode.ERROR, "hard_timeout"))
            return {
                "answer": _UNAVAILABLE,
                "tool_calls": [],
                "grounded_row_ids": {},
                "components": [],
                "provider": PROVIDER,
                "latency_ms": int((time.monotonic() - start) * 1000),
                "prompt_tokens": None,
                "completion_tokens": None,
                "tokens": None,
                "soft_error": True,
            }
        root.set_attribute("output.value", result.answer)
        root.set_attribute("output.mime_type", "text/plain")
        if result.total_tokens is not None:
            root.set_attribute("llm.token_count.total", result.total_tokens)
        root.set_status(
            Status(StatusCode.ERROR, "soft_error") if result.soft_error else Status(StatusCode.OK)
        )
        return {
            "answer": result.answer,
            "tool_calls": result.tool_trace,
            "grounded_row_ids": result.grounded_row_ids,
            # UI-only: typed component descriptors for the presenter. `caller` (a validated
            # CallerContext) is in scope, so the role-gate for action affordances is honest.
            "components": build_components(result.tool_results, caller),
            "provider": PROVIDER,
            "latency_ms": int((time.monotonic() - start) * 1000),
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "tokens": result.total_tokens,
            "soft_error": result.soft_error,
        }
