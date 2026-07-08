"""Session-IDOR defenses proven against real Redis (integration).

Two layers close "user A reads user B's conversation by passing B's session_id":
  1. keys namespaced by the immutable user_id (sub) — a colliding session_id reaches only the
     caller's OWN namespace;
  2. an owner stamp asserted on load — any weakening of the key still fails closed (403).

Env: REDIS_URL (redis://localhost:16379/0 — the host port the committed compose publishes).
"""

from __future__ import annotations

import json

import pytest

from core.memory.session import SessionOwnershipError, SessionStore

pytestmark = pytest.mark.integration

SID = "shared-session-id"


def test_namespace_isolates_two_users_with_the_same_session_id():
    store = SessionStore()
    store.save("user-A-sub", SID, [{"role": "user", "content": "A's secret question"}])

    # B passes A's exact session_id — but reaches only B's own (empty) namespace, never A's.
    assert store.load("user-B-sub", SID) == []
    a_history = store.load("user-A-sub", SID)
    assert a_history and a_history[0]["content"] == "A's secret question"


def test_owner_stamp_rejects_a_mismatched_record():
    """Defense-in-depth: if a record ever lands under a caller's key with a different owner
    (a key-scheme regression, tampering), load fails closed rather than leaking it."""
    store = SessionStore()
    # Forge a record owned by A directly under B's key, bypassing the namespaced save().
    store._redis.set(
        store._key("victim-B-sub", SID),
        json.dumps({"owner": "attacker-A-sub", "messages": [{"role": "user", "content": "leak"}]}),
    )
    with pytest.raises(SessionOwnershipError):
        store.load("victim-B-sub", SID)
