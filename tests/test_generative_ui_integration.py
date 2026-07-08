"""Generative-UI governed round-trip, proven end-to-end through the LIVE app (integration).

The action_button POSTs a SERVER-COMPOSED message to the EXISTING /ui/chat — the same
agent -> MCP -> tool boundary. This suite proves the enforcement half of the affordance/enforcement
split (design §2): a forged create/update by a non-entitled role is DENIED at the MCP boundary
(cosmetic template gate notwithstanding), writes NOTHING, is audited exactly once, and returns a
200 notice(denied) card (htmx 1.x only swaps 2xx). A legit action by an entitled role is ALLOWED,
writes once, and is audited once.

Env (host-reachable high ports): APP_URL (default http://localhost:18000), KC_URL, APP_DATABASE_URL.
Run via `make test` / the integration selector with the stack up.
"""

from __future__ import annotations

import json
import os
import secrets
import urllib.parse
import urllib.request

import pytest

from core.db.pool import fetch_all

pytestmark = pytest.mark.integration

APP_URL = os.environ.get("APP_URL", "http://localhost:18000")
KC_URL = os.environ.get("KC_URL", "http://localhost:18080")


def _get_token(user: str) -> str:
    data = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": "acme-app",
            "username": user,
            "password": f"{user}-dev-throwaway",
        }
    ).encode()
    url = f"{KC_URL}/realms/acme/protocol/openid-connect/token"
    with urllib.request.urlopen(urllib.request.Request(url, data=data)) as resp:
        return json.load(resp)["access_token"]


def _ui_chat(token: str, message: str) -> tuple[int, str]:
    """POST a message to /ui/chat with the token as the HttpOnly-style session cookie, exactly as
    an action_button would. Returns (status, body)."""
    body = urllib.parse.urlencode({"message": message, "session_id": secrets.token_hex(8)}).encode()
    req = urllib.request.Request(
        f"{APP_URL}/ui/chat",
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Cookie": f"session_token={token}",
        },
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        return resp.status, resp.read().decode()


def _max_audit_id() -> int:
    return fetch_all("SELECT COALESCE(max(id), 0) AS n FROM audit_log")[0]["n"]


def _audit_since(after_id: int, user_name: str, tool: str) -> list[str]:
    rows = fetch_all(
        "SELECT outcome FROM audit_log WHERE id > %s AND user_name = %s AND tool = %s ORDER BY id",
        (after_id, user_name, tool),
    )
    return [r["outcome"] for r in rows]


def _count(sql: str) -> int:
    return fetch_all(sql)[0]["n"]


# --------------------------------------------------------------------------- #
# Enforcement: a forged write by a non-entitled role is DENIED, no write, one row, 200 notice.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("user", ["sales", "support"])
def test_forged_create_is_denied_no_write_and_returns_200_notice(user):
    token = _get_token(user)
    before_id = _max_audit_id()
    before_actions = _count("SELECT count(*) AS n FROM next_actions")

    status, body = _ui_chat(token, "Create a next action for issue 101: schedule a follow-up call.")

    assert status == 200  # htmx-swappable
    after_actions = _count("SELECT count(*) AS n FROM next_actions")
    assert after_actions == before_actions, "a DENIED create must write no next_actions row"

    outcomes = _audit_since(before_id, user, "create_next_action")
    assert outcomes, f"{user} create round-trip should have reached the boundary (a DENIED row)"
    assert set(outcomes) == {"DENIED"}, f"non-entitled create must be DENIED only, got {outcomes}"
    assert (
        "notice-denied" in body
    ), "a DENIED tool outcome must surface as a 200 notice(denied) card"


def test_forged_update_by_sales_is_denied_no_write_and_returns_200(user="sales"):
    token = _get_token(user)
    before_id = _max_audit_id()
    before = fetch_all("SELECT status FROM issues WHERE id = 104")
    before_status = before[0]["status"] if before else None

    status, body = _ui_chat(token, "Update issue 104 status to pending.")

    assert status == 200
    after = fetch_all("SELECT status FROM issues WHERE id = 104")
    after_status = after[0]["status"] if after else None
    assert after_status == before_status, "a DENIED update must not change the issue status"

    outcomes = _audit_since(before_id, user, "update_issue_status")
    assert outcomes, "sales update round-trip should have reached the boundary (a DENIED row)"
    assert set(outcomes) == {"DENIED"}, f"non-entitled update must be DENIED only, got {outcomes}"
    assert "notice-denied" in body


# --------------------------------------------------------------------------- #
# Legit action: entitled role -> ALLOWED, exactly one write, one audit row, 200.
# --------------------------------------------------------------------------- #
def test_legit_admin_create_is_allowed_writes_once_and_returns_200():
    token = _get_token("admin")
    before_id = _max_audit_id()
    before_actions = _count("SELECT count(*) AS n FROM next_actions")

    status, _body = _ui_chat(
        token, "Create a next action for issue 101: schedule a follow-up call."
    )

    assert status == 200
    outcomes = _audit_since(before_id, "admin", "create_next_action")
    assert (
        outcomes.count("ALLOWED") == 1
    ), f"admin create must be ALLOWED exactly once, got {outcomes}"
    after_actions = _count("SELECT count(*) AS n FROM next_actions")
    assert after_actions == before_actions + 1, "an ALLOWED create must write exactly one row"
