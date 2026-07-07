"""The audit writer — one INSERT-only row per tool call (domain-free machinery).

Writes to the append-only ``audit_log`` table as the least-privilege app role (which has
INSERT but not UPDATE/DELETE — see the schema). When called inside `core.db.pool.transaction`
the audit INSERT shares the tool write's transaction, so a domain mutation and its audit row
commit together or roll back together (no committed, unaudited write).

``args_hash`` is a SHA-256 of the tool arguments as canonical (sorted-key) JSON, computed
BEFORE execution so it is present on ALLOWED, DENIED, and ERROR rows alike. The raw args are
never stored — only the hash — so the audit row is not a PII/secret sink.

Each row also stores a ``prev_hash`` linking it to the previous row (see `core.audit.chain`),
so content tampering is EVIDENT (verify with ``make verify-audit-chain``) on top of the
DB-level immutability. Writes take a transaction advisory lock so concurrent audit writes
serialize and the chain cannot fork.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from psycopg.types.json import Json

from core.audit.chain import CHAINED_FIELDS, chain_hash
from core.db.pool import execute, fetch_one

# Mirrors the audit_outcome enum in the schema.
Outcome = Literal["ALLOWED", "DENIED", "ERROR", "AUTH_FAILED"]

# Fixed key for the per-transaction advisory lock that serializes audit inserts.
_AUDIT_LOCK_KEY = 0x4155444954  # "AUDIT"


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
    """INSERT exactly one audit row, chained to the previous row. Raises if the write fails —
    callers must fail closed (never return tool data when the audit did not write)."""
    # Serialize audit writes for the lifetime of the (ambient) transaction so the read-last +
    # insert is atomic and the hash-chain can't fork under concurrency.
    execute("SELECT pg_advisory_xact_lock(%s)", (_AUDIT_LOCK_KEY,))

    fields = ", ".join(CHAINED_FIELDS)
    last = fetch_one(f"SELECT {fields}, prev_hash FROM audit_log ORDER BY id DESC LIMIT 1")
    prev_hash = chain_hash(last, last["prev_hash"]) if last is not None else None

    execute(
        "INSERT INTO audit_log "
        "(user_id, role, tool, args_hash, grounded_row_ids, outcome, latency_ms, prev_hash) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            user_id,
            role,
            tool,
            args_hash,
            Json(grounded_row_ids if grounded_row_ids is not None else {}),
            outcome,
            latency_ms,
            prev_hash,
        ),
    )
