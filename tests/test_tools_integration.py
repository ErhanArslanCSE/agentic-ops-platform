"""Integration tests for the domain tools against the live seeded DB.

Run via `make test` (needs the stack up + a host-reachable APP_DATABASE_URL for acme_app,
and a freshly seeded DB — `make reset`). These call the tools directly, no agent, and assert
row-ids, the field mask, fuzzy match, lifecycle writes, and clean not-found handling.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from core.auth.context import CallerContext
from core.db.pool import fetch_all
from domains.acme.sla_policy import evaluate_sla
from domains.acme.tools.definitions import (
    _MAX_NOTE_LEN,
    add_issue_update,
    complete_next_action,
    create_next_action,
    escalate_issue,
    get_customer_profile,
    get_open_issues,
    get_queue_summary,
    list_next_actions,
    summarize_issue_history,
    update_issue_status,
)

pytestmark = pytest.mark.integration

SALES = CallerContext(user_id="sales", roles=frozenset({"sales_user"}), username="sales")
SUPPORT = CallerContext(user_id="support", roles=frozenset({"support_user"}), username="support")
ADMIN = CallerContext(user_id="admin", roles=frozenset({"admin"}), username="admin")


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
    # F10: the pre-mask has_contact_email flag is role-INDEPENDENT — sales sees the email masked to
    # "***" yet the flag is still True (computed from the raw row before masking), so a downstream
    # consumer never has to (wrongly) infer presence from the masked field.
    assert sales_view.data["has_contact_email"] is True
    assert support_view.data["has_contact_email"] is True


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


def test_get_open_issues_resolves_a_typo_like_get_customer_profile():
    # F17: get_open_issues resolves the customer name through the SAME shared resolver as
    # get_customer_profile, so a typo yields the SAME existence answer (no contradiction where the
    # profile fuzzy-hits but get_open_issues reports not-found).
    typo = "Meridian Retail Groop"
    prof = get_customer_profile(SALES, typo)
    issues = get_open_issues(SALES, typo)
    assert prof.found and prof.data["match_type"] == "fuzzy"
    assert issues.found, "the same typo must resolve for get_open_issues too"
    assert {i["id"] for i in issues.data["open_issues"]} == {101, 102}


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


def test_create_next_action_accepts_optional_due_at():
    r = create_next_action(ADMIN, 101, "Time-boxed follow up.", due_at="2099-01-01T00:00:00Z")
    assert r.found and r.data["due_at"] == "2099-01-01T00:00:00Z"
    new_id = r.row_ids["next_actions"][0]
    stored = fetch_all("SELECT due_at FROM next_actions WHERE id = %s", (new_id,))[0]["due_at"]
    assert stored is not None


@pytest.mark.parametrize("bad", ["", "next Friday", "2026-13-01", "2026-02-30"])
def test_create_next_action_rejects_malformed_due_at_before_writing(bad):
    # F16: a malformed due_at is a clean found=False (actionable message) BEFORE any write — not an
    # opaque ERROR from a rolled-back INSERT that gives the agent nothing to act on.
    before = fetch_all("SELECT count(*) AS n FROM next_actions WHERE issue_id = 101")[0]["n"]
    r = create_next_action(ADMIN, 101, "x", due_at=bad)
    assert r.found is False and "due_at" in (r.error or ""), f"{bad!r} must be rejected"
    after = fetch_all("SELECT count(*) AS n FROM next_actions WHERE issue_id = 101")[0]["n"]
    assert after == before, "a rejected due_at must write nothing"


# ---- list_next_actions (read, all roles) ----


def test_list_next_actions_flags_the_overdue_action_on_issue_101():
    r = list_next_actions(SALES, 101)
    assert r.found
    assert r.row_ids["issues"] == [101]
    by_id = {a["id"]: a for a in r.data["next_actions"]}
    # 5002 is the seeded OPEN + OVERDUE demo target (due 9 days ago).
    assert 5002 in by_id, "the overdue demo action 5002 must be present on issue 101"
    assert by_id[5002]["status"] == "open" and by_id[5002]["overdue"] is True
    assert set(r.row_ids["next_actions"]) == set(by_id)


def test_list_next_actions_unknown_issue_not_found():
    assert list_next_actions(SALES, 999999).found is False


# ---- complete_next_action (write, idempotent) ----


def test_complete_next_action_lifecycle_and_idempotent():
    # Create a fresh disposable action so the open->done transition is tested independently of
    # test ordering (the seeded throwaway 5009 is also exercised by the RBAC matrix cell).
    created = create_next_action(ADMIN, 101, "[test] disposable action to complete.")
    action_id = created.row_ids["next_actions"][0]

    r = complete_next_action(ADMIN, action_id)
    assert r.found and r.data["status"] == "done" and r.data["already_done"] is False
    assert r.data["done_by"] == "admin"
    assert r.row_ids == {"next_actions": [action_id]}
    row = fetch_all(
        "SELECT status, done_at, done_by FROM next_actions WHERE id = %s", (action_id,)
    )[0]
    assert row["status"] == "done" and row["done_at"] is not None and row["done_by"] == "admin"

    # Idempotent: completing an already-done action is a clean no-op.
    again = complete_next_action(ADMIN, action_id)
    assert again.found and again.data["status"] == "done" and again.data["already_done"] is True


def test_complete_next_action_unknown_not_found():
    assert complete_next_action(ADMIN, 999999).found is False


# ---- escalate_issue (write, idempotent on the null->set transition) ----


def test_escalate_issue_sets_state_and_writes_one_note_idempotently():
    # 110 is an OPEN, un-escalated, low-priority issue in the seed. Escalating it raises priority
    # to urgent and writes exactly one escalation note; a repeat call is a no-op.
    r = escalate_issue(SUPPORT, 110, "Customer pushing for a fix.")
    assert r.found and r.data["escalated"] is True
    assert r.row_ids["issues"] == [110]
    issue = fetch_all("SELECT priority, escalated_at FROM issues WHERE id = 110")[0]
    assert issue["escalated_at"] is not None
    assert issue["priority"] == "urgent"  # raised from low
    esc_note_sql = "SELECT count(*) AS n FROM issue_updates WHERE issue_id = 110 AND note LIKE %s"
    note_count = fetch_all(esc_note_sql, ("Escalated by %",))[0]["n"]
    assert note_count == 1, "exactly one escalation note on the null->set transition"

    # Idempotent rerun: no second note, timestamp unchanged, still urgent.
    before_ts = issue["escalated_at"]
    r2 = escalate_issue(SUPPORT, 110, "second call")
    assert r2.found and r2.data["already_escalated"] is True
    assert "issue_updates" not in r2.row_ids  # no note on a no-op
    after = fetch_all("SELECT priority, escalated_at FROM issues WHERE id = 110")[0]
    assert after["escalated_at"] == before_ts and after["priority"] == "urgent"
    note_count_after = fetch_all(esc_note_sql, ("Escalated by %",))[0]["n"]
    assert note_count_after == 1, "a repeat escalation must not duplicate the note"


def test_escalate_issue_unknown_not_found():
    assert escalate_issue(SUPPORT, 999999, "x").found is False


def test_escalate_issue_rejects_a_settled_issue():
    # F6: you do not escalate a resolved/closed ticket. 105 is resolved + un-escalated in the seed;
    # the guard is a clean found=False and writes nothing (no escalated_at, no note).
    before = fetch_all("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 105")[0]["n"]
    r = escalate_issue(SUPPORT, 105, "should be rejected")
    assert r.found is False and "resolved" in (r.error or "")
    row = fetch_all("SELECT escalated_at FROM issues WHERE id = 105")[0]
    assert row["escalated_at"] is None, "a rejected escalation must not stamp escalated_at"
    after = fetch_all("SELECT count(*) AS n FROM issue_updates WHERE issue_id = 105")[0]["n"]
    assert after == before, "a rejected escalation must not write a note"


def test_escalation_anchor_prevents_sla_born_breach_cross_tool():
    # F18 (escalate -> SLA cross-tool): issue 113 is a SEEDED escalated urgent issue — opened ~2d
    # ago but escalated only ~12h ago. Its urgent SLA (24h) must measure from the escalation anchor
    # (within), NOT opened_at (~48h, which would falsely read a born-breach the instant it escalated).
    row = fetch_all("SELECT priority, opened_at, escalated_at FROM issues WHERE id = 113")[0]
    assert row["priority"] == "urgent" and row["escalated_at"] is not None
    now = datetime.now(timezone.utc)
    anchored = evaluate_sla(
        priority=row["priority"],
        opened_at=row["opened_at"],
        escalated_at=row["escalated_at"],
        now=now,
    )
    born = evaluate_sla(priority=row["priority"], opened_at=row["opened_at"], now=now)
    assert anchored["breached"] is False, "urgent SLA must measure from the escalation anchor"
    assert born["breached"] is True, "measured from opened_at it WOULD (wrongly) read breached"


# ---- add_issue_update (write) ----


def test_add_issue_update_inserts_and_grounds():
    r = add_issue_update(SUPPORT, 104, "Chased the customer's IT team for the allowlist.")
    assert r.found
    new_id = r.data["id"]
    assert r.row_ids == {"issues": [104], "issue_updates": [new_id]}
    row = fetch_all("SELECT issue_id, author, note FROM issue_updates WHERE id = %s", (new_id,))[0]
    assert row["issue_id"] == 104 and row["author"] == "support"


def test_add_issue_update_caps_note_length():
    r = add_issue_update(SUPPORT, 104, "x" * (_MAX_NOTE_LEN + 500))
    assert r.found and len(r.data["note"]) == _MAX_NOTE_LEN
    stored = fetch_all(
        "SELECT length(note) AS n FROM issue_updates WHERE id = %s", (r.data["id"],)
    )[0]["n"]
    assert stored == _MAX_NOTE_LEN


def test_add_issue_update_unknown_issue_not_found():
    assert add_issue_update(SUPPORT, 999999, "x").found is False


# ---- get_queue_summary (zero-arg read) ----


def test_get_queue_summary_aggregates_the_board():
    r = get_queue_summary(SUPPORT)
    assert r.found
    d = r.data
    # Board-wide status counts cover the whole board; the open queue drives the rest.
    assert d["by_status"].get("open", 0) >= 1
    assert d["open_count"] == sum(d["by_priority"].values())
    assert d["open_count"] == sum(d["category_breakdown"].values())
    assert d["escalated_count"] >= 1  # >=1 open escalated issue seeded
    assert d["sla_breach_count"] >= 1  # >=1 breaching open issue seeded
    assert d["oldest_open_id"] is not None and d["oldest_open_at"] is not None
    assert d["sla_targets_hours"]["urgent"] == 24
    # Grounded to the counted open-issue ids (the "traceable to rows" pillar).
    assert len(r.row_ids["issues"]) == d["open_count"]
    # The category breakdown (top-problem-areas KPI) only uses governed enum labels.
    assert set(d["category_breakdown"]) <= {"api-errors", "latency", "billing", "auth", "other"}
