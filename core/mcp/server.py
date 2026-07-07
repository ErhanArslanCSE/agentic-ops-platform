"""The MCP server — the RBAC ENFORCEMENT POINT (domain-free machinery).

This is the governance centrepiece. The network is not the boundary; this handler is. Per
tool call, in one place (`_govern`):
  1. the caller is taken from a token this server RE-VALIDATED itself (JWKS, RS256 pinned) —
     never a forwarded role or header. Validation happens ONCE, in `KeycloakTokenVerifier`
     (reusing `core.auth.token.validate_access_token`); handlers only read the result.
  2. authorization is a deterministic role check against the tool's `required_roles`,
     fail-closed: an unknown tool or empty policy DENIES.
  3. every call writes exactly one `audit_log` row — DENIED (no execution), ALLOWED (with
     grounded row-ids + latency), or ERROR. The tool write and its audit row share one
     transaction, so there is never a committed-but-unaudited mutation.

The caller identity is SERVER-INJECTED from the validated token, never a client-supplied tool
argument, so `created_by`/audit `user_id` cannot be spoofed. The domain pack is loaded via the
`DOMAIN` env var (the one allowed domain import); nothing here hardcodes a domain string.
"""

from __future__ import annotations

import importlib
import inspect
import logging
import os
import time
from typing import Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.server.dependencies import get_access_token
from fastmcp.tools.tool import Tool as MCPTool
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from core.audit.writer import args_hash, write_audit
from core.auth.config import load_auth_config
from core.auth.context import AuthorizationError, CallerContext, assert_roles
from core.auth.deps import get_jwks_client
from core.auth.token import roles_from_claims, validate_access_token
from core.db.pool import transaction
from core.tools.base import Tool

logger = logging.getLogger("mcp")

_JSON_TYPES: dict[str, type] = {"string": str, "integer": int, "number": float, "boolean": bool}


def _load_tools() -> dict[str, Tool]:
    """Load the active domain pack's tool registry (the one allowed domain import)."""
    module = importlib.import_module(f"domains.{os.environ['DOMAIN']}.tools")
    return dict(module.TOOLS)


# ---------------------------------------------------------------------------
# Token verification — the single validation authority (reuses core.auth.token)
# ---------------------------------------------------------------------------


class KeycloakTokenVerifier(TokenVerifier):
    """Validates the bearer JWT against the realm JWKS on EVERY request (FastMCP re-runs this
    per tool-call POST, so mid-session expiry/revocation is honoured). Reuses the RS256-pinned
    `validate_access_token` — no second validator, no widened algorithm."""

    def __init__(self) -> None:
        super().__init__()
        self._cfg = load_auth_config()
        self._jwks = get_jwks_client()

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = validate_access_token(
                token, jwks_client=self._jwks, issuer=self._cfg.issuer, audience=self._cfg.audience
            )
        except Exception:  # noqa: BLE001 — any validation failure is an auth rejection
            _audit_auth_failure()
            return None
        # Fail closed if the token carries no immutable identity (`sub`) — symmetric with the
        # HTTP guard (core.auth.deps.get_caller). Every audited call must be attributable.
        if not claims.get("sub"):
            _audit_auth_failure()
            return None
        return AccessToken(
            token=token,
            client_id=claims.get("azp") or claims.get("sub", ""),
            scopes=[],
            expires_at=claims.get("exp"),
            subject=claims.get("sub"),
            claims=claims,
        )


def _audit_auth_failure() -> None:
    """A forged/expired token rejected at the boundary is a security-valuable probe. Best-effort
    audit with a null caller; an audit failure must never change the rejection."""
    try:
        with transaction():
            write_audit(user_id=None, role=None, tool="<authentication>", outcome="AUTH_FAILED")
    except Exception:  # noqa: BLE001
        logger.warning("failed to audit an AUTH_FAILED event", exc_info=True)


# ---------------------------------------------------------------------------
# The single governance chokepoint
# ---------------------------------------------------------------------------


def _current_caller() -> CallerContext:
    """Build the caller from the already-validated access token (never re-decoded here)."""
    token = get_access_token()
    claims = token.claims if token is not None else {}
    return CallerContext(
        user_id=claims.get("sub") or "",
        roles=frozenset(roles_from_claims(claims)),
        username=claims.get("preferred_username"),
    )


def _audit_role(caller: CallerContext, required: frozenset[str]) -> str | None:
    """Pick one role to record on the audit row: the matched role if any, else any held role."""
    matched = caller.roles & required
    if matched:
        return sorted(matched)[0]
    return sorted(caller.roles)[0] if caller.roles else None


def _govern(tools: dict[str, Tool], name: str, args: dict[str, Any]) -> dict[str, Any]:
    caller = _current_caller()
    ahash = args_hash(args)
    spec = tools.get(name)
    required = spec.required_roles if spec is not None else frozenset()
    role = _audit_role(caller, required)

    # Default-deny: unknown tool or empty policy DENIES before the role check; the role check
    # itself is the shared `assert_roles` primitive (same one the HTTP guard uses — no drift).
    denied = spec is None or not required
    if not denied:
        try:
            assert_roles(caller, *required)
        except AuthorizationError:
            denied = True
    if denied:
        with transaction():
            write_audit(
                user_id=caller.user_id or None,
                user_name=caller.username,
                role=role,
                tool=name,
                outcome="DENIED",
                args_hash=ahash,
            )
        raise ToolError(f"authorization_error: not permitted to call {name!r}")

    start = time.monotonic()
    try:
        with transaction():
            result = spec.fn(caller, **args)
            latency = int((time.monotonic() - start) * 1000)
            write_audit(
                user_id=caller.user_id or None,
                user_name=caller.username,
                role=role,
                tool=name,
                outcome="ALLOWED",
                args_hash=ahash,
                grounded_row_ids=result.row_ids,
                latency_ms=latency,
            )
    except Exception as exc:  # tool raised OR the audit INSERT failed -> the tx rolled back
        latency = int((time.monotonic() - start) * 1000)
        try:
            with transaction():
                write_audit(
                    user_id=caller.user_id or None,
                    user_name=caller.username,
                    role=role,
                    tool=name,
                    outcome="ERROR",
                    args_hash=ahash,
                    latency_ms=latency,
                )
        except Exception:  # noqa: BLE001
            logger.error("failed to audit an ERROR for tool %r", name, exc_info=True)
        raise ToolError(f"tool_error in {name!r}") from exc

    return {
        "found": result.found,
        "error": result.error,
        "data": result.data,
        "row_ids": result.row_ids,
    }


# ---------------------------------------------------------------------------
# Dynamic, schema-typed tool registration (keeps core/ domain-free)
# ---------------------------------------------------------------------------


def _make_handler(tools: dict[str, Tool], spec: Tool):
    """Build a handler whose signature mirrors the tool's args schema (so FastMCP derives the
    client-facing schema) and whose body routes through the single `_govern` chokepoint. The
    caller is NOT a parameter — it is server-injected inside `_govern` from the validated token."""

    def handler(**kwargs: Any) -> dict[str, Any]:
        return _govern(tools, spec.name, kwargs)

    props: dict[str, Any] = spec.args_schema.get("properties", {})
    required_args = set(spec.args_schema.get("required", []))
    params, annotations = [], {}
    for pname, pschema in props.items():
        # Carry an enum into the client-facing schema as a Literal so the calling LLM sees the
        # allowed values (the tool still re-validates server-side regardless).
        if pschema.get("enum"):
            pytype: Any = Literal[tuple(pschema["enum"])]
        else:
            pytype = _JSON_TYPES.get(pschema.get("type", "string"), str)
        default = inspect.Parameter.empty if pname in required_args else None
        params.append(
            inspect.Parameter(
                pname, inspect.Parameter.KEYWORD_ONLY, annotation=pytype, default=default
            )
        )
        annotations[pname] = pytype
    handler.__signature__ = inspect.Signature(params, return_annotation=dict)  # type: ignore[attr-defined]
    handler.__annotations__ = {**annotations, "return": dict}
    handler.__name__ = spec.name
    handler.__doc__ = spec.description
    return handler


def build_server(tools: dict[str, Tool] | None = None) -> FastMCP:
    """Assemble the MCP server: JWT verifier + one governed handler per registered tool.

    `tools` defaults to the active domain pack; it is a parameter so the fail-closed
    registration guard can be exercised in tests.
    """
    if tools is None:
        tools = _load_tools()
    mcp = FastMCP(f"{os.environ['DOMAIN']}-ops-mcp", auth=KeycloakTokenVerifier())

    for name, spec in tools.items():
        # Fail-closed at load: never register a tool that no role can reach (would be a hole
        # if it defaulted to allow-all somewhere downstream).
        if not spec.required_roles:
            raise RuntimeError(f"refusing to register tool {name!r} with empty required_roles")
        mcp.add_tool(
            MCPTool.from_function(
                _make_handler(tools, spec), name=name, description=spec.description
            )
        )

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request: Request) -> PlainTextResponse:  # noqa: ARG001
        return PlainTextResponse("ok")

    return mcp


# Module-level ASGI app for uvicorn (streamable-HTTP at /mcp, plus /health).
app = build_server().http_app()
