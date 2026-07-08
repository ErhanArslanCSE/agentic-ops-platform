"""UAT harness — the deterministic helpers every scenario is built on.

Three call channels + the audit/DB oracle:
  * ``mcp(role, tool, args)``           — drive the FastMCP streamable-HTTP boundary with a REAL
    Keycloak bearer (per role), returning the tool's envelope + is_error. This is the pure,
    LLM-free path used for the RBAC/data/grounding assertions.
  * ``mcp_raw(token, tool, args)``      — same, with an arbitrary (e.g. forged) bearer.
  * ``ui_chat(role, message)``          — POST /ui/chat with the role's token as the session
    cookie (exactly as an action_button does), returning (status, html_fragment). Used for the
    governed-action round-trips + generative-UI component assertions.
  * ``governed_inprocess(...)``         — call ``_governed_leaf`` in-process (real DB, real audit
    write), optionally forcing the RAG embed arm OFF. Used only for the FTS-degraded RAG cases.

The token helper shells out to ``scripts/get-token.sh`` (the shipped helper), per the brief.

DB/audit oracle: ``fetch``/``one``/``count`` (least-privilege acme_app pool) and
``max_audit_id``/``audit_since`` — every audit assertion is scoped to ``id > baseline`` captured
just before the call, so scenarios are order-independent.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from unittest import mock

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from core.auth.context import CallerContext
from core.db.pool import fetch_all

REPO = Path(__file__).resolve().parent.parent

KC_URL = os.environ.get("KC_URL", "http://localhost:18080")
MCP_URL = os.environ.get("MCP_URL", "http://localhost:18001/mcp")
APP_URL = os.environ.get("APP_URL", "http://localhost:18000")

# role short-name -> (realm role, preferred_username). The token's preferred_username IS the
# short name, so audit user_name == role short name.
ROLE_REALM = {"sales": "sales_user", "support": "support_user", "admin": "admin"}

_token_cache: dict[str, str] = {}


def get_token(role: str) -> str:
    """Real Keycloak bearer via the shipped ``scripts/get-token.sh`` (cached per role)."""
    if role not in _token_cache:
        out = subprocess.run(
            [str(REPO / "scripts" / "get-token.sh"), role],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "KC_URL": KC_URL},
        )
        _token_cache[role] = out.stdout.strip()
    return _token_cache[role]


# --------------------------------------------------------------------------- #
# MCP boundary
# --------------------------------------------------------------------------- #
@dataclass
class McpResult:
    is_error: bool
    envelope: dict[str, Any] | None  # {"found","error","data","row_ids"} on success
    text: str  # raw text content (error string on is_error)

    @property
    def found(self) -> bool:
        return bool(self.envelope and self.envelope.get("found"))

    @property
    def data(self) -> dict[str, Any]:
        return (self.envelope or {}).get("data") or {}

    @property
    def row_ids(self) -> dict[str, list[int]]:
        return (self.envelope or {}).get("row_ids") or {}

    @property
    def error(self) -> str | None:
        return (self.envelope or {}).get("error")


async def _acall(token: str, tool: str, args: dict) -> McpResult:
    transport = StreamableHttpTransport(url=MCP_URL, headers={"Authorization": f"Bearer {token}"})
    async with Client(transport) as client:
        r = await client.call_tool(tool, args, raise_on_error=False)
    text = r.content[0].text if r.content else ""
    env = r.data if isinstance(getattr(r, "data", None), dict) else None
    return McpResult(is_error=r.is_error, envelope=env, text=text or "")


def mcp_raw(token: str, tool: str, args: dict) -> McpResult:
    return asyncio.run(_acall(token, tool, args))


def mcp(role: str, tool: str, args: dict) -> McpResult:
    return mcp_raw(get_token(role), tool, args)


def mcp_connect_error(token: str, tool: str, args: dict) -> Exception | None:
    """Return the transport/auth exception a bad token raises at connect, or None if it went
    through. Used by the fail-closed auth-boundary scenario."""
    try:
        mcp_raw(token, tool, args)
        return None
    except Exception as exc:  # noqa: BLE001 — the point is to capture the boundary rejection
        return exc


# --------------------------------------------------------------------------- #
# /ui/chat (generative-UI + governed round-trips)
# --------------------------------------------------------------------------- #
def ui_chat(role: str, message: str, session_id: str | None = None) -> tuple[int, str]:
    import secrets

    token = get_token(role)
    sid = session_id or secrets.token_hex(8)
    body = urllib.parse.urlencode({"message": message, "session_id": sid}).encode()
    req = urllib.request.Request(
        f"{APP_URL}/ui/chat",
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Cookie": f"session_token={token}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:  # non-2xx still carries a body
        return exc.code, exc.read().decode()


# --------------------------------------------------------------------------- #
# In-process governed call (FTS-degraded RAG only)
# --------------------------------------------------------------------------- #
def _caller(role: str) -> CallerContext:
    return CallerContext(user_id=role, roles=frozenset({ROLE_REALM[role]}), username=role)


def governed_inprocess(role: str, tool: str, args: dict, *, embed_off: bool = False) -> McpResult:
    """Run one governed leaf-tool access in-process against the real DB, writing the SAME audit row
    the MCP boundary would (authorize -> transaction -> tool fn -> write_audit). When ``embed_off``
    is set, the RAG query-embed route is forced to return None so retrieval degrades to the FTS arm
    — the deterministic way to exercise the degraded path (real governed fn, real DB), mirroring
    tests/test_rag_integration.py. Kept independent of the MCP server module so it needs no DOMAIN
    env / JWKS bootstrap."""
    import time as _time

    from core.audit.writer import args_hash, write_audit
    from core.db.pool import transaction
    from core.tools.base import ToolResult
    from domains.acme.tools import TOOLS

    spec = TOOLS[tool]
    caller = _caller(role)
    matched = caller.roles & spec.required_roles
    role_label = (
        sorted(matched)[0] if matched else (sorted(caller.roles)[0] if caller.roles else None)
    )
    ahash = args_hash(args)

    if not matched:  # fail-closed DENIED, one audit row, no execution
        with transaction():
            write_audit(
                user_id=caller.user_id,
                user_name=caller.username,
                role=role_label,
                tool=tool,
                outcome="DENIED",
                args_hash=ahash,
            )
        return McpResult(is_error=True, envelope=None, text="authorization_error")

    ctx = (
        mock.patch("domains.acme.tools.definitions._embed_query", return_value=None)
        if embed_off
        else _nullctx()
    )
    start = _time.monotonic()
    try:
        with ctx, transaction():
            res: ToolResult = spec.fn(caller, **args)
            write_audit(
                user_id=caller.user_id,
                user_name=caller.username,
                role=role_label,
                tool=tool,
                outcome="ALLOWED",
                args_hash=ahash,
                grounded_row_ids=res.row_ids,
                latency_ms=int((_time.monotonic() - start) * 1000),
            )
    except Exception as exc:  # noqa: BLE001
        return McpResult(is_error=True, envelope=None, text=str(exc))
    return McpResult(
        is_error=False,
        envelope={"found": res.found, "error": res.error, "data": res.data, "row_ids": res.row_ids},
        text="",
    )


@contextlib.contextmanager
def _nullctx():
    yield


# --------------------------------------------------------------------------- #
# DB + audit oracle
# --------------------------------------------------------------------------- #
def fetch(sql: str, params: tuple = ()) -> list[dict]:
    return fetch_all(sql, params)


def one(sql: str, params: tuple = ()) -> dict | None:
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def scalar(sql: str, params: tuple = ()) -> Any:
    row = one(sql, params)
    if not row:
        return None
    return next(iter(row.values()))


def count(sql: str, params: tuple = ()) -> int:
    return int(scalar(sql, params) or 0)


def owner_sql(sql: str) -> str:
    """Run SQL as the DB OWNER via `docker compose exec postgres` (for throwaway fixtures the
    least-privilege app role may not INSERT, e.g. customers/issues). Returns stdout (tuples-only,
    unaligned). Raises on error."""
    out = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "postgres",
            "sh",
            "-c",
            'psql -v ON_ERROR_STOP=1 -tA -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
            f"-c {_shquote(sql)}",
        ],
        cwd=str(REPO),
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        raise RuntimeError(f"owner_sql failed: {out.stderr.strip()}\nSQL: {sql}")
    return out.stdout.strip()


def _shquote(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def max_audit_id() -> int:
    return int(scalar("SELECT COALESCE(max(id),0) AS n FROM audit_log") or 0)


def audit_since(
    after_id: int, *, user_name: str | None = None, tool: str | None = None
) -> list[dict]:
    sql = (
        "SELECT id, user_name, role, tool, outcome, args_hash, grounded_row_ids, latency_ms "
        "FROM audit_log WHERE id > %s"
    )
    params: list[Any] = [after_id]
    if user_name is not None:
        sql += " AND user_name = %s"
        params.append(user_name)
    if tool is not None:
        sql += " AND tool = %s"
        params.append(tool)
    sql += " ORDER BY id"
    return fetch_all(sql, tuple(params))


# --------------------------------------------------------------------------- #
# Scenario descriptor
# --------------------------------------------------------------------------- #
@dataclass
class Scenario:
    id: str
    category: str
    role: str | None
    channel: str  # mcp | mcp-degraded | ui-chat | auth
    capability: str  # tool/skill/component under test (for the coverage report)
    check: Callable[["Harness"], None]
    tags: tuple[str, ...] = field(default_factory=tuple)  # e.g. ("write","injection","denied")


class Harness:
    """Bundle passed to every scenario check — thin namespace over the module helpers so a check
    reads like ``h.mcp(...)`` / ``h.audit_since(...)``."""

    get_token = staticmethod(get_token)
    mcp = staticmethod(mcp)
    mcp_raw = staticmethod(mcp_raw)
    mcp_connect_error = staticmethod(mcp_connect_error)
    ui_chat = staticmethod(ui_chat)
    governed_inprocess = staticmethod(governed_inprocess)
    fetch = staticmethod(fetch)
    one = staticmethod(one)
    scalar = staticmethod(scalar)
    count = staticmethod(count)
    max_audit_id = staticmethod(max_audit_id)
    audit_since = staticmethod(audit_since)
    owner_sql = staticmethod(owner_sql)

    # ---- common composite assertions ----
    def assert_one_audit(
        self, after: int, *, user_name: str, tool: str, outcome: str, grounding: dict | None = None
    ) -> dict:
        rows = self.audit_since(after, user_name=user_name, tool=tool)
        assert len(rows) == 1, f"expected exactly 1 {tool} audit row for {user_name}, got {rows}"
        row = rows[0]
        assert row["outcome"] == outcome, f"expected {outcome}, got {row['outcome']} ({tool})"
        assert row["args_hash"], f"args_hash must be set on the {tool} audit row"
        if grounding is not None:
            assert (
                row["grounded_row_ids"] == grounding
            ), f"grounded_row_ids mismatch for {tool}: {row['grounded_row_ids']} != {grounding}"
        return row
