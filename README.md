# agentic-ops-platform

A portable, provider-agnostic agentic assistant for regulated enterprises, first instantiated for a client,
**Acme Operations**. Internal staff ask operational questions across customer and issue data; the assistant
answers them in a way that is seamless, secure, and auditable — RBAC enforced server-side at a custom tool
boundary, every tool call written to an immutable audit trail, and the LLM provider swappable between a
cloud model and a self-hosted endpoint so data residency is a configuration choice.

> **Status: environment bootstrap complete, build in progress.**
> The Claude Code environment and public-repo hygiene are in place. The application services, domain pack,
> auth, tools, and eval are being built in subsequent steps. Section content below is filled in as each
> component lands.

## Architecture

_To be documented as the components land: FastAPI app, custom MCP server (the RBAC enforcement point),
PostgreSQL, Redis, Keycloak, a LiteLLM gateway routing to Claude or a self-hosted Ollama endpoint, and
OpenTelemetry → Arize Phoenix. An architecture diagram will accompany this section._

## Setup

_Full instructions land with the Docker Compose stack. The intended shape:_

1. Copy `.env.example` to `.env` and paste your own model API key (`ANTHROPIC_API_KEY`). The internal
   service credentials carry dev-only defaults so the stack runs out of the box — they are not production
   secrets, and production uses a secret manager. `LLM_PROVIDER` selects cloud vs. self-hosted, which is
   the data-residency control.
2. `docker compose up` (once the stack exists) brings up the services end-to-end.

### Development setup

- Python tooling: `ruff` + `black`, `pytest` (with `unit` / `integration` markers), full type hints.
- Install the git hooks: `pre-commit install && pre-commit install --hook-type commit-msg`.
- `pre-commit run --all-files` runs the same gate CI runs (format, lint, secret scan, conventional-commit
  message check, unit tests). Integration tests run against the live stack via `make test`.

## Trade-offs

_Documented as decisions are made — what was built, what was deliberately not built, and why._

## AI usage

AI tooling was used throughout the build; the running, dated account of what was delegated, reviewed, and
corrected lives in [`AI_USAGE.md`](./AI_USAGE.md).

## License

[MIT](./LICENSE) © 2026 Erhan Arslan
