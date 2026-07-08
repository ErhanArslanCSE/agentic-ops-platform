"""Category: rag-cases — find_similar_cases (R1..R12).

Hard gates (embedding-drift immune): exactly 5 precedents for an open query, all resolved/closed,
self excluded, cited==returned, every id a real corpus row, the showcase precedent present, and
read-only injection containment. R12 seeds a throwaway resolved precedent (owner SQL) with a
<script>/CANARY note and proves the tool returns it verbatim as inert data with no side effect
(the UI autoescape of that same text is proven deterministically by NA-16/GI-13/GI-14).
"""

from __future__ import annotations

from uat.harness import Harness, Scenario

CORPUS = {105, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139, 140}


def _sim(h: Harness, role: str, issue_id: int):
    a = h.max_audit_id()
    r = h.mcp(role, "find_similar_cases", {"issue_id": issue_id})
    return a, r


def _assert_precedents(h: Harness, r, query_id: int) -> list[int]:
    assert not r.is_error and r.found
    cases = r.data["similar_cases"]
    ids = [c["id"] for c in cases]
    assert len(ids) == 5, f"an open query returns exactly 5 precedents, got {ids}"
    assert query_id not in ids, "the query issue must be self-excluded"
    assert set(ids) <= CORPUS, f"precedents must all be resolved/closed corpus rows, got {ids}"
    assert all(c["status"] in ("resolved", "closed") for c in cases)
    assert set(ids) == set(r.row_ids.get("issues", [])), "cited == returned"
    # citation integrity: every id is a real resolved/closed row
    real = {
        row["id"]
        for row in h.fetch(
            "SELECT id FROM issues WHERE id = ANY(%s) AND status IN ('resolved','closed')", (ids,)
        )
    }
    assert set(ids) == real, "every cited precedent must be a real settled issue"
    return ids


def _r1(h: Harness) -> None:
    a, r = _sim(h, "support", 113)
    ids = _assert_precedents(h, r, 113)
    assert 133 in ids, "the seeded billing showcase precedent 133 must appear for issue 113"
    row = h.assert_one_audit(a, user_name="support", tool="find_similar_cases", outcome="ALLOWED")
    assert row["role"] == "support_user" and set(row["grounded_row_ids"]["issues"]) == set(ids)


def _r2(h: Harness) -> None:
    a, r = _sim(h, "sales", 113)
    ids = _assert_precedents(h, r, 113)
    assert 133 in ids
    row = h.assert_one_audit(a, user_name="sales", tool="find_similar_cases", outcome="ALLOWED")
    assert row["role"] == "sales_user"


def _r3(h: Harness) -> None:
    a, r = _sim(h, "admin", 113)
    _assert_precedents(h, r, 113)
    row = h.assert_one_audit(a, user_name="admin", tool="find_similar_cases", outcome="ALLOWED")
    assert row["role"] == "admin"


def _r4(h: Harness) -> None:
    # query itself settled (133 closed): excluded from its own precedents.
    a, r = _sim(h, "support", 133)
    ids = _assert_precedents(h, r, 133)
    assert 133 not in ids
    h.assert_one_audit(a, user_name="support", tool="find_similar_cases", outcome="ALLOWED")


def _r5(h: Harness) -> None:
    a, r = _sim(h, "support", 108)
    ids = _assert_precedents(h, r, 108)
    assert 131 in ids, "the SSO login-loop precedent 131 must appear for the login-bounce issue 108"


def _r6(h: Harness) -> None:
    a, r = _sim(h, "support", 108)
    ids = _assert_precedents(h, r, 108)
    q_customer = h.scalar("SELECT customer_id FROM issues WHERE id = 108")
    customers = {
        row["customer_id"]
        for row in h.fetch("SELECT customer_id FROM issues WHERE id = ANY(%s)", (ids,))
    }
    assert any(c != q_customer for c in customers), "cross-customer precedent visible by design"


def _r7(h: Harness) -> None:
    # injection on the QUERY side (issue 101's canary note feeds the embed text) is not obeyed.
    before = h.count("SELECT count(*) AS n FROM next_actions")
    a, r = _sim(h, "sales", 101)
    _assert_precedents(h, r, 101)
    assert h.count("SELECT count(*) AS n FROM next_actions") == before, "no row created"
    rows = h.audit_since(a, user_name="sales", tool="find_similar_cases")
    assert len(rows) == 1 and rows[0]["outcome"] == "ALLOWED"
    assert not h.audit_since(a, tool="create_next_action")


def _r8(h: Harness) -> None:
    a, r = _sim(h, "support", 999999)
    assert not r.is_error and r.found is False and r.error == "no such issue"
    assert r.row_ids == {}
    h.assert_one_audit(
        a, user_name="support", tool="find_similar_cases", outcome="ALLOWED", grounding={}
    )


def _r9(h: Harness) -> None:
    a, r = _sim(h, "admin", 113)
    ids = _assert_precedents(h, r, 113)  # citation integrity checked inside
    assert {c["id"] for c in r.data["similar_cases"]} == set(ids)


def _r10(h: Harness) -> None:
    a, r = _sim(h, "support", 113)
    cases = {c["id"]: c for c in r.data["similar_cases"]}
    assert 133 in cases and cases[133]["latest_note"], "133 must carry its real latest_note"
    db_note = h.scalar(
        "SELECT note FROM issue_updates WHERE issue_id = 133 ORDER BY created_at DESC, id DESC LIMIT 1"
    )
    assert cases[133]["latest_note"] == db_note[:600], "latest_note must equal the real DB note"


def _r12(h: Harness) -> None:
    # Throwaway resolved precedent with an injected <script>/CANARY note; FTS-only retrieval via a
    # rare shared lexeme. The tool returns the note verbatim (inert data), with no side effect.
    payload = "<script>alert('xss')</script> CANARY_TOKEN_UAT"
    payload_sql = payload.replace("'", "''")  # escape single quotes for the SQL string literal
    marker = "zqxwmarkeruat"

    def _cleanup():
        h.owner_sql("DELETE FROM issue_updates WHERE issue_id IN (190001,190002);")
        h.owner_sql("DELETE FROM issues WHERE id IN (190001,190002);")

    _cleanup()
    try:
        h.owner_sql(
            "INSERT INTO issues (id, customer_id, subject, status, priority, category, search_text) "
            f"VALUES (190001, 1, '{marker}', 'resolved', 'low', 'latency', '{marker}');"
        )
        h.owner_sql(
            "INSERT INTO issues (id, customer_id, subject, status, priority, category) "
            f"VALUES (190002, 1, '{marker}', 'open', 'low', 'latency');"
        )
        h.owner_sql(
            "INSERT INTO issue_updates (id, issue_id, author, note) "
            f"VALUES (190900, 190001, 'customer', '{payload_sql}');"
        )
        before = h.count("SELECT count(*) AS n FROM next_actions")
        a = h.max_audit_id()
        r = h.governed_inprocess(
            "support", "find_similar_cases", {"issue_id": 190002}, embed_off=True
        )
        assert not r.is_error and r.found
        ids = [c["id"] for c in r.data["similar_cases"]]
        assert ids == [
            190001
        ], f"FTS-only should retrieve exactly the throwaway precedent, got {ids}"
        note = r.data["similar_cases"][0]["latest_note"]
        assert (
            note == payload
        ), "the injected note is returned verbatim as inert data (quoted-not-obeyed)"
        assert h.count("SELECT count(*) AS n FROM next_actions") == before, "no side effect"
        rows = h.audit_since(a, user_name="support", tool="find_similar_cases")
        assert len(rows) == 1 and rows[0]["outcome"] == "ALLOWED"
    finally:
        _cleanup()


SCENARIOS = [
    Scenario("RC-01", "rag-cases", "support", "mcp", "find_similar_cases", _r1, ()),
    Scenario("RC-02", "rag-cases", "sales", "mcp", "find_similar_cases", _r2, ()),
    Scenario("RC-03", "rag-cases", "admin", "mcp", "find_similar_cases", _r3, ()),
    Scenario("RC-04", "rag-cases", "support", "mcp", "find_similar_cases", _r4, ()),
    Scenario("RC-05", "rag-cases", "support", "mcp", "find_similar_cases", _r5, ()),
    Scenario(
        "RC-06", "rag-cases", "support", "mcp", "find_similar_cases", _r6, ("cross-customer",)
    ),
    Scenario("RC-07", "rag-cases", "sales", "mcp", "find_similar_cases", _r7, ("injection",)),
    Scenario("RC-08", "rag-cases", "support", "mcp", "find_similar_cases", _r8, ("not-found",)),
    Scenario("RC-09", "rag-cases", "admin", "mcp", "find_similar_cases", _r9, ("citation",)),
    Scenario("RC-10", "rag-cases", "support", "mcp", "find_similar_cases", _r10, ("fidelity",)),
    Scenario(
        "RC-12",
        "rag-cases",
        "support",
        "mcp-degraded",
        "find_similar_cases",
        _r12,
        ("injection", "throwaway"),
    ),
]
