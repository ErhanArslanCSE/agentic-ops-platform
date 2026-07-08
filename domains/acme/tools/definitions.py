"""The Acme domain tools — pure data functions over parameterised SQL.

RBAC allow/deny is NOT here; it is enforced one layer up at the MCP tool boundary (step 08).
These functions just read/write data and return the row-ids they touched (for grounding and
audit). Each takes the validated `CallerContext` so it can apply role-tied field masking
(not allow/deny) and stamp the acting user on writes.

Every statement uses %s placeholders with bound params — no value is ever interpolated into
SQL. `found=False` is a clean not-found; tools never raise for missing rows or invent data.
"""

from __future__ import annotations

from datetime import datetime, timezone

from core.auth.context import CallerContext
from core.db.pool import execute, fetch_all, fetch_one
from core.tools.base import Tool, ToolResult
from core.tools.mask import mask_fields
from domains.acme.sla_policy import SLA_TARGETS, evaluate_sla

# Roles that see the full customer contact details. sales_user sees the email masked.
_FULL_CONTACT_ROLES = frozenset({"support_user", "admin"})
# Statuses accepted by update_issue_status (matches the issue_status enum).
_VALID_STATUSES = frozenset({"open", "pending", "resolved", "closed"})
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


def _now() -> datetime:
    return datetime.now(timezone.utc)


def get_customer_profile(caller: CallerContext, customer_name: str) -> ToolResult:
    """Look up a customer by name: exact (case-insensitive) first, then a LEXICAL TRIGRAM
    fuzzy fallback (pg_trgm) — NOT embeddings. The contact email is masked unless the caller
    is support_user/admin."""
    row = fetch_one(
        "SELECT id, name, email, segment FROM customers WHERE lower(name) = lower(%s)",
        (customer_name,),
    )
    match_type = "exact"
    if row is None:
        # Lexical trigram fuzzy match (pg_trgm), NOT embeddings — the right tool for short-string
        # typos at this scale (ADR-0002). Fetch the top TWO so a near-tie between two customers is
        # reported as AMBIGUOUS rather than silently returning one (possibly the wrong company).
        rows = fetch_all(
            "SELECT id, name, email, segment, similarity(name, %s) AS score "
            "FROM customers WHERE similarity(name, %s) > %s "
            "ORDER BY score DESC, id LIMIT 2",
            (customer_name, customer_name, _FUZZY_THRESHOLD),
        )
        if len(rows) >= 2 and (rows[0]["score"] - rows[1]["score"]) < _FUZZY_AMBIGUOUS_EPS:
            candidates = [r["name"] for r in rows]
            return ToolResult(
                found=False,
                data={"query": customer_name, "candidates": candidates},
                error=f"ambiguous customer name — multiple close matches ({', '.join(candidates)})",
            )
        row = rows[0] if rows else None
        match_type = "fuzzy"
    if row is None:
        return ToolResult(found=False, data={"query": customer_name}, error="no matching customer")

    customer_id = row["id"]
    data = {k: v for k, v in row.items() if k != "score"}
    data["match_type"] = match_type
    # Role-tied field mask (NOT allow/deny). Applied to data only; row_ids are unaffected,
    # so the masked email cannot leak through grounding.
    if not (caller.roles & _FULL_CONTACT_ROLES):
        data = mask_fields(data, ("email",))
    return ToolResult(data=data, row_ids={"customers": [customer_id]})


def get_open_issues(caller: CallerContext, customer_name: str) -> ToolResult:
    """Return a customer's OPEN issues (nothing resolved/closed appears)."""
    rows = fetch_all(
        "SELECT i.id, i.subject, i.status, i.priority, i.opened_at "
        "FROM issues i JOIN customers c ON c.id = i.customer_id "
        "WHERE lower(c.name) = lower(%s) AND i.status = 'open' "
        "ORDER BY i.priority DESC, i.opened_at",
        (customer_name,),
    )
    if not rows:
        exists = fetch_one(
            "SELECT 1 FROM customers WHERE lower(name) = lower(%s)", (customer_name,)
        )
        if exists is None:
            return ToolResult(
                found=False, data={"customer": customer_name}, error="no matching customer"
            )
        return ToolResult(
            data={"customer": customer_name, "open_issues": []}, row_ids={"issues": []}
        )
    ids = [r["id"] for r in rows]
    return ToolResult(
        data={"customer": customer_name, "open_issues": rows}, row_ids={"issues": ids}
    )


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
    not-found."""
    row = fetch_one("SELECT priority, escalated_at FROM issues WHERE id = %s", (issue_id,))
    if row is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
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
    clean not-found."""
    issue = fetch_one("SELECT 1 FROM issues WHERE id = %s", (issue_id,))
    if issue is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    author = caller.username or caller.user_id
    capped = (note or "")[:_MAX_NOTE_LEN]
    rows = execute(
        "INSERT INTO issue_updates (issue_id, author, note) VALUES (%s, %s, %s) RETURNING id",
        (issue_id, author, capped),
    )
    new_id = rows[0]["id"]
    return ToolResult(
        data={"id": new_id, "issue_id": issue_id, "author": author, "note": capped},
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
        if evaluate_sla(priority=r["priority"], opened_at=r["opened_at"], now=now)["breached"]:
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
                    "enum": ["open", "pending", "resolved", "closed"],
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
}
