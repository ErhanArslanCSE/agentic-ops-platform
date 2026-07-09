"""The identity read-model (`users` / `user_roles`) — a login-synced MIRROR, never the authz source.

`record_identity` upserts the caller and re-syncs their role snapshot from the validated token; only
realm roles (present in the seeded `roles` reference) are kept, so a built-in Keycloak role in the
token can't violate the `user_roles.role` foreign key. Authorization is deliberately UNAFFECTED — it is
enforced from the JWT at the tool boundary (proven by the RBAC-matrix tests), never from these tables.

Env: APP_DATABASE_URL (acme_app). Cleanup runs as the DB owner (a throwaway sub the app can't DELETE).
"""

from __future__ import annotations

import subprocess

import pytest

from core.auth.context import CallerContext
from core.auth.identity import record_identity
from core.db.pool import fetch_all

pytestmark = pytest.mark.integration

_SUB = "00000000-0000-4000-8000-0000deadbeef"  # a throwaway identity, never a real Keycloak sub


def _roles() -> list[str]:
    return sorted(
        r["role"] for r in fetch_all("SELECT role FROM user_roles WHERE user_sub = %s", (_SUB,))
    )


def _owner_delete() -> None:
    # acme_app is not granted DELETE on `users`; clean the throwaway row as the DB owner.
    subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "postgres",
            "sh",
            "-c",
            f'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
            f"-c \"DELETE FROM users WHERE sub = '{_SUB}'\"",
        ],
        capture_output=True,
    )


@pytest.fixture(autouse=True)
def _clean():
    _owner_delete()
    yield
    _owner_delete()


def test_upsert_creates_user_and_syncs_roles():
    record_identity(
        CallerContext(user_id=_SUB, roles=frozenset({"support_user"}), username="probe")
    )
    rows = fetch_all("SELECT username FROM users WHERE sub = %s", (_SUB,))
    assert rows and rows[0]["username"] == "probe"
    assert _roles() == ["support_user"]


def test_resync_drops_stale_and_filters_non_realm_roles():
    record_identity(
        CallerContext(user_id=_SUB, roles=frozenset({"support_user", "admin"}), username="p1")
    )
    assert _roles() == ["admin", "support_user"]
    # Re-sync to a different set that also carries a built-in Keycloak role: stale roles are dropped,
    # the non-realm role is filtered out (FK-safe), and the username upsert updates.
    record_identity(
        CallerContext(
            user_id=_SUB, roles=frozenset({"sales_user", "offline_access"}), username="p2"
        )
    )
    assert _roles() == ["sales_user"]
    assert fetch_all("SELECT username FROM users WHERE sub = %s", (_SUB,))[0]["username"] == "p2"


def test_seeded_realm_users_match_pinned_subs():
    # The seed mirrors the realm's three users with the pinned Keycloak subs, so the login upsert
    # refreshes these rows instead of duplicating them.
    got = {
        r["username"]: r["sub"]
        for r in fetch_all(
            "SELECT username, sub FROM users WHERE username IN ('sales','support','admin')"
        )
    }
    assert got == {
        "sales": "00000000-0000-4000-8000-0000000000a1",
        "support": "00000000-0000-4000-8000-0000000000b2",
        "admin": "00000000-0000-4000-8000-0000000000c3",
    }
