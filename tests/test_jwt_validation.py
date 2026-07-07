"""Deterministic unit tests for the RS256-pinned JWT validator (core.auth.token).

These prove the load-bearing authentication invariant WITHOUT a live Keycloak: a
locally-generated RSA keypair mints both a genuine RS256 token and the forgeries an
attacker would try. The forged-algorithm and unknown-`kid` tokens MUST be rejected —
otherwise the validator would be an authentication bypass. `scripts/inspect-token.py`
runs the same positive/negative shape against the real realm end-to-end.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWKSet
from jwt.algorithms import RSAAlgorithm

from core.auth.token import validate_access_token

pytestmark = pytest.mark.unit

ISSUER = "http://keycloak:8080/realms/acme"
AUDIENCE = "acme-app"
KID = "test-key-1"


@pytest.fixture(scope="module")
def private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def resolver(private_key: rsa.RSAPrivateKey):
    """A local stand-in for jwt.PyJWKClient backed by the test public key."""
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": KID, "alg": "RS256", "use": "sig"})
    jwkset = PyJWKSet.from_dict({"keys": [jwk]})

    class LocalResolver:
        def get_signing_key_from_jwt(self, token: str):
            kid = jwt.get_unverified_header(token).get("kid")
            for key in jwkset.keys:
                if key.key_id == kid:
                    return key
            raise jwt.exceptions.PyJWKClientError(f"no signing key for kid={kid!r}")

    return LocalResolver()


def _claims(**overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    base = {
        "iss": ISSUER,
        "aud": [AUDIENCE, "account"],
        "azp": AUDIENCE,
        "iat": now,
        "exp": now + 300,
        "realm_access": {"roles": ["sales_user", "offline_access"]},
    }
    base.update(overrides)
    return base


def _public_pem(private_key: rsa.RSAPrivateKey) -> bytes:
    return private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _forge_hs256(payload: dict[str, Any], *, kid: str, secret: bytes) -> str:
    """Hand-assemble an HS256 token (bypassing PyJWT's encode-time RS->HS guard).

    This is what an attacker does — sign with HMAC-SHA256 using the public key bytes as
    the secret. The validator must still reject it because HS256 is not in its pinned set.
    """
    header = {"alg": "HS256", "typ": "JWT", "kid": kid}
    signing_input = (
        f"{_b64url(json.dumps(header).encode())}.{_b64url(json.dumps(payload).encode())}"
    )
    signature = hmac.new(secret, signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(signature)}"


# ---- positive ----------------------------------------------------------------


def test_valid_rs256_token_is_accepted(private_key, resolver):
    token = jwt.encode(_claims(), private_key, algorithm="RS256", headers={"kid": KID})
    claims = validate_access_token(token, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE)
    assert claims["iss"] == ISSUER
    assert AUDIENCE in claims["aud"]
    assert "sales_user" in claims["realm_access"]["roles"]


# ---- negatives: the forgeries that MUST be rejected --------------------------


def test_alg_none_token_is_rejected(private_key, resolver):
    """A signature-less alg=none token must never validate."""
    token = jwt.encode(_claims(), key="", algorithm="none", headers={"kid": KID})
    with pytest.raises(jwt.InvalidAlgorithmError):
        validate_access_token(token, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE)


def test_hs256_forgery_with_public_key_is_rejected(private_key, resolver):
    """The classic RS->HS confusion: HMAC-sign with the public key as the secret.

    The real signing key (`kid`) resolves fine, so this exercises the alg pin itself:
    HS256 is not in the allowed set, so decode raises before the HMAC is ever trusted.
    """
    forged = _forge_hs256(_claims(), kid=KID, secret=_public_pem(private_key))
    with pytest.raises(jwt.InvalidAlgorithmError):
        validate_access_token(forged, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE)


def test_unknown_kid_is_rejected(private_key, resolver):
    token = jwt.encode(_claims(), private_key, algorithm="RS256", headers={"kid": "attacker"})
    with pytest.raises(jwt.exceptions.PyJWKClientError):
        validate_access_token(token, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE)


@pytest.mark.parametrize("weak", [("RS256", "none"), ("HS256",), ("none",), ()])
def test_weakening_the_algorithm_allowlist_is_refused(private_key, resolver, weak):
    """A caller must NOT be able to weaken the pin by passing a symmetric/none/empty set.

    This locks the invariant structurally: the step-08 MCP boundary reuses this function,
    and a future caller passing algorithms=("HS256",) must fail here, not silently pass.
    """
    token = jwt.encode(_claims(), private_key, algorithm="RS256", headers={"kid": KID})
    with pytest.raises(ValueError):
        validate_access_token(
            token, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE, algorithms=weak
        )


def test_token_without_kid_is_rejected(private_key, resolver):
    """No kid -> the resolver trusts no key. Never fall back to a lone JWKS key."""
    token = jwt.encode(_claims(), private_key, algorithm="RS256")  # no kid header
    with pytest.raises(jwt.exceptions.PyJWKClientError):
        validate_access_token(token, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE)


# ---- negatives: standard claim checks ----------------------------------------


def test_expired_token_is_rejected(private_key, resolver):
    token = jwt.encode(
        _claims(exp=int(time.time()) - 10), private_key, algorithm="RS256", headers={"kid": KID}
    )
    with pytest.raises(jwt.ExpiredSignatureError):
        validate_access_token(token, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE)


def test_wrong_issuer_is_rejected(private_key, resolver):
    token = jwt.encode(
        _claims(iss="http://evil/realms/acme"), private_key, algorithm="RS256", headers={"kid": KID}
    )
    with pytest.raises(jwt.InvalidIssuerError):
        validate_access_token(token, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE)


def test_wrong_audience_is_rejected(private_key, resolver):
    token = jwt.encode(
        _claims(aud=["some-other-client"]), private_key, algorithm="RS256", headers={"kid": KID}
    )
    with pytest.raises(jwt.InvalidAudienceError):
        validate_access_token(token, jwks_client=resolver, issuer=ISSUER, audience=AUDIENCE)
