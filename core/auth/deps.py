"""FastAPI wiring for Keycloak bearer validation and role-based guards.

Cache boundary (deliberate and load-bearing):
  * the JWKS client is cached — it memoises the realm's public signing KEYS, which rotate
    rarely; caching them avoids a network fetch per request.
  * the authorization DECISION is never cached — `get_caller` re-validates the bearer token
    (signature, exp, iss, aud) and re-derives roles on EVERY request, so an expired or
    revoked token stops working immediately. Nothing here reads a role from a session or
    from Redis.

`require_roles` is the HTTP guard; it delegates the actual role check to the shared
`core.auth.context.assert_roles`, the same function the step-08 MCP tool boundary uses —
one authorization check, not a parallel copy.
"""

from __future__ import annotations

from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from core.auth.config import AuthConfig, load_auth_config
from core.auth.context import AuthorizationError, CallerContext, assert_roles
from core.auth.token import roles_from_claims, validate_access_token

# auto_error=False so a missing/blank header yields our own clear 401, not a bare 403.
_bearer = HTTPBearer(auto_error=False)


@lru_cache
def get_auth_config() -> AuthConfig:
    """Cached auth config (issuer/audience/JWKS URL). Overridable in tests."""
    return load_auth_config()


@lru_cache
def get_jwks_client() -> jwt.PyJWKClient:
    """Cached JWKS client — caches the realm signing KEYS, not any auth decision."""
    return jwt.PyJWKClient(get_auth_config().jwks_url)


def get_caller(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    jwks_client: jwt.PyJWKClient = Depends(get_jwks_client),
    config: AuthConfig = Depends(get_auth_config),
) -> CallerContext:
    """Validate the bearer token freshly and return the caller. Distinct 401s per failure.

    Reuses `validate_access_token` with NO `algorithms` argument, inheriting its RS256 pin
    (alg=none / HS256 / unknown-kid are rejected there). This authorization is re-derived
    every request — never from session/cache.
    """
    if credentials is None or not credentials.credentials:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
    try:
        claims = validate_access_token(
            credentials.credentials,
            jwks_client=jwks_client,
            issuer=config.issuer,
            audience=config.audience,
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token expired")
    except jwt.InvalidIssuerError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token issuer")
    except jwt.InvalidAudienceError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token audience")
    except jwt.InvalidAlgorithmError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unacceptable token algorithm")
    except (jwt.PyJWTError, jwt.exceptions.PyJWKClientError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token")
    # Note: a ValueError from validate_access_token means a caller passed a disallowed
    # algorithm set — a programming error, not a token problem. get_caller never passes
    # `algorithms`, so it can't happen here; if it ever did we let it surface as a 500
    # rather than mask a config bug as an auth-shaped 401.

    # Identity key is the IMMUTABLE `sub` (a username can be renamed/reused); a validly-signed
    # token without it is rejected rather than defaulting to an unattributable caller.
    user_id = claims.get("sub")
    if not user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token missing caller identity (sub)")
    return CallerContext(
        user_id=user_id,
        roles=frozenset(roles_from_claims(claims)),
        username=claims.get("preferred_username"),
    )


def require_roles(*required: str):
    """Return a FastAPI dependency that admits callers holding ANY of `required` (else 403).

    The role check itself is `core.auth.context.assert_roles` — shared with the tool layer.
    """

    def guard(caller: CallerContext = Depends(get_caller)) -> CallerContext:
        try:
            assert_roles(caller, *required)
        except AuthorizationError:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "insufficient role")
        return caller

    return guard
