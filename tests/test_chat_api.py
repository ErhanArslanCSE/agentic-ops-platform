"""Unit tests for the /chat API + minimal UI (no DB, no Redis, no LLM).

Covers the load-bearing UI-security properties: output escaping (XSS), auth gating on /chat,
and the graceful re-login when the cookie is missing/expired. The session-IDOR owner-assert is
proven against real Redis in tests/test_session_idor_integration.py.
"""

from __future__ import annotations

import os

os.environ.setdefault("JWT_ISSUER", "http://keycloak:8080/realms/acme")
os.environ.setdefault("JWT_AUDIENCE", "acme-app")
os.environ.setdefault("KEYCLOAK_JWKS_URL", "http://localhost/certs")
os.environ.setdefault("DOMAIN", "acme")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app, templates  # noqa: E402
from core.auth.config import AuthConfig  # noqa: E402
from core.auth.deps import get_auth_config, get_jwks_client  # noqa: E402

pytestmark = pytest.mark.unit

_XSS = "<script>alert('xss')</script>"


@pytest.fixture
def client():
    app.dependency_overrides[get_auth_config] = lambda: AuthConfig(
        "http://keycloak:8080/realms/acme", "acme-app", "unused"
    )
    app.dependency_overrides[get_jwks_client] = lambda: object()  # never used on these paths
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_message_fragment_escapes_untrusted_model_and_tool_content():
    """Model output AND tool/DB content are untrusted: an injected <script> must render inert."""
    result = {
        "answer": _XSS,
        "tool_calls": [{"tool": _XSS, "args": {"x": _XSS}, "outcome": "ALLOWED", "row_ids": {}}],
        "grounded_row_ids": {"issues": [1]},
        "provider": "cloud",
        "latency_ms": 5,
        "soft_error": False,
    }
    html = templates.env.get_template("_chat_response.html").render(
        message=_XSS, result=result, denied=False
    )
    assert "<script>" not in html  # never rendered as live markup
    assert "&lt;script&gt;" in html  # rendered as inert, escaped text


def test_chat_requires_a_bearer_token(client):
    resp = client.post("/chat", json={"message": "hi", "session_id": "s"})
    assert resp.status_code == 401


def test_index_shows_login_box_when_not_authenticated(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Log in" in resp.text
    assert "/static/htmx.min.js" in resp.text  # the shell references the vendored htmx


def test_ui_chat_without_cookie_returns_clean_relogin(client):
    resp = client.post("/ui/chat", data={"message": "hi", "session_id": "s"})
    # 200 on purpose: htmx 1.9.12 only swaps 2xx, so the re-login fragment must be 2xx to render
    # (the real auth decision already happened server-side). The JSON /chat keeps its 401/403.
    assert resp.status_code == 200
    assert "expired" in resp.text.lower()  # a clean re-login prompt, not a crash
