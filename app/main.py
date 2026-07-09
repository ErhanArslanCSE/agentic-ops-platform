"""FastAPI application: JWT-validated `/chat` API + a deliberately minimal trace-rendering UI.

The UI is a SHELL, not a frontend project — one server-rendered Jinja page + HTMX (vendored,
no build step, no framework). Its only job is to make the flow visible: the answer, the
tool-call trace with each ALLOWED/DENIED outcome (the RBAC contrast), the caller's role, and
the grounded row-ids.

Auth (one validation authority — `core.auth.deps.caller_from_token` — for both surfaces):
  * `/chat` takes a Bearer token (`get_caller`).
  * the UI takes an HttpOnly, SameSite=Strict cookie set at login (password grant or paste).
    HttpOnly means XSS cannot read the token; SameSite=Strict blocks cross-site POSTs. An
    expired cookie drops the UI to a clean re-login, never a hang.
Identity/roles ALWAYS come from the validated token, never a request body. `session_id` is
client-supplied but the store is namespaced by the immutable `sub` and owner-stamped, so one
user cannot read another's conversation (a mismatch is a 403, audited).

`/health` stays liveness-only (no auth, no LLM, no DB) so the stack boots green on a fresh clone.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

import jwt
from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.chat import PROVIDER, run_chat
from core.audit.writer import write_audit
from core.auth.config import AuthConfig, load_auth_config
from core.auth.context import CallerContext
from core.auth.deps import caller_from_token, get_auth_config, get_caller, get_jwks_client
from core.auth.identity import record_identity
from core.db.pool import transaction
from core.memory.session import SessionOwnershipError
from core.observability import install_log_redaction, setup_tracing

_COOKIE = "session_token"
_COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() == "true"
_KC_URL = os.environ.get("KEYCLOAK_URL", "http://keycloak:8080")
_KC_REALM = os.environ.get("KEYCLOAK_REALM") or os.environ.get("DOMAIN", "acme")
_KC_CLIENT = os.environ.get("KEYCLOAK_CLIENT_ID", "acme-app")
_HERE = Path(__file__).parent
templates = Jinja2Templates(directory=str(_HERE / "templates"))  # Jinja autoescape ON for .html
_bearer = HTTPBearer(auto_error=False)
_MAX_BODY_BYTES = 64 * 1024  # reject oversized bodies early (the loop truncates the message too)
logger = logging.getLogger("app")


def _reject_oversized(request: Request) -> None:
    """Bound the request body before it is buffered/parsed (auth-gated, but cheap to abuse)."""
    length = request.headers.get("content-length")
    if length is not None and length.isdigit() and int(length) > _MAX_BODY_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "request body too large")


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_auth_config()  # fail-fast on missing auth config, not at first request
    install_log_redaction("agent", "mcp", "app", "observability", "uvicorn.error")
    setup_tracing("app")  # OTel -> RedactingSpanExporter -> Phoenix (no-op if unset; never fatal)
    yield


app = FastAPI(title="agentic-ops-platform (app)", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(_HERE / "static")), name="static")


# --------------------------------------------------------------------------- #
# Auth helpers
# --------------------------------------------------------------------------- #
def _ui_caller(
    request: Request,
    jwks: jwt.PyJWKClient = Depends(get_jwks_client),
    config: AuthConfig = Depends(get_auth_config),
) -> CallerContext | None:
    """The UI caller from the cookie, or None if absent/invalid/expired (drop to re-login).
    Reuses the SAME `caller_from_token` as the Bearer path — one validation authority."""
    token = request.cookies.get(_COOKIE)
    if not token:
        return None
    try:
        return caller_from_token(token, jwks_client=jwks, config=config)
    except HTTPException:
        return None  # expired/invalid cookie -> clean re-login, never a crash


def _audit_session_denied(caller: CallerContext) -> None:
    try:
        with transaction():
            write_audit(
                user_id=caller.user_id or None,
                user_name=caller.username,
                role=(sorted(caller.roles)[0] if caller.roles else None),
                tool="<chat_session>",
                outcome="DENIED",
            )
    except Exception:  # noqa: BLE001 — auditing the denial must not change the 403
        logger.error(
            "failed to audit a <chat_session> DENIED for %s", caller.user_id, exc_info=True
        )


# --------------------------------------------------------------------------- #
# Health + API
# --------------------------------------------------------------------------- #
@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe. Intentionally does no I/O and never calls the LLM."""
    return {"status": "ok", "service": "app"}


@app.get("/whoami")
def whoami(caller: CallerContext = Depends(get_caller)) -> dict[str, object]:
    """Protected: echo the validated caller's identity (immutable sub), display name, roles."""
    return {"user_id": caller.user_id, "username": caller.username, "roles": sorted(caller.roles)}


@app.post("/chat")
async def chat(
    request: Request,
    caller: CallerContext = Depends(get_caller),
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
) -> JSONResponse:
    """JSON chat API. Body: {message, session_id}. Identity comes from the validated token,
    never the body. Returns {answer, tool_calls, grounded_row_ids, provider, latency_ms}."""
    _reject_oversized(request)
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "body must be a JSON object")
    message_raw = body.get("message")
    session_raw = body.get("session_id")
    if not isinstance(message_raw, (str, type(None))) or not isinstance(
        session_raw, (str, type(None))
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "message and session_id must be strings")
    message = (message_raw or "").strip()
    session_id = (session_raw or "").strip() or secrets.token_hex(8)
    if not message:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "message is required")
    try:
        result = await run_chat(caller, credentials.credentials, message, session_id)
    except SessionOwnershipError:
        _audit_session_denied(caller)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "session does not belong to this caller")
    # `components` are UI-only typed descriptor objects (rendered by Jinja on /ui/chat), not part
    # of the JSON API contract — drop them so the /chat response shape is unchanged.
    return JSONResponse({k: v for k, v in result.items() if k != "components"})


# --------------------------------------------------------------------------- #
# UI (shell only)
# --------------------------------------------------------------------------- #
def _ops_links() -> list[dict[str, str]]:
    """Operator-console quick-links for the UI header — OFF by default, shown only when OPS_LINKS
    is truthy. A dev/demo convenience, never part of the user experience or the RBAC model; the
    consoles are self-hosted on the host and the URLs are overridable for other deployments."""
    if os.environ.get("OPS_LINKS", "").strip().lower() not in ("1", "true", "yes", "on"):
        return []
    return [
        {
            "label": "Traces · Phoenix",
            "url": os.environ.get("PHOENIX_UI_URL", "http://localhost:16006"),
        },
        {
            "label": "Auth · Keycloak",
            "url": os.environ.get("KEYCLOAK_UI_URL", "http://localhost:18080/admin/"),
        },
    ]


@app.get("/", response_class=HTMLResponse)
def index(request: Request, caller: CallerContext | None = Depends(_ui_caller)) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "caller": caller,
            "session_id": secrets.token_hex(8),
            "provider": PROVIDER,
            "ops_links": _ops_links(),
        },
    )


@app.post("/ui/login")
def ui_login(
    response: Response,
    username: str = Form(""),
    password: str = Form(""),
    token: str = Form(""),
    jwks: jwt.PyJWKClient = Depends(get_jwks_client),
    config: AuthConfig = Depends(get_auth_config),
) -> Response:
    """Password-grant OR token-paste login (no OIDC redirect). Validates before setting the
    cookie so bad credentials give immediate feedback."""
    raw = token.strip()
    if not raw:
        raw = _password_grant(username.strip(), password)
    if not raw:
        return _login_error("Login failed — check your credentials or paste a valid token.")
    try:
        caller = caller_from_token(
            raw, jwks_client=jwks, config=config
        )  # reject a bad/expired token now
    except HTTPException:
        return _login_error("That token is invalid or expired.")
    # Refresh the identity read-model (users / user_roles) from the validated token. Best-effort:
    # a mirror for reporting, never the authorization source, and never a blocker on a valid login.
    record_identity(caller)

    redirect = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    redirect.set_cookie(
        _COOKIE, raw, httponly=True, samesite="strict", secure=_COOKIE_SECURE, path="/"
    )
    return redirect


@app.post("/ui/logout")
def ui_logout() -> Response:
    redirect = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    redirect.delete_cookie(_COOKIE, path="/")
    return redirect


@app.post("/ui/chat", response_class=HTMLResponse)
async def ui_chat(
    request: Request,
    message: str = Form(""),
    session_id: str = Form(""),
    caller: CallerContext | None = Depends(_ui_caller),
) -> HTMLResponse:
    """HTMX target. Renders an ESCAPED fragment (answer + tool trace + grounded ids)."""
    _reject_oversized(request)
    if caller is None:
        # Expired/absent cookie -> a clean re-login prompt, never a hang. Returned 200 on purpose:
        # htmx 1.9.12 only swaps 2xx responses, and the real auth decision + any audit already
        # happened server-side — the fragment is pure presentation, so a 200 "please re-login" is
        # correct (a 401 here would be silently swallowed and render a blank screen).
        return templates.TemplateResponse(request, "_expired.html", {})

    token = request.cookies.get(_COOKIE) or ""
    message = message.strip()
    session_id = session_id.strip() or secrets.token_hex(8)
    if not message:
        return HTMLResponse("")
    try:
        result = await run_chat(caller, token, message, session_id)
    except SessionOwnershipError:
        _audit_session_denied(caller)
        # 200 for the same reason as the expired path: the 403 decision + audit already happened
        # server-side; htmx 1.9.12 would swallow a non-2xx and render nothing.
        return templates.TemplateResponse(
            request, "_chat_response.html", {"denied": True, "message": message, "caller": caller}
        )
    return templates.TemplateResponse(
        request, "_chat_response.html", {"message": message, "result": result, "caller": caller}
    )


def _password_grant(username: str, password: str) -> str:
    """Direct-access (password) grant against Keycloak — reuses the get-token.sh logic."""
    if not username or not password:
        return ""
    data = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": _KC_CLIENT,
            "username": username,
            "password": password,
        }
    ).encode()
    url = f"{_KC_URL}/realms/{_KC_REALM}/protocol/openid-connect/token"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=10) as resp:
            return json.load(resp).get("access_token", "")
    except (urllib.error.URLError, TimeoutError, ValueError):
        return ""


def _login_error(msg: str) -> HTMLResponse:
    return HTMLResponse(
        f'<!doctype html><meta charset="utf-8"><p style="font-family:system-ui;margin:2rem">'
        f'{_escape(msg)} <a href="/">Back</a></p>',
        status_code=401,
    )


def _escape(s: str) -> str:
    from markupsafe import escape

    return str(escape(s))
