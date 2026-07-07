"""FastAPI application entrypoint.

As of step 06 the app validates Keycloak bearer tokens and exposes a protected `/whoami`.
Authorization is re-derived from a freshly validated token on every request (see
`core.auth.deps`) — never from session or cache. The RBAC *enforcement point* for domain
tools is the MCP server (step 08); the primitives here (`get_caller`, `require_roles`,
`assert_roles`) are what that boundary reuses.

`/health` stays liveness-only: no auth, no LLM call, no DB — so the stack boots green on a
fresh clone (the app healthcheck must not depend on external reachability).
"""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from core.auth.config import load_auth_config
from core.auth.context import CallerContext
from core.auth.deps import get_caller


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail-fast: surface missing Keycloak/JWT config as a clear boot error rather than a
    # deep failure at the first request. (The LLM key is intentionally not required here.)
    load_auth_config()
    yield


app = FastAPI(title="agentic-ops-platform (app)", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe. Intentionally does no I/O and never calls the LLM."""
    return {"status": "ok", "service": "app"}


@app.get("/whoami")
def whoami(caller: CallerContext = Depends(get_caller)) -> dict[str, object]:
    """Protected: echo the validated caller's identity (immutable sub), display name, roles."""
    return {"user_id": caller.user_id, "username": caller.username, "roles": sorted(caller.roles)}
