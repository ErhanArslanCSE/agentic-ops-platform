#!/usr/bin/env python3
"""vertical-slice.py — prove the functional slice: token -> agent -> tools -> grounded answer.

Runs the hand-rolled loop against the live stack with a REAL token: the agent dynamically
selects tools, the MCP boundary authorizes + audits each call, and the answer is grounded in
the row-ids the tools returned. Prints the answer, the tool-call trace, the grounded row-ids,
and the audit rows the turn produced.

Env (host-reachable, standard-port defaults; override for a remapped host port):
  KC_URL (http://localhost:18080), MCP_URL (http://localhost:18001/mcp),
  LITELLM_BASE_URL (http://localhost:14000), LITELLM_MASTER_KEY, REDIS_URL, APP_DATABASE_URL,
  LLM_PROVIDER (cloud).

Usage:  uv run scripts/vertical-slice.py [user] ["question"]   (default: support, Globex query)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


import jwt  # noqa: E402

from core.agent.loop import run_turn  # noqa: E402
from core.auth.context import CallerContext  # noqa: E402
from core.db.pool import fetch_all  # noqa: E402
from core.llm.gateway import LLMGateway  # noqa: E402
from core.memory.session import SessionStore  # noqa: E402

KC_URL = os.environ.setdefault("KC_URL", "http://localhost:18080")
os.environ.setdefault("LITELLM_BASE_URL", "http://localhost:14000")
os.environ.setdefault("LITELLM_MASTER_KEY", "dev-only-litellm-master-key-change-me")
os.environ.setdefault("REDIS_URL", "redis://localhost:16379/0")
os.environ.setdefault("LLM_PROVIDER", "cloud")
MCP_URL = os.environ.setdefault("MCP_URL", "http://localhost:18001/mcp")

ROLE_OF = {"sales": "sales_user", "support": "support_user", "admin": "admin"}
_PROMPT = (Path(__file__).resolve().parent.parent / "domains/acme/prompts/system.md").read_text()


def get_token(user: str) -> str:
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


async def main() -> None:
    user = sys.argv[1] if len(sys.argv) > 1 else "support"
    question = (
        sys.argv[2]
        if len(sys.argv) > 2
        else "Show the open issues for Globex Corporation and summarise the status of the most active one."
    )
    token = get_token(user)
    # The caller identity comes from the token (unverified decode here is only to build the
    # CallerContext for the demo; the MCP boundary re-validates the token on every tool call).
    claims = jwt.decode(token, options={"verify_signature": False})
    caller = CallerContext(
        user_id=claims["sub"],
        roles=frozenset(claims.get("realm_access", {}).get("roles", [])),
        username=claims.get("preferred_username"),
    )
    gateway = LLMGateway()
    sessions = SessionStore()

    print(f"USER: {user}\nQUESTION: {question}\n")
    result = await run_turn(
        token=token,
        caller=caller,
        user_message=question,
        session_id="vertical-slice",
        system_prompt=_PROMPT,
        mcp_url=MCP_URL,
        gateway=gateway,
        session_store=sessions,
    )

    print("=== TOOL-CALL TRACE (dynamic selection) ===")
    for step in result.tool_trace:
        print(f"  {step['tool']}({step['args']}) -> {step['outcome']} rows={step.get('row_ids')}")
    print(f"\n=== GROUNDED ROW-IDS ===\n  {result.grounded_row_ids}")
    print(f"\n=== ANSWER (soft_error={result.soft_error}) ===\n{result.answer}\n")

    print("=== AUDIT ROWS this turn produced ===")
    try:
        for row in fetch_all(
            "SELECT user_name, role, tool, outcome, grounded_row_ids FROM audit_log "
            "WHERE user_name = %s ORDER BY id DESC LIMIT 10",
            (user,),
        ):
            print(
                f"  {row['user_name']}/{row['role']} {row['tool']} -> {row['outcome']} {row['grounded_row_ids']}"
            )
    except Exception as exc:  # noqa: BLE001 — e.g. the break-the-DB test has Postgres down
        print(f"  (could not read the audit trail: {exc})")


if __name__ == "__main__":
    asyncio.run(main())
