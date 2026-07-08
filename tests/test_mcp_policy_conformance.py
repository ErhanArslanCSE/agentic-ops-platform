"""Conformance tests for the RBAC policy + registration (unit, no live services).

These pin the exact per-tool authorization matrix (3 roles across the full tool + skill set) so
a domain pack can't silently self-escalate a tool's roles, and they prove the boundary
fail-closes: no tool ships with an empty role set, and every exposed MCP tool is one the
governed registrar wrapped.
"""

from __future__ import annotations

import os

import pytest

# Env required to build the server (no network/DB at build time).
os.environ.setdefault("DOMAIN", "acme")
os.environ.setdefault("JWT_ISSUER", "http://keycloak:8080/realms/acme")
os.environ.setdefault("JWT_AUDIENCE", "acme-app")
os.environ.setdefault("KEYCLOAK_JWKS_URL", "http://localhost/certs")

import asyncio  # noqa: E402

from core.mcp.server import build_server  # noqa: E402
from core.tools.base import Tool, ToolResult  # noqa: E402
from domains.acme.skills import SKILLS  # noqa: E402
from domains.acme.tools import TOOLS  # noqa: E402

pytestmark = pytest.mark.unit

KNOWN_ROLES = frozenset({"sales_user", "support_user", "admin"})

# The pinned matrix. If a tool's roles drift from this, that's a governance change and MUST
# fail here (not silently ship).
EXPECTED_POLICY = {
    # per-customer reads (all roles)
    "get_customer_profile": {"sales_user", "support_user", "admin"},
    "get_open_issues": {"sales_user", "support_user", "admin"},
    "summarize_issue_history": {"sales_user", "support_user", "admin"},
    "list_next_actions": {"sales_user", "support_user", "admin"},
    # queue/SLA read (support + admin)
    "get_queue_summary": {"support_user", "admin"},
    # issue writes (support + admin)
    "update_issue_status": {"support_user", "admin"},
    "add_issue_update": {"support_user", "admin"},
    "escalate_issue": {"support_user", "admin"},
    # next-action lifecycle (admin only)
    "create_next_action": {"admin"},
    "complete_next_action": {"admin"},
    # governed RAG reads (all roles; KB visibility is role-filtered IN the tool SQL, not by policy)
    "search_knowledge": {"sales_user", "support_user", "admin"},
    "find_similar_cases": {"sales_user", "support_user", "admin"},
}

# Skills are governed identically (they also fail closed on an empty role set).
EXPECTED_SKILL_POLICY = {
    "escalation_summary": {"sales_user", "support_user", "admin"},
    "sla_status": {"support_user", "admin"},
}


def test_policy_matrix_is_exactly_pinned():
    actual = {name: set(tool.required_roles) for name, tool in TOOLS.items()}
    assert actual == EXPECTED_POLICY


def test_skill_policy_matrix_is_exactly_pinned():
    actual = {name: set(skill.required_roles) for name, skill in SKILLS.items()}
    assert actual == EXPECTED_SKILL_POLICY


def test_required_roles_are_a_subset_of_known_realm_roles():
    for name, spec in {**TOOLS, **SKILLS}.items():
        assert spec.required_roles, f"{name} has an empty role set (would be a hole)"
        assert set(spec.required_roles) <= KNOWN_ROLES, f"{name} references an unknown role"


def test_exposed_tools_equal_the_wrapped_registry():
    """Every MCP-exposed tool/skill is one the governed registrar wrapped — no raw bypass."""
    mcp = build_server()
    exposed = {t.name for t in asyncio.run(mcp.list_tools())}
    assert exposed == set(TOOLS) | set(SKILLS)


def test_registrar_refuses_a_tool_with_empty_required_roles():
    """Fail-closed at load: a tool no role can reach must not register."""
    bad = {
        "danger": Tool(
            name="danger",
            description="no roles -> must be refused",
            args_schema={"type": "object", "properties": {}},
            fn=lambda caller: ToolResult(data=None),
            required_roles=frozenset(),
        )
    }
    with pytest.raises(RuntimeError):
        build_server(tools=bad)
