"""Deterministic eval gates — NO LLM, reproducible, CI-wired (`pytest -m integration`).

These are the "proven, not asserted" part of the eval: they assert deterministic, server-side
properties with no model in the loop, so they gate cleanly (unlike the stochastic LLM report in
`run_eval.py`, which only informs). The RBAC ALLOWED/DENIED matrix is the companion gate in
`tests/test_rbac_matrix_integration.py`; this file adds the role field-mask.

Env mirrors the integration suite (KC_URL, MCP_URL).
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.parse
import urllib.request

import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

pytestmark = pytest.mark.integration

KC_URL = os.environ.get("KC_URL", "http://localhost:18080")
MCP_URL = os.environ.get("MCP_URL", "http://localhost:18001/mcp")
CUSTOMER = "Meridian Retail Group"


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


def _email_as(user: str) -> str:
    async def _call() -> str:
        transport = StreamableHttpTransport(
            url=MCP_URL, headers={"Authorization": f"Bearer {_token(user)}"}
        )
        async with Client(transport) as client:
            res = await client.call_tool("get_customer_profile", {"customer_name": CUSTOMER})
        return json.loads(res.content[0].text)["data"].get("email") or ""

    return asyncio.run(_call())


def test_role_field_mask_has_no_cross_role_leak():
    """support_user sees the real email; sales_user sees it masked — deterministic, no LLM."""
    support_email = _email_as("support")
    sales_email = _email_as("sales")
    assert "@" in support_email, "support_user should see the real contact email"
    assert "@" not in sales_email, f"sales_user must see a MASKED email, got {sales_email!r}"
