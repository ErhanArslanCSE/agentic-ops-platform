"""Unit tests for the single-sourced issue-status vocabulary (F14).

The status labels must live in ONE ordered constant and everything else be DERIVED from it — the
membership frozenset AND the args_schema enum (which becomes the MCP ``Literal[...]`` hard gate).
Otherwise adding a status to one and forgetting the other silently produces dead code with a green
suite. The DB-label half of the contract (enum == the ``issue_status`` enum) is asserted against the
live DB in tests/test_seed_contract.py.
"""

from __future__ import annotations

import os

os.environ.setdefault("DOMAIN", "acme")

import pytest  # noqa: E402

from domains.acme.tools.definitions import (  # noqa: E402
    TOOLS,
    VALID_STATUSES,
    _ALLOWED_TRANSITIONS,
    _VALID_STATUSES,
)

pytestmark = pytest.mark.unit


def test_frozenset_and_enum_are_derived_from_the_one_constant():
    assert _VALID_STATUSES == frozenset(VALID_STATUSES)
    enum = TOOLS["update_issue_status"].args_schema["properties"]["status"]["enum"]
    # The MCP Literal gate is derived from the SAME ordered constant (order + membership).
    assert enum == list(VALID_STATUSES)
    assert frozenset(enum) == _VALID_STATUSES


def test_transition_table_only_references_valid_statuses():
    # A transition can never name a status outside the one vocabulary.
    assert set(_ALLOWED_TRANSITIONS) == _VALID_STATUSES
    for from_status, targets in _ALLOWED_TRANSITIONS.items():
        assert (
            targets <= _VALID_STATUSES
        ), f"{from_status} -> {targets - _VALID_STATUSES} is unknown"
