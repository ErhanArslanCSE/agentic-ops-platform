"""Ephemeral conversation memory in Redis — conversation state ONLY, never authorization.

Two layers close the session-IDOR (one user reading another's conversation by passing their
``session_id``): (1) keys are namespaced by the caller's ``user_id`` (the immutable Keycloak
``sub``, derived from the validated token, not the client) — a colliding ``session_id`` reaches
only the caller's OWN namespace; (2) each record also stamps its ``owner`` and ``load`` asserts
it matches, so any future weakening of the key still fails closed (raises `SessionOwnershipError`
→ the caller sees a 403, audited). Each key carries a TTL, and history is truncated to a bounded
number of turns. Nothing here stores or reads a role or an authorization decision — authz is
re-derived from a freshly validated token every turn.
"""

from __future__ import annotations

import json
import os

import redis

# Only user/assistant turns are persisted (never system/tool scaffolding or authz).
_PERSISTED_ROLES = ("user", "assistant")


class SessionOwnershipError(Exception):
    """A session record's stamped owner does not match the requesting caller."""


class SessionStore:
    def __init__(
        self, *, url: str | None = None, ttl_seconds: int = 3600, max_turns: int = 10
    ) -> None:
        # Bounded socket timeouts so a down/slow Redis fails fast (a couple of seconds) instead of
        # hanging the caller; the agent loop degrades to no history rather than returning a 500.
        self._redis = redis.Redis.from_url(
            url or os.environ["REDIS_URL"],
            decode_responses=True,
            socket_timeout=2,
            socket_connect_timeout=2,
        )
        self._ttl = ttl_seconds
        self._max_messages = max_turns * 2  # a turn ~= one user + one assistant message

    def _key(self, user_id: str, session_id: str) -> str:
        # Namespaced by user_id first — cross-user isolation regardless of session_id.
        return f"session:{user_id}:{session_id}"

    def load(self, user_id: str, session_id: str) -> list[dict]:
        """Return the (truncated) prior conversation for this user's session. Raises
        `SessionOwnershipError` if a record exists whose owner is not this caller."""
        raw = self._redis.get(self._key(user_id, session_id))
        if not raw:
            return []
        record = json.loads(raw)
        # Fail CLOSED: a record that isn't a dict owned by exactly this caller (mismatched,
        # missing, or a legacy/forged shape) is rejected, never returned.
        if not isinstance(record, dict) or record.get("owner") != user_id:
            raise SessionOwnershipError(session_id)
        return record.get("messages", [])[-self._max_messages :]

    def save(self, user_id: str, session_id: str, messages: list[dict]) -> None:
        """Persist only the user/assistant turns, truncated, with a TTL, stamped with owner."""
        turns = [
            {"role": m["role"], "content": m.get("content") or ""}
            for m in messages
            if m.get("role") in _PERSISTED_ROLES and m.get("content")
        ]
        self._redis.set(
            self._key(user_id, session_id),
            json.dumps({"owner": user_id, "messages": turns[-self._max_messages :]}),
            ex=self._ttl,
        )
