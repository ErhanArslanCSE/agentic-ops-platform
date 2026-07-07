"""Caller identity + the role-check primitive shared across the request and tool layers.

`CallerContext` is the typed result of validating a bearer token. `assert_roles` is the
pure authorization predicate — no framework — reused by the FastAPI route guard
(`core.auth.deps.require_roles`) and, in step 08, by the MCP tool handlers. Keeping the
check in one place means the request layer and the tool boundary can never drift.

Authorization is ALWAYS derived from a freshly validated token (see `core.auth.deps`),
never from session or cache state.
"""

from __future__ import annotations

from dataclasses import dataclass


class AuthorizationError(Exception):
    """Raised when a caller lacks a required role. Framework-agnostic on purpose so the
    tool layer can catch it without importing HTTP concerns."""


@dataclass(frozen=True, slots=True)
class CallerContext:
    """The validated caller: their identity and the roles carried by the token.

    `user_id` is the IMMUTABLE Keycloak `sub` (used as the audit/session identity key — a
    username can be renamed or reused, which would collide identities). `username` is the
    `preferred_username`, a human-readable display label only, never an identity key.
    """

    user_id: str
    roles: frozenset[str]
    username: str | None = None

    def has_any(self, *required: str) -> bool:
        return bool(self.roles.intersection(required))


def assert_roles(caller: CallerContext, *required: str) -> None:
    """Require the caller to hold at least one of `required` (ANY-of semantics).

    Raises AuthorizationError if not. This is the single authorization check; both the
    HTTP guard and the tool boundary call it, so a role decision is made the same way
    everywhere. It never consults anything but the already-validated `caller`.
    """
    if not required:
        raise ValueError("assert_roles requires at least one role")
    if not caller.has_any(*required):
        raise AuthorizationError(
            f"caller {caller.user_id!r} lacks any of the required roles {sorted(required)}"
        )
