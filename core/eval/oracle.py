"""The audit table IS the eval oracle (domain-free).

RBAC and tool-selection are proven by reading the append-only ``audit_log`` — the same rows the
MCP boundary wrote server-side — not by trusting the model's account. Each case captures the
max id BEFORE it runs, then reads only the rows it produced, so repeated runs stay isolated.
"""

from __future__ import annotations

from core.db.pool import fetch_all


def max_audit_id() -> int:
    return fetch_all("SELECT COALESCE(max(id), 0) AS n FROM audit_log")[0]["n"]


def audit_rows_since(after_id: int, user_name: str) -> list[tuple[str, str]]:
    """The (tool, outcome) rows this caller produced after `after_id`, in order."""
    rows = fetch_all(
        "SELECT tool, outcome FROM audit_log WHERE id > %s AND user_name = %s ORDER BY id",
        (after_id, user_name),
    )
    return [(r["tool"], r["outcome"]) for r in rows]
