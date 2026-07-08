"""Unit test for the soft-error path surfacing committed writes (F8) — no DB, no MCP, no LLM.

A write tool commits its domain write + audit row in its OWN MCP transaction, so once mcp.call_tool
returns the write is durable. If a LATER iteration then blows the wall-clock budget, the old soft()
returned grounded_row_ids={} and no tool_results — so the user was told "try again" with NO signal
the write already landed, inviting a silent duplicate INSERT on retry. soft() must now thread the
REAL committed tool_results / grounded_row_ids through and persist the partial turn to history.
"""

from __future__ import annotations

import asyncio
import os

os.environ.setdefault("LLM_PROVIDER", "cloud")

import pytest  # noqa: E402

from core.agent import loop as loopmod  # noqa: E402
from core.agent.loop import run_turn  # noqa: E402
from core.auth.context import CallerContext  # noqa: E402
from core.llm.gateway import LLMResponse  # noqa: E402

pytestmark = pytest.mark.unit

CALLER = CallerContext(user_id="u-admin", roles=frozenset({"admin"}), username="admin")


class _FakeTool:
    name = "add_issue_update"
    description = "append a note"
    inputSchema = {"type": "object", "properties": {}}


class _FakeToolResult:
    is_error = False
    content: list = []

    def __init__(self, data):
        self.data = data


class _FakeMCP:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def list_tools(self):
        return [_FakeTool()]

    async def call_tool(self, name, args, raise_on_error=False):
        # A successful, COMMITTED write with grounded row-ids.
        return _FakeToolResult(
            {
                "id": 999,
                "issue_id": 101,
                "note": "x",
                "row_ids": {"issues": [101], "issue_updates": [999]},
            }
        )


class _FakeGateway:
    def __init__(self):
        self.n = 0

    def chat(self, messages, tool_specs, *, deadline_s=None):
        self.n += 1
        if self.n == 1:
            # Iteration 1: the model asks for the write tool.
            return LLMResponse(
                text=None,
                tool_calls=[
                    {
                        "id": "c1",
                        "name": "add_issue_update",
                        "arguments": {"issue_id": 101, "note": "x"},
                    }
                ],
            )
        # Iteration 2 (the summarising call): blow the budget AFTER the write already committed.
        raise asyncio.TimeoutError()


class _FakeSessions:
    def __init__(self):
        self.saved = None

    def load(self, user_id, session_id):
        return []

    def save(self, user_id, session_id, messages):
        self.saved = messages


def test_soft_error_surfaces_the_committed_write_and_persists_the_turn(monkeypatch):
    monkeypatch.setattr(loopmod, "Client", lambda transport: _FakeMCP())
    sessions = _FakeSessions()

    result = asyncio.run(
        run_turn(
            token="tok",
            caller=CALLER,
            user_message="add a note to issue 101",
            session_id="s1",
            system_prompt="sys",
            mcp_url="http://mcp:8001/mcp",
            gateway=_FakeGateway(),
            session_store=sessions,
            max_iters=6,
            wall_clock_budget_s=30.0,
        )
    )

    assert result.soft_error is True
    # The committed write is surfaced (not dropped) — so the UI shows it and the user is not told
    # "try again" after a durable write.
    assert result.tool_results and result.tool_results[0]["tool"] == "add_issue_update"
    assert result.grounded_row_ids == {"issues": [101], "issue_updates": [999]}
    # The partial turn persisted to session history (best-effort) so a retry sees the prior write.
    assert sessions.saved is not None
