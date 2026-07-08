#!/usr/bin/env python3
"""inspect-token.py — end-to-end auth proof against the live realm.

For each requested user it:
  1. obtains a real access token via the password grant,
  2. validates it with the shared validator (core.auth.token, RS256-pinned) against the
     realm JWKS, and prints iss / aud / azp / exp / roles,
  3. asserts (membership, not equality — aud is an array and roles carry Keycloak
     defaults) that `acme-app` ∈ aud and the user's expected role ∈ realm_access.roles.

Then it runs the NEGATIVE proof once: it forges alg=none, an HS256 token signed with the
realm public key, and an unknown-`kid` token from a genuine one, and asserts every forgery
is REJECTED. If any forgery were accepted the process exits non-zero (a security failure).

The JWKS is fetched from a HOST-reachable URL (KC_URL, default localhost:18080) while the
expected issuer stays the in-network `http://keycloak:8080/realms/acme` — PyJWT decouples
the two, which is exactly the localhost-vs-service-name trap this step closes.

Run:  uv run scripts/inspect-token.py [user ...]   (default: sales support admin)
Env:  KC_URL (host base URL). On a remapped host port: KC_URL=http://localhost:18080 ...
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.auth.token import validate_access_token  # noqa: E402

KC_URL = os.environ.get("KC_URL", "http://localhost:18080")
REALM = os.environ.get("KEYCLOAK_REALM", "acme")
CLIENT_ID = os.environ.get("KEYCLOAK_CLIENT_ID", "acme-app")

# The canonical issuer a backend INSIDE the compose network validates against. This is
# pinned to the service name on purpose and is independent of KC_URL (the fetch host).
EXPECTED_ISSUER = f"http://keycloak:8080/realms/{REALM}"
JWKS_URL = f"{KC_URL}/realms/{REALM}/protocol/openid-connect/certs"

EXPECTED_ROLE = {"sales": "sales_user", "support": "support_user", "admin": "admin"}

_HERE = Path(__file__).resolve().parent


def _b64pad(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _forge_hs256(payload: dict, *, kid: str, secret: bytes) -> str:
    """Hand-assemble an HS256 token (PyJWT refuses to HMAC-sign with a PEM key)."""
    import hashlib
    import hmac

    header = {"alg": "HS256", "typ": "JWT", "kid": kid}
    signing_input = (
        f"{_b64url(json.dumps(header).encode())}.{_b64url(json.dumps(payload).encode())}"
    )
    sig = hmac.new(secret, signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(sig)}"


def _tamper_kid(token: str, new_kid: str) -> str:
    """Rewrite a genuine token's header `kid` (signature left intact; kid lookup fails)."""
    header_b64, payload_b64, sig_b64 = token.split(".")
    header = json.loads(_b64pad(header_b64))
    header["kid"] = new_kid
    return f"{_b64url(json.dumps(header).encode())}.{payload_b64}.{sig_b64}"


def get_token(user: str) -> str:
    out = subprocess.run(
        [str(_HERE / "get-token.sh"), user],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "KC_URL": KC_URL},
    )
    return out.stdout.strip()


def inspect_user(user: str, jwks_client: jwt.PyJWKClient) -> None:
    token = get_token(user)
    claims = validate_access_token(
        token, jwks_client=jwks_client, issuer=EXPECTED_ISSUER, audience=CLIENT_ID
    )
    roles = claims.get("realm_access", {}).get("roles", [])
    print(f"\n=== {user} ===")
    print(f"  iss : {claims['iss']}")
    print(f"  aud : {claims['aud']}")
    print(f"  azp : {claims.get('azp')}")
    print(f"  exp : {claims['exp']}")
    print(f"  roles: {roles}")

    assert claims["iss"] == EXPECTED_ISSUER, f"iss mismatch: {claims['iss']}"
    aud = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    assert CLIENT_ID in aud, f"{CLIENT_ID} not in aud {aud}"
    expected = EXPECTED_ROLE[user]
    assert expected in roles, f"expected role {expected} not in {roles}"
    print(f"  OK: signature valid, iss/aud consistent, role {expected!r} present")


def prove_forgeries_rejected(sample_token: str, jwks_client: jwt.PyJWKClient) -> None:
    """Forge from a genuine token and assert each forgery is rejected."""
    header = json.loads(_b64pad(sample_token.split(".")[0]))
    payload = json.loads(_b64pad(sample_token.split(".")[1]))
    kid = header["kid"]
    public_key = jwks_client.get_signing_key_from_jwt(sample_token).key
    public_pem = public_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )

    # Each forgery is paired with the SPECIFIC exception it must raise, so a rejection for
    # the wrong reason (e.g. a network error) does not masquerade as a pass.
    forgeries = [
        (
            "alg=none",
            jwt.encode(payload, key="", algorithm="none", headers={"kid": kid}),
            jwt.InvalidAlgorithmError,
        ),
        (
            "HS256-with-public-key",
            _forge_hs256(payload, kid=kid, secret=public_pem),
            jwt.InvalidAlgorithmError,
        ),
        ("unknown-kid", _tamper_kid(sample_token, "attacker-key"), jwt.exceptions.PyJWKClientError),
    ]

    print("\n=== negative proof: forgeries must be REJECTED (for the right reason) ===")
    failures = []
    for name, forged, expected_exc in forgeries:
        try:
            validate_access_token(
                forged, jwks_client=jwks_client, issuer=EXPECTED_ISSUER, audience=CLIENT_ID
            )
        except expected_exc as exc:
            print(f"  OK rejected {name}: {type(exc).__name__}")
        except Exception as exc:  # noqa: BLE001
            print(f"  FAIL {name} rejected for the WRONG reason: {type(exc).__name__}")
            failures.append(name)
        else:
            print(f"  FAIL accepted {name} — AUTHENTICATION BYPASS")
            failures.append(name)
    if failures:
        raise SystemExit(f"SECURITY FAILURE: forgeries not properly rejected: {failures}")


def main() -> None:
    users = sys.argv[1:] or ["sales", "support", "admin"]
    jwks_client = jwt.PyJWKClient(JWKS_URL)
    print(f"JWKS fetched from: {JWKS_URL}")
    print(f"expected issuer  : {EXPECTED_ISSUER}")
    for user in users:
        inspect_user(user, jwks_client)
    prove_forgeries_rejected(get_token(users[0]), jwks_client)
    print("\nAll users validated; all forgeries rejected.")


if __name__ == "__main__":
    main()
