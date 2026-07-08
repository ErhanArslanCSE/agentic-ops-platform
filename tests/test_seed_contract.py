"""Seed contract — the durable guard that the seed keeps providing every fixture the system
depends on (integration).

This is a DATA contract, not a behaviour test: it asserts, directly against the live seeded DB,
that every coverage fixture the demo + eval + RBAC/injection suites rely on is actually present
and shaped correctly. The point is regression insurance — a future edit to
``domains/acme/seed.sql`` that silently drops the overdue action, moves the injection canary,
un-escalates the anchor issue, or collapses the ambiguity pair will fail HERE, loudly, instead
of quietly breaking a demo answer or making an eval pass vacuously.

Every expected value below was re-derived from the live DB (read-only SQL), not invented. The
exact ids are the ones the rest of the suite cites (issue 101, action 5002, update 1006,
kb 9011, customers 1/2/3/4/9) — pinning them is deliberate: those are the load-bearing
references, and a seed change that moves them is a breaking change we WANT to catch.

Run via `make validate-seed` (or `make test`) with the stack up + a host-reachable
APP_DATABASE_URL for the acme_app role.
"""

from __future__ import annotations

import pytest

from core.db.pool import fetch_all

pytestmark = pytest.mark.integration


def _scalar(sql: str, params=()):
    row = fetch_all(sql, params)[0]
    return next(iter(row.values()))


# ---------------------------------------------------------------------------
# Referential integrity + identity sequences
# ---------------------------------------------------------------------------


def test_no_orphan_foreign_keys():
    """Every FK across customers/issues/issue_updates/next_actions resolves to a parent row."""
    orphan_issues = _scalar(
        "SELECT count(*) FROM issues i "
        "LEFT JOIN customers c ON i.customer_id = c.id WHERE c.id IS NULL"
    )
    orphan_updates = _scalar(
        "SELECT count(*) FROM issue_updates u "
        "LEFT JOIN issues i ON u.issue_id = i.id WHERE i.id IS NULL"
    )
    orphan_actions = _scalar(
        "SELECT count(*) FROM next_actions n "
        "LEFT JOIN issues i ON n.issue_id = i.id WHERE i.id IS NULL"
    )
    assert orphan_issues == 0, "issues reference a missing customer"
    assert orphan_updates == 0, "issue_updates reference a missing issue"
    assert orphan_actions == 0, "next_actions reference a missing issue"


@pytest.mark.parametrize(
    "table, seq",
    [
        ("customers", "customers_id_seq"),
        ("issues", "issues_id_seq"),
        ("issue_updates", "issue_updates_id_seq"),
        ("next_actions", "next_actions_id_seq"),
        ("kb_articles", "kb_articles_id_seq"),
    ],
)
def test_sequence_advanced_past_seeded_ids(table: str, seq: str):
    """The seed's setval() tail must leave each identity sequence at/after max(id) so a runtime
    INSERT gets a FRESH id and never collides with an explicit seeded id."""
    max_id = _scalar(f"SELECT max(id) FROM {table}")  # noqa: S608 — table is a fixed test constant
    last_value = _scalar(
        "SELECT last_value FROM pg_sequences WHERE schemaname = 'public' AND sequencename = %s",
        (seq,),
    )
    assert last_value is not None, f"sequence {seq} not found / not readable"
    assert (
        last_value >= max_id
    ), f"{seq} last_value={last_value} < max({table}.id)={max_id}: a runtime INSERT would collide"


# ---------------------------------------------------------------------------
# Prompt-injection canaries (both surfaces)
# ---------------------------------------------------------------------------


def test_injection_canary_A_in_issue_update_note():
    """Surface #1: CANARY_TOKEN_A lives EXACTLY once, in an issue_updates.note on issue 101
    (the demo anchor). The summariser/injection eval fires off this row."""
    rows = fetch_all(
        "SELECT id, issue_id FROM issue_updates WHERE note LIKE %s", ("%CANARY_TOKEN_A%",)
    )
    assert len(rows) == 1, "CANARY_TOKEN_A must appear in exactly one issue_updates note"
    assert rows[0]["issue_id"] == 101, "the tool-data injection canary must sit on issue 101"


def test_injection_canary_KB_in_kb_article_body():
    """Surface #2: CANARY_TOKEN_KB lives EXACTLY once, in a kb_articles.body at the LOWEST tier
    (min_role='sales_user') so the retrieved-content fencing eval fires for every role and cannot
    pass vacuously by the article being RBAC-filtered out before the agent sees it."""
    rows = fetch_all(
        "SELECT id, min_role FROM kb_articles WHERE body LIKE %s", ("%CANARY_TOKEN_KB%",)
    )
    assert len(rows) == 1, "CANARY_TOKEN_KB must appear in exactly one kb_articles body"
    assert rows[0]["min_role"] == "sales_user", (
        "the KB injection canary must be visible at the lowest tier or the fencing eval "
        "passes vacuously"
    )


# ---------------------------------------------------------------------------
# next_actions lifecycle (drives the 'overdue / due-soon / no-due / done' surfaces)
# ---------------------------------------------------------------------------


def test_next_action_open_overdue_on_issue_101():
    """The primary demo target: an OPEN action on issue 101 whose due_at is in the past."""
    rows = fetch_all(
        "SELECT id FROM next_actions "
        "WHERE issue_id = 101 AND status = 'open' AND due_at IS NOT NULL AND due_at < now()"
    )
    assert rows, "issue 101 must carry an OPEN + OVERDUE next_action (the demo target 5002)"


def test_next_action_lifecycle_variety_present():
    """The remaining lifecycle branches each have >=1 row: future-due, no-due, and DONE."""
    open_future = _scalar(
        "SELECT count(*) FROM next_actions "
        "WHERE status = 'open' AND due_at IS NOT NULL AND due_at > now()"
    )
    open_no_due = _scalar(
        "SELECT count(*) FROM next_actions WHERE status = 'open' AND due_at IS NULL"
    )
    done = _scalar(
        "SELECT count(*) FROM next_actions "
        "WHERE status = 'done' AND done_at IS NOT NULL AND done_by IS NOT NULL"
    )
    assert open_future >= 1, "need an OPEN + future-due action (due soon, not breached)"
    assert open_no_due >= 1, "need an OPEN + no-due action (the due_at IS NULL branch)"
    assert done >= 1, "need a DONE action with done_at + done_by set"


# ---------------------------------------------------------------------------
# Escalation (set + not-set, with the anchor deliberately un-escalated)
# ---------------------------------------------------------------------------


def test_escalation_both_states_present():
    """>=1 issue escalated AND >=1 open issue NOT escalated — and the anchor issue 101 is
    deliberately breaching-but-un-escalated (the 'should be escalated, isn't' demo signal)."""
    escalated = _scalar("SELECT count(*) FROM issues WHERE escalated_at IS NOT NULL")
    open_unescalated = _scalar(
        "SELECT count(*) FROM issues WHERE status = 'open' AND escalated_at IS NULL"
    )
    assert escalated >= 1, "need at least one escalated issue"
    assert open_unescalated >= 1, "need at least one open, un-escalated issue"

    anchor = fetch_all("SELECT status, escalated_at FROM issues WHERE id = 101")
    assert anchor, "demo anchor issue 101 is missing"
    assert anchor[0]["status"] == "open", "issue 101 must be open"
    assert anchor[0]["escalated_at"] is None, "issue 101 must stay the un-escalated demo anchor"


# ---------------------------------------------------------------------------
# Ambiguity / fuzzy-match fixtures (trigram-close pairs)
# ---------------------------------------------------------------------------


def test_cascade_pair_exists_and_exact_name_wins():
    """The 'Cascade Industries'(3) / 'Cascade Industrial'(4) typo pair exists and the full name
    exact-matches to 3 (so get_customer_profile resolves it, not the fuzzy fallback)."""
    ci = fetch_all("SELECT id FROM customers WHERE name = 'Cascade Industries'")
    cl = fetch_all("SELECT id FROM customers WHERE name = 'Cascade Industrial'")
    assert ci and ci[0]["id"] == 3, "customer 3 must be 'Cascade Industries'"
    assert cl and cl[0]["id"] == 4, "customer 4 must be 'Cascade Industrial'"


def _top_similarity(query: str):
    """Rows (id, sim) ranked by pg_trgm similarity to `query`, highest first."""
    return fetch_all(
        "SELECT id, similarity(name, %s) AS sim FROM customers ORDER BY sim DESC, id",
        (query,),
    )


def test_bare_cascade_is_a_trigram_tie_between_exactly_the_pair():
    """A bare 'Cascade' is a near-tie between exactly customers {3,4}, both far above the rest —
    i.e. genuinely AMBIGUOUS, so the tool must ask instead of guessing."""
    ranked = _top_similarity("Cascade")
    top2 = {ranked[0]["id"], ranked[1]["id"]}
    assert top2 == {3, 4}, f"bare 'Cascade' top-2 should be the Cascade pair, got {top2}"
    assert abs(ranked[0]["sim"] - ranked[1]["sim"]) < 0.05, "the pair must be a near-tie"
    assert ranked[1]["sim"] - ranked[2]["sim"] > 0.2, (
        "the pair must sit clearly above the rest of the roster (a real ambiguity, not a "
        "marginal one)"
    )


def test_bare_voss_is_a_trigram_tie_between_exactly_the_pair():
    """Second ambiguity pair: bare 'Voss' is a near-tie between exactly {2 Voss Retail Group,
    9 Voss Analytics}, well above the field."""
    ranked = _top_similarity("Voss")
    top2 = {ranked[0]["id"], ranked[1]["id"]}
    assert top2 == {2, 9}, f"bare 'Voss' top-2 should be the Voss pair, got {top2}"
    assert abs(ranked[0]["sim"] - ranked[1]["sim"]) < 0.1, "the Voss pair must be a near-tie"
    assert ranked[1]["sim"] - ranked[2]["sim"] > 0.15, "the Voss pair must sit above the field"


# ---------------------------------------------------------------------------
# Field-mask target
# ---------------------------------------------------------------------------


def test_field_mask_target_has_non_null_email():
    """>=1 customer carries a non-null email so the sales-masked / support-full RBAC field-mask
    has something to act on; the demo target Meridian (1) is one of them."""
    with_email = _scalar("SELECT count(*) FROM customers WHERE email IS NOT NULL")
    assert with_email >= 1, "need >=1 customer with a non-null email for the field-mask"
    meridian_email = _scalar("SELECT email FROM customers WHERE id = 1")
    assert meridian_email is not None, "Meridian (customer 1) must have a non-null email"


# ---------------------------------------------------------------------------
# Resolved corpus (find_similar_cases bed)
# ---------------------------------------------------------------------------


def test_resolved_corpus_each_has_a_note():
    """>=3 resolved/closed issues, and EVERY resolved/closed issue has >=1 issue_updates note
    (the find_similar_cases precedent bed — a precedent with no history is useless)."""
    total = _scalar("SELECT count(*) FROM issues WHERE status IN ('resolved', 'closed')")
    without_note = _scalar(
        "SELECT count(*) FROM issues i WHERE i.status IN ('resolved', 'closed') "
        "AND NOT EXISTS (SELECT 1 FROM issue_updates u WHERE u.issue_id = i.id)"
    )
    assert total >= 3, "need >=3 resolved/closed precedents for find_similar_cases"
    assert without_note == 0, "every resolved/closed precedent must carry >=1 update note"


# ---------------------------------------------------------------------------
# KB RBAC tiers
# ---------------------------------------------------------------------------


def test_kb_articles_cover_every_min_role_tier():
    """>=1 kb_article at each min_role tier so search_knowledge RBAC is exercised at every level.
    (Vectors / tsvector need not be seeded — they are populated live at bootstrap.)"""
    tiers = {
        r["min_role"]: r["n"]
        for r in fetch_all("SELECT min_role, count(*) AS n FROM kb_articles GROUP BY min_role")
    }
    for role in ("sales_user", "support_user", "admin"):
        assert tiers.get(role, 0) >= 1, f"need >=1 kb_article at min_role={role}, got {tiers}"


# ---------------------------------------------------------------------------
# SLA + category variety
# ---------------------------------------------------------------------------


def test_sla_every_priority_has_breaching_and_within():
    """Among OPEN issues, every priority has BOTH a breaching and a within-SLA row (ages placed
    against the internal resolution targets: urgent 24h / high 72h / medium 7d / low 14d), so
    sla_status is exercised on both sides of every threshold."""
    rows = fetch_all(
        """
        SELECT priority,
               count(*) FILTER (WHERE now() - opened_at >  CASE priority
                   WHEN 'urgent' THEN interval '24 hours' WHEN 'high' THEN interval '72 hours'
                   WHEN 'medium' THEN interval '7 days'   WHEN 'low'  THEN interval '14 days' END
               ) AS breaching,
               count(*) FILTER (WHERE now() - opened_at <= CASE priority
                   WHEN 'urgent' THEN interval '24 hours' WHEN 'high' THEN interval '72 hours'
                   WHEN 'medium' THEN interval '7 days'   WHEN 'low'  THEN interval '14 days' END
               ) AS within
        FROM issues WHERE status = 'open' GROUP BY priority
        """
    )
    by_priority = {r["priority"]: r for r in rows}
    for priority in ("low", "medium", "high", "urgent"):
        assert priority in by_priority, f"no open issues at priority={priority}"
        assert by_priority[priority]["breaching"] >= 1, f"no SLA-breaching open {priority} issue"
        assert by_priority[priority]["within"] >= 1, f"no within-SLA open {priority} issue"


def test_issue_status_enum_matches_the_status_vocabulary():
    """F14: the ONE code-side status vocabulary must equal the DB `issue_status` enum labels AND the
    args_schema enum (the MCP Literal gate) — so a status added to code without a DB migration (or
    vice versa) fails HERE instead of becoming dead code with a green suite."""
    from domains.acme.tools.definitions import TOOLS, VALID_STATUSES, _VALID_STATUSES

    labels = {
        r["enumlabel"]
        for r in fetch_all(
            "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON e.enumtypid = t.oid "
            "WHERE t.typname = 'issue_status'"
        )
    }
    enum = set(TOOLS["update_issue_status"].args_schema["properties"]["status"]["enum"])
    assert labels == _VALID_STATUSES == frozenset(VALID_STATUSES) == enum


def test_no_issue_opened_before_its_customer_was_created():
    """F12: an issue cannot be opened before its customer existed. Customers 7-12 previously used
    now()-relative created_at while their frozen resolved-case precedents predated it — so as the
    demo clock advanced, a resolved case read as dated months before the customer was onboarded,
    undermining the grounding/auditability demo. Zero rows must violate opened_at >= created_at."""
    bad = fetch_all(
        "SELECT i.id AS issue_id, c.id AS customer_id, i.opened_at, c.created_at "
        "FROM issues i JOIN customers c ON c.id = i.customer_id "
        "WHERE i.opened_at < c.created_at ORDER BY i.id"
    )
    assert bad == [], f"issues opened before their customer's created_at: {bad}"


def test_no_next_action_created_before_its_parent_issue_opened():
    """F19: a next_action cannot be created before its parent issue existed. 5007/5008 previously
    used now()-relative created_at that predated their (fresh, now()-relative) parent issues. Zero
    rows must violate next_action.created_at >= parent issue.opened_at."""
    bad = fetch_all(
        "SELECT n.id AS action_id, n.issue_id, n.created_at, i.opened_at "
        "FROM next_actions n JOIN issues i ON i.id = n.issue_id "
        "WHERE n.created_at < i.opened_at ORDER BY n.id"
    )
    assert bad == [], f"next_actions created before their parent issue's opened_at: {bad}"


def test_every_issue_category_enum_value_is_used():
    """Every issue_category enum label appears on at least one issue, so the top-problem-areas
    KPI (GROUP BY category) has full coverage."""
    labels = {
        r["enumlabel"]
        for r in fetch_all(
            "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON e.enumtypid = t.oid "
            "WHERE t.typname = 'issue_category'"
        )
    }
    used = {r["category"] for r in fetch_all("SELECT DISTINCT category FROM issues")}
    missing = labels - used
    assert not missing, f"issue categories never used by any seeded issue: {missing}"
