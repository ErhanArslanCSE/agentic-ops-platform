"""Ephemeral conversation memory in Redis — conversation state ONLY, never authorization.

Keys are namespaced by the caller's ``user_id`` (derived from the validated token, not the
client), so one user can never read another's history even with a colliding session id. Each
key carries a TTL, and history is truncated to a bounded number of turns before it is handed
to the loop (cost + context-overflow control). Nothing here stores or reads a role or an
authorization decision — authz is re-derived from a freshly validated token every turn.
"""

from __future__ import annotations

import json
import os

import redis

# Only user/assistant turns are persisted (never system/tool scaffolding or authz).
_PERSISTED_ROLES = ("user", "assistant")


class SessionStore:
    def __init__(
        self, *, url: str | None = None, ttl_seconds: int = 3600, max_turns: int = 10
    ) -> None:
        self._redis = redis.Redis.from_url(url or os.environ["REDIS_URL"], decode_responses=True)
        self._ttl = ttl_seconds
        self._max_messages = max_turns * 2  # a turn ~= one user + one assistant message

    def _key(self, user_id: str, session_id: str) -> str:
        # Namespaced by user_id first — cross-user isolation regardless of session_id.
        return f"session:{user_id}:{session_id}"

    def load(self, user_id: str, session_id: str) -> list[dict]:
        """Return the (truncated) prior conversation for this user's session."""
        raw = self._redis.get(self._key(user_id, session_id))
        history = json.loads(raw) if raw else []
        return history[-self._max_messages :]

    def save(self, user_id: str, session_id: str, messages: list[dict]) -> None:
        """Persist only the user/assistant turns, truncated, with a TTL."""
        turns = [
            {"role": m["role"], "content": m.get("content") or ""}
            for m in messages
            if m.get("role") in _PERSISTED_ROLES and m.get("content")
        ]
        self._redis.set(
            self._key(user_id, session_id),
            json.dumps(turns[-self._max_messages :]),
            ex=self._ttl,
        )
