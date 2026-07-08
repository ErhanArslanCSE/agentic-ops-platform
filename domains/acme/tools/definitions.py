"""The five Acme domain tools — pure data functions over parameterised SQL.

RBAC allow/deny is NOT here; it is enforced one layer up at the MCP tool boundary (step 08).
These functions just read/write data and return the row-ids they touched (for grounding and
audit). Each takes the validated `CallerContext` so it can apply role-tied field masking
(not allow/deny) and stamp the acting user on writes.

Every statement uses %s placeholders with bound params — no value is ever interpolated into
SQL. `found=False` is a clean not-found; tools never raise for missing rows or invent data.
"""

from __future__ import annotations

from core.auth.context import CallerContext
from core.db.pool import execute, fetch_all, fetch_one
from core.tools.base import Tool, ToolResult
from core.tools.mask import mask_fields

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


def create_next_action(caller: CallerContext, issue_id: int, action: str) -> ToolResult:
    """WRITE (admin only at the boundary): create a next action on an issue, stamped with the
    acting user. The issue is checked first so a missing one is a clean not-found, not an FK
    error."""
    issue = fetch_one("SELECT 1 FROM issues WHERE id = %s", (issue_id,))
    if issue is None:
        return ToolResult(found=False, data={"issue_id": issue_id}, error="no such issue")
    # Stamp the human-readable username (display), not the opaque sub identity key.
    created_by = caller.username or caller.user_id
    rows = execute(
        "INSERT INTO next_actions (issue_id, action, created_by) VALUES (%s, %s, %s) RETURNING id",
        (issue_id, action, created_by),
    )
    new_id = rows[0]["id"]
    return ToolResult(
        data={"id": new_id, "issue_id": issue_id, "action": action, "created_by": created_by},
        row_ids={"issues": [issue_id], "next_actions": [new_id]},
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
            },
            "required": ["issue_id", "action"],
        },
        fn=create_next_action,
        required_roles=frozenset({"admin"}),
        writes=True,
    ),
}
