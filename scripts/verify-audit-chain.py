#!/usr/bin/env python3
"""verify-audit-chain.py — prove the audit_log hash-chain is intact (content tamper-evidence).

Walks audit_log in id order and checks each row's prev_hash against the chain hash of the row
before it (core.audit.chain). A privileged DBA who mutates a row's content cannot repair the
chain without recomputing every subsequent hash, so tampering surfaces here as a break at the
first affected row.

Reads the trail via the app role (APP_DATABASE_URL, which has SELECT). Exit 0 = intact, 1 =
broken (prints the offending row id).
"""

from __future__ import annotations

import sys

from core.audit.chain import verify_chain
from core.db.pool import fetch_all


def main() -> None:
    rows = fetch_all(
        "SELECT id, ts, user_id, user_name, role, tool, args_hash, grounded_row_ids, outcome, prev_hash "
        "FROM audit_log ORDER BY id"
    )
    ok, broken_id = verify_chain(rows)
    if ok:
        print(f"AUDIT CHAIN: intact ({len(rows)} rows).")
        sys.exit(0)
    print(
        f"AUDIT CHAIN: BROKEN — row id={broken_id}'s prev_hash does not match the row before it. "
        f"A content edit surfaces at the NEXT row's link, so the tampering is in row {broken_id} "
        f"or its immediate predecessor."
    )
    sys.exit(1)


if __name__ == "__main__":
    main()
