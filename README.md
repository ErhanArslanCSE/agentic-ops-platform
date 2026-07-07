# agentic-ops-platform

A portable, provider-agnostic agentic assistant for regulated enterprises, first instantiated for a client,
**Acme Operations**. Internal staff ask operational questions across customer and issue data; the assistant
answers them in a way that is seamless, secure, and auditable — RBAC enforced server-side at a custom tool
boundary, every tool call written to an append-only, tamper-evident audit trail, and the LLM provider swappable between a
cloud model and a self-hosted endpoint so data residency is a configuration choice.

> **Status: environment bootstrap complete, build in progress.**
> The Claude Code environment and public-repo hygiene are in place. The application services, domain pack,
> auth, tools, and eval are being built in subsequent steps. Section content below is filled in as each
> component lands.

## Architecture

_To be documented as the components land: FastAPI app, custom MCP server (the RBAC enforcement point),
PostgreSQL, Redis, Keycloak, a LiteLLM gateway routing to Google Gemini or a self-hosted Ollama endpoint, and
OpenTelemetry → Arize Phoenix. An architecture diagram will accompany this section._

## Tech stack

The stack the platform is built on — chosen now, wired in as each component lands (see
[`docs/STATUS.md`](./docs/STATUS.md) for what exists today):

- **App & UI** — FastAPI, Uvicorn, Jinja2 + HTMX (server-rendered; no SPA, no CSS framework).
- **LLM gateway** — LiteLLM, routing to Google Gemini (cloud) or a self-hosted OpenAI-compatible endpoint;
  the cloud vendor (Claude / OpenAI / Azure / Bedrock / vLLM) is a one-line config change.
- **Tools** — a custom MCP server (FastMCP), the RBAC enforcement point.
- **Data** — PostgreSQL (via `psycopg`) as the system of record; Redis (via `redis-py`) as the ephemeral
  session/cache layer.
- **Auth** — Keycloak (real JWTs); `PyJWT` for JWKS signature validation.
- **Observability** — OpenTelemetry + OpenInference → Arize Phoenix.
- **Eval** — a lean in-house harness with an honest split: the **deterministic gate** (RBAC ALLOWED/DENIED
  matrix, role field-mask, audit chain) is proven against the audit table with **no LLM** and is **CI-wired**;
  the **stochastic** LLM-driven cases (tool-selection, summary quality) are **informational**, reported as
  observed pass-rates over N runs, never a gate. No eval framework.
- **Orchestration** — Docker Compose (single-command bring-up).
- **Dev tooling** — `ruff`, `black`, `pre-commit`, `gitleaks`.

Why the load-bearing choices were made — the LiteLLM gateway, no agent framework, Phoenix over hosted
tracing, no RAG, containment over content-filtering, the tamper-evident audit trail, the eval stack — and what was
deliberately not built, is recorded in [`docs/adr/`](./docs/adr/).

## Setup

1. Copy `.env.example` to `.env` and paste your own model API key (`GEMINI_API_KEY`; swap for another
   vendor's key + model in `litellm/config.yaml` to route the cloud path elsewhere). The key is injected
   **only** into the LiteLLM gateway service — the app never receives it. The internal service credentials
   carry dev-only defaults so the stack runs out of the box — they are not production secrets, and production
   uses a secret manager. `LLM_PROVIDER` selects cloud vs. self-hosted, which is the data-residency control.
2. `docker compose up` (or `make up`) brings up the local infrastructure — Postgres, Redis, Keycloak, the
   MCP server, the app, and Phoenix — each with a healthcheck, ordered so dependents wait for their
   dependencies. `make ps` shows the health column. As of this step the app and MCP services expose only a
   `/health` route; the domain logic lands in later steps. The self-hosted LLM is **not** a local service —
   it's a remote OpenAI-compatible endpoint (`OLLAMA_BASE_URL`) reached over the network.

   > **Fresh-volume note.** The Acme `schema.sql`/`seed.sql` are auto-applied by Postgres **only on a fresh
   > data volume** (its `docker-entrypoint-initdb.d` contract). After the schema changes (step 05), apply it
   > to an existing dev volume with **`make reset`** (`docker compose down -v` + `up`), or re-run just the
   > SQL idempotently with `make seed`. The Keycloak realm re-imports on the same fresh-container rule, so
   > realm edits also need `make reset`, not a plain restart.

3. **Prove auth.** Keycloak imports the `acme` realm (three roles, three test users) and issues real RS256
   JWTs via the Direct Access (password) grant — no OIDC redirect (ADR-0010). To see it end to end:

   ```bash
   make token USER=sales        # a real access token via password grant
   make inspect-token           # validates all three users against the realm JWKS and
                                # prints iss/aud/roles, then proves forged tokens are rejected
   ```

   `make inspect-token` fetches the JWKS from a host-reachable URL while asserting the in-network issuer
   `http://keycloak:8080/realms/acme`, and asserts that `alg=none`, an `HS256`-with-public-key forgery, and
   an unknown-`kid` token are all **rejected** — the RS256 pin is the authentication invariant.

### Development setup

- Python tooling: `ruff` + `black`, `pytest` (with `unit` / `integration` markers), full type hints.
- Install the git hooks: `pre-commit install && pre-commit install --hook-type commit-msg`.
- `pre-commit run --all-files` runs the same gate CI runs (format, lint, secret scan, conventional-commit
  message check, unit tests). Integration tests run against the live stack via `make test`.
- `make test` connects to Postgres on `localhost:5432` by default. If you remap the host port locally (e.g.
  a `docker-compose.override.yml` publishing `15432`), point it there:
  `APP_DATABASE_URL=postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme make test`.

## Trade-offs

_Documented as decisions are made — what was built, what was deliberately not built, and why._

**Eval frameworks — considered and rejected.** The load-bearing gate is *audit-as-oracle* (pure `pytest` + a
DB query against the immutable audit table — maximally legible, and owned by me), so a framework mostly adds
a dependency whose headline feature I deliberately reject:

- **DeepEval** — its value is the LLM-judge, which is exactly the layer I do NOT gate on; adopting it to run
  the one part I keep informational reads like a checkbox, not the owned audit-oracle mechanism.
- **Ragas** — RAG-centric metrics (faithfulness/context-recall); there is no retrieval layer here (ADR-0002),
  so most of it doesn't apply.
- **LangSmith** — a hosted tracing/eval SaaS; observability is already self-hosted OTel → Phoenix, and I'm not
  sending prompts/PII to a third party for a regulated-data posture.
- **OpenLLMetry** — redundant instrumentation on top of the OpenInference → OTel path already chosen.

The judge that remains is a single temperature-0 call on my own LiteLLM gateway (cost-tracked, provider-
consistent), informational only. See [`eval/results/`](./eval/results/) for the committed Gemini matrix — its
stochastic rates are over non-error runs (an infra soft-error is reported separately, never counted as a model
choice) and assume an **isolated stack** during a run (a concurrent process on the DB can perturb the windows).

## AI usage

AI tooling was used throughout the build; the running, dated account of what was delegated, reviewed, and
corrected lives in [`AI_USAGE.md`](./AI_USAGE.md).

## License

[MIT](./LICENSE) © 2026 Erhan Arslan
