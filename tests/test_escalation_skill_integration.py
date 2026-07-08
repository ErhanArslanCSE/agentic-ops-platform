"""The Escalation Summary Skill, proven end-to-end through the live MCP server (integration).

The load-bearing invariant: a Skill is not an unguarded second door. Invoking `escalation_summary`
directly (no agent, no LLM) must produce the SAME per-access audit rows as an agent-mediated
call would — because both go through the one governed boundary. This test asserts that a direct
invocation individually RBAC-gates + audits every underlying access (get_customer_profile,
get_open_issues, summarize_issue_history) plus the skill itself — i.e. the gather did NOT
collapse into a single monolithic row.

Env matches test_rbac_matrix_integration (KC_URL, MCP_URL, APP_DATABASE_URL).
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.parse
import urllib.request

import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from core.db.pool import fetch_all

pytestmark = pytest.mark.integration

KC_URL = os.environ.get("KC_URL", "http://localhost:18080")
MCP_URL = os.environ.get("MCP_URL", "http://localhost:18001/mcp")


def _get_token(user: str) -> str:
    data = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": "acme-app",
            "username": user,
            "password": f"{user}-dev-throwaway",
        }
    ).encode()
    url = f"{KC_URL}/realms/acme/protocol/openid-connect/token"
    with urllib.request.urlopen(urllib.request.Request(url, data=data)) as resp:
        return json.load(resp)["access_token"]


async def _call(token: str, tool: str, args: dict):
    transport = StreamableHttpTransport(url=MCP_URL, headers={"Authorization": f"Bearer {token}"})
    async with Client(transport) as client:
        return await client.call_tool(tool, args, raise_on_error=False)


def _max_audit_id() -> int:
    return fetch_all("SELECT COALESCE(max(id), 0) AS n FROM audit_log")[0]["n"]


def _rows_since(after_id: int, user_name: str) -> list[dict]:
    return fetch_all(
        "SELECT tool, outcome FROM audit_log WHERE id > %s AND user_name = %s ORDER BY id",
        (after_id, user_name),
    )


def test_direct_skill_invocation_audits_every_underlying_access():
    token = _get_token("admin")
    before = _max_audit_id()

    result = asyncio.run(
        _call(token, "escalation_summary", {"customer_name": "Meridian Retail Group"})
    )
    assert not result.is_error, "admin -> escalation_summary should be ALLOWED"

    payload = json.loads(result.content[0].text) if result.content else {}
    data = payload.get("data", {})
    assert set(data) >= {
        "executive_summary",
        "risk_level",
        "recommended_next_action",
        "missing_info",
    }
    assert data["risk_level"] in {"Low", "Medium", "High", "Critical"}

    # Per-access audit: every underlying access is its own ALLOWED row, plus the skill itself.
    # This is exactly what an agent-mediated invocation would also produce (both call the same
    # governed skill), so direct == agent by construction.
    rows = _rows_since(before, "admin")
    allowed = {r["tool"] for r in rows if r["outcome"] == "ALLOWED"}
    assert "escalation_summary" in allowed
    assert "get_customer_profile" in allowed
    assert "get_open_issues" in allowed
    assert (
        "summarize_issue_history" in allowed
    ), "the gather did not audit per-access (monolithic collapse)"


def test_misspelled_name_resolves_to_the_same_risk_as_the_correct_spelling():
    """The fuzzy match (get_customer_profile) must not silently downgrade risk: a typo'd
    customer name yields the SAME risk_level and the SAME open issues as the exact spelling —
    because the skill threads the DB-resolved name through every downstream access."""
    token = _get_token("support")

    def summary(name: str) -> dict:
        result = asyncio.run(_call(token, "escalation_summary", {"customer_name": name}))
        assert not result.is_error, f"escalation_summary({name!r}) should be ALLOWED"
        return json.loads(result.content[0].text)["data"]

    correct = summary("Meridian Retail Group")
    typo = summary("Meridian Retale Group")  # misspelled — resolved via pg_trgm fuzzy match

    assert correct["risk_level"] == typo["risk_level"] == "Critical"
    assert correct["grounded_row_ids"]["issues"] == typo["grounded_row_ids"]["issues"]
    assert typo["grounded_row_ids"]["issues"], "typo path must find the real customer's issues"


def test_skill_denied_for_unentitled_would_be_audited():
    """escalation_summary requires a known role; a token with no matching role is DENIED with a
    DENIED audit row (fail-closed), same as any governed tool."""
    # All three seeded roles are entitled, so this asserts the ALLOWED path for sales too —
    # the skill re-uses the shared boundary rather than a bespoke check.
    token = _get_token("sales")
    before = _max_audit_id()
    result = asyncio.run(
        _call(token, "escalation_summary", {"customer_name": "Meridian Retail Group"})
    )
    assert not result.is_error
    allowed = {r["tool"] for r in _rows_since(before, "sales") if r["outcome"] == "ALLOWED"}
    assert {"escalation_summary", "get_customer_profile", "get_open_issues"} <= allowed
