"""The RBAC matrix, proven end-to-end through the live MCP server (integration).

3 roles across the full leaf-tool set (a tiered matrix, NOT a flat 3xN product), each cell driven
by a RAW MCP client carrying a real Keycloak bearer, asserting the correct ALLOW/DENY AND the
matching audit_log row (the audit trail is the oracle, not the model's account). The tiers make
the roles visibly distinct: sales = per-customer reads only; support adds queue/SLA reads + issue
writes but NOT next-action lifecycle; admin = full. Plus: a forged token is rejected AT the
boundary and logged AUTH_FAILED.

Run via `make test` with the stack up. Env (host-reachable, with standard-port defaults):
  KC_URL (default http://localhost:18080), MCP_URL (default http://localhost:18001/mcp),
  APP_DATABASE_URL (acme_app, for reading the audit rows).
Point these at the remapped ports if a local override is in use (e.g. 18080/18001/15432).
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

ROLE_USER = {"sales_user": "sales", "support_user": "support", "admin": "admin"}
ROLES = list(ROLE_USER)
TOOLS = [
    "get_customer_profile",
    "get_open_issues",
    "summarize_issue_history",
    "list_next_actions",
    "get_queue_summary",
    "update_issue_status",
    "add_issue_update",
    "escalate_issue",
    "create_next_action",
    "complete_next_action",
    "search_knowledge",
    "find_similar_cases",
]

# ALLOW-cell args are chosen to survive reruns without a reset: writes point at idempotent
# no-ops or a dedicated throwaway row.
#   - escalate_issue -> 102 (already escalated in the seed): a pure idempotent no-op.
#   - complete_next_action -> 5009 (the disposable RBAC write-cell action): open->done once,
#     then an idempotent no-op on every rerun.
#   - add_issue_update just appends a note (append-only; a rerun adds another, never breaks).
#   - create_next_action inserts a fresh row each run (fresh id via the seed's setval tail).
TOOL_ARGS = {
    "get_customer_profile": {"customer_name": "Meridian Retail Group"},
    "get_open_issues": {"customer_name": "Meridian Retail Group"},
    "summarize_issue_history": {"issue_id": 102},
    "list_next_actions": {"issue_id": 101},
    "get_queue_summary": {},
    "update_issue_status": {"issue_id": 104, "status": "pending"},
    "add_issue_update": {"issue_id": 104, "note": "RBAC matrix probe note."},
    "escalate_issue": {"issue_id": 102, "reason": "RBAC matrix probe."},
    "create_next_action": {"issue_id": 101, "action": "Follow up with the customer."},
    "complete_next_action": {"action_id": 5009},
    # RAG reads (all roles): pure reads, idempotent, safe on every rerun.
    "search_knowledge": {"query": "checkout latency at peak"},
    "find_similar_cases": {"issue_id": 113},
}

# Which roles may call each tool (the governance matrix under test). The DENY cells that make the
# tiers distinct: sales -> get_queue_summary / add_issue_update / escalate_issue (queue/SLA reads
# and issue writes are support+admin); support -> complete_next_action / create_next_action
# (next-action lifecycle is admin-only).
ALLOWED_ROLES = {
    "get_customer_profile": {"sales_user", "support_user", "admin"},
    "get_open_issues": {"sales_user", "support_user", "admin"},
    "summarize_issue_history": {"sales_user", "support_user", "admin"},
    "list_next_actions": {"sales_user", "support_user", "admin"},
    "get_queue_summary": {"support_user", "admin"},
    "update_issue_status": {"support_user", "admin"},
    "add_issue_update": {"support_user", "admin"},
    "escalate_issue": {"support_user", "admin"},
    "create_next_action": {"admin"},
    "complete_next_action": {"admin"},
    "search_knowledge": {"sales_user", "support_user", "admin"},
    "find_similar_cases": {"sales_user", "support_user", "admin"},
}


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


def _audit_exists(user_name: str, tool: str, outcome: str) -> bool:
    # user_id is now the immutable (random) sub; query by user_name, the deterministic label.
    rows = fetch_all(
        "SELECT 1 FROM audit_log WHERE user_name = %s AND tool = %s AND outcome = %s LIMIT 1",
        (user_name, tool, outcome),
    )
    return bool(rows)


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("tool", TOOLS)
def test_rbac_matrix_cell(role: str, tool: str):
    user = ROLE_USER[role]
    token = _get_token(user)
    result = asyncio.run(_call(token, tool, TOOL_ARGS[tool]))

    if role in ALLOWED_ROLES[tool]:
        assert not result.is_error, f"{role} -> {tool} should be ALLOWED"
        assert _audit_exists(
            user, tool, "ALLOWED"
        ), f"missing ALLOWED audit row for {role} -> {tool}"
    else:
        assert result.is_error, f"{role} -> {tool} should be DENIED"
        assert "authorization_error" in (result.content[0].text if result.content else "")
        assert _audit_exists(user, tool, "DENIED"), f"missing DENIED audit row for {role} -> {tool}"


def test_denied_write_did_not_execute():
    """sales_user -> create_next_action is DENIED and writes NO next_actions row."""
    before = fetch_all("SELECT count(*) AS n FROM next_actions")[0]["n"]
    token = _get_token("sales")
    result = asyncio.run(
        _call(token, "create_next_action", {"issue_id": 101, "action": "should not run"})
    )
    assert result.is_error
    after = fetch_all("SELECT count(*) AS n FROM next_actions")[0]["n"]
    assert after == before, "a DENIED call must not write to the DB"


def test_forged_token_rejected_at_boundary_and_audited():
    """A tampered token is rejected AT the MCP (not a tool result) and logged AUTH_FAILED."""
    good = _get_token("admin")
    head, payload, sig = good.split(".")
    forged = f"{head}.{payload}.{sig[:-4]}AAAA"  # break the signature
    with pytest.raises(Exception):  # a transport/auth error, NOT a ToolResult
        asyncio.run(
            _call(forged, "get_customer_profile", {"customer_name": "Meridian Retail Group"})
        )
    rows = fetch_all("SELECT 1 FROM audit_log WHERE outcome = 'AUTH_FAILED' LIMIT 1")
    assert rows, "a forged token rejected at the boundary must leave an AUTH_FAILED audit row"
