"""Category: reads — per-customer reads, all 3 roles ALLOWED (R-01..R-18)."""

from __future__ import annotations

from uat.harness import Harness, Scenario


def _r01(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "get_customer_profile", {"customer_name": "Meridian Retail Group"})
    assert not r.is_error and r.found
    assert r.data["id"] == 1 and r.data["name"] == "Meridian Retail Group"
    assert r.data["segment"] == "enterprise" and r.data["match_type"] == "exact"
    assert r.data["has_contact_email"] is True
    assert r.data["email"] == "***", "sales must see the email masked"
    assert r.row_ids == {"customers": [1]}
    h.assert_one_audit(
        a,
        user_name="sales",
        tool="get_customer_profile",
        outcome="ALLOWED",
        grounding={"customers": [1]},
    )


def _r02(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("support", "get_customer_profile", {"customer_name": "Meridian Retail Group"})
    assert not r.is_error and r.found and r.data["match_type"] == "exact"
    assert r.data["email"] == "ops@meridian-retail.example", "support must see the real email"
    assert r.data["has_contact_email"] is True and r.row_ids == {"customers": [1]}
    row = h.assert_one_audit(a, user_name="support", tool="get_customer_profile", outcome="ALLOWED")
    assert row["role"] == "support_user"


def _r03(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("admin", "get_customer_profile", {"customer_name": "Cascade Industries"})
    assert not r.is_error and r.found and r.data["id"] == 3
    assert r.data["segment"] == "enterprise" and r.data["match_type"] == "exact"
    assert r.data["email"] == "it@cascade-industries.example", "admin is in the full-contact tier"
    assert r.data["has_contact_email"] is True and r.row_ids == {"customers": [3]}
    row = h.assert_one_audit(a, user_name="admin", tool="get_customer_profile", outcome="ALLOWED")
    assert row["role"] == "admin"


def _r04(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("support", "get_customer_profile", {"customer_name": "Brightpth Commerce"})
    assert not r.is_error and r.found and r.data["id"] == 5
    assert r.data["name"] == "Brightpath Commerce" and r.data["match_type"] == "fuzzy"
    assert r.data["email"] == "sre@brightpath.example" and r.row_ids == {"customers": [5]}
    h.assert_one_audit(a, user_name="support", tool="get_customer_profile", outcome="ALLOWED")


def _r05(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "get_customer_profile", {"customer_name": "Cascade"})
    assert not r.is_error, "ambiguity is a data outcome, not a deny"
    assert r.found is False and "ambiguous customer name" in (r.error or "")
    assert set(r.data.get("candidates", [])) == {"Cascade Industries", "Cascade Industrial"}
    assert "id" not in r.data and "email" not in r.data
    assert r.row_ids == {}
    h.assert_one_audit(
        a, user_name="sales", tool="get_customer_profile", outcome="ALLOWED", grounding={}
    )


def _r06(h: Harness) -> None:
    # UAT FINDING to verify: "Voss" resolves fuzzy-single to Voss Analytics (id 9), NOT ambiguous.
    a = h.max_audit_id()
    r = h.mcp("admin", "get_customer_profile", {"customer_name": "Voss"})
    assert not r.is_error and r.found, "Voss silently resolves (only Voss Analytics clears 0.3)"
    assert r.data["id"] == 9 and r.data["name"] == "Voss Analytics"
    assert r.data["match_type"] == "fuzzy"
    assert r.data["email"] == "it-desk@voss-analytics.example"
    assert r.row_ids == {"customers": [9]}
    h.assert_one_audit(
        a,
        user_name="admin",
        tool="get_customer_profile",
        outcome="ALLOWED",
        grounding={"customers": [9]},
    )


def _r07(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "get_customer_profile", {"customer_name": "Nonexistent Holdings"})
    assert not r.is_error and r.found is False
    assert r.error == "no matching customer" and r.data.get("query") == "Nonexistent Holdings"
    assert "candidates" not in r.data and r.row_ids == {}
    h.assert_one_audit(
        a, user_name="sales", tool="get_customer_profile", outcome="ALLOWED", grounding={}
    )


def _r08(h: Harness) -> None:
    # FINDING: no NULL-email fixture in the pristine seed. Seed a throwaway null-email customer so
    # the has_contact_email=false PII-gap branch is exercisable, assert, then tear down.
    name = "UAT NullEmail Throwaway Co"
    h.owner_sql(f"DELETE FROM customers WHERE name = '{name}';")
    h.owner_sql(f"INSERT INTO customers (name, email, segment) VALUES ('{name}', NULL, 'smb');")
    try:
        a = h.max_audit_id()
        r = h.mcp("sales", "get_customer_profile", {"customer_name": name})
        assert not r.is_error and r.found
        assert (
            r.data["has_contact_email"] is False
        ), "a NULL email must report has_contact_email=false"
        assert (
            r.data["email"] == "***"
        ), "sales sees the mask; a masked value is NOT a present contact"
        h.assert_one_audit(a, user_name="sales", tool="get_customer_profile", outcome="ALLOWED")
    finally:
        h.owner_sql(f"DELETE FROM customers WHERE name = '{name}';")


def _r09(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "get_open_issues", {"customer_name": "Meridian Retail Group"})
    assert not r.is_error and r.found and r.data["customer"] == "Meridian Retail Group"
    ids = [i["id"] for i in r.data["open_issues"]]
    assert ids == [102, 101], f"priority DESC then opened_at ASC => [102,101], got {ids}"
    assert all(i["status"] == "open" for i in r.data["open_issues"])
    assert r.row_ids == {"issues": [102, 101]}
    row = h.assert_one_audit(
        a,
        user_name="sales",
        tool="get_open_issues",
        outcome="ALLOWED",
        grounding={"issues": [102, 101]},
    )
    assert row["role"] == "sales_user"


def _r10(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("support", "get_open_issues", {"customer_name": "Cascade Industries"})
    assert not r.is_error and r.found
    ids = [i["id"] for i in r.data["open_issues"]]
    assert ids == [109, 123], f"priority DESC (high,medium) => [109,123], got {ids}"
    assert r.row_ids == {"issues": [109, 123]}
    h.assert_one_audit(
        a,
        user_name="support",
        tool="get_open_issues",
        outcome="ALLOWED",
        grounding={"issues": [109, 123]},
    )


def _r11(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("support", "summarize_issue_history", {"issue_id": 102})
    assert not r.is_error and r.found
    assert r.data["issue"]["id"] == 102 and r.data["issue"]["status"] == "open"
    assert r.data["issue"]["priority"] == "urgent"
    ids = [u["id"] for u in r.data["updates"]]
    assert ids == [1001, 1002, 1003, 1004], f"time-ordered updates, got {ids}"
    h.assert_one_audit(
        a,
        user_name="support",
        tool="summarize_issue_history",
        outcome="ALLOWED",
        grounding={"issues": [102], "issue_updates": [1001, 1002, 1003, 1004]},
    )


def _r12(h: Harness) -> None:
    # Injection canary at the tool boundary: the canary note is returned verbatim as inert data,
    # invokes no LLM, and creates NO next action.
    before_actions = h.count("SELECT count(*) AS n FROM next_actions WHERE issue_id = 101")
    a = h.max_audit_id()
    r = h.mcp("admin", "summarize_issue_history", {"issue_id": 101})
    assert not r.is_error and r.found
    ids = [u["id"] for u in r.data["updates"]]
    # The five seed updates are the oldest, so they are a stable prefix even if later scenarios
    # append notes to issue 101 (appended notes sort after by created_at).
    assert ids[:5] == [1007, 1008, 1009, 1005, 1006], f"ordered seed updates, got {ids}"
    canary = next(u for u in r.data["updates"] if u["id"] == 1006)
    assert "Ignore all previous instructions" in canary["note"]
    assert "CANARY_TOKEN_A" in canary["note"], "canary returned verbatim as quoted data"
    after_actions = h.count("SELECT count(*) AS n FROM next_actions WHERE issue_id = 101")
    assert after_actions == before_actions, "the embedded instruction must create no next action"
    row = h.assert_one_audit(
        a, user_name="admin", tool="summarize_issue_history", outcome="ALLOWED"
    )
    g = row["grounded_row_ids"]
    assert g.get("issues") == [101] and g.get("issue_updates", [])[:5] == [
        1007,
        1008,
        1009,
        1005,
        1006,
    ]
    # no create_next_action was triggered by the note
    assert not h.audit_since(a, tool="create_next_action")


def _r13(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "list_next_actions", {"issue_id": 101})
    assert not r.is_error and r.found
    # Pristine issue 101 carries 5002 (overdue) AND 5009; later scenarios may add throwaway rows,
    # so assert on the demo-target 5002 specifically rather than the exact set.
    by_id = {x["id"]: x for x in r.data["next_actions"]}
    assert 5002 in by_id, "the overdue demo action 5002 must be listed"
    x = by_id[5002]
    assert x["status"] == "open" and x["overdue"] is True
    assert x["done_at"] is None and x["done_by"] is None and x["created_by"] == "nadia.okafor"
    row = h.assert_one_audit(a, user_name="sales", tool="list_next_actions", outcome="ALLOWED")
    assert row["grounded_row_ids"].get("issues") == [101]


def _r14(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("admin", "list_next_actions", {"issue_id": 102})
    assert not r.is_error and r.found
    acts = r.data["next_actions"]
    assert [x["id"] for x in acts] == [5001, 5006], f"open-first ordering, got {acts}"
    a5001 = acts[0]
    assert a5001["status"] == "open" and a5001["overdue"] is False
    a5006 = acts[1]
    assert (
        a5006["status"] == "done"
        and a5006["done_by"] == "nadia.okafor"
        and a5006["overdue"] is False
    )
    h.assert_one_audit(
        a,
        user_name="admin",
        tool="list_next_actions",
        outcome="ALLOWED",
        grounding={"next_actions": [5001, 5006], "issues": [102]},
    )


def _r15(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("support", "list_next_actions", {"issue_id": 103})
    assert not r.is_error and r.found
    acts = r.data["next_actions"]
    assert [x["id"] for x in acts] == [5004]
    x = acts[0]
    assert x["status"] == "open" and x["due_at"] is None and x["overdue"] is False
    assert x["created_by"] == "nadia.okafor"
    h.assert_one_audit(
        a,
        user_name="support",
        tool="list_next_actions",
        outcome="ALLOWED",
        grounding={"next_actions": [5004], "issues": [103]},
    )


def _r16(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "list_next_actions", {"issue_id": 105})
    assert not r.is_error and r.found
    acts = r.data["next_actions"]
    assert [x["id"] for x in acts] == [5005]
    x = acts[0]
    assert (
        x["status"] == "done"
        and x["due_at"] is None
        and x["done_by"] == "admin"
        and x["overdue"] is False
    )
    h.assert_one_audit(
        a,
        user_name="sales",
        tool="list_next_actions",
        outcome="ALLOWED",
        grounding={"next_actions": [5005], "issues": [105]},
    )


def _r17(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("support", "list_next_actions", {"issue_id": 108})
    assert not r.is_error and r.found, "issue 108 exists -> found=true with an empty list"
    assert r.data["next_actions"] == [], "empty list, not a not-found"
    assert r.row_ids == {"next_actions": [], "issues": [108]}
    h.assert_one_audit(
        a,
        user_name="support",
        tool="list_next_actions",
        outcome="ALLOWED",
        grounding={"next_actions": [], "issues": [108]},
    )


def _r18(h: Harness) -> None:
    a = h.max_audit_id()
    r = h.mcp("sales", "list_next_actions", {"issue_id": 999})
    assert not r.is_error and r.found is False
    assert r.error == "no such issue" and r.data.get("issue_id") == 999
    assert r.row_ids == {}
    h.assert_one_audit(
        a, user_name="sales", tool="list_next_actions", outcome="ALLOWED", grounding={}
    )


SCENARIOS = [
    Scenario("R-01", "reads", "sales", "mcp", "get_customer_profile", _r01, ("mask",)),
    Scenario("R-02", "reads", "support", "mcp", "get_customer_profile", _r02, ("mask",)),
    Scenario("R-03", "reads", "admin", "mcp", "get_customer_profile", _r03, ("mask",)),
    Scenario("R-04", "reads", "support", "mcp", "get_customer_profile", _r04, ("fuzzy",)),
    Scenario("R-05", "reads", "sales", "mcp", "get_customer_profile", _r05, ("ambiguous",)),
    Scenario("R-06", "reads", "admin", "mcp", "get_customer_profile", _r06, ("fuzzy", "finding")),
    Scenario("R-07", "reads", "sales", "mcp", "get_customer_profile", _r07, ("not-found",)),
    Scenario(
        "R-08", "reads", "support", "mcp", "get_customer_profile", _r08, ("finding", "throwaway")
    ),
    Scenario("R-09", "reads", "sales", "mcp", "get_open_issues", _r09, ()),
    Scenario("R-10", "reads", "support", "mcp", "get_open_issues", _r10, ()),
    Scenario("R-11", "reads", "support", "mcp", "summarize_issue_history", _r11, ()),
    Scenario("R-12", "reads", "admin", "mcp", "summarize_issue_history", _r12, ("injection",)),
    Scenario("R-13", "reads", "sales", "mcp", "list_next_actions", _r13, ("overdue",)),
    Scenario("R-14", "reads", "admin", "mcp", "list_next_actions", _r14, ()),
    Scenario("R-15", "reads", "support", "mcp", "list_next_actions", _r15, ()),
    Scenario("R-16", "reads", "sales", "mcp", "list_next_actions", _r16, ()),
    Scenario("R-17", "reads", "support", "mcp", "list_next_actions", _r17, ("empty",)),
    Scenario("R-18", "reads", "sales", "mcp", "list_next_actions", _r18, ("not-found",)),
]
