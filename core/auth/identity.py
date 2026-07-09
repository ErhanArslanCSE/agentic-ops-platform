"""Sync the validated caller into the identity read-model (`users` / `user_roles`).

A LOCAL MIRROR kept fresh on login — NOT the authorization source. Authorization is always
re-derived from the freshly-validated JWT at the tool boundary (the MCP server + tool handlers),
never from these tables; if the mirror and Keycloak ever disagree, the token wins. The rows exist
only for reporting and relational joins. Best-effort by design: a DB hiccup here must never block a
valid login, so every failure is swallowed and logged — exactly like the session/audit paths
degrade rather than surface a 500.
"""

from __future__ import annotations

import logging

from core.auth.context import CallerContext
from core.db.pool import execute, transaction

logger = logging.getLogger("auth")


def record_identity(caller: CallerContext) -> None:
    """Upsert `caller` into `users` and re-sync their `user_roles` snapshot from the token's roles.

    Only roles present in the seeded `roles` reference (the realm's application roles) are kept, so a
    built-in Keycloak role carried in the token can't violate the `user_roles.role` foreign key. The
    whole sync is one transaction; any failure is swallowed (identity mirroring never breaks auth).
    """
    if not caller.user_id:
        return
    roles = sorted(caller.roles)
    try:
        with transaction():
            execute(
                "INSERT INTO users (sub, username, last_seen_at) VALUES (%s, %s, now()) "
                "ON CONFLICT (sub) DO UPDATE SET username = EXCLUDED.username, last_seen_at = now()",
                (caller.user_id, caller.username or caller.user_id),
            )
            # Re-sync to EXACTLY the token's application roles (drop stale, add current).
            execute("DELETE FROM user_roles WHERE user_sub = %s", (caller.user_id,))
            if roles:
                execute(
                    "INSERT INTO user_roles (user_sub, role) "
                    "SELECT %s, r FROM unnest(%s::text[]) AS r "
                    "WHERE r IN (SELECT role FROM roles) ON CONFLICT DO NOTHING",
                    (caller.user_id, roles),
                )
    except Exception as exc:  # noqa: BLE001 — best-effort mirror; must never block authentication
        logger.warning("identity read-model sync skipped: %s", exc)
