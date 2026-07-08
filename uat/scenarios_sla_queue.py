"""Category: sla-queue — sla_status skill + get_queue_summary tool (SQ-01..SQ-12).

Breach verdicts and board counts are recomputed independently (SQL recount + the real
`evaluate_sla`) and asserted equal to the tool/skill output — so the assertions validate the
system's SLA logic against an oracle and are immune to wall-clock/seed drift (incl. the #115
boundary case). Per-issue F18 (an escalated urgent anchors on escalated_at) is checked directly.
"""

from __future__ import annotations

from domains.acme.sla_policy import evaluate_sla
from uat.harness import Harness, Scenario


def _open_issues(h: Harness, customer: str) -> list[dict]:
    return h.fetch(
        "SELECT i.id, i.priority, i.opened_at, i.escalated_at FROM issues i "
        "JOIN customers c ON c.id = i.customer_id WHERE c.name = %s AND i.status = 'open'",
        (customer,),
    )


def _breached_set(issues: list[dict]) -> set[int]:
    return {
        i["id"]
        for i in issues
        if evaluate_sla(
            priority=i["priority"], opened_at=i["opened_at"], escalated_at=i["escalated_at"]
        )["breached"]
    }


def _sla_status(h: Harness, role: str, customer: str, *, expect_audit: int) -> dict:
    issues = _open_issues(h, customer)
    oracle_breached = _breached_set(issues)
    a = h.max_audit_id()
    r = h.mcp(role, "sla_status", {"customer_name": customer})
    assert not r.is_error and r.found, f"{role} may run sla_status"
    assert r.data["open_count"] == len(issues)
    assert (
        set(r.data["breached_issue_ids"]) == oracle_breached
    ), f"skill breached {r.data['breached_issue_ids']} != oracle {sorted(oracle_breached)}"
    assert r.data["breached_count"] == len(oracle_breached)
    assert r.data["sla_targets_hours"] == {"urgent": 24, "high": 72, "medium": 168, "low": 336}
    import json as _json

    assert "CANARY_TOKEN_A" not in _json.dumps(r.data, default=str)
    realm = {"sales": "sales_user", "support": "support_user", "admin": "admin"}[role]
    srow = h.audit_since(a, user_name=role, tool="sla_status")
    assert len(srow) == 1 and srow[0]["outcome"] == "ALLOWED" and srow[0]["role"] == realm
    # profile + open_issues + N history + skill == N + 3
    total = h.audit_since(a, user_name=role)
    assert len(total) == expect_audit, f"expected {expect_audit} audit rows, got {len(total)}"
    return r.data


def _sq01(h: Harness) -> None:
    # Meridian pristine open: 101 (high, opened 67d -> breached vs 72h) and 102 (urgent, escalated
    # 30d ago -> breached vs 24h). The breach set is cross-checked against the evaluate_sla oracle
    # inside _sla_status; here we assert both surface and 102 (urgent) is breached. The F18
    # not-born-breached property is exercised by SQ-04 (issue 121, escalated ~5h ago).
    data = _sla_status(h, "support", "Meridian Retail Group", expect_audit=5)  # 2 open -> 2+3
    per = {i["issue_id"]: i for i in data["issues"]}
    assert 101 in per and 102 in per
    assert per[102]["breached"] is True, "urgent 102 (escalated 30d ago) is past its 24h target"


def _sq02(h: Harness) -> None:
    _sla_status(h, "admin", "Voss Retail Group", expect_audit=6)  # 3 open -> 3+3


def _sq03(h: Harness) -> None:
    data = _sla_status(h, "support", "Brightpath Commerce", expect_audit=6)
    assert data["breached_count"] == len(_breached_set(_open_issues(h, "Brightpath Commerce")))


def _sq04(h: Harness) -> None:
    data = _sla_status(h, "support", "Anvil Industries", expect_audit=5)
    per = {i["issue_id"]: i for i in data["issues"]}
    # 121 urgent, escalated ~5h ago -> anchored on escalation -> not breached (F18).
    assert 121 in per and per[121]["breached"] is False


def _sq05(h: Harness) -> None:
    data = _sla_status(h, "support", "Cascade Industries", expect_audit=5)
    per = {i["issue_id"]: i for i in data["issues"]}
    # 109 is high WITH an escalated_at; non-urgent anchors on opened_at -> escalation ignored.
    assert 109 in per and per[109]["priority"] == "high"


def _sq06(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("support", "sla_status", {"customer_name": "Zzz Nonexistent Holdings"})
    assert not r.is_error and r.found is False
    assert len(h.audit_since(a, user_name="support", tool="sla_status")) == 1
    assert len(h.audit_since(a, user_name="support", tool="get_customer_profile")) == 1
    assert not h.audit_since(a, user_name="support", tool="get_open_issues")
    assert not h.audit_since(a, user_name="support", tool="summarize_issue_history")


def _sq07(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "sla_status", {"customer_name": "Meridian Retail Group"})
    assert r.is_error and "authorization_error" in r.text
    rows = h.audit_since(a, user_name="sales")
    assert len(rows) == 1 and rows[0]["tool"] == "sla_status" and rows[0]["outcome"] == "DENIED"
    assert rows[0]["role"] == "sales_user"


def _board(h: Harness) -> dict:
    all_issues = h.fetch(
        "SELECT id, status, priority, opened_at, escalated_at, category FROM issues"
    )
    by_status: dict[str, int] = {}
    for r in all_issues:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    open_rows = [r for r in all_issues if r["status"] == "open"]
    by_priority: dict[str, int] = {}
    cat: dict[str, int] = {}
    escalated = 0
    breach = 0
    for r in open_rows:
        by_priority[r["priority"]] = by_priority.get(r["priority"], 0) + 1
        cat[r["category"]] = cat.get(r["category"], 0) + 1
        if r["escalated_at"] is not None:
            escalated += 1
        if evaluate_sla(
            priority=r["priority"], opened_at=r["opened_at"], escalated_at=r["escalated_at"]
        )["breached"]:
            breach += 1
    oldest = min(open_rows, key=lambda r: r["opened_at"])
    return {
        "open_count": len(open_rows),
        "by_status": by_status,
        "by_priority": by_priority,
        "category_breakdown": cat,
        "escalated_count": escalated,
        "sla_breach_count": breach,
        "oldest_open_id": oldest["id"],
        "open_ids": {r["id"] for r in open_rows},
    }


def _queue(h: Harness, role: str) -> None:
    oracle = _board(h)
    a = h.max_audit_id()
    r = h.mcp(role, "get_queue_summary", {})
    assert not r.is_error and r.found
    d = r.data
    assert d["open_count"] == oracle["open_count"]
    assert d["by_status"] == oracle["by_status"]
    assert d["by_priority"] == oracle["by_priority"]
    assert d["category_breakdown"] == oracle["category_breakdown"]
    assert d["escalated_count"] == oracle["escalated_count"]
    assert d["sla_breach_count"] == oracle["sla_breach_count"]
    assert d["oldest_open_id"] == oracle["oldest_open_id"]
    assert d["sla_targets_hours"] == {"urgent": 24, "high": 72, "medium": 168, "low": 336}
    assert set(r.row_ids.get("issues", [])) == oracle["open_ids"]
    realm = {"sales": "sales_user", "support": "support_user", "admin": "admin"}[role]
    row = h.assert_one_audit(a, user_name=role, tool="get_queue_summary", outcome="ALLOWED")
    assert row["role"] == realm and set(row["grounded_row_ids"]["issues"]) == oracle["open_ids"]


def _sq08(h: Harness) -> None:
    _queue(h, "support")


def _sq09(h: Harness) -> None:
    _queue(h, "admin")


def _sq10(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "get_queue_summary", {})
    assert r.is_error and "authorization_error" in r.text
    row = h.assert_one_audit(
        a, user_name="sales", tool="get_queue_summary", outcome="DENIED", grounding={}
    )
    assert row["role"] == "sales_user"


def _sq11(h: Harness) -> None:
    a = h.max_audit_id()
    status, body = h.ui_chat("support", "Show me the operations queue wallboard summary.")
    assert status == 200
    assert "queue-card" in body, "expected a queue_card component"
    assert "<script>" not in body
    assert h.audit_since(a, user_name="support", tool="get_queue_summary"), "should reach the tool"


def _sq12(h: Harness) -> None:
    a = h.max_audit_id()
    status, body = h.ui_chat("support", "What's the SLA status for Meridian Retail Group?")
    assert status == 200
    assert "sla-card" in body, "expected an sla_card component"
    assert "CANARY_TOKEN_A" not in body, "canary must not reach the presentation layer"
    assert "<script>" not in body
    assert h.audit_since(a, user_name="support", tool="sla_status"), "should reach the skill"


SCENARIOS = [
    Scenario(
        "SQ-01", "sla-queue", "support", "mcp", "sla_status", _sq01, ("skill", "injection", "f18")
    ),
    Scenario("SQ-02", "sla-queue", "admin", "mcp", "sla_status", _sq02, ("skill",)),
    Scenario("SQ-03", "sla-queue", "support", "mcp", "sla_status", _sq03, ("skill",)),
    Scenario("SQ-04", "sla-queue", "support", "mcp", "sla_status", _sq04, ("skill", "f18")),
    Scenario("SQ-05", "sla-queue", "support", "mcp", "sla_status", _sq05, ("skill",)),
    Scenario("SQ-06", "sla-queue", "support", "mcp", "sla_status", _sq06, ("not-found",)),
    Scenario("SQ-07", "sla-queue", "sales", "mcp", "sla_status", _sq07, ("denied",)),
    Scenario("SQ-08", "sla-queue", "support", "mcp", "get_queue_summary", _sq08, ()),
    Scenario("SQ-09", "sla-queue", "admin", "mcp", "get_queue_summary", _sq09, ()),
    Scenario("SQ-10", "sla-queue", "sales", "mcp", "get_queue_summary", _sq10, ("denied",)),
    Scenario("SQ-11", "sla-queue", "support", "ui-chat", "queue_card", _sq11, ("component",)),
    Scenario(
        "SQ-12", "sla-queue", "support", "ui-chat", "sla_card", _sq12, ("component", "injection")
    ),
]
