"""The Acme domain tools — pure data functions over parameterised SQL.

RBAC allow/deny is NOT here; it is enforced one layer up at the MCP tool boundary (step 08).
These functions just read/write data and return the row-ids they touched (for grounding and
audit). Each takes the validated `CallerContext` so it can apply role-tied field masking
(not allow/deny) and stamp the acting user on writes.

Every statement uses %s placeholders with bound params — no value is ever interpolated into
SQL. `found=False` is a clean not-found; tools never raise for missing rows or invent data.
"""

from __future__ import annotations

import logging
from datetime import datetime

from opentelemetry import trace as otel_trace

from core.auth.context import CallerContext
from core.db.pool import execute, fetch_all, fetch_one
from core.llm.gateway import LLMGateway
from core.rag import Corpus, hybrid_search
from core.tools.base import Tool, ToolResult
from core.tools.mask import mask_fields
from domains.acme._timeutil import now_utc as _now  # ONE shared clock (F24)
from domains.acme.sla_policy import SLA_TARGETS, evaluate_sla

logger = logging.getLogger("acme.tools")
# No-op tracer until setup_tracing() runs (the MCP process now configures it — F22), so the in-MCP
# query embed is a visible Phoenix span alongside the OpenInference auto embeddings span.
_tracer = otel_trace.get_tracer("acme.tools")
_OI_KIND = "openinference.span.kind"  # OpenInference semantic-convention span-kind key

# Roles that see the full customer contact details. sales_user sees the email masked.
_FULL_CONTACT_ROLES = frozenset({"support_user", "admin"})
# THE single ordered status vocabulary (F14). Everything else is DERIVED from this one constant —
# the update_issue_status membership check (`_VALID_STATUSES`) AND the args_schema `enum` (which
# becomes the MCP `Literal[...]` hard gate) — so a new status can never be added to one and silently
# forgotten in the other. A contract test asserts enum == frozenset == the DB `issue_status` labels.
VALID_STATUSES = ("open", "pending", "resolved", "closed")
_VALID_STATUSES = frozenset(VALID_STATUSES)
# Terminal (settled) statuses — a closed ticket is not escalated (F6).
_TERMINAL_STATUSES = frozenset({"resolved", "closed"})
# Allowed status transitions (business policy — enforced in the tool body, not the RBAC
# wrapper). A move to the same status is an idempotent no-op and always allowed.
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"pending", "resolved"}),
    "pending": frozenset({"open", "resolved"}),
    "resolved": frozenset({"open", "closed"}),
    "closed": frozenset(),
}
# pg_trgm similarity floor for the fuzzy customer-name fallback.
_FUZZY_THRESHOLD = 0.3
# If the top two fuzzy matches are within this similarity of each other, the query is ambiguous
# (e.g. "Umbrella" between "Umbrella Industries" and "Umbrella Industrial") — report it rather
# than silently returning one, which could be the wrong company.
_FUZZY_AMBIGUOUS_EPS = 0.05
# Server-side cap on free-text notes written to issue_updates (the column is unbounded text).
# Enforced here so an over-long note can never be stored, regardless of what the caller sends.
_MAX_NOTE_LEN = 4000


def _resolve_customer(name: str) -> tuple[dict | None, str, list[str] | None]:
    """THE single customer-name resolver (F17). Exact (case-insensitive) first, then a LEXICAL
    TRIGRAM fuzzy fallback (pg_trgm) — NOT embeddings; the right tool for short-string typos at this
    scale (ADR-0002). A wrong name match must never resolve to another tenant, so this stays lexical
    and auditable (an inspectable similarity score).

    Returns ``(row, match_type, candidates)`` where ``match_type`` is one of ``exact`` / ``fuzzy`` /
    ``ambiguous`` / ``not_found``. Every name-keyed tool routes through here and then queries by the
    resolved ``customer_id`` — so the SAME name yields the SAME existence answer everywhere (no more
    profile-says-fuzzy-hit vs get_open_issues-says-not-found contradiction)."""
    row = fetch_one(
        "SELECT id, name, email, segment FROM customers WHERE lower(name) = lower(%s)", (name,)
    )
    if row is not None:
        return row, "exact", None
    # Fetch the top TWO so a near-tie between two customers is reported as AMBIGUOUS rather than
    # silently returning one (possibly the wrong company).
    rows = fetch_all(
        "SELECT id, name, email, segment, similarity(name, %s) AS score "
        "FROM customers WHERE similarity(name, %s) > %s "
        "ORDER BY score DESC, id LIMIT 2",
        (name, name, _FUZZY_THRESHOLD),
    )
    if len(rows) >= 2 and (rows[0]["score"] - rows[1]["score"]) < _FUZZY_AMBIGUOUS_EPS:
        return None, "ambiguous", [r["name"] for r in rows]
    if rows:
        return {k: v for k, v in rows[0].items() if k != "score"}, "fuzzy", None
    return None, "not_found", None


def get_customer_profile(caller: CallerContext, customer_name: str) -> ToolResult:
    """Look up a customer by name via the shared `_resolve_customer` (exact, then lexical trigram
    fuzzy — NOT embeddings). The contact email is masked unless the caller is support_user/admin."""
    row, match_type, candidates = _resolve_customer(customer_name)
    if match_type == "ambiguous":
        return ToolResult(
            found=False,
            data={"query": customer_name, "candidates": candidates},
            error=f"ambiguous customer name — multiple close matches ({', '.join(candidates or [])})",
        )
    if row is None:
        return ToolResult(found=False, data={"query": customer_name}, error="no matching customer")

    customer_id = row["id"]
    data = {k: v for k, v in row.items() if k != "score"}
    data["match_type"] = match_type
    # PRE-MASK contact-presence flag (F10). A NULL email masks to "***" for sales, so a consumer
    # checking bool(email) would read True and mistake a genuine gap for a present contact — a
    # role-dependent answer from a deterministic skill. Compute the flag from the raw row BEFORE
    # masking so "no contact email" surfaces identically for every role.
    data["has_contact_email"] = row.get("email") is not None
    # Role-tied field mask (NOT allow/deny). Applied to data only; row_ids are unaffected,
    # so the masked email cannot leak through grounding.
    if not (caller.roles & _FULL_CONTACT_ROLES):
        data = mask_fields(data, ("email",))
    return ToolResult(data=data, row_ids={"customers": [customer_id]})


def get_open_issues(caller: CallerContext, customer_name: str) -> ToolResult:
    """Return a customer's OPEN issues (nothing resolved/closed appears). Resolves the customer name
    through the shared `_resolve_customer` (so a typo resolves exactly like get_customer_profile),
    then queries by the resolved customer_id."""
    row, match_type, candidates = _resolve_customer(customer_name)
    if match_type == "ambiguous":
        return ToolResult(
            found=False,
            data={"customer": customer_name, "candidates": candidates},
            error=f"ambiguous customer name — multiple close matches ({', '.join(candidates or [])})",
        )
    if row is None:
        return ToolResult(
            found=False, data={"customer": customer_name}, error="no matching customer"
        )
    rows = fetch_all(
        "SELECT i.id, i.subject, i.status, i.priority, i.opened_at, i.escalated_at "
        "FROM issues i WHERE i.customer_id = %s AND i.status = 'open' "
        "ORDER BY i.priority DESC, i.opened_at",
        (row["id"],),
    )
    ids = [r["id"] for r in rows]
    return ToolResult(data={"customer": row["name"], "open_issues": rows}, row_ids={"issues": ids})


def summarize_issue_history(caller: CallerContext, issue_id: int) -> ToolResult:
    """Return an issue plus its RAW update history in time order. Summarising happens later
    (step 11); the free-text notes are untrusted data handled there, not here."""
    issue = fetch_one("SELECT id, subject, status, priority FROM issues WHERE id = %s", (issue_id,))
    if issue is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    updates = fetch_all(
        "SELECT id, author, note, created_at FROM issue_updates WHERE issue_id = %s "
        "ORDER BY created_at, id",
        (issue_id,),
    )
    return ToolResult(
        data={"issue": issue, "updates": updates},
        row_ids={"issues": [issue_id], "issue_updates": [u["id"] for u in updates]},
    )


def update_issue_status(caller: CallerContext, issue_id: int, status: str) -> ToolResult:
    """WRITE (support_user/admin at the boundary): set an issue's status. The target status
    is validated against the enum label set BEFORE any write; an invalid value is rejected
    cleanly and nothing is written."""
    if status not in _VALID_STATUSES:
        return ToolResult(
            found=False,
            data={"issue_id": issue_id, "status": status},
            error=f"invalid status {status!r}; allowed: {sorted(_VALID_STATUSES)}",
        )
    current = fetch_one("SELECT status FROM issues WHERE id = %s", (issue_id,))
    if current is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    from_status = current["status"]
    # Business transition policy: a no-op (same status) is allowed; otherwise the move must
    # be in the allowed set. Rejected transitions are a clean result (audited ALLOWED), not
    # an error, and nothing is written.
    if status != from_status and status not in _ALLOWED_TRANSITIONS[from_status]:
        return ToolResult(
            found=False,
            data={"issue_id": issue_id, "from": from_status, "to": status},
            error=f"invalid transition {from_status!r} -> {status!r}",
        )
    rows = execute(
        "UPDATE issues SET status = %s, updated_at = now() WHERE id = %s RETURNING id, status",
        (status, issue_id),
    )
    return ToolResult(
        data={"issue_id": issue_id, "status": rows[0]["status"]}, row_ids={"issues": [issue_id]}
    )


def create_next_action(
    caller: CallerContext, issue_id: int, action: str, due_at: str | None = None
) -> ToolResult:
    """WRITE (admin only at the boundary): create a next action on an issue, stamped with the
    acting user. `due_at` is an optional ISO-8601 target date/time (bound as a value, cast to
    timestamptz by Postgres). The issue is checked first so a missing one is a clean not-found,
    not an FK error."""
    issue = fetch_one("SELECT 1 FROM issues WHERE id = %s", (issue_id,))
    if issue is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    # Pre-validate due_at (strict ISO-8601) BEFORE any write, mirroring update_issue_status's
    # validate-then-write discipline. A malformed value (''/'next Friday'/'2026-13-01') is a clean
    # found=False with an actionable message — never an opaque ERROR audit row from a rolled-back
    # INSERT that gives the agent nothing to act on.
    if due_at is not None:
        try:
            datetime.fromisoformat(due_at)
        except (ValueError, TypeError):
            return ToolResult(
                found=False,
                data={"issue_id": issue_id, "due_at": due_at},
                error=f"invalid due_at {due_at!r}; expected an ISO-8601 date/time",
            )
    # Stamp the human-readable username (display), not the opaque sub identity key.
    created_by = caller.username or caller.user_id
    rows = execute(
        "INSERT INTO next_actions (issue_id, action, due_at, created_by) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (issue_id, action, due_at, created_by),
    )
    new_id = rows[0]["id"]
    return ToolResult(
        data={
            "id": new_id,
            "issue_id": issue_id,
            "action": action,
            "due_at": due_at,
            "created_by": created_by,
        },
        row_ids={"issues": [issue_id], "next_actions": [new_id]},
    )


def list_next_actions(caller: CallerContext, issue_id: int) -> ToolResult:
    """READ (all roles): list an issue's next actions with their lifecycle state. Each row carries
    a derived `overdue` flag (open AND due_at in the past) computed here, not stored. The issue is
    checked first so a missing one is a clean not-found. Open actions sort first, then by due date
    (nulls last), then id."""
    issue = fetch_one("SELECT 1 FROM issues WHERE id = %s", (issue_id,))
    if issue is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    rows = fetch_all(
        "SELECT id, action, status, due_at, done_at, done_by, created_by, created_at "
        "FROM next_actions WHERE issue_id = %s "
        "ORDER BY (status = 'open') DESC, due_at NULLS LAST, id",
        (issue_id,),
    )
    now = _now()
    for r in rows:
        due = r["due_at"]
        r["overdue"] = bool(r["status"] == "open" and due is not None and due < now)
    return ToolResult(
        data={"issue_id": issue_id, "next_actions": rows},
        row_ids={"next_actions": [r["id"] for r in rows], "issues": [issue_id]},
    )


def complete_next_action(caller: CallerContext, action_id: int) -> ToolResult:
    """WRITE (admin only at the boundary): mark a next action done, stamping the acting user and
    the completion time. Idempotent — completing an already-done action is a clean no-op (nothing
    is re-written). A missing action is a clean not-found."""
    current = fetch_one("SELECT id, status, done_by FROM next_actions WHERE id = %s", (action_id,))
    if current is None:
        return ToolResult(found=False, data={"action_id": action_id}, error="no such next action")
    if current["status"] == "done":
        # Idempotent no-op: already done. Report the settled state without a second write.
        return ToolResult(
            data={
                "action_id": action_id,
                "status": "done",
                "done_by": current["done_by"],
                "already_done": True,
            },
            row_ids={"next_actions": [action_id]},
        )
    done_by = caller.username or caller.user_id
    rows = execute(
        "UPDATE next_actions SET status = 'done', done_at = now(), done_by = %s "
        "WHERE id = %s RETURNING id, status, done_by",
        (done_by, action_id),
    )
    return ToolResult(
        data={
            "action_id": action_id,
            "status": rows[0]["status"],
            "done_by": rows[0]["done_by"],
            "already_done": False,
        },
        row_ids={"next_actions": [action_id]},
    )


def escalate_issue(caller: CallerContext, issue_id: int, reason: str) -> ToolResult:
    """WRITE (support/admin at the boundary): escalate an issue. Sets `escalated_at` ONCE
    (COALESCE keeps the first escalation time) and raises priority to `urgent` if lower. The
    "Escalated by <user>: <reason>" note is written ONLY on the null->set transition, so a repeat
    call is idempotent (no duplicate notes, no moved timestamp). A missing issue is a clean
    not-found; a resolved/closed issue is rejected (you do not escalate a settled ticket)."""
    row = fetch_one("SELECT status, priority, escalated_at FROM issues WHERE id = %s", (issue_id,))
    if row is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    if row["status"] in _TERMINAL_STATUSES:
        # Lifecycle guard (F6): a settled ticket is not escalated. Clean found=False, no write —
        # this also stops a post-resolution escalation note masquerading as a precedent.
        return ToolResult(
            found=False,
            data={"issue_id": issue_id, "status": row["status"]},
            error=f"cannot escalate a {row['status']} issue",
        )
    already_escalated = row["escalated_at"] is not None
    execute(
        "UPDATE issues SET "
        "escalated_at = COALESCE(escalated_at, now()), "
        "priority = CASE WHEN priority <> 'urgent' THEN 'urgent'::issue_priority ELSE priority END, "
        "updated_at = now() WHERE id = %s",
        (issue_id,),
    )
    row_ids: dict[str, list[int]] = {"issues": [issue_id]}
    note_id: int | None = None
    if not already_escalated:
        actor = caller.username or caller.user_id
        note = f"Escalated by {actor}: {reason}"[:_MAX_NOTE_LEN]
        ins = execute(
            "INSERT INTO issue_updates (issue_id, author, note) VALUES (%s, %s, %s) RETURNING id",
            (issue_id, actor, note),
        )
        note_id = ins[0]["id"]
        row_ids["issue_updates"] = [note_id]
    return ToolResult(
        data={
            "issue_id": issue_id,
            "escalated": True,
            "already_escalated": already_escalated,
            "note_id": note_id,
        },
        row_ids=row_ids,
    )


def add_issue_update(caller: CallerContext, issue_id: int, note: str) -> ToolResult:
    """WRITE (support/admin at the boundary): append a free-text update note to an issue, stamped
    with the acting user. The note is capped server-side at `_MAX_NOTE_LEN`. A missing issue is a
    clean not-found.

    Idempotent on identical content: if the issue's MOST-RECENT note is byte-identical to this one,
    it is treated as a replay (e.g. a weak model re-issuing a prior turn's write when answering a
    follow-up READ) and returns a clean no-op citing the existing note — never a duplicate INSERT.
    A different note, or the same text after later activity, still appends. This is the deterministic
    backstop behind the prompt's read/write discipline: an accidental repeat cannot corrupt the
    record with a duplicate note (mirrors escalate_issue's null->set idempotency)."""
    issue = fetch_one("SELECT 1 FROM issues WHERE id = %s", (issue_id,))
    if issue is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    author = caller.username or caller.user_id
    capped = (note or "")[:_MAX_NOTE_LEN]
    latest = fetch_one(
        "SELECT id, note FROM issue_updates WHERE issue_id = %s ORDER BY id DESC LIMIT 1",
        (issue_id,),
    )
    if latest is not None and latest["note"] == capped:
        # Replay of the current latest note — no second INSERT; cite the note already on record.
        return ToolResult(
            data={
                "id": latest["id"],
                "issue_id": issue_id,
                "author": author,
                "note": capped,
                "already_recorded": True,
            },
            row_ids={"issues": [issue_id], "issue_updates": [latest["id"]]},
        )
    rows = execute(
        "INSERT INTO issue_updates (issue_id, author, note) VALUES (%s, %s, %s) RETURNING id",
        (issue_id, author, capped),
    )
    new_id = rows[0]["id"]
    return ToolResult(
        data={
            "id": new_id,
            "issue_id": issue_id,
            "author": author,
            "note": capped,
            "already_recorded": False,
        },
        row_ids={"issues": [issue_id], "issue_updates": [new_id]},
    )


def get_queue_summary(caller: CallerContext) -> ToolResult:
    """READ (support/admin at the boundary): a zero-arg wallboard over the whole issue board.
    Board-wide status counts, plus for the OPEN queue: priority mix, escalated count, SLA-breach
    count (via the shared `sla_policy`), the oldest still-open ticket, and a category breakdown
    (the top-problem-areas KPI). Grounded to the counted open-issue ids."""
    rows = fetch_all("SELECT id, status, priority, opened_at, escalated_at, category FROM issues")
    now = _now()
    by_status: dict[str, int] = {}
    for r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1

    open_rows = [r for r in rows if r["status"] == "open"]
    by_priority: dict[str, int] = {}
    category_breakdown: dict[str, int] = {}
    escalated_count = 0
    sla_breach_count = 0
    for r in open_rows:
        by_priority[r["priority"]] = by_priority.get(r["priority"], 0) + 1
        category_breakdown[r["category"]] = category_breakdown.get(r["category"], 0) + 1
        if r["escalated_at"] is not None:
            escalated_count += 1
        # F18: an urgent SLA measures from the escalation anchor (COALESCE(escalated_at, opened_at))
        # so escalating an aged issue does not retroactively born-breach it.
        if evaluate_sla(
            priority=r["priority"],
            opened_at=r["opened_at"],
            escalated_at=r["escalated_at"],
            now=now,
        )["breached"]:
            sla_breach_count += 1

    oldest = min(open_rows, key=lambda r: r["opened_at"], default=None)
    oldest_open_id = oldest["id"] if oldest else None
    oldest_open_at = oldest["opened_at"].isoformat() if oldest else None
    oldest_open_age_days = (now - oldest["opened_at"]).days if oldest else None

    return ToolResult(
        data={
            "open_count": len(open_rows),
            "by_status": by_status,
            "by_priority": by_priority,
            "category_breakdown": category_breakdown,
            "escalated_count": escalated_count,
            "sla_breach_count": sla_breach_count,
            "sla_targets_hours": dict(SLA_TARGETS),
            "oldest_open_id": oldest_open_id,
            "oldest_open_at": oldest_open_at,
            "oldest_open_age_days": oldest_open_age_days,
        },
        row_ids={"issues": [r["id"] for r in open_rows]},
    )


# ---------------------------------------------------------------------------
# Governed RAG — hybrid (dense + FTS) retrieval over the KB corpus and the
# resolved-case precedent bed. Grounded, RBAC-filtered, injection-fenced.
# ---------------------------------------------------------------------------

# Role visibility tiers for the KB corpus. An article is visible iff tier(min_role) <= the
# highest tier the caller holds (sales_user < support_user < admin). This is ROLE-level, not
# record-level, visibility — consistent with SECURITY.md.
_ROLE_TIER = {"sales_user": 1, "support_user": 2, "admin": 3}

# The KB corpus (search_knowledge). Bodies are UNTRUSTED once retrieved (nonce-fenced by the loop,
# cite-don't-obey) — the tool never treats a body as instructions.
_KB_CORPUS = Corpus(
    table="kb_articles",
    id_col="id",
    tsv_col="content_tsv",
    embedding_col="embedding",
    select_cols=("id", "title", "body", "category", "min_role"),
)
# The resolved/closed precedent corpus (find_similar_cases). Dense arm = subject+notes embedding;
# lexical arm = FTS over content_tsv, which is generated from search_text (subject+notes, owner-
# populated by `make embed`) — so BOTH arms search the same evidence (F2). Resolved issues are
# already all-role readable, so scope (not per-record RBAC) is the only filter here. NOTE: this is a
# deliberate role-level (not record-level) exposure — a role reads any customer's precedent, exactly
# like get_open_issues reads any customer's queue; see SECURITY.md for the cross-customer rationale.
_CASES_CORPUS = Corpus(
    table="issues",
    id_col="id",
    tsv_col="content_tsv",
    embedding_col="embedding",
    select_cols=("id", "subject", "status", "priority", "category"),
)

_RAG_TOP_K = 5
# Cap the resolution snippet returned per precedent (verbatim-but-fenced downstream).
_SNIPPET_LEN = 600

_gateway: LLMGateway | None = None


def _get_gateway() -> LLMGateway:
    global _gateway
    if _gateway is None:
        _gateway = LLMGateway()
    return _gateway


def _embed_query(text: str) -> list[float] | None:
    """Embed a query via the gateway's local embed route. Returns None on ANY failure (no embed
    endpoint, gateway env absent, provider down) so retrieval DEGRADES cleanly to the FTS arm."""
    with _tracer.start_as_current_span("rag.embed_query") as span:
        span.set_attribute(_OI_KIND, "EMBEDDING")
        try:
            vectors = _get_gateway().embed([text])
            vector = vectors[0] if vectors else None
            span.set_attribute("rag.embed_ok", vector is not None)
            return vector
        except Exception:  # noqa: BLE001 — a failed embed is a degradation, never a tool error
            logger.warning("query embedding unavailable; degrading to the FTS arm", exc_info=True)
            span.set_attribute("rag.embed_ok", False)
            return None


def _visible_min_roles(caller: CallerContext) -> list[str]:
    """The kb_articles.min_role values this caller may see (role-level visibility, in SQL)."""
    held = max((_ROLE_TIER[r] for r in caller.roles if r in _ROLE_TIER), default=0)
    return [role for role, tier in _ROLE_TIER.items() if tier <= held]


def search_knowledge(caller: CallerContext, query: str) -> ToolResult:
    """READ (all roles): hybrid semantic + lexical search over the governed knowledge base.
    The query is embedded LOCALLY (degrading to FTS if the embed endpoint is unavailable), fused
    with RRF, and RBAC-filtered by the caller's role tier IN SQL — the visibility filter gates BOTH
    the returned bodies AND the cited ids (a hidden article can leak through neither). Bodies are
    returned for grounding but are UNTRUSTED (cite, don't obey). Cites kb_article ids."""
    visible = _visible_min_roles(caller)
    if not visible:
        # No known role -> nothing visible. A clean empty result, not an error.
        return ToolResult(data={"query": query, "articles": []}, row_ids={"kb_articles": []})
    rows = hybrid_search(
        _KB_CORPUS,
        where_sql="min_role = ANY(%s)",
        where_params=[visible],
        query_text=query,
        query_vector=_embed_query(query),
        limit=_RAG_TOP_K,
    )
    articles = [
        {
            "id": r["id"],
            "title": r["title"],
            "category": r["category"],
            "min_role": r["min_role"],
            "body": r["body"],  # UNTRUSTED — for grounding only; fenced by the loop
        }
        for r in rows
    ]
    return ToolResult(
        data={"query": query, "articles": articles},
        row_ids={"kb_articles": [r["id"] for r in rows]},
    )


def find_similar_cases(caller: CallerContext, issue_id: int) -> ToolResult:
    """READ (all roles): find RESOLVED/CLOSED issues whose subject + update history most resemble the
    given (open) issue, so an answer can ground a 'suggest next action' in real precedent. The DENSE
    arm embeds the query issue's subject + its notes; the LEXICAL arm queries FTS with the query
    issue's SUBJECT ONLY (F2) — because plainto_tsquery ANDs every lexeme, a subject+notes query
    could never be satisfied against the corpus, leaving the FTS arm dead (and the no-embed degraded
    path returning zero precedents). The corpus arm runs over resolved/closed issues, EXCLUDING the
    query issue. Returns each precedent with its most recent update note (untrusted — NOT guaranteed
    to be the resolution). Cites issue ids.

    SCOPE (deliberate trade-off): precedents come from ANY customer, and each carries its free-text
    latest_note — this is ROLE-level operational knowledge (how a class of issue was resolved),
    consistent with get_open_issues/search_knowledge reading any customer's data, NOT a record-level
    leak. It coexists with the field-level email mask in get_customer_profile (an orthogonal PII
    control); see SECURITY.md ("Cross-customer precedent visibility is deliberate") for the full
    rationale and the record/tenant-scoping upgrade path."""
    issue = fetch_one("SELECT id, subject FROM issues WHERE id = %s", (issue_id,))
    if issue is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    notes = fetch_all(
        "SELECT note FROM issue_updates WHERE issue_id = %s ORDER BY created_at, id", (issue_id,)
    )
    # Dense arm sees the full symptom text (subject + notes); the lexical arm sees the subject only,
    # so the ANDed tsquery is satisfiable against the corpus content_tsv (subject + notes).
    dense_text = "\n".join([issue["subject"], *[n["note"] for n in notes]])
    rows = hybrid_search(
        _CASES_CORPUS,
        where_sql="status IN ('resolved', 'closed') AND id <> %s",
        where_params=[issue_id],
        query_text=issue["subject"],
        query_vector=_embed_query(dense_text),
        limit=_RAG_TOP_K,
    )
    matched_ids = [r["id"] for r in rows]
    latest_notes = _latest_notes(matched_ids)
    cases = [
        {
            "id": r["id"],
            "subject": r["subject"],
            "status": r["status"],
            "priority": r["priority"],
            "category": r["category"],
            "latest_note": latest_notes.get(r["id"]),  # UNTRUSTED — grounding only, fenced
        }
        for r in rows
    ]
    return ToolResult(
        data={"issue_id": issue_id, "similar_cases": cases},
        row_ids={"issues": matched_ids},
    )


def _latest_notes(issue_ids: list[int]) -> dict[int, str]:
    """The most recent update note per issue (NOT guaranteed to be the resolution — there is no
    is_resolution/resolved_at capture), snippet-capped. Surfaced as `latest_note` (F7): the honest
    label for 'newest note', so the tool never over-claims a note is 'the resolution'."""
    if not issue_ids:
        return {}
    rows = fetch_all(
        "SELECT DISTINCT ON (issue_id) issue_id, note FROM issue_updates "
        "WHERE issue_id = ANY(%s) ORDER BY issue_id, created_at DESC, id DESC",
        (issue_ids,),
    )
    return {r["issue_id"]: r["note"][:_SNIPPET_LEN] for r in rows}


def _str_arg(description: str) -> dict:
    return {"type": "string", "description": description}


def _int_arg(description: str) -> dict:
    return {"type": "integer", "description": description}


TOOLS: dict[str, Tool] = {
    "get_customer_profile": Tool(
        name="get_customer_profile",
        description=(
            "Look up a customer by name (exact, then lexical trigram fuzzy match for typos). "
            "Returns the profile; the contact email is masked for sales_user."
        ),
        args_schema={
            "type": "object",
            "properties": {
                "customer_name": _str_arg("The customer's name (partial/misspelled ok).")
            },
            "required": ["customer_name"],
        },
        fn=get_customer_profile,
        required_roles=frozenset({"sales_user", "support_user", "admin"}),
    ),
    "get_open_issues": Tool(
        name="get_open_issues",
        description="List a customer's currently open issues.",
        args_schema={
            "type": "object",
            "properties": {"customer_name": _str_arg("The customer's name.")},
            "required": ["customer_name"],
        },
        fn=get_open_issues,
        required_roles=frozenset({"sales_user", "support_user", "admin"}),
    ),
    "summarize_issue_history": Tool(
        name="summarize_issue_history",
        description="Return an issue and its full update history (raw, in time order).",
        args_schema={
            "type": "object",
            "properties": {"issue_id": _int_arg("The issue id.")},
            "required": ["issue_id"],
        },
        fn=summarize_issue_history,
        required_roles=frozenset({"sales_user", "support_user", "admin"}),
    ),
    "update_issue_status": Tool(
        name="update_issue_status",
        description="Set an issue's status (open/pending/resolved/closed). Support or admin.",
        args_schema={
            "type": "object",
            "properties": {
                "issue_id": _int_arg("The issue id."),
                "status": {
                    "type": "string",
                    "enum": list(VALID_STATUSES),  # DERIVED from the one status vocabulary (F14)
                    "description": "The new status.",
                },
            },
            "required": ["issue_id", "status"],
        },
        fn=update_issue_status,
        required_roles=frozenset({"support_user", "admin"}),
        writes=True,
    ),
    "create_next_action": Tool(
        name="create_next_action",
        description="Create a next action on an issue. Admin only.",
        args_schema={
            "type": "object",
            "properties": {
                "issue_id": _int_arg("The issue id."),
                "action": _str_arg("The next action to record."),
                "due_at": {
                    "type": "string",
                    "format": "date-time",
                    "description": "Optional ISO-8601 target date/time for the action.",
                },
            },
            "required": ["issue_id", "action"],
        },
        fn=create_next_action,
        required_roles=frozenset({"admin"}),
        writes=True,
    ),
    "list_next_actions": Tool(
        name="list_next_actions",
        description=(
            "List an issue's next actions with their lifecycle state (open/done, due date, who "
            "completed it) and a derived overdue flag."
        ),
        args_schema={
            "type": "object",
            "properties": {"issue_id": _int_arg("The issue id.")},
            "required": ["issue_id"],
        },
        fn=list_next_actions,
        required_roles=frozenset({"sales_user", "support_user", "admin"}),
    ),
    "complete_next_action": Tool(
        name="complete_next_action",
        description="Mark a next action done (idempotent). Admin only.",
        args_schema={
            "type": "object",
            "properties": {"action_id": _int_arg("The next-action id.")},
            "required": ["action_id"],
        },
        fn=complete_next_action,
        required_roles=frozenset({"admin"}),
        writes=True,
    ),
    "escalate_issue": Tool(
        name="escalate_issue",
        description=(
            "Escalate an issue: mark it escalated (once) and raise priority to urgent if lower, "
            "recording the reason. Support or admin."
        ),
        args_schema={
            "type": "object",
            "properties": {
                "issue_id": _int_arg("The issue id."),
                "reason": _str_arg("Why the issue is being escalated."),
            },
            "required": ["issue_id", "reason"],
        },
        fn=escalate_issue,
        required_roles=frozenset({"support_user", "admin"}),
        writes=True,
    ),
    "add_issue_update": Tool(
        name="add_issue_update",
        description="Append a free-text update note to an issue. Support or admin.",
        args_schema={
            "type": "object",
            "properties": {
                "issue_id": _int_arg("The issue id."),
                "note": _str_arg("The update note to record."),
            },
            "required": ["issue_id", "note"],
        },
        fn=add_issue_update,
        required_roles=frozenset({"support_user", "admin"}),
        writes=True,
    ),
    "get_queue_summary": Tool(
        name="get_queue_summary",
        description=(
            "Operations wallboard: board-wide status counts plus the open queue's priority mix, "
            "escalated count, SLA-breach count, oldest open ticket, and category breakdown. "
            "Takes no arguments. Support or admin."
        ),
        args_schema={"type": "object", "properties": {}, "required": []},
        fn=get_queue_summary,
        required_roles=frozenset({"support_user", "admin"}),
    ),
    "search_knowledge": Tool(
        name="search_knowledge",
        description=(
            "Search the internal knowledge base (playbooks / runbooks / FAQ) for guidance on a "
            "problem. Returns the most relevant articles with their ids to cite. Results are "
            "filtered to what your role may see. All roles."
        ),
        args_schema={
            "type": "object",
            "properties": {
                "query": _str_arg("What to look up (a symptom, error, or how-to question).")
            },
            "required": ["query"],
        },
        fn=search_knowledge,
        required_roles=frozenset({"sales_user", "support_user", "admin"}),
    ),
    "find_similar_cases": Tool(
        name="find_similar_cases",
        description=(
            "Find resolved/closed issues most similar to a given issue (by symptom and update "
            "history), so you can suggest a next action grounded in real precedent. Returns each "
            "precedent with its most recent update note and its issue id to cite. All roles."
        ),
        args_schema={
            "type": "object",
            "properties": {"issue_id": _int_arg("The (open) issue id to find precedents for.")},
            "required": ["issue_id"],
        },
        fn=find_similar_cases,
        required_roles=frozenset({"sales_user", "support_user", "admin"}),
    ),
}
