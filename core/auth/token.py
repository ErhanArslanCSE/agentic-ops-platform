"""Strict JWT access-token validation — the shared, domain-free auth primitive.

This is the validator the MCP server reuses at the tool boundary (step 08). The
load-bearing invariant (CLAUDE.md §2, RULES.md, ADR-0003): the signing algorithm is
**pinned to RS256**. `alg=none`, HMAC (`HS256`), and an unknown `kid` are all rejected.

Why this matters: if the algorithm were not pinned, an attacker who cannot sign with the
realm's private key could still forge a token — set `alg=none` (no signature) or `HS256`
using the *public* key as the HMAC secret — and it would validate. That is a full
authentication bypass. Pinning to RS256 and resolving the key strictly by `kid` from the
realm JWKS closes both. The negative cases are proved by `tests/test_jwt_validation.py`.

The JWKS *fetch* is decoupled from the *expected issuer* on purpose: a caller may reach
the JWKS over one hostname (e.g. `localhost` from the host) while the token's `iss` is the
in-network realm URL (`http://keycloak:8080/realms/<realm>`). The `issuer` argument is what
is asserted; the resolver only supplies keys.
"""

from __future__ import annotations

from typing import Any, Iterable, Protocol

import jwt

DEFAULT_ALGORITHMS: tuple[str, ...] = ("RS256",)

# The only algorithms this validator will ever accept: asymmetric signatures, where
# verification uses the *public* key and forging requires the realm's private key. This
# is a hard structural allow-list, NOT just a default — it prevents any caller (including
# the step-08 MCP boundary that reuses this function) from weakening the pin by passing a
# symmetric alg (`HS256`, which enables the RS->HS public-key confusion attack) or `none`.
_PERMITTED_ALGORITHMS: frozenset[str] = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"}
)


class SigningKeyResolver(Protocol):
    """The slice of ``jwt.PyJWKClient`` this validator depends on.

    Declaring it as a Protocol lets the deterministic unit test inject a local JWKS
    without a network round-trip, while production passes a real ``PyJWKClient``.
    """

    def get_signing_key_from_jwt(self, token: str) -> Any: ...


def validate_access_token(
    token: str,
    *,
    jwks_client: SigningKeyResolver,
    issuer: str,
    audience: str,
    algorithms: Iterable[str] = DEFAULT_ALGORITHMS,
) -> dict[str, Any]:
    """Validate a bearer token and return its claims, or raise on any failure.

    Steps, in order:
    1. Resolve the signing key by the token's ``kid`` via the JWKS. An unknown ``kid``
       raises (no key is trusted implicitly).
    2. Verify the signature under the pinned ``algorithms`` (RS256). A token whose header
       names any other algorithm — including ``none`` or ``HS256`` — is rejected before
       any signature bytes are trusted.
    3. Verify ``exp``, ``iss`` (== ``issuer``) and ``aud`` (``audience`` ∈ the ``aud``
       claim; Keycloak emits ``aud`` as an array).

    Raises:
        ValueError: if ``algorithms`` contains anything outside the asymmetric allow-list
            (e.g. ``none`` or any HMAC alg) — the pin is enforced structurally, not by a
            default a caller could override.
        jwt.PyJWTError / PyJWKClientError: on any validation or key-resolution failure.
    """
    allowed = list(algorithms)
    disallowed = {a for a in allowed if a not in _PERMITTED_ALGORITHMS}
    if disallowed or not allowed:
        raise ValueError(
            f"refusing to validate: algorithms must be a non-empty subset of "
            f"{sorted(_PERMITTED_ALGORITHMS)}; got disallowed {sorted(disallowed)}"
        )

    signing_key = jwks_client.get_signing_key_from_jwt(token)
    return jwt.decode(
        token,
        signing_key.key,
        algorithms=allowed,
        issuer=issuer,
        audience=audience,
        options={"require": ["exp", "iat", "iss"], "verify_aud": True},
    )


def roles_from_claims(claims: dict[str, Any]) -> list[str]:
    """Extract realm roles from a validated token's ``realm_access.roles``.

    Returns an empty list if absent. This reads a *validated* claims dict — it is a
    convenience accessor, not a trust boundary; authorization decisions still happen in
    the tool handler (step 08), never here.
    """
    realm_access = claims.get("realm_access") or {}
    roles = realm_access.get("roles") or []
    return [str(r) for r in roles]
