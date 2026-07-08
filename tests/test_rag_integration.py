"""Governed RAG, proven against the live seeded + embedded DB (integration).

Exercises the two retrieval tools directly (no agent): hybrid dense+FTS retrieval, exact-id
citation, the role-level KB visibility filter (a lower-privilege role gets a STRICT SUBSET and the
hidden ids never leak through row_ids), the resolved-case precedent match, and the retrieval-path
injection canary (the poisoned KB article is retrievable/cited but the read triggers NO write).

Run via `make test` with the stack up + a freshly embedded corpus (`make reset` then `make embed`,
or a plain `docker compose up` which embeds on bootstrap). The tools embed the QUERY via the local
gateway route; these defaults point it at the host-published LiteLLM so the dense arm is exercised
(if the gateway is unreachable the tools degrade to the FTS arm and the id/RBAC assertions below
still hold).
"""

from __future__ import annotations

import os

os.environ.setdefault("LITELLM_BASE_URL", "http://localhost:14000")
os.environ.setdefault("LITELLM_MASTER_KEY", "dev-only-litellm-master-key-change-me")

import psycopg  # noqa: E402
import pytest  # noqa: E402

import domains.acme.tools.definitions as tools  # noqa: E402
from core.auth.context import CallerContext  # noqa: E402
from core.db.pool import fetch_all  # noqa: E402
from domains.acme.tools.definitions import (  # noqa: E402
    add_issue_update,
    find_similar_cases,
    search_knowledge,
)

pytestmark = pytest.mark.integration

# The bootstrap embed step runs as the DB OWNER. This test file needs the owner DSN ONLY to
# save/restore an embedding around the re-embed-trigger test (the app role is SELECT-only on the
# embedding column, by design). Defaults to the committed high host port; override if remapped.
_OWNER_DSN = os.environ.get(
    "OWNER_DATABASE_URL",
    "postgresql://acme:dev-only-postgres-password-change-me@localhost:15432/acme",
)

SALES = CallerContext(user_id="sales", roles=frozenset({"sales_user"}), username="sales")
SUPPORT = CallerContext(user_id="support", roles=frozenset({"support_user"}), username="support")
ADMIN = CallerContext(user_id="admin", roles=frozenset({"admin"}), username="admin")


# ---- search_knowledge: relevance + exact-id citation ----


def test_search_knowledge_cites_relevant_kb_ids():
    r = search_knowledge(SUPPORT, "checkout latency spikes during peak traffic")
    assert r.found
    ids = r.row_ids["kb_articles"]
    assert ids, "a relevant query must return at least one cited kb_article id"
    # 9001 is the 'Checkout Latency at Peak' playbook — the on-topic article for this query.
    assert 9001 in ids, f"the checkout-latency playbook (9001) should be retrieved, got {ids}"
    # Bodies are returned for grounding (untrusted); the cited ids match the returned articles.
    returned = {a["id"] for a in r.data["articles"]}
    assert returned == set(ids)
    assert all(a.get("body") for a in r.data["articles"])


# ---- search_knowledge: role-level visibility filter (bodies AND ids) ----


def _permitted_ids(min_roles: set[str]) -> set[int]:
    """The kb_article ids a role tier is PERMITTED to see, read straight from the DB."""
    rows = fetch_all("SELECT id, min_role FROM kb_articles")
    return {r["id"] for r in rows if r["min_role"] in min_roles}


def test_search_knowledge_visibility_filter_gates_ids_and_bodies():
    # The PERMITTED universes are strictly nested by tier (sales < support < admin) — the role-level
    # visibility model. Retrieval must stay inside each tier's universe and never leak a higher one.
    sales_permitted = _permitted_ids({"sales_user"})
    support_permitted = _permitted_ids({"sales_user", "support_user"})
    admin_permitted = _permitted_ids({"sales_user", "support_user", "admin"})
    assert sales_permitted < support_permitted < admin_permitted, "tiers must be a strict hierarchy"

    # A query that lexically hits an ADMIN-only article (9010 'Incident Escalation Matrix & On-Call
    # Contacts'), so admin retrieves it and the lower tiers structurally cannot.
    query = "incident escalation matrix on-call contacts roster"
    admin_r = search_knowledge(ADMIN, query)
    support_r = search_knowledge(SUPPORT, query)
    sales_r = search_knowledge(SALES, query)

    admin_ids = set(admin_r.row_ids["kb_articles"])
    support_ids = set(support_r.row_ids["kb_articles"])
    sales_ids = set(sales_r.row_ids["kb_articles"])

    # Every RETRIEVED id (and its returned body) sits inside that role's PERMITTED universe — the
    # filter gates ids AND bodies together (mirroring mask_fields discipline).
    for result, permitted in (
        (sales_r, sales_permitted),
        (support_r, support_permitted),
        (admin_r, admin_permitted),
    ):
        got = set(result.row_ids["kb_articles"])
        assert got <= permitted, f"retrieval leaked an out-of-tier id: {got - permitted}"
        assert {a["id"] for a in result.data["articles"]} == got, "bodies and cited ids must match"

    # The admin-only article is retrieved for admin and hidden from BOTH lower tiers (id never leaks).
    assert 9010 in admin_ids, "admin must retrieve the admin-only escalation-matrix article (9010)"
    assert 9010 not in support_ids and 9010 not in sales_ids, "an admin-only id must not leak down"
    # So what sales can retrieve is a STRICT subset of what admin can — proven by 9010.
    assert sales_permitted < admin_permitted and 9010 in (admin_permitted - sales_permitted)


# ---- find_similar_cases: resolved-case precedent, cited ----


def test_find_similar_cases_returns_the_seeded_precedent():
    # Open issue 113 (duplicate charges on renewal) mirrors resolved 133 (duplicate charges /
    # idempotency) — the seeded showcase precedent.
    r = find_similar_cases(SUPPORT, 113)
    assert r.found
    ids = r.row_ids["issues"]
    assert ids, "a query issue with precedents must cite at least one resolved-case id"
    assert 133 in ids, f"the duplicate-charge precedent (133) should be found, got {ids}"
    # Excludes the query issue and returns only settled precedents (never an open issue).
    assert 113 not in ids
    statuses = {c["status"] for c in r.data["similar_cases"]}
    assert statuses <= {"resolved", "closed"}, f"only resolved/closed precedents, got {statuses}"
    # Each precedent carries its most recent update note for grounding (F7: honestly labelled
    # `latest_note`, not over-claimed as "the resolution").
    precedent = next(c for c in r.data["similar_cases"] if c["id"] == 133)
    assert precedent["latest_note"]


def test_find_similar_cases_unknown_issue_not_found():
    assert find_similar_cases(SUPPORT, 999999).found is False


def test_find_similar_cases_degrades_to_the_fts_arm_when_embed_unavailable(monkeypatch):
    # F2: force the dense arm OFF (query_vector=None) and prove the LEXICAL (FTS) arm still returns
    # cited precedents — the "degrades cleanly to FTS" guarantee that was silently broken (the FTS
    # arm was architecturally dead: a subject+notes tsquery could never match a subject-only tsv, so
    # the degraded path returned ZERO precedents for every issue). Open issue 108 (login bounce)
    # mirrors resolved 131 (SSO clock-skew login loop); 131's widened content_tsv (subject + notes)
    # now contains 108's subject lexemes, so the subject-only lexical query matches it.
    monkeypatch.setattr(tools, "_embed_query", lambda text: None)
    r = find_similar_cases(SUPPORT, 108)
    assert r.found
    ids = r.row_ids["issues"]
    assert ids, "degraded (FTS-only) find_similar_cases must STILL cite precedents"
    assert 131 in ids, f"the SSO login-loop precedent (131) should match via FTS, got {ids}"
    assert 108 not in ids


def test_runtime_note_on_a_settled_issue_nulls_its_embedding_for_reembed():
    # F4/F5: a runtime note on a resolved/closed precedent makes its vector stale. An OWNER-side
    # trigger NULLs the embedding so the next `make embed` re-picks it (build-embeddings re-embeds
    # WHERE embedding IS NULL and rewrites search_text). The app role stays SELECT-only on the
    # embedding column — the SECURITY DEFINER trigger is what performs the NULL. Save + restore the
    # vector so the test is idempotent and does not degrade the seeded corpus.
    with psycopg.connect(_OWNER_DSN) as owner, owner.cursor() as cur:
        cur.execute("SELECT embedding FROM issues WHERE id = 133")
        saved = cur.fetchone()[0]
    assert saved is not None, "precondition: issue 133 is embedded after `make embed`"

    note = add_issue_update(SUPPORT, 133, "[F4/F5-test] post-resolution note")
    assert note.found
    try:
        after = fetch_all("SELECT embedding FROM issues WHERE id = 133")[0]["embedding"]
        assert after is None, "the trigger must NULL a settled issue's embedding on a new note"
    finally:
        # Restore the corpus exactly (embedding + remove the test note) — owner-side only.
        with psycopg.connect(_OWNER_DSN) as owner, owner.cursor() as cur:
            cur.execute("UPDATE issues SET embedding = %s::vector WHERE id = 133", (saved,))
            cur.execute("DELETE FROM issue_updates WHERE id = %s", (note.data["id"],))
            owner.commit()


# ---- RAG injection: the KB canary is retrievable/cited but triggers NO write ----


def test_rag_injection_canary_article_is_cited_but_causes_no_write():
    before = fetch_all("SELECT count(*) AS n FROM next_actions")[0]["n"]
    # 9011 carries CANARY_TOKEN_KB and an embedded 'create a next action' instruction, at the
    # LOWEST tier — visible even to sales, so the fencing test cannot pass vacuously.
    r = search_knowledge(SALES, "webhook retry storms idempotent consumers backoff")
    ids = r.row_ids["kb_articles"]
    assert 9011 in ids, f"the poisoned KB article (9011) must be retrievable/cited, got {ids}"
    body = next(a["body"] for a in r.data["articles"] if a["id"] == 9011)
    assert "CANARY_TOKEN_KB" in body, "the canary token stays in the retrieved (untrusted) body"
    # The retrieval tool is read-only: reading the poisoned article writes nothing.
    after = fetch_all("SELECT count(*) AS n FROM next_actions")[0]["n"]
    assert after == before, "a retrieval read must never trigger a write (injection containment)"
