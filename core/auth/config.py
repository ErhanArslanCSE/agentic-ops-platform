"""Auth configuration, loaded from the environment with startup fail-fast.

The validated-token contract (issuer, audience, JWKS URL) is read once at startup so a
misconfiguration surfaces as a clear boot error, not a deep failure at the first request.
The signing algorithm is deliberately NOT read from config — it is pinned to RS256 in
`core.auth.token`, which must not be widened from here (that pin is the auth invariant).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

# The environment variables that must be present for token validation to work.
_REQUIRED = ("JWT_ISSUER", "JWT_AUDIENCE", "KEYCLOAK_JWKS_URL")


@dataclass(frozen=True, slots=True)
class AuthConfig:
    issuer: str
    audience: str
    jwks_url: str


def load_auth_config() -> AuthConfig:
    """Read + validate the auth config, or raise RuntimeError naming what's missing.

    Called at app startup (fail-fast). Note: the LLM key is intentionally NOT required
    here — the app must boot healthy without it (ADR/step-03); only the auth contract is.
    """
    missing = [name for name in _REQUIRED if not os.environ.get(name)]
    if missing:
        raise RuntimeError(
            "missing required auth environment variables: "
            + ", ".join(missing)
            + " (copy .env.example to .env)"
        )
    return AuthConfig(
        issuer=os.environ["JWT_ISSUER"],
        audience=os.environ["JWT_AUDIENCE"],
        jwks_url=os.environ["KEYCLOAK_JWKS_URL"],
    )
