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

import asyncio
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
from core.observability import install_log_redaction, log_tool_call, setup_tracing
from core.skills.base import Skill
from core.tools.base import Tool, ToolResult

logger = logging.getLogger("mcp")
install_log_redaction("mcp", "observability")  # scrub secret/PII patterns from this process's logs

_JSON_TYPES: dict[str, type] = {"string": str, "integer": int, "number": float, "boolean": bool}


def _load_tools() -> dict[str, Tool]:
    """Load the active domain pack's tool registry (the one allowed domain import)."""
    module = importlib.import_module(f"domains.{os.environ['DOMAIN']}.tools")
    return dict(module.TOOLS)


def _load_skills() -> dict[str, Skill]:
    """Load the active domain pack's skill registry (empty if the pack ships no skills)."""
    try:
        module = importlib.import_module(f"domains.{os.environ['DOMAIN']}.skills")
    except ModuleNotFoundError:
        return {}
    return dict(getattr(module, "SKILLS", {}))


# ---------------------------------------------------------------------------
# Token verification — the single validation authority (reuses core.auth.token)
# ---------------------------------------------------------------------------


class KeycloakTokenVerifier(TokenVerifier):
    """Validates the bearer JWT against the realm JWKS on EVERY request (FastMCP re-runs this
    per tool-call POST, so an expired token is rejected mid-session and a revoked one within the
    short access-token lifetime). Reuses the RS256-pinned
    `validate_access_token` — no second validator, no widened algorithm."""

    def __init__(self) -> None:
        super().__init__()
        self._cfg = load_auth_config()
        self._jwks = get_jwks_client()

    async def verify_token(self, token: str) -> AccessToken | None:
        # Both the JWKS validation (an unknown `kid` can trigger a network refetch) and the
        # AUTH_FAILED audit write are synchronous/blocking — run them in a worker thread so a slow
        # key fetch can't stall the whole async boundary for every other caller.
        try:
            claims = await asyncio.to_thread(
                validate_access_token,
                token,
                jwks_client=self._jwks,
                issuer=self._cfg.issuer,
                audience=self._cfg.audience,
            )
        except Exception:  # noqa: BLE001 — any validation failure is an auth rejection
            await asyncio.to_thread(_audit_auth_failure)
            return None
        # Fail closed if the token carries no immutable identity (`sub`) — symmetric with the
        # HTTP guard (core.auth.deps.get_caller). Every audited call must be attributable.
        if not claims.get("sub"):
            await asyncio.to_thread(_audit_auth_failure)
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


class _GovernedAccessError(ToolError):
    """Raised by `_governed_leaf` for a DENIED/ERROR access it has ALREADY audited. `_run_skill`
    catches this specifically and re-raises without writing another row — so an exception a skill
    raises on its OWN (not from a governed access) still gets its own ERROR audit row rather than
    silently producing zero rows."""


def _authorize(caller: CallerContext, required: frozenset[str]) -> bool:
    """Deterministic, fail-closed authorization: empty policy or no role match -> denied."""
    if not required:
        return False
    try:
        assert_roles(caller, *required)
    except AuthorizationError:
        return False
    return True


def _serialize(result: ToolResult) -> dict[str, Any]:
    return {
        "found": result.found,
        "error": result.error,
        "data": result.data,
        "row_ids": result.row_ids,
    }


def _governed_leaf(
    tools: dict[str, Tool], caller: CallerContext, name: str, args: dict[str, Any]
) -> ToolResult:
    """Authorize + audit + execute ONE leaf tool, in its own transaction. Returns its
    ToolResult; raises ToolError on deny/error. A Skill's `invoke` routes every underlying
    access through here, so each access is RBAC-gated and gets its own audit row — the same
    rows whether the skill is invoked by the agent or directly."""
    ahash = args_hash(args)
    spec = tools.get(name)
    required = spec.required_roles if spec is not None else frozenset()
    role = _audit_role(caller, required)

    if spec is None or not _authorize(caller, required):
        with transaction():
            write_audit(
                user_id=caller.user_id or None,
                user_name=caller.username,
                role=role,
                tool=name,
                outcome="DENIED",
                args_hash=ahash,
            )
        log_tool_call(user=caller.user_id, role=role, tool=name, args_hash=ahash, outcome="DENIED")
        raise _GovernedAccessError(f"authorization_error: not permitted to call {name!r}")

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
        log_tool_call(
            user=caller.user_id,
            role=role,
            tool=name,
            args_hash=ahash,
            outcome="ERROR",
            latency_ms=latency,
        )
        raise _GovernedAccessError(f"tool_error in {name!r}") from exc
    log_tool_call(
        user=caller.user_id,
        role=role,
        tool=name,
        args_hash=ahash,
        outcome="ALLOWED",
        latency_ms=latency,
        grounded_row_ids=result.row_ids,
    )
    return result


def _govern(tools: dict[str, Tool], name: str, args: dict[str, Any]) -> dict[str, Any]:
    """MCP entry for a leaf tool call."""
    return _serialize(_governed_leaf(tools, _current_caller(), name, args))


def _run_skill(
    skills: dict[str, Skill], tools: dict[str, Tool], name: str, args: dict[str, Any]
) -> dict[str, Any]:
    """MCP entry for a Skill: authorize the skill, then run it OUTSIDE a transaction, passing an
    `invoke` that governs each underlying access independently (its own transaction + audit row)
    — so accesses are audited per-tool and never nest inside the skill's own audit write."""
    caller = _current_caller()
    ahash = args_hash(args)
    spec = skills.get(name)
    required = spec.required_roles if spec is not None else frozenset()
    role = _audit_role(caller, required)

    if spec is None or not _authorize(caller, required):
        with transaction():
            write_audit(
                user_id=caller.user_id or None,
                user_name=caller.username,
                role=role,
                tool=name,
                outcome="DENIED",
                args_hash=ahash,
            )
        log_tool_call(user=caller.user_id, role=role, tool=name, args_hash=ahash, outcome="DENIED")
        raise _GovernedAccessError(f"authorization_error: not permitted to call {name!r}")

    def invoke(tool_name: str, tool_args: dict) -> ToolResult:
        return _governed_leaf(tools, caller, tool_name, tool_args)

    start = time.monotonic()
    try:
        result = spec.fn(caller, invoke, **args)
    except _GovernedAccessError:
        raise  # an underlying access already audited its own DENIED/ERROR
    except Exception as exc:  # noqa: BLE001 — the skill itself failed; audit it as ERROR
        latency = int((time.monotonic() - start) * 1000)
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
        log_tool_call(
            user=caller.user_id,
            role=role,
            tool=name,
            args_hash=ahash,
            outcome="ERROR",
            latency_ms=latency,
        )
        raise ToolError(f"skill_error in {name!r}") from exc

    latency = int((time.monotonic() - start) * 1000)
    with transaction():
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
    log_tool_call(
        user=caller.user_id,
        role=role,
        tool=name,
        args_hash=ahash,
        outcome="ALLOWED",
        latency_ms=latency,
        grounded_row_ids=result.row_ids,
    )
    return _serialize(result)


# ---------------------------------------------------------------------------
# Dynamic, schema-typed registration (keeps core/ domain-free)
# ---------------------------------------------------------------------------


def _make_handler(dispatch, spec):
    """Build a handler whose signature mirrors the spec's args schema (so FastMCP derives the
    client-facing schema) and whose body routes through `dispatch(name, kwargs)`. The caller is
    NOT a parameter — it is server-injected from the validated token."""

    def handler(**kwargs: Any) -> dict[str, Any]:
        return dispatch(spec.name, kwargs)

    props: dict[str, Any] = spec.args_schema.get("properties", {})
    required_args = set(spec.args_schema.get("required", []))
    params, annotations = [], {}
    for pname, pschema in props.items():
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


def build_server(
    tools: dict[str, Tool] | None = None, skills: dict[str, Skill] | None = None
) -> FastMCP:
    """Assemble the MCP server: JWT verifier + one governed handler per registered tool and
    skill. Args default to the active domain pack; they are parameters so the fail-closed
    registration guard can be exercised in tests."""
    if tools is None:
        tools = _load_tools()
    if skills is None:
        skills = _load_skills()
    if set(tools) & set(skills):
        raise RuntimeError(f"tool/skill name collision: {sorted(set(tools) & set(skills))}")
    mcp = FastMCP(f"{os.environ['DOMAIN']}-ops-mcp", auth=KeycloakTokenVerifier())

    def register(spec, dispatch) -> None:
        # Fail-closed at load: never register anything no role can reach.
        if not spec.required_roles:
            raise RuntimeError(f"refusing to register {spec.name!r} with empty required_roles")
        mcp.add_tool(
            MCPTool.from_function(
                _make_handler(dispatch, spec), name=spec.name, description=spec.description
            )
        )

    for spec in tools.values():
        register(spec, lambda name, args: _govern(tools, name, args))
    for spec in skills.values():
        register(spec, lambda name, args: _run_skill(skills, tools, name, args))

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request: Request) -> PlainTextResponse:  # noqa: ARG001
        return PlainTextResponse("ok")

    return mcp


def _allowed_hosts() -> list[str]:
    """FastMCP's streamable-HTTP transport runs DNS-rebinding/Host validation and only trusts
    localhost/127.0.0.1 by default — so an in-network `Host: mcp:8001` (the app reaching us over
    the compose network) is rejected with 421. We keep that protection ON and add ONLY the
    internal hostname(s) the app connects by (MCP_URL -> `Host: mcp:8001`, normalised to `mcp`).
    The host publish is loopback-only (127.0.0.1) for host-based testing, not exposed to the
    network/internet; and the real authorization boundary is the per-call JWT re-validation, not
    this Host guard — this is NOT a blanket `*` disable."""
    raw = os.environ.get("MCP_ALLOWED_HOSTS", "mcp")
    return [h.strip() for h in raw.split(",") if h.strip()]


# Configure OTel for THIS process (F22) so the in-MCP embed, hybrid pgvector+FTS+RRF retrieval, and
# audit write are visible Phoenix spans — not a black box. Idempotent + best-effort (a no-op when
# PHOENIX_COLLECTOR_ENDPOINT is unset), sharing one project with the app via the same env; each is
# distinguished within it by service.name. OpenAIInstrumentor (enabled inside) then captures the
# gateway embed span in this process too.
setup_tracing("mcp")

# Module-level ASGI app for uvicorn (streamable-HTTP at /mcp, plus /health).
app = build_server().http_app(allowed_hosts=_allowed_hosts())
