"""Integration tests for the 5 domain tools against the live seeded DB.

Run via `make test` (needs the stack up + a host-reachable APP_DATABASE_URL for acme_app,
and a freshly seeded DB — `make reset`). These call the tools directly, no agent, and assert
row-ids, the field mask, fuzzy match, and clean not-found handling.
"""

from __future__ import annotations

import pytest

from core.auth.context import CallerContext
from domains.acme.tools.definitions import (
    create_next_action,
    get_customer_profile,
    get_open_issues,
    summarize_issue_history,
    update_issue_status,
)

pytestmark = pytest.mark.integration

SALES = CallerContext(user_id="sales", roles=frozenset({"sales_user"}))
SUPPORT = CallerContext(user_id="support", roles=frozenset({"support_user"}))
ADMIN = CallerContext(user_id="admin", roles=frozenset({"admin"}))


# ---- get_customer_profile: exact, fuzzy, not-found, mask ----


def test_get_customer_profile_exact():
    r = get_customer_profile(SUPPORT, "Meridian Retail Group")
    assert r.found and r.data["match_type"] == "exact"
    assert r.row_ids == {"customers": [1]}


def test_get_customer_profile_fuzzy_typo():
    # A misspelled name must still resolve via the lexical trigram fallback.
    r = get_customer_profile(SUPPORT, "Meridian Retail Groop")
    assert r.found and r.data["match_type"] == "fuzzy"
    assert r.row_ids == {"customers": [1]}


def test_get_customer_profile_near_duplicate_resolves_to_best_match():
    # "Cascade Industries" vs "Cascade Industrial" — a near-dup pair; the exact name wins.
    r = get_customer_profile(SUPPORT, "Cascade Industries")
    assert r.found and r.data["match_type"] == "exact"
    assert r.row_ids == {"customers": [3]}


def test_get_customer_profile_ambiguous_fuzzy_is_reported_not_guessed():
    # A bare "Cascade" is a near-tie between the two Cascade customers — reported as AMBIGUOUS,
    # not silently resolved to one (which could be the wrong company).
    r = get_customer_profile(SUPPORT, "Cascade")
    assert r.found is False and "ambiguous" in (r.error or "")
    assert set(r.data.get("candidates", [])) == {"Cascade Industries", "Cascade Industrial"}


def test_get_customer_profile_not_found_is_clean():
    r = get_customer_profile(SUPPORT, "No Such Company Ltd")
    assert r.found is False and r.error and r.row_ids == {}


def test_get_customer_profile_email_masked_for_sales_only():
    sales_view = get_customer_profile(SALES, "Meridian Retail Group")
    support_view = get_customer_profile(SUPPORT, "Meridian Retail Group")
    assert sales_view.data["email"] == "***"
    assert support_view.data["email"] == "ops@meridian-retail.example"
    # masking must not affect the grounded row-ids
    assert sales_view.row_ids == support_view.row_ids == {"customers": [1]}


# ---- get_open_issues ----


def test_get_open_issues_returns_only_open():
    r = get_open_issues(SALES, "Meridian Retail Group")
    assert r.found
    ids = {i["id"] for i in r.data["open_issues"]}
    assert ids == {101, 102}  # 103 & 122 pending, 139 resolved, 133 closed -> excluded
    assert set(r.row_ids["issues"]) == {101, 102}
    assert all(i["status"] == "open" for i in r.data["open_issues"])


def test_get_open_issues_unknown_customer_not_found():
    assert get_open_issues(SALES, "No Such Company").found is False


# ---- summarize_issue_history ----


def test_summarize_issue_history_returns_raw_ordered_history():
    r = summarize_issue_history(SUPPORT, 102)
    assert r.found
    ids = [u["id"] for u in r.data["updates"]]
    assert ids == sorted(ids)  # time-ordered
    assert set(r.row_ids["issue_updates"]) == set(ids)
    assert r.row_ids["issues"] == [102]


def test_summarize_issue_history_not_found():
    assert summarize_issue_history(SUPPORT, 999999).found is False


# ---- update_issue_status (write) ----


def test_update_issue_status_writes_and_grounds():
    r = update_issue_status(SUPPORT, 104, "pending")
    assert r.found and r.data["status"] == "pending"
    assert r.row_ids == {"issues": [104]}


def test_update_issue_status_invalid_status_rejected_before_write():
    r = update_issue_status(SUPPORT, 104, "banana")
    assert r.found is False and "invalid status" in r.error


def test_update_issue_status_invalid_transition_rejected():
    # Issue 105 is 'resolved'; resolved -> pending is not an allowed transition.
    r = update_issue_status(SUPPORT, 105, "pending")
    assert r.found is False and "invalid transition" in r.error


def test_update_issue_status_unknown_issue_not_found():
    assert update_issue_status(SUPPORT, 999999, "open").found is False


# ---- create_next_action (write) ----


def test_create_next_action_writes_and_grounds():
    r = create_next_action(ADMIN, 101, "Follow up with the customer.")
    assert r.found
    assert r.data["created_by"] == "admin"
    assert r.row_ids["issues"] == [101]
    assert len(r.row_ids["next_actions"]) == 1


def test_create_next_action_unknown_issue_not_found():
    assert create_next_action(ADMIN, 999999, "x").found is False
