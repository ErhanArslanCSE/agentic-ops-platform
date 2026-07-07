"""The audit writer — one INSERT-only row per tool call (domain-free machinery).

Writes to the append-only ``audit_log`` table as the least-privilege app role (which has
INSERT but not UPDATE/DELETE — see the schema). When called inside `core.db.pool.transaction`
the audit INSERT shares the tool write's transaction, so a domain mutation and its audit row
commit together or roll back together (no committed, unaudited write).

``args_hash`` is a SHA-256 of the tool arguments as canonical (sorted-key) JSON, computed
BEFORE execution so it is present on ALLOWED, DENIED, and ERROR rows alike. The raw args are
never stored — only the hash — so the audit row is not a PII/secret sink.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from psycopg.types.json import Json

from core.db.pool import execute

# Mirrors the audit_outcome enum in the schema.
Outcome = Literal["ALLOWED", "DENIED", "ERROR", "AUTH_FAILED"]


def args_hash(args: dict[str, Any]) -> str:
    """SHA-256 of the tool args as canonical sorted-key JSON (stable across key order)."""
    canonical = json.dumps(args, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def write_audit(
    *,
    user_id: str | None,
    role: str | None,
    tool: str,
    outcome: Outcome,
    args_hash: str | None = None,
    grounded_row_ids: dict[str, list[int]] | None = None,
    latency_ms: int | None = None,
) -> None:
    """INSERT exactly one audit row. Raises if the write fails — callers must fail closed
    (never return tool data when the audit did not write)."""
    execute(
        "INSERT INTO audit_log "
        "(user_id, role, tool, args_hash, grounded_row_ids, outcome, latency_ms) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            user_id,
            role,
            tool,
            args_hash,
            Json(grounded_row_ids if grounded_row_ids is not None else {}),
            outcome,
            latency_ms,
        ),
    )
