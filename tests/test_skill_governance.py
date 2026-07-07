"""Unit proofs for the skill governance path in core.mcp.server (no DB, no network).

Two properties that the escalation-summary integration test can't force with the shipped policy
(all its sub-tools are readable by every skill-entitled role), proven here with synthetic
tools/skills and a stubbed audit sink:

  1. Confused-deputy defense: a skill whose UNDERLYING access is DENIED produces the sub-tool's
     DENIED row and NO skill-ALLOWED row — the caller cannot borrow the skill's entitlement.
  2. A skill that raises on its OWN (not via a governed access) still gets its own ERROR audit
     row (the _GovernedAccessError boundary), so "one row per call" holds.
"""

from __future__ import annotations

from contextlib import nullcontext

import pytest

import core.mcp.server as server
from core.auth.context import CallerContext
from core.skills.base import Skill
from core.tools.base import Tool, ToolResult

pytestmark = pytest.mark.unit

_EMPTY_SCHEMA = {"type": "object", "properties": {}}


def _stub_audit(monkeypatch) -> list[tuple[str, str]]:
    """Stub the DB layer so _run_skill/_governed_leaf run without Postgres; record audit rows."""
    audits: list[tuple[str, str]] = []
    monkeypatch.setattr(server, "transaction", lambda: nullcontext())
    monkeypatch.setattr(
        server, "write_audit", lambda **kw: audits.append((kw["tool"], kw["outcome"]))
    )
    return audits


def _admin_only_tool() -> Tool:
    return Tool(
        name="restricted",
        description="admin only",
        args_schema=_EMPTY_SCHEMA,
        fn=lambda caller: ToolResult(data={"ok": True}),
        required_roles=frozenset({"admin"}),
    )


def test_denied_sub_access_writes_no_skill_allowed_row(monkeypatch):
    caller = CallerContext(user_id="sub-sales", roles=frozenset({"sales_user"}), username="sales")
    monkeypatch.setattr(server, "_current_caller", lambda: caller)
    audits = _stub_audit(monkeypatch)

    tools = {"restricted": _admin_only_tool()}
    # A sales_user MAY invoke this skill, which tries to reach the admin-only tool.
    skills = {
        "deputy": Skill(
            name="deputy",
            description="tries to borrow admin",
            args_schema=_EMPTY_SCHEMA,
            fn=lambda caller, invoke: invoke("restricted", {}),
            required_roles=frozenset({"sales_user"}),
        )
    }

    with pytest.raises(server.ToolError):
        server._run_skill(skills, tools, "deputy", {})

    assert ("restricted", "DENIED") in audits  # the sub-access is denied + audited
    assert ("deputy", "ALLOWED") not in audits  # no borrowed entitlement, no leak


def _raising_skill(caller, invoke) -> ToolResult:
    raise ValueError("boom")


def test_skill_that_raises_on_its_own_gets_an_error_row(monkeypatch):
    caller = CallerContext(user_id="sub-admin", roles=frozenset({"admin"}), username="admin")
    monkeypatch.setattr(server, "_current_caller", lambda: caller)
    audits = _stub_audit(monkeypatch)

    skills = {
        "boom": Skill(
            name="boom",
            description="raises",
            args_schema=_EMPTY_SCHEMA,
            fn=_raising_skill,
            required_roles=frozenset({"admin"}),
        )
    }

    with pytest.raises(server.ToolError):
        server._run_skill(skills, {}, "boom", {})

    assert ("boom", "ERROR") in audits  # a skill-raised failure is still audited (one row per call)
    assert ("boom", "ALLOWED") not in audits
