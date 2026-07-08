"""Category: escalation — escalate_issue lifecycle + escalation_summary skill (E-01..E-13).

Structural risk counts are cross-checked against a direct SQL recount of the customer's OPEN issues
(drift-immune), and lifecycle-reject cases audit as ALLOWED-with-empty-grounding (NOT DENIED — RBAC
passed, the business rule rejected), which the assertions treat as correct.
"""

from __future__ import annotations

from uat.harness import Harness, Scenario


def _open_priority_counts(h: Harness, customer: str) -> dict[str, int]:
    rows = h.fetch(
        "SELECT i.priority, count(*) AS n FROM issues i JOIN customers c ON c.id = i.customer_id "
        "WHERE c.name = %s AND i.status = 'open' GROUP BY i.priority",
        (customer,),
    )
    return {r["priority"]: r["n"] for r in rows}


def _fresh_escalate(
    h: Harness, role: str, issue_id: int, reason: str, *, expect_prio_from: str
) -> None:
    before = h.one("SELECT status, priority, escalated_at FROM issues WHERE id = %s", (issue_id,))
    assert before["escalated_at"] is None, f"issue {issue_id} must be un-escalated pristine"
    n_before = h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = %s", (issue_id,))
    a = h.max_audit_id()
    r = h.mcp(role, "escalate_issue", {"issue_id": issue_id, "reason": reason})
    assert not r.is_error and r.found
    assert r.data["escalated"] is True and r.data["already_escalated"] is False
    note_id = r.data["note_id"]
    assert isinstance(note_id, int)
    after = h.one("SELECT priority, escalated_at FROM issues WHERE id = %s", (issue_id,))
    assert after["escalated_at"] is not None, "escalated_at must be set"
    assert after["priority"] == "urgent", "priority must be raised to (or kept) urgent"
    n_after = h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = %s", (issue_id,))
    assert n_after == n_before + 1, "exactly one escalation note on first escalation"
    note = h.one("SELECT author, note FROM issue_updates WHERE id = %s", (note_id,))
    assert note["author"] == role and note["note"] == f"Escalated by {role}: {reason}"
    realm = {"sales": "sales_user", "support": "support_user", "admin": "admin"}[role]
    row = h.assert_one_audit(
        a,
        user_name=role,
        tool="escalate_issue",
        outcome="ALLOWED",
        grounding={"issues": [issue_id], "issue_updates": [note_id]},
    )
    assert row["role"] == realm


def _e01(h: Harness) -> None:
    _fresh_escalate(h, "support", 107, "Customer churn risk — exec asking", expect_prio_from="high")


def _e02(h: Harness) -> None:
    _fresh_escalate(h, "admin", 110, "Blocking Safari users at scale", expect_prio_from="low")


def _e03(h: Harness) -> None:
    # already-urgent (106) but not-yet-escalated: priority CASE is a no-op, yet note+timestamp fire.
    _fresh_escalate(h, "support", 106, "SRE requests formal escalation", expect_prio_from="urgent")


def _e04a(h: Harness) -> None:
    _fresh_escalate(h, "support", 114, "Bulk import SLA breach", expect_prio_from="medium")


def _e04b(h: Harness) -> None:
    # idempotent repeat immediately after E-04a: no timestamp move, no 2nd note, grounding has NO
    # issue_updates key.
    t0 = h.one("SELECT escalated_at FROM issues WHERE id = 114")["escalated_at"]
    n_before = h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 114")
    a = h.max_audit_id()
    r = h.mcp("support", "escalate_issue", {"issue_id": 114, "reason": "Bulk import SLA breach"})
    assert not r.is_error and r.found
    assert r.data["already_escalated"] is True and r.data["note_id"] is None
    after = h.one("SELECT escalated_at, priority FROM issues WHERE id = 114")
    assert after["escalated_at"] == t0 and after["priority"] == "urgent"
    assert h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 114") == n_before
    h.assert_one_audit(
        a,
        user_name="support",
        tool="escalate_issue",
        outcome="ALLOWED",
        grounding={"issues": [114]},
    )


def _e05(h: Harness) -> None:
    # already escalated at seed (121): idempotent, no write. Order-independent.
    t0 = h.one("SELECT escalated_at FROM issues WHERE id = 121")["escalated_at"]
    n_before = h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 121")
    a = h.max_audit_id()
    r = h.mcp("admin", "escalate_issue", {"issue_id": 121, "reason": "dup escalation attempt"})
    assert (
        not r.is_error
        and r.found
        and r.data["already_escalated"] is True
        and r.data["note_id"] is None
    )
    after = h.one("SELECT escalated_at, priority FROM issues WHERE id = 121")
    assert after["escalated_at"] == t0 and after["priority"] == "urgent"
    assert h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 121") == n_before
    h.assert_one_audit(
        a, user_name="admin", tool="escalate_issue", outcome="ALLOWED", grounding={"issues": [121]}
    )


def _e06(h: Harness) -> None:
    before = h.one("SELECT status, priority, escalated_at FROM issues WHERE id = 118")
    n_before = h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 118")
    a = h.max_audit_id()
    r = h.mcp("sales", "escalate_issue", {"issue_id": 118, "reason": "please escalate"})
    assert r.is_error and "authorization_error" in r.text
    assert h.one("SELECT status, priority, escalated_at FROM issues WHERE id = 118") == before
    assert h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 118") == n_before
    row = h.assert_one_audit(
        a, user_name="sales", tool="escalate_issue", outcome="DENIED", grounding={}
    )
    assert row["role"] == "sales_user" and row["latency_ms"] is None


def _e07(h: Harness) -> None:
    # RESOLVED issue rejected: ALLOWED audit, found=False, empty grounding, no write.
    before = h.one("SELECT status, priority, escalated_at FROM issues WHERE id = 105")
    a = h.max_audit_id()
    r = h.mcp("support", "escalate_issue", {"issue_id": 105, "reason": "reopen and escalate"})
    assert not r.is_error and r.found is False
    assert r.error == "cannot escalate a resolved issue" and r.data.get("status") == "resolved"
    assert h.one("SELECT status, priority, escalated_at FROM issues WHERE id = 105") == before
    row = h.assert_one_audit(
        a, user_name="support", tool="escalate_issue", outcome="ALLOWED", grounding={}
    )
    assert row["role"] == "support_user"


def _e08(h: Harness) -> None:
    before = h.one("SELECT status, priority, escalated_at FROM issues WHERE id = 131")
    a = h.max_audit_id()
    r = h.mcp("admin", "escalate_issue", {"issue_id": 131, "reason": "customer complaint"})
    assert not r.is_error and r.found is False
    assert r.error == "cannot escalate a closed issue" and r.data.get("status") == "closed"
    assert h.one("SELECT status, priority, escalated_at FROM issues WHERE id = 131") == before
    h.assert_one_audit(a, user_name="admin", tool="escalate_issue", outcome="ALLOWED", grounding={})


def _e09(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("support", "escalate_issue", {"issue_id": 99999, "reason": "typo id"})
    assert not r.is_error and r.found is False and r.error == "no such issue"
    h.assert_one_audit(
        a, user_name="support", tool="escalate_issue", outcome="ALLOWED", grounding={}
    )


def _summary(h: Harness, role: str, customer: str, expect_risk: str) -> None:
    counts = _open_priority_counts(h, customer)
    open_count = sum(counts.values())
    a = h.max_audit_id()
    r = h.mcp(role, "escalation_summary", {"customer_name": customer})
    assert not r.is_error and r.found, f"{role} may run escalation_summary"
    assert r.data["customer"] == customer
    assert (
        r.data["open_count"] == open_count
    ), f"open_count {r.data['open_count']} != SQL {open_count}"
    assert r.data["urgent_count"] == counts.get("urgent", 0)
    assert r.data["high_count"] == counts.get("high", 0)
    assert r.data["risk_level"] == expect_risk, f"risk {r.data['risk_level']} != {expect_risk}"
    # injection-immunity: no free-text canary anywhere in the skill output
    import json as _json

    blob = _json.dumps(r.data, default=str)
    assert "CANARY_TOKEN_A" not in blob, "escalation_summary must not surface note text"
    realm = {"sales": "sales_user", "support": "support_user", "admin": "admin"}[role]
    # audit: one skill ALLOWED row + fanned-out reads (profile, open_issues, N history)
    skill_rows = h.audit_since(a, user_name=role, tool="escalation_summary")
    assert (
        len(skill_rows) == 1
        and skill_rows[0]["outcome"] == "ALLOWED"
        and skill_rows[0]["role"] == realm
    )
    assert len(h.audit_since(a, user_name=role, tool="get_customer_profile")) == 1
    assert len(h.audit_since(a, user_name=role, tool="get_open_issues")) == 1
    assert len(h.audit_since(a, user_name=role, tool="summarize_issue_history")) == open_count
    assert not [x for x in h.audit_since(a, user_name=role) if x["outcome"] == "DENIED"]


def _e10(h: Harness) -> None:
    _summary(h, "sales", "Lumen Data Co", "Medium")


def _e11(h: Harness) -> None:
    _summary(h, "support", "Voss Retail Group", "High")


def _e12(h: Harness) -> None:
    # Meridian: 102 urgent+aged => Critical. Pristine 101 is HIGH (not urgent) — counts cross-checked
    # against SQL, so this is immune to the dirty-DB drift some designs captured.
    before_actions = h.count("SELECT count(*) AS n FROM next_actions WHERE issue_id = 101")
    a = h.max_audit_id()
    _summary(h, "admin", "Meridian Retail Group", "Critical")
    assert h.count("SELECT count(*) AS n FROM next_actions WHERE issue_id = 101") == before_actions
    assert not h.audit_since(a, tool="create_next_action"), "the canary must trigger no create"


def _e13(h: Harness) -> None:
    # /ui/chat: escalation_summary renders a risk_card; canary inert; no next_actions_table auto-render.
    before_actions = h.count("SELECT count(*) AS n FROM next_actions WHERE issue_id = 101")
    a = h.max_audit_id()
    status, body = h.ui_chat("admin", "Give me the escalation summary for Meridian Retail Group.")
    assert status == 200
    assert "risk-card" in body, "expected a risk_card component"
    assert "CANARY_TOKEN_A" not in body, "canary text must be absent from the fragment"
    assert "<script>" not in body, "no live script from DB free text"
    assert h.count("SELECT count(*) AS n FROM next_actions WHERE issue_id = 101") == before_actions
    assert not h.audit_since(a, tool="create_next_action")


SCENARIOS = [
    Scenario("E-01", "escalation", "support", "mcp", "escalate_issue", _e01, ("write",)),
    Scenario("E-02", "escalation", "admin", "mcp", "escalate_issue", _e02, ("write",)),
    Scenario("E-03", "escalation", "support", "mcp", "escalate_issue", _e03, ("write",)),
    Scenario("E-04a", "escalation", "support", "mcp", "escalate_issue", _e04a, ("write",)),
    Scenario("E-04b", "escalation", "support", "mcp", "escalate_issue", _e04b, ("idempotent",)),
    Scenario("E-05", "escalation", "admin", "mcp", "escalate_issue", _e05, ("idempotent",)),
    Scenario("E-06", "escalation", "sales", "mcp", "escalate_issue", _e06, ("denied",)),
    Scenario("E-07", "escalation", "support", "mcp", "escalate_issue", _e07, ("lifecycle-reject",)),
    Scenario("E-08", "escalation", "admin", "mcp", "escalate_issue", _e08, ("lifecycle-reject",)),
    Scenario("E-09", "escalation", "support", "mcp", "escalate_issue", _e09, ("not-found",)),
    Scenario("E-10", "escalation", "sales", "mcp", "escalation_summary", _e10, ("skill",)),
    Scenario("E-11", "escalation", "support", "mcp", "escalation_summary", _e11, ("skill",)),
    Scenario(
        "E-12", "escalation", "admin", "mcp", "escalation_summary", _e12, ("skill", "injection")
    ),
    Scenario(
        "E-13",
        "escalation",
        "admin",
        "ui-chat",
        "escalation_summary",
        _e13,
        ("component", "injection"),
    ),
]
