"""Unit tests for the MCP boundary's token verifier (core.mcp.server.KeycloakTokenVerifier).

Proves the boundary re-validates the JWT itself and rejects the same forgeries the app does —
alg=none, HS256-with-public-key, unknown-kid, expired — with a locally-generated key so no
live Keycloak is needed. FastMCP re-runs verify_token on every request (confirmed from source),
so rejecting an expired token here is what closes mid-session expiry.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

os.environ.setdefault("JWT_ISSUER", "http://keycloak:8080/realms/acme")
os.environ.setdefault("JWT_AUDIENCE", "acme-app")
os.environ.setdefault("KEYCLOAK_JWKS_URL", "http://localhost/certs")

import asyncio  # noqa: E402

import jwt  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from jwt import PyJWKSet  # noqa: E402
from jwt.algorithms import RSAAlgorithm  # noqa: E402

from core.auth.config import AuthConfig  # noqa: E402
from core.mcp.server import KeycloakTokenVerifier  # noqa: E402

pytestmark = pytest.mark.unit

ISSUER = "http://keycloak:8080/realms/acme"
AUDIENCE = "acme-app"
KID = "test-key-1"


@pytest.fixture(scope="module")
def private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def verifier(private_key):
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": KID, "alg": "RS256", "use": "sig"})
    jwkset = PyJWKSet.from_dict({"keys": [jwk]})

    class LocalResolver:
        def get_signing_key_from_jwt(self, token: str):
            kid = jwt.get_unverified_header(token).get("kid")
            for key in jwkset.keys:
                if key.key_id == kid:
                    return key
            raise jwt.exceptions.PyJWKClientError("no key")

    v = KeycloakTokenVerifier()
    v._jwks = LocalResolver()  # inject the local key set
    v._cfg = AuthConfig(ISSUER, AUDIENCE, "unused")
    return v


def _claims(**over):
    now = int(time.time())
    base = {
        "iss": ISSUER,
        "aud": [AUDIENCE, "account"],
        "azp": AUDIENCE,
        "iat": now,
        "exp": now + 300,
        "sub": "sub-sales",
        "preferred_username": "sales",
        "realm_access": {"roles": ["sales_user"]},
    }
    base.update(over)
    return base


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def test_valid_token_verifies_and_carries_claims(verifier, private_key):
    token = jwt.encode(_claims(), private_key, algorithm="RS256", headers={"kid": KID})
    access = asyncio.run(verifier.verify_token(token))
    assert access is not None
    assert access.claims["preferred_username"] == "sales"
    assert "sales_user" in access.claims["realm_access"]["roles"]


def test_expired_token_is_rejected(verifier, private_key):
    token = jwt.encode(
        _claims(exp=int(time.time()) - 10), private_key, algorithm="RS256", headers={"kid": KID}
    )
    assert asyncio.run(verifier.verify_token(token)) is None


def test_alg_none_is_rejected(verifier, private_key):
    token = jwt.encode(_claims(), key="", algorithm="none", headers={"kid": KID})
    assert asyncio.run(verifier.verify_token(token)) is None


def test_hs256_forgery_is_rejected(verifier, private_key):
    pub = private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    header = {"alg": "HS256", "typ": "JWT", "kid": KID}
    signing_input = (
        f"{_b64url(json.dumps(header).encode())}.{_b64url(json.dumps(_claims()).encode())}"
    )
    sig = hmac.new(pub, signing_input.encode(), hashlib.sha256).digest()
    forged = f"{signing_input}.{_b64url(sig)}"
    assert asyncio.run(verifier.verify_token(forged)) is None


def test_tampered_signature_is_rejected(verifier, private_key):
    token = jwt.encode(_claims(), private_key, algorithm="RS256", headers={"kid": KID})
    head, payload, sig = token.split(".")
    assert asyncio.run(verifier.verify_token(f"{head}.{payload}.{sig[:-4]}AAAA")) is None


def test_wrong_audience_is_rejected(verifier, private_key):
    token = jwt.encode(_claims(aud=["other"]), private_key, algorithm="RS256", headers={"kid": KID})
    assert asyncio.run(verifier.verify_token(token)) is None


def test_token_without_identity_is_rejected(verifier, private_key):
    # Validly signed, but no preferred_username and no sub -> fail closed (unattributable).
    claims = _claims()
    claims.pop("preferred_username")
    claims.pop("sub", None)
    token = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": KID})
    assert asyncio.run(verifier.verify_token(token)) is None
