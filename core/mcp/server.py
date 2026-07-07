"""MCP server entrypoint — STEP 03 SCAFFOLD STUB.

This is a placeholder so the ``mcp`` compose service has a real healthcheck target and
the startup ordering can be proven before any tool logic exists. It is a minimal
FastAPI ``/health`` stub, NOT the real server.

In step 08 this is replaced by the real custom FastMCP server, which is the RBAC
enforcement point: it re-validates the Keycloak JWT itself against the realm JWKS
(RS256 pinned), derives roles from the validated token, and enforces RBAC inside each
tool handler before any data access. Nothing about that boundary is implemented here
yet — this stub only proves the container comes up and stays reachable.
"""

from fastapi import FastAPI

app = FastAPI(title="agentic-ops-platform (mcp) — scaffold stub")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe for the MCP container scaffold."""
    return {"status": "ok", "service": "mcp"}
