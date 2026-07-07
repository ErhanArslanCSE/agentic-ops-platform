"""Unit tests for the audit hash-chain logic (pure, no DB)."""

from __future__ import annotations

import pytest

from core.audit.chain import chain_hash, verify_chain

pytestmark = pytest.mark.unit


def _row(id_, prev_hash, **over):
    base = {
        "id": id_,
        "ts": f"2026-07-07T00:00:{id_:02d}+00:00",
        "user_id": "sub-sales",
        "user_name": "sales",
        "role": "sales_user",
        "tool": "get_customer_profile",
        "args_hash": "abc",
        "grounded_row_ids": {"customers": [1]},
        "outcome": "ALLOWED",
        "prev_hash": prev_hash,
    }
    base.update(over)
    return base


def _build_chain(n):
    """Build n correctly-chained rows (genesis prev_hash=None)."""
    rows = []
    prev = None
    for i in range(1, n + 1):
        row = _row(i, prev, tool=f"tool_{i}")
        rows.append(row)
        prev = chain_hash(row, row["prev_hash"])
    return rows


def test_intact_chain_verifies():
    rows = _build_chain(5)
    ok, broken = verify_chain(rows)
    assert ok and broken is None


def test_genesis_must_have_null_prev_hash():
    rows = _build_chain(3)
    rows[0]["prev_hash"] = "not-null"
    ok, broken = verify_chain(rows)
    assert not ok and broken == 1


def test_tampering_a_field_breaks_the_chain_at_the_next_row():
    rows = _build_chain(5)
    # Mutate row 3's content — the break surfaces at row 4 (whose prev_hash no longer matches).
    rows[2]["outcome"] = "DENIED"
    ok, broken = verify_chain(rows)
    assert not ok and broken == 4


def test_tampering_a_prev_hash_breaks_at_that_row():
    rows = _build_chain(5)
    rows[3]["prev_hash"] = "forged"
    ok, broken = verify_chain(rows)
    assert not ok and broken == 4


def test_chain_hash_is_deterministic_and_order_independent_on_keys():
    a = _row(1, None, grounded_row_ids={"customers": [1], "issues": [2]})
    b = _row(1, None, grounded_row_ids={"issues": [2], "customers": [1]})
    assert chain_hash(a, None) == chain_hash(b, None)
