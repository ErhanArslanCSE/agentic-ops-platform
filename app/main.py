"""FastAPI application entrypoint.

Step 03 scaffold: this exposes ONLY a liveness ``/health`` route so the compose
healthcheck (and the ``depends_on: service_healthy`` cascade) has something real to
probe. There is deliberately no agent loop, no LLM call, and no domain logic here yet
— those land in later steps (06 ``/whoami``, 09 agent loop, 12 ``/chat``).

Design note honoured here: the health route must NOT call the LLM. The stack has to
boot green on a fresh clone with an empty ``.env`` (no ``ANTHROPIC_API_KEY``), so
liveness is decoupled from any provider reachability.
"""

from fastapi import FastAPI

app = FastAPI(title="agentic-ops-platform (app)")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe. Intentionally does no I/O and never calls the LLM."""
    return {"status": "ok", "service": "app"}
