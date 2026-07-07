"""FastAPI-level tests for the auth dependency + RBAC guard (core.auth.deps).

Complements tests/test_jwt_validation.py (which proves the crypto primitive): here we drive
the real `/whoami` route and a role-guarded route through the FastAPI dependency stack, with
the JWKS client overridden by a local RSA resolver so no live Keycloak is needed.
"""

from __future__ import annotations

import os

# Set the auth env BEFORE importing the app, so its startup fail-fast passes. Values are
# dummy — token validation uses the overridden config/resolver below, not these.
os.environ.setdefault("JWT_ISSUER", "http://keycloak:8080/realms/acme")
os.environ.setdefault("JWT_AUDIENCE", "acme-app")
os.environ.setdefault("KEYCLOAK_JWKS_URL", "http://localhost/certs")

import base64  # noqa: E402
import hashlib  # noqa: E402
import hmac  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
from typing import Any  # noqa: E402

import jwt  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from jwt import PyJWKSet  # noqa: E402
from jwt.algorithms import RSAAlgorithm  # noqa: E402

from app.main import app  # noqa: E402
from core.auth.config import AuthConfig  # noqa: E402
from core.auth.context import CallerContext  # noqa: E402
from core.auth.deps import get_auth_config, get_jwks_client, require_roles  # noqa: E402

pytestmark = pytest.mark.unit

ISSUER = "http://keycloak:8080/realms/acme"
AUDIENCE = "acme-app"
KID = "test-key-1"
ROLES = ("sales_user", "support_user", "admin")


@pytest.fixture(scope="module")
def private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def resolver(private_key: rsa.RSAPrivateKey):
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


def _make_token(
    private_key: rsa.RSAPrivateKey,
    *,
    roles: list[str],
    alg: str = "RS256",
    kid: str = KID,
    iss: str = ISSUER,
    aud: Any = None,
    exp_delta: int = 300,
    username: str = "tester",
) -> str:
    now = int(time.time())
    claims = {
        "iss": iss,
        "aud": aud if aud is not None else [AUDIENCE, "account"],
        "azp": AUDIENCE,
        "iat": now,
        "exp": now + exp_delta,
        "sub": f"sub-{username}",
        "preferred_username": username,
        "realm_access": {"roles": roles},
    }
    return jwt.encode(claims, private_key, algorithm=alg, headers={"kid": kid})


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _forge_hs256(private_key: rsa.RSAPrivateKey) -> str:
    """Hand-assembled HS256 token signed with the public key (bypasses PyJWT's encode guard)."""
    pub_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "aud": [AUDIENCE],
        "iat": now,
        "exp": now + 300,
        "preferred_username": "attacker",
        "realm_access": {"roles": ["admin"]},
    }
    header = {"alg": "HS256", "typ": "JWT", "kid": KID}
    signing_input = (
        f"{_b64url(json.dumps(header).encode())}.{_b64url(json.dumps(payload).encode())}"
    )
    sig = hmac.new(pub_pem, signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(sig)}"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(resolver):
    app.dependency_overrides[get_auth_config] = lambda: AuthConfig(ISSUER, AUDIENCE, "unused")
    app.dependency_overrides[get_jwks_client] = lambda: resolver
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def guarded_client(resolver):
    """A throwaway app exercising require_roles, sharing the same overrides."""
    guarded = FastAPI()

    @guarded.get("/admin-only")
    def admin_only(caller: CallerContext = Depends(require_roles("admin"))):
        return {"user_id": caller.user_id}

    @guarded.get("/support-or-admin")
    def support_or_admin(caller: CallerContext = Depends(require_roles("support_user", "admin"))):
        return {"user_id": caller.user_id}

    guarded.dependency_overrides[get_auth_config] = lambda: AuthConfig(ISSUER, AUDIENCE, "unused")
    guarded.dependency_overrides[get_jwks_client] = lambda: resolver
    with TestClient(guarded) as test_client:
        yield test_client


# ---- positive: valid token per role ----


@pytest.mark.parametrize("role", ROLES)
def test_whoami_valid_token_per_role(client, private_key, role):
    token = _make_token(private_key, roles=[role], username=f"{role}-user")
    resp = client.get("/whoami", headers=_bearer(token))
    assert resp.status_code == 200
    body = resp.json()
    assert body["user_id"] == f"sub-{role}-user"  # immutable sub is the identity
    assert body["username"] == f"{role}-user"  # preferred_username is the display label
    assert role in body["roles"]


# ---- negatives: every rejection is a 401 ----


def test_whoami_missing_token_is_401(client):
    assert client.get("/whoami").status_code == 401


def test_whoami_non_bearer_scheme_is_401(client):
    # A malformed / wrong-scheme header (HTTPBearer yields no credentials) is a clean 401.
    assert client.get("/whoami", headers={"Authorization": "Basic Zm9vOmJhcg=="}).status_code == 401


def test_whoami_expired_token_is_401(client, private_key):
    token = _make_token(private_key, roles=["admin"], exp_delta=-10)
    assert client.get("/whoami", headers=_bearer(token)).status_code == 401


def test_whoami_tampered_signature_is_401(client, private_key):
    token = _make_token(private_key, roles=["admin"])
    head, payload, sig = token.split(".")
    tampered = f"{head}.{payload}.{sig[:-4]}AAAA"
    assert client.get("/whoami", headers=_bearer(tampered)).status_code == 401


def test_whoami_wrong_audience_is_401(client, private_key):
    token = _make_token(private_key, roles=["admin"], aud=["some-other-client"])
    assert client.get("/whoami", headers=_bearer(token)).status_code == 401


def test_whoami_wrong_issuer_is_401(client, private_key):
    token = _make_token(private_key, roles=["admin"], iss="http://evil/realms/x")
    assert client.get("/whoami", headers=_bearer(token)).status_code == 401


def test_whoami_token_without_identity_is_401(client, private_key):
    # Validly signed, correct iss/aud, but no preferred_username and no sub.
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": [AUDIENCE],
        "iat": now,
        "exp": now + 300,
        "realm_access": {"roles": ["admin"]},
    }
    token = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": KID})
    assert client.get("/whoami", headers=_bearer(token)).status_code == 401


def test_whoami_alg_none_is_401(client, private_key):
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": [AUDIENCE],
        "iat": now,
        "exp": now + 300,
        "realm_access": {"roles": ["admin"]},
    }
    token = jwt.encode(claims, key="", algorithm="none", headers={"kid": KID})
    assert client.get("/whoami", headers=_bearer(token)).status_code == 401


def test_whoami_hs256_forgery_is_401(client, private_key):
    assert client.get("/whoami", headers=_bearer(_forge_hs256(private_key))).status_code == 401


# ---- require_roles: allow/block per role ----


def test_require_roles_admin_allowed(guarded_client, private_key):
    token = _make_token(private_key, roles=["admin"])
    assert guarded_client.get("/admin-only", headers=_bearer(token)).status_code == 200


def test_require_roles_sales_blocked_from_admin_route(guarded_client, private_key):
    token = _make_token(private_key, roles=["sales_user"])
    assert guarded_client.get("/admin-only", headers=_bearer(token)).status_code == 403


def test_require_roles_support_allowed_on_multi_role_route(guarded_client, private_key):
    token = _make_token(private_key, roles=["support_user"])
    assert guarded_client.get("/support-or-admin", headers=_bearer(token)).status_code == 200


def test_require_roles_sales_blocked_from_multi_role_route(guarded_client, private_key):
    token = _make_token(private_key, roles=["sales_user"])
    assert guarded_client.get("/support-or-admin", headers=_bearer(token)).status_code == 403
