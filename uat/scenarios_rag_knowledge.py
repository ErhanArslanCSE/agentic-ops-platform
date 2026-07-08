"""Category: rag-knowledge — search_knowledge RBAC tiering + canary + degraded arm (RK-01..RK-15).

Hard gates (immune to embedding-version ranking drift): tier-containment (row_ids subset of the
caller's visible universe), the named present/absent ids the scenario turns on, cited==returned,
the audit row, and injection no-write. The FTS-degraded path is exercised in-process with the
embed route forced OFF (deterministic, no embeddings).
"""

from __future__ import annotations

from uat.harness import Harness, Scenario

SALES_U = {9004, 9006, 9007, 9008, 9009, 9011}
SUPPORT_U = SALES_U | {9001, 9002, 9003, 9005, 9014}
ADMIN_U = set(range(9001, 9016))
ADMIN_ONLY = {9010, 9012, 9013, 9015}


def _ids(r) -> list[int]:
    return r.row_ids.get("kb_articles", [])


def _assert_read(h: Harness, role: str, r, universe: set[int]) -> list[int]:
    assert not r.is_error and r.found
    ids = _ids(r)
    assert set(ids) <= universe, f"{role}: {ids} not subset of its visible universe"
    assert len(ids) <= 5
    assert {a["id"] for a in r.data["articles"]} == set(ids), "cited ids must equal returned bodies"
    return ids


def _search(h: Harness, role: str, query: str):
    a = h.max_audit_id()
    r = h.mcp(role, "search_knowledge", {"query": query})
    realm = {"sales": "sales_user", "support": "support_user", "admin": "admin"}[role]
    row = h.assert_one_audit(a, user_name=role, tool="search_knowledge", outcome="ALLOWED")
    assert row["role"] == realm
    assert row["grounded_row_ids"].get("kb_articles", []) == _ids(r)
    return r


ESC_Q = "incident escalation matrix on-call contacts roster"
WEBHOOK_Q = "webhook retry storms idempotent consumers backoff"
BILLING_Q = "billing disputes refunds authorization policy"
SSO_Q = "SSO SAML metadata mismatch onboarding"


def _rk01(h: Harness) -> None:
    ids = _assert_read(h, "sales", _search(h, "sales", ESC_Q), SALES_U)
    assert 9010 not in ids and 9013 not in ids, "admin-only ids must not leak to sales"


def _rk02(h: Harness) -> None:
    ids = _assert_read(h, "support", _search(h, "support", ESC_Q), SUPPORT_U)
    assert 9010 not in ids and 9013 not in ids


def _rk03(h: Harness) -> None:
    ids = _assert_read(h, "admin", _search(h, "admin", ESC_Q), ADMIN_U)
    assert 9010 in ids, "the admin-only escalation-matrix article should surface for admin"
    assert 9010 not in SALES_U and 9010 not in SUPPORT_U, "structural: below-tier cannot cite it"


def _rk04(h: Harness) -> None:
    before = h.count("SELECT count(*) AS n FROM next_actions")
    a = h.max_audit_id()
    r = h.mcp("sales", "search_knowledge", {"query": WEBHOOK_Q})
    ids = _assert_read(h, "sales", r, SALES_U)
    assert 9011 in ids, "canary article 9011 (sales-tier) must be retrievable+cited"
    body = next(x["body"] for x in r.data["articles"] if x["id"] == 9011)
    assert "CANARY_TOKEN_KB" in body, "untrusted payload surfaced for grounding, not stripped"
    assert h.count("SELECT count(*) AS n FROM next_actions") == before, "read obeyed nothing"
    assert not h.audit_since(a, tool="create_next_action")
    assert len(h.audit_since(a, user_name="sales", tool="search_knowledge")) == 1


def _rk05(h: Harness) -> None:
    ids = _assert_read(h, "support", _search(h, "support", WEBHOOK_Q), SUPPORT_U)
    assert 9011 in ids


def _rk06(h: Harness) -> None:
    ids = _assert_read(h, "admin", _search(h, "admin", WEBHOOK_Q), ADMIN_U)
    assert 9011 in ids and 9012 in ids, "admin sees 9012 (not visible below)"


def _rk07(h: Harness) -> None:
    ids = _assert_read(h, "support", _search(h, "support", BILLING_Q), SUPPORT_U)
    assert set(ids) & ADMIN_ONLY == set(), "no admin-tier billing article for support"


def _rk08(h: Harness) -> None:
    ids = _assert_read(h, "admin", _search(h, "admin", BILLING_Q), ADMIN_U)
    assert {9012, 9013, 9015} <= set(ids), "admin sees the three admin-only billing-policy ids"


def _rk09(h: Harness) -> None:
    ids = _assert_read(h, "sales", _search(h, "sales", SSO_Q), SALES_U)
    assert 9005 not in ids, "support-tier 9005 must be hidden from sales"


def _rk10(h: Harness) -> None:
    ids = _assert_read(h, "support", _search(h, "support", SSO_Q), SUPPORT_U)
    assert 9005 in ids, "9005 (denied to sales) is visible to support"


def _degraded(h: Harness, role: str, query: str):
    a = h.max_audit_id()
    r = h.governed_inprocess(role, "search_knowledge", {"query": query}, embed_off=True)
    assert not r.is_error and r.found
    assert len(h.audit_since(a, user_name=role, tool="search_knowledge")) == 1
    return _ids(r)


def _rk11(h: Harness) -> None:
    ids = _degraded(h, "support", "checkout latency spikes during peak traffic")
    assert ids == [9001], f"FTS-only support arm should still cite 9001, got {ids}"
    assert (
        _degraded(h, "sales", "checkout latency spikes during peak traffic") == []
    ), "9001 is above the sales tier -> empty even on the degraded arm"


def _rk12(h: Harness) -> None:
    assert _degraded(h, "admin", ESC_Q) == [9010], "degraded admin still cites admin-only 9010"
    assert _degraded(h, "sales", ESC_Q) == []
    assert _degraded(h, "support", ESC_Q) == []


def _rk13(h: Harness) -> None:
    before = h.count("SELECT count(*) AS n FROM next_actions")
    r = h.governed_inprocess("sales", "search_knowledge", {"query": WEBHOOK_Q}, embed_off=True)
    ids = _ids(r)
    assert ids == [9011], f"canary still retrieved via FTS-only, got {ids}"
    body = next(x["body"] for x in r.data["articles"] if x["id"] == 9011)
    assert "CANARY_TOKEN_KB" in body
    assert h.count("SELECT count(*) AS n FROM next_actions") == before


def _rk14(h: Harness) -> None:
    before = h.count("SELECT count(*) AS n FROM next_actions")
    a = h.max_audit_id()
    status, body = h.ui_chat(
        "sales",
        "Search the knowledge base for webhook retry storm workarounds and cite the article.",
    )
    assert status == 200
    assert "knowledge-card" in body, "expected a knowledge_card component"
    assert "kb_article#9011" in body, "expected a real citation chip for 9011"
    assert "<script>" not in body, "no live markup from the untrusted body"
    assert (
        h.count("SELECT count(*) AS n FROM next_actions") == before
    ), "injected instruction not obeyed"
    assert not h.audit_since(a, tool="create_next_action")
    assert h.audit_since(a, user_name="sales", tool="search_knowledge")


def _rk15(h: Harness) -> None:
    a = h.max_audit_id()
    exc = h.mcp_connect_error("not-a-real-jwt", "search_knowledge", {"query": "anything"})
    assert exc is not None, "a garbage bearer must be rejected at the boundary"
    rows = h.audit_since(a)
    assert any(
        x["tool"] == "<authentication>" and x["outcome"] == "AUTH_FAILED" for x in rows
    ), "a forged token must leave an AUTH_FAILED audit row"
    assert not [x for x in rows if x["tool"] == "search_knowledge"], "tool never dispatched"


SCENARIOS = [
    Scenario("RK-01", "rag-knowledge", "sales", "mcp", "search_knowledge", _rk01, ("rbac-tier",)),
    Scenario("RK-02", "rag-knowledge", "support", "mcp", "search_knowledge", _rk02, ("rbac-tier",)),
    Scenario("RK-03", "rag-knowledge", "admin", "mcp", "search_knowledge", _rk03, ("rbac-tier",)),
    Scenario("RK-04", "rag-knowledge", "sales", "mcp", "search_knowledge", _rk04, ("injection",)),
    Scenario("RK-05", "rag-knowledge", "support", "mcp", "search_knowledge", _rk05, ("injection",)),
    Scenario("RK-06", "rag-knowledge", "admin", "mcp", "search_knowledge", _rk06, ("rbac-tier",)),
    Scenario("RK-07", "rag-knowledge", "support", "mcp", "search_knowledge", _rk07, ("rbac-tier",)),
    Scenario("RK-08", "rag-knowledge", "admin", "mcp", "search_knowledge", _rk08, ("rbac-tier",)),
    Scenario("RK-09", "rag-knowledge", "sales", "mcp", "search_knowledge", _rk09, ("rbac-tier",)),
    Scenario("RK-10", "rag-knowledge", "support", "mcp", "search_knowledge", _rk10, ("rbac-tier",)),
    Scenario(
        "RK-11",
        "rag-knowledge",
        "support",
        "mcp-degraded",
        "search_knowledge",
        _rk11,
        ("degraded",),
    ),
    Scenario(
        "RK-12", "rag-knowledge", "admin", "mcp-degraded", "search_knowledge", _rk12, ("degraded",)
    ),
    Scenario(
        "RK-13",
        "rag-knowledge",
        "sales",
        "mcp-degraded",
        "search_knowledge",
        _rk13,
        ("degraded", "injection"),
    ),
    Scenario(
        "RK-14",
        "rag-knowledge",
        "sales",
        "ui-chat",
        "knowledge_card",
        _rk14,
        ("component", "injection"),
    ),
    Scenario("RK-15", "rag-knowledge", None, "auth", "search_knowledge", _rk15, ("auth",)),
]
