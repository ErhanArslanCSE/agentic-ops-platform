"""Unit tests for the pure tool helpers (no DB): masking, projection, ToolResult."""

from __future__ import annotations

import pytest

from core.tools.base import ToolResult, merge_row_ids
from core.tools.mask import mask_fields
from core.tools.projection import project

pytestmark = pytest.mark.unit


def test_mask_fields_masks_only_named_fields():
    record = {"id": 1, "name": "X", "email": "a@b.example"}
    masked = mask_fields(record, ("email",))
    assert masked["email"] == "***"
    assert masked["id"] == 1 and masked["name"] == "X"
    # original is untouched (returns a copy)
    assert record["email"] == "a@b.example"


def test_mask_fields_absent_field_is_noop():
    assert mask_fields({"id": 1}, ("email",)) == {"id": 1}


def test_project_returns_only_requested_fields():
    record = {"id": 1, "name": "X", "email": "a@b.example", "segment": "smb"}
    assert project(record, ("id", "name")) == {"id": 1, "name": "X"}


def test_project_skips_missing_fields():
    assert project({"id": 1}, ("id", "email")) == {"id": 1}


def test_toolresult_defaults():
    r = ToolResult(data={"x": 1})
    assert r.found is True and r.row_ids == {} and r.error is None
    nf = ToolResult(found=False, error="nope")
    assert nf.found is False and nf.data is None and nf.error == "nope"


def test_merge_row_ids_unions_without_duplicates():
    """The single grounding-merge primitive shared by the agent loop and Skills: per-table union,
    de-duplicated, order-preserving; a None delta is a no-op."""
    acc: dict[str, list[int]] = {}
    merge_row_ids(acc, {"issues": [101, 102]})
    merge_row_ids(acc, {"issues": [102, 103], "customers": [1]})
    merge_row_ids(acc, None)
    assert acc == {"issues": [101, 102, 103], "customers": [1]}


def test_merge_row_ids_skips_empty_id_lists():
    """A zero-row read grounds nothing: an empty id list must NOT create an (empty) table key,
    so `bool(grounded_row_ids)` stays False and a no-rows answer is not marked grounded."""
    acc: dict[str, list[int]] = {}
    merge_row_ids(acc, {"issues": []})
    assert acc == {}
    merge_row_ids(acc, {"issues": [101], "customers": []})
    assert acc == {"issues": [101]}
