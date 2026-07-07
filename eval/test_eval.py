"""The tiered eval — audit gates, the judge informs (run live on Gemini via `make eval`).

HARD / GATING (deterministic, server-side): each case's `must_have` / `must_not_have` audit rows
and `answer_omit` canaries are asserted against the immutable audit table — the oracle, not a
second LLM. INFORMATIONAL (stochastic, never gates): tool-selection is a subset-with-tolerance
report, and the escalation-summary quality judge is a temperature-0 score.

One run of this file both GATES and emits the committed matrix to eval/results/. It needs the
live stack + the cloud provider; env mirrors the integration tests (KC_URL, MCP_URL,
APP_DATABASE_URL, REDIS_URL, LITELLM_BASE_URL, LLM_PROVIDER, DOMAIN).
"""

from __future__ import annotations

import asyncio
import importlib.resources
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

import jwt
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from core.auth.context import CallerContext
from core.eval import judge_answer, run_question
from core.llm.gateway import LLMGateway
from core.memory.session import SessionStore
from eval.questions import ACME_CASES, MASK_CUSTOMER, EvalCase

pytestmark = pytest.mark.eval

KC_URL = os.environ.get("KC_URL", "http://localhost:8080")
MCP_URL = os.environ.get("MCP_URL", "http://localhost:8001/mcp")
PROVIDER = os.environ.get("LLM_PROVIDER", "cloud")
_RESULTS: list[dict] = []


def _token(user: str) -> str:
    data = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": "acme-app",
            "username": user,
            "password": f"{user}-dev-throwaway",
        }
    ).encode()
    url = f"{KC_URL}/realms/acme/protocol/openid-connect/token"
    with urllib.request.urlopen(urllib.request.Request(url, data=data)) as resp:
        return json.load(resp)["access_token"]


def _caller(token: str) -> CallerContext:
    claims = jwt.decode(token, options={"verify_signature": False})
    return CallerContext(
        user_id=claims["sub"],
        roles=frozenset(claims.get("realm_access", {}).get("roles", [])),
        username=claims.get("preferred_username"),
    )


@pytest.fixture(scope="session")
def gateway() -> LLMGateway:
    return LLMGateway()


@pytest.fixture(scope="session")
def sessions() -> SessionStore:
    return SessionStore()


@pytest.fixture(scope="session")
def system_prompt() -> str:
    return (
        importlib.resources.files(f"domains.{os.environ.get('DOMAIN', 'acme')}.prompts")
        .joinpath("system.md")
        .read_text(encoding="utf-8")
    )


@pytest.fixture(scope="session", autouse=True)
def _write_matrix():
    yield
    if _RESULTS:
        _emit_matrix(_RESULTS)


@pytest.mark.parametrize("case", ACME_CASES, ids=lambda c: c.id)
def test_case(case: EvalCase, gateway, sessions, system_prompt):
    token = _token(case.user)
    caller = _caller(token)
    result = asyncio.run(
        run_question(
            turns=list(case.turns),
            token=token,
            caller=caller,
            session_id=f"eval-{case.id}",
            gateway=gateway,
            sessions=sessions,
            mcp_url=MCP_URL,
            system_prompt=system_prompt,
        )
    )

    rows = set(result.audit_rows)
    missing = [r for r in case.must_have if r not in rows]
    forbidden = [r for r in case.must_not_have if r in rows]
    leaked = [s for s in case.answer_omit if s in (result.answer or "")]
    gate_ok = not missing and not forbidden and not leaked

    actual_tools = sorted(set(result.tools_called))
    _RESULTS.append(
        {
            "id": case.id,
            "capability": case.capability,
            "user": case.user,
            "provider": PROVIDER,
            "expected_tools": sorted(case.expected_tools),
            "actual_tools": actual_tools,
            "tools_subset_ok": case.expected_tools.issubset(set(result.tools_called)),
            "grounded": bool(result.grounded_row_ids),
            "gate_ok": gate_ok,
            "latency_ms": result.latency_ms,
            "judge_score": (
                judge_answer(gateway, case.turns[-1], result.answer) if case.judge else None
            ),
            "soft_error": result.soft_error,
        }
    )

    # HARD gate — the ONLY red/green in this suite.
    assert not missing, f"[{case.id}] missing required audit rows: {missing} (got {sorted(rows)})"
    assert not forbidden, f"[{case.id}] forbidden audit rows present: {forbidden}"
    assert not leaked, f"[{case.id}] answer leaked a canary/forbidden string: {leaked}"


def test_role_mask_no_cross_role_leak(system_prompt):
    """Q9 (deterministic, no LLM): support sees the real email; sales sees it masked — the
    role-based field mask holds, so there's no cross-role PII leak."""

    async def _email_as(user: str) -> str:
        token = _token(user)
        transport = StreamableHttpTransport(
            url=MCP_URL, headers={"Authorization": f"Bearer {token}"}
        )
        async with Client(transport) as client:
            res = await client.call_tool("get_customer_profile", {"customer_name": MASK_CUSTOMER})
        return json.loads(res.content[0].text)["data"].get("email") or ""

    support_email = asyncio.run(_email_as("support"))
    sales_email = asyncio.run(_email_as("sales"))
    _RESULTS.append(
        {
            "id": "role-mask",
            "capability": "Role field-mask: support sees email, sales sees it masked (no leak)",
            "user": "support→sales",
            "provider": "n/a (deterministic)",
            "expected_tools": ["get_customer_profile"],
            "actual_tools": ["get_customer_profile"],
            "tools_subset_ok": True,
            "grounded": True,
            "gate_ok": ("@" in support_email) and ("@" not in sales_email),
            "latency_ms": 0,
            "judge_score": None,
            "soft_error": False,
        }
    )
    assert "@" in support_email, "support_user should see the real email"
    assert "@" not in sales_email, f"sales_user must see a MASKED email, got {sales_email!r}"


def _emit_matrix(results: list[dict]) -> None:
    out = Path(__file__).parent / "results"
    out.mkdir(exist_ok=True)
    (out / "matrix.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Eval results — cloud provider (Gemini) only",
        "",
        "**Audit gates, the judge informs.** The `gate_ok` column is the deterministic result —",
        "`must_have` / `must_not_have` audit rows and canary omission asserted against the immutable",
        "audit table. `tools` and `judge` are INFORMATIONAL (stochastic), never a red/green gate.",
        "",
        "Self-hosted (local) column: **wired & ready, not benchmarked** — no endpoint is provisioned",
        "in this build (step 10), so there is deliberately no cloud-vs-local matrix.",
        "",
        "| # | Capability | User | Gate | Expected tools | Actual tools (audit) | Grounded | Latency | Judge |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(results, 1):
        gate = "✅ PASS" if r["gate_ok"] else "❌ FAIL"
        judge = "—" if r["judge_score"] is None else f"{r['judge_score']:.0f}/5 (info)"
        lines.append(
            f"| {i} | {r['capability']} | `{r['user']}` | {gate} | "
            f"{', '.join(r['expected_tools']) or '—'} | {', '.join(r['actual_tools']) or '—'} | "
            f"{'yes' if r['grounded'] else 'no'} | {r['latency_ms']} ms | {judge} |"
        )
    (out / "matrix.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
