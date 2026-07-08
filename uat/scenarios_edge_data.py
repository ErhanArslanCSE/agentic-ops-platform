"""Category: edge-data — edge cases & data-correctness (ED-01..ED-13).

Crux (ED-01..ED-10): a rejected/not-found call returns normally -> exactly ONE audit row with
outcome='ALLOWED' and grounded_row_ids='{}' (NEVER 'ERROR', which is reserved for a raised
exception) and ZERO domain-table writes. ED-04/11/12 are the mutating positive controls.
"""

from __future__ import annotations

from uat.harness import Harness, Scenario


def _reject(
    h: Harness, role: str, tool: str, args: dict, *, err_contains: str, count_sql: str
) -> None:
    before = h.count(count_sql)
    a = h.max_audit_id()
    r = h.mcp(role, tool, args)
    assert not r.is_error, f"{role} is entitled for {tool}; the reject is tool-body, not RBAC"
    assert r.found is False and err_contains in (r.error or ""), f"error={r.error!r}"
    row = h.assert_one_audit(a, user_name=role, tool=tool, outcome="ALLOWED", grounding={})
    assert row["outcome"] == "ALLOWED", "a clean not-found/reject must NOT be an ERROR row"
    assert h.count(count_sql) == before, "no domain write on a reject"


def _ed01(h: Harness) -> None:
    _reject(
        h,
        "admin",
        "create_next_action",
        {"issue_id": 104, "action": "Follow up with customer", "due_at": ""},
        err_contains="invalid due_at",
        count_sql="SELECT count(*) AS n FROM next_actions",
    )


def _ed02(h: Harness) -> None:
    _reject(
        h,
        "admin",
        "create_next_action",
        {"issue_id": 104, "action": "Schedule review", "due_at": "next Friday"},
        err_contains="invalid due_at",
        count_sql="SELECT count(*) AS n FROM next_actions",
    )


def _ed03(h: Harness) -> None:
    _reject(
        h,
        "admin",
        "create_next_action",
        {"issue_id": 104, "action": "Patch config", "due_at": "2026-13-01"},
        err_contains="invalid due_at",
        count_sql="SELECT count(*) AS n FROM next_actions",
    )


def _ed04(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp(
        "admin",
        "create_next_action",
        {"issue_id": 104, "action": "Confirm mitigation", "due_at": "2026-12-31T00:00:00+00:00"},
    )
    assert not r.is_error and r.found
    assert r.data["due_at"] == "2026-12-31T00:00:00+00:00" and r.data["created_by"] == "admin"
    new_id = r.data["id"]
    row = h.one("SELECT issue_id, status FROM next_actions WHERE id = %s", (new_id,))
    assert row and row["issue_id"] == 104 and row["status"] == "open"
    h.assert_one_audit(
        a,
        user_name="admin",
        tool="create_next_action",
        outcome="ALLOWED",
        grounding={"issues": [104], "next_actions": [new_id]},
    )


def _ed05(h: Harness) -> None:
    assert h.scalar("SELECT status FROM issues WHERE id = 104") == "open", "precondition: 104 open"
    _reject(
        h,
        "support",
        "update_issue_status",
        {"issue_id": 104, "status": "closed"},
        err_contains="invalid transition",
        count_sql="SELECT status='open' AS n FROM issues WHERE id=104",
    )
    assert h.scalar("SELECT status FROM issues WHERE id = 104") == "open"


def _ed06(h: Harness) -> None:
    _reject(
        h,
        "support",
        "update_issue_status",
        {"issue_id": 131, "status": "open"},
        err_contains="invalid transition",
        count_sql="SELECT status='closed' AS n FROM issues WHERE id=131",
    )
    assert h.scalar("SELECT status FROM issues WHERE id = 131") == "closed"


def _ed07(h: Harness) -> None:
    _reject(
        h,
        "support",
        "update_issue_status",
        {"issue_id": 999, "status": "resolved"},
        err_contains="no such issue",
        count_sql="SELECT count(*) AS n FROM issues",
    )


def _ed08(h: Harness) -> None:
    _reject(
        h,
        "admin",
        "create_next_action",
        {"issue_id": 999, "action": "anything", "due_at": "also-garbage"},
        err_contains="no such issue",
        count_sql="SELECT count(*) AS n FROM next_actions",
    )


def _ed09(h: Harness) -> None:
    _reject(
        h,
        "sales",
        "summarize_issue_history",
        {"issue_id": 99999},
        err_contains="no such issue",
        count_sql="SELECT count(*) AS n FROM issue_updates",
    )


def _ed10(h: Harness) -> None:
    _reject(
        h,
        "admin",
        "complete_next_action",
        {"action_id": 999999},
        err_contains="no such next action",
        count_sql="SELECT count(*) AS n FROM next_actions",
    )


def _ed11(h: Harness) -> None:
    # add_issue_update on a SETTLED issue nulls its embedding (re-embed trigger), scoped to that row.
    assert (
        h.scalar("SELECT embedding IS NOT NULL FROM issues WHERE id = 105") is True
    ), "precondition: 105 has a seeded embedding (run `make embed` first)"
    assert h.scalar("SELECT embedding IS NOT NULL FROM issues WHERE id = 130") is True
    n_before = h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 105")
    a = h.max_audit_id()
    r = h.mcp("support", "add_issue_update", {"issue_id": 105, "note": "UAT re-embed probe"})
    assert (
        not r.is_error
        and r.found
        and r.data["author"] == "support"
        and r.data["note"] == "UAT re-embed probe"
    )
    new_id = r.data["id"]
    assert h.count("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 105") == n_before + 1
    assert (
        h.scalar("SELECT embedding IS NULL FROM issues WHERE id = 105") is True
    ), "the settled-issue embedding must be nulled by the AFTER-INSERT trigger"
    assert (
        h.scalar("SELECT embedding IS NOT NULL FROM issues WHERE id = 130") is True
    ), "the trigger must be scoped to NEW.issue_id (no collateral nulling)"
    h.assert_one_audit(
        a,
        user_name="support",
        tool="add_issue_update",
        outcome="ALLOWED",
        grounding={"issues": [105], "issue_updates": [new_id]},
    )


def _ed12(h: Harness) -> None:
    # cross-tool consistency: escalate 117 -> get_open_issues + get_queue_summary agree.
    assert h.one("SELECT status, priority, escalated_at FROM issues WHERE id = 117") == {
        "status": "open",
        "priority": "high",
        "escalated_at": None,
    }, "precondition: 117 pristine"
    esc_before = h.count(
        "SELECT count(*) AS n FROM issues WHERE status='open' AND escalated_at IS NOT NULL"
    )
    a = h.mcp("support", "escalate_issue", {"issue_id": 117, "reason": "UAT cross-tool probe"})
    assert not a.is_error and a.found and a.data["already_escalated"] is False
    assert h.one("SELECT priority FROM issues WHERE id = 117")["priority"] == "urgent"
    # B: get_open_issues(Halden Imports) shows 117 urgent + escalated
    b = h.mcp("support", "get_open_issues", {"customer_name": "Halden Imports"})
    row117 = {i["id"]: i for i in b.data["open_issues"]}.get(117)
    assert row117 and row117["priority"] == "urgent" and row117["escalated_at"] is not None
    # C: get_queue_summary escalated_count reflects the +1, 117 in grounding
    c = h.mcp("support", "get_queue_summary", {})
    assert (
        c.data["escalated_count"] == esc_before + 1
    ), "board escalated_count must reflect the escalation"
    assert 117 in c.row_ids["issues"]


def _ed13(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "get_open_issues", {"customer_name": "Voss Retail Group"})
    assert not r.is_error and r.found and r.data["customer"] == "Voss Retail Group"
    ids = [i["id"] for i in r.data["open_issues"]]
    assert ids == [108, 104, 124], f"priority DESC (high,medium,low), got {ids}"
    assert all(i["status"] == "open" for i in r.data["open_issues"])
    # ground truth cross-check
    truth = [
        row["id"]
        for row in h.fetch(
            "SELECT id FROM issues WHERE customer_id=(SELECT id FROM customers WHERE name='Voss Retail Group') "
            "AND status='open' ORDER BY priority DESC, opened_at"
        )
    ]
    assert ids == truth
    h.assert_one_audit(
        a,
        user_name="sales",
        tool="get_open_issues",
        outcome="ALLOWED",
        grounding={"issues": [108, 104, 124]},
    )


SCENARIOS = [
    Scenario("ED-01", "edge-data", "admin", "mcp", "create_next_action", _ed01, ("validate",)),
    Scenario("ED-02", "edge-data", "admin", "mcp", "create_next_action", _ed02, ("validate",)),
    Scenario("ED-03", "edge-data", "admin", "mcp", "create_next_action", _ed03, ("validate",)),
    Scenario("ED-04", "edge-data", "admin", "mcp", "create_next_action", _ed04, ("write",)),
    Scenario("ED-05", "edge-data", "support", "mcp", "update_issue_status", _ed05, ("transition",)),
    Scenario("ED-06", "edge-data", "support", "mcp", "update_issue_status", _ed06, ("transition",)),
    Scenario("ED-07", "edge-data", "support", "mcp", "update_issue_status", _ed07, ("not-found",)),
    Scenario("ED-08", "edge-data", "admin", "mcp", "create_next_action", _ed08, ("not-found",)),
    Scenario(
        "ED-09", "edge-data", "sales", "mcp", "summarize_issue_history", _ed09, ("not-found",)
    ),
    Scenario("ED-10", "edge-data", "admin", "mcp", "complete_next_action", _ed10, ("not-found",)),
    Scenario(
        "ED-11", "edge-data", "support", "mcp", "add_issue_update", _ed11, ("write", "trigger")
    ),
    Scenario(
        "ED-12", "edge-data", "support", "mcp", "escalate_issue", _ed12, ("write", "cross-tool")
    ),
    Scenario("ED-13", "edge-data", "sales", "mcp", "get_open_issues", _ed13, ()),
]
