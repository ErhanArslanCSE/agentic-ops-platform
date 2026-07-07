"""The audit-trail hash-chain — content tamper-evidence on top of DB-level immutability.

Each `audit_log` row stores a `prev_hash`: a SHA-256 over the PREVIOUS row's chained fields
plus that previous row's own `prev_hash`. Because every link depends on all prior links,
mutating any row's content (even by a privileged DBA who can bypass the INSERT-only grant)
breaks the chain from that row onward — which `verify_chain` detects and localises.

This is content-tamper-EVIDENCE, not prevention: the app role still cannot UPDATE/DELETE at
all (the DB privilege model), and a DBA who edits a row cannot silently repair the chain
without recomputing every subsequent hash. These are pure functions (no DB) so the logic is
unit-tested independently of the live trail.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence

# The row fields covered by the chain hash: the security-relevant record of who did what,
# with what outcome, and WHEN. `ts` is included so an in-chain timestamp forgery breaks the
# chain (an owner can still forge `ts` on a full-tail rewrite — see the schema's grant note).
# `latency_ms` and `id` are excluded as incidental/environmental.
CHAINED_FIELDS: tuple[str, ...] = (
    "ts",
    "user_id",
    "user_name",
    "role",
    "tool",
    "args_hash",
    "grounded_row_ids",
    "outcome",
)


def chain_hash(row: Mapping[str, Any], prev_hash: str | None) -> str:
    """The chain link for `row`: SHA-256 of its chained fields + its own `prev_hash`.

    A row's stored `prev_hash` must equal `chain_hash(previous_row, previous_row.prev_hash)`.
    """
    payload = {field: row.get(field) for field in CHAINED_FIELDS}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256()
    digest.update(canonical.encode())
    digest.update((prev_hash or "").encode())
    return digest.hexdigest()


def verify_chain(rows: Sequence[Mapping[str, Any]]) -> tuple[bool, int | None]:
    """Verify rows (ordered by ascending id). Returns (ok, first_broken_row_id).

    The genesis row must have prev_hash = NULL; each later row's prev_hash must equal the
    chain hash of the row before it. On the first mismatch, returns that row's id.
    """
    expected_prev: str | None = None
    for row in rows:
        if row["prev_hash"] != expected_prev:
            return False, int(row["id"])
        expected_prev = chain_hash(row, row["prev_hash"])
    return True, None
