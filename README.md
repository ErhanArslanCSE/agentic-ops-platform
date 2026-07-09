# agentic-ops-platform

**A portable, provider-agnostic agentic platform for regulated enterprises — instantiated for Acme.** Internal staff ask operational questions across customer and issue data; the assistant answers them in a way that is seamless, secure, and auditable.

[![docker compose up](https://img.shields.io/badge/docker%20compose%20up-one%20command-2496ED)](#quickstart)
[![CI gates](https://img.shields.io/badge/CI-deterministic%20gates-brightgreen)](.github/workflows/ci.yml)
[![auth](https://img.shields.io/badge/auth-Keycloak%20RS256-orange)](#security--governance)
[![boundary](https://img.shields.io/badge/RBAC-MCP%20tool%20boundary-red)](#mcp--tool-contracts)
[![llm](https://img.shields.io/badge/LLM-provider--agnostic-blueviolet)](#provider-agnostic-llm-layer)
[![license](https://img.shields.io/badge/license-MIT-black)](./LICENSE)

A FastAPI app runs a hand-rolled agent loop that reasons over typed tools exposed by a custom MCP server — the RBAC enforcement point. Who it is for: internal ops/sales/support staff of a single enterprise tenant. What is different: authorization is deterministic server-side code at the tool boundary (never the LLM's judgement), every tool call writes one row to an append-only, tamper-evident audit trail, and the model provider is swappable between cloud and self-hosted by one config line — the same code deploys against a controlled endpoint, so provisioning that endpoint is what makes data residency real.

```mermaid
%%{init: {'theme':'base','themeVariables':{'fontSize':'15px'}}}%%
flowchart LR
  subgraph EDGE["Application"]
    direction TB
    APP["FastAPI app + agent loop<br/>chat · HTMX UI"]:::svc
    RD[("Redis<br/>session · never authz")]:::store
  end
  subgraph SEC["Security + data — the trust boundary"]
    direction TB
    KC["Keycloak<br/>RS256 JWT"]:::svc
    MCP{{"MCP server — ENFORCEMENT POINT<br/>re-validate JWT (JWKS)<br/>RBAC: role vs required_roles<br/>1 audit row / call"}}:::enforce
    PG[("PostgreSQL + pgvector<br/>records · audit · RAG corpus")]:::store
  end
  subgraph MODEL["Model plane — one gateway"]
    direction TB
    GW["LiteLLM gateway<br/>chat + embed routes"]:::svc
    GEM["Gemini<br/>cloud · not sovereign"]:::ext
    OLL["Ollama<br/>embeddings · local"]:::svc
    SELF["Self-hosted<br/>wired, not provisioned"]:::extdim
  end
  subgraph OBS["Observability"]
    direction TB
    RED["Redacting exporter<br/>scrub PII before export"]:::obs
    PHX["Phoenix"]:::obs
  end
  U([Staff browser]) ==>|cookie / bearer| APP
  APP ==>|call_tool · forward token| MCP
  MCP ==>|parameterised SQL · 1 audit row| PG
  APP -->|session| RD
  APP -->|login + JWKS| KC
  MCP -->|re-validate JWKS| KC
  APP -->|chat| GW
  MCP -->|embed query| GW
  GW -->|cloud| GEM
  GW -->|local| OLL
  GW -.->|local, wired| SELF
  APP -->|OTel| RED
  MCP -->|OTel| RED
  RED --> PHX
  linkStyle 0,1,2 stroke:#b8860b,stroke-width:4px
  classDef svc fill:#eef2ff,stroke:#5b6bb0,color:#26306b
  classDef store fill:#e6f0fb,stroke:#2f6fb0,color:#123a5e
  classDef enforce fill:#fff3cd,stroke:#c79100,color:#5f4500,stroke-width:3px
  classDef ext fill:#fdecea,stroke:#c0392b,color:#7b241c
  classDef extdim fill:#f4f6f7,stroke:#95a5a6,color:#566573
  classDef obs fill:#e9f7ef,stroke:#27ae60,color:#145a32
```

*The runtime topology, end to end. The **bold gold path** is one request — browser → app → the **MCP enforcement point** → Postgres. Two off-request-path pieces are omitted for clarity: the one-shot `embedder` (builds the RAG corpus at startup) and the login-time identity-mirror write to Postgres. The request lifecycle is stepped through in [§ Architecture](#architecture--the-request-lifecycle); the `core/` ↔ `domains/` seam is drawn in [`docs/architecture.md`](docs/architecture.md).*

## Quickstart

Prerequisites: Docker + Docker Compose, and `make`. Integration/eval targets additionally use [`uv`](https://docs.astral.sh/uv/).

1. **One secret.** Copy `.env.example` to `.env` and paste a `GEMINI_API_KEY` (Google AI Studio) to run the cloud demo live. That is the only key you supply — every other credential ships as a dev-only throwaway default. The key is injected only into the LiteLLM gateway; the app and MCP never receive it.
2. **Bring it up.** `docker compose up` (or `make up`) starts Postgres (pgvector), Redis, Keycloak, the LiteLLM gateway, an in-stack `ollama` embedding service, the MCP server, the app, and Phoenix — each health-checked and ordered. A one-shot `embedder` job embeds the governed RAG corpus locally before the app starts (no cloud embedding call). `make ps` shows health.
3. **Sign in.** Keycloak imports the `acme` realm (three roles, three users) and issues real RS256 JWTs via the Direct Access (password) grant — no OIDC redirect ([ADR-0010](docs/adr/0010-keycloak-auth-password-grant-public-client.md) explains why). Open the chat UI at **`http://localhost:18000`** and sign in at the login form with one of these username / password pairs (or run `make token USER=sales` to mint a bearer token for API calls):

   | Username | Password | Role | Can see | Denied |
   |---|---|---|---|---|
   | `sales` | `sales-dev-throwaway` | `sales_user` | customer + issue reads (email masked), KB search, similar cases | queue/SLA, all writes, next-actions |
   | `support` | `support-dev-throwaway` | `support_user` | all sales reads + queue/SLA reads + issue writes | next-action lifecycle |
   | `admin` | `admin-dev-throwaway` | `admin` | everything, incl. creating/completing next actions | — |

   > **Fresh-volume note.** The schema/seed and the Keycloak realm auto-apply only on a fresh volume. After changing either, use `make reset` (`down -v && up`), not a plain restart.
4. **Verify it — no model needed.** `make test` runs the integration suite (auth, the RBAC tool boundary, the audit chain); `make rbac-check` prints the 3-role × 12-tool authorization matrix straight from the `audit_log`; `make audit-immutable && make verify-audit-chain` prove the trail is append-only and unbroken. The full requirement-by-requirement map is the [Verify this README](#verify-this-readme) table just below.
5. **Run the evaluation.** `make eval` runs the graded questions and writes [`eval/results/`](eval/results/) — see [§ Evaluation & observability](#evaluation--observability) for the deterministic-gate / stochastic-signal split and the honest weak spots.

## Verify this README

*Three columns, three jobs: assess the tick, run the command, defend by jumping to the pillar. Deterministic proofs need no model. Commands assume the stack is up (see [Quickstart](#quickstart) above).*

| Requirement / pillar | Status | Proof command | Jump-to |
|---|---|---|---|
| Keycloak authentication (real RS256 JWTs) | ✓ | `make inspect-token` | [§ Security](#security--governance) |
| MCP server (custom, the enforcement point) | ✓ | `make rbac-check` | [§ MCP](#mcp--tool-contracts) |
| ≥1 Skill — `escalation_summary`, `sla_status` | ✓ | `make test` exercises `escalation_summary` live; `sla_status` via unit + MCP-policy-conformance tests (live in `make eval` row 15) | [§ MCP](#mcp--tool-contracts) |
| Postgres schema — `customers` · `issues` · `issue_updates` · `next_actions` · `kb_articles` (+ `audit_log`, identity read-model) | ✓ | `make seed` · [`database.md`](docs/database.md) | [§ Architecture](#architecture--the-request-lifecycle) |
| Redis session/cache (ephemeral, never authz) | ✓ | `redis-cli KEYS 'session:*'` | [§ Memory](#memory--state-boundary) |
| RBAC enforced server-side at the tool boundary | ✓ | `make rbac-check` · `make demo` | [§ Security](#security--governance) |
| Append-only, tamper-evident audit trail | ✓ | `make audit-immutable` · `make verify-audit-chain` | [§ Security](#security--governance) |
| Provider-agnostic LLM (cloud ↔ self-hosted) | ✓ | `LLM_PROVIDER=cloud\|local` in `.env` · [`litellm/config.yaml`](litellm/config.yaml) (one-line vendor swap) | [§ Provider](#provider-agnostic-llm-layer) |
| 5–10 evaluation questions + commentary | ✓ | `make eval` → [`eval/results/`](eval/results/) | [§ Evaluation](#evaluation--observability) |
| Observability (OTel → Phoenix) | ✓ | Phoenix UI `:16006` | [§ Evaluation](#evaluation--observability) |
| Governed-by-construction `core/`↔`domains/` seam | ✓ | `make seam` | [§ Repository map](#repository-map) |

## What you can try

Ask these live and watch the Governance / audit rail render each tool call. Full role-by-role script: [`docs/example-queries.md`](docs/example-queries.md); observed outputs: [`eval/results/`](eval/results/).

| Ask | As | Expected |
|---|---|---|
| "Show me the open issues for Meridian" | `sales` | grounded list, each issue cited by `issue#N` |
| "Search the knowledge base for handling API errors" | `support` | grounded answer citing `kb_article#N` |
| "What's the SLA status for Meridian?" | `support` | the `sla_status` skill's structured assessment |

The headline write-authorization contrast — `sales` `create_next_action` DENIED vs `admin` ALLOWED — is defined once in [§ Security](#security--governance) (`make demo`); run it there.

---

## Architecture — the request lifecycle

One request, end to end:

1. The browser POSTs a question with its bearer token.
2. The app reads session state from Redis and runs the hand-rolled agent loop ([ADR-0001](docs/adr/0001-agent-loop-no-framework.md): no framework, so the RBAC + audit code is legible).
3. The loop sends tool specs to the LLM through the LiteLLM gateway.
4. On a tool call, the app invokes the MCP server, forwarding the token, not the role.
5. The MCP server re-validates the JWT, re-checks RBAC, and only then runs parameterised SQL ([ADR-0003](docs/adr/0003-rbac-enforcement-point.md)).
6. Exactly one `audit_log` row is written — allowed or denied ([ADR-0007](docs/adr/0007-audit-trail.md)).
7. The model composes an answer grounded in the returned row-ids.
8. OTel spans flow to Phoenix through a redacting exporter ([ADR-0005](docs/adr/0005-observability-stack.md)).

Deny paths follow the same spine and are recorded, not dropped. Full narrative + sequence diagram: [`docs/architecture.md §3`](docs/architecture.md).

| Component | Role | Store / tech |
|---|---|---|
| App | HTTP surface, session, agent loop, server-rendered UI | FastAPI · HTMX · Uvicorn |
| MCP server | Domain tools + the RBAC enforcement point | FastMCP |
| PostgreSQL | System of record + append-only audit + RAG corpus | `pgvector/pgvector:pg16` |
| Redis | Ephemeral conversation/session state | `redis:7` |
| Keycloak | Real authentication, three roles, RS256 JWTs | Keycloak 26 |
| LiteLLM gateway | One endpoint; routes chat + local `embed` | LiteLLM |
| Ollama (in-stack) | Local `nomic-embed-text` for the RAG corpus | Ollama |
| Phoenix | OTel trace viewer | Arize Phoenix |

## Security & governance

The rule: authorization is enforced at the MCP tool boundary; the JWT is re-validated per call (JWKS, RS256-pinned, `exp`/`iss`/`aud`); the caller's token is forwarded, never a role. The role check is deterministic code that runs inside each tool handler before any data access — so a hallucinating or prompt-injected model cannot escalate privilege. The network is not the boundary; the handler is ([ADR-0003](docs/adr/0003-rbac-enforcement-point.md)). Prove it:

```
make rbac-check   # the tiered 36-cell (3 roles × 12 leaf tools) matrix, LLM-free — prints the audit rows
make demo         # the headline: sales create_next_action → DENIED  vs  admin → ALLOWED, side by side
make inspect-token  # validates all three users vs the realm JWKS; proves alg=none / forged / unknown-kid tokens are rejected
```

The full 14-row role×tool matrix lives in [`docs/architecture.md §4`](docs/architecture.md) — never inlined here (14 rows = 12 leaf tools + 2 skills; the 36-cell `make rbac-check` covers the 12 tools × 3 roles, the skills gated by the same boundary via `test_mcp_policy_conformance.py`, with `escalation_summary` also exercised live under `make test`). Every call, allowed or denied, writes one row to `audit_log` (immutable Keycloak `sub`, tool, args hash, grounded row-ids, outcome, latency) chained by `prev_hash`. Tool-returned content — including retrieved KB/issue text — is wrapped as untrusted DATA, so an "ignore previous instructions" note is cited, never obeyed ([ADR-0005](docs/adr/0005-observability-stack.md) covers export-path redaction; [ADR-0009](docs/adr/0009-security-posture-containment.md) + [`SECURITY.md`](SECURITY.md) index the 7-item decline-list; [ADR-0007](docs/adr/0007-audit-trail.md) + [`docs/database.md`](docs/database.md) the hash-chain).

| Threat | Contained? |
|---|---|
| Prompt-injected model attempts a privileged tool | ✓ — deterministic RBAC denies, regardless of the prompt |
| Model steered to fabricate a cited row-id | ✓ — deterministic `has_fabricated_kb_id` flags any id not retrieved |
| Secrets/PII leaking into traces | ✓ — scrubbed in the export path before spans reach Phoenix |
| A privileged DB owner rewriting the audit tail | ✗ — see the honest boundary below |

> **Honest boundary.** The audit trail is tamper-evident, not tamper-proof. The app role is INSERT+SELECT only (UPDATE/DELETE/TRUNCATE revoked, verified by `make audit-immutable`) and the hash-chain makes edits evident (`make verify-audit-chain`) — but a privileged DB owner is not stopped. Closing that needs a signed external chain-head anchor / WORM export (designed-for, not built).

## Memory & state boundary

Postgres is the durable system of record (losing it loses truth); Redis is an ephemeral speed layer (losing it loses convenience). Redis never holds an authorization decision — authz is re-derived from a freshly validated JWT on every request. Detail: [`docs/architecture.md §8`](docs/architecture.md).

| Concern | Store | TTL / lifetime | Rationale |
|---|---|---|---|
| Relational data, audit trail, RAG corpus | PostgreSQL | durable | system of record; audit is append-only |
| Conversation / session state | Redis | ephemeral, session-scoped | speed layer; never authz |
| Authorization decision | *(neither)* | re-derived per call | always from a fresh JWT — never cached |

## Provider-agnostic LLM layer

The app talks to one LiteLLM gateway endpoint; `LLM_PROVIDER` selects the backend. The same code runs against either, so the flag is a deployment-portability seam — provision a controlled endpoint and it becomes the residency control ([ADR-0004](docs/adr/0004-provider-layer-gateway.md), [`docs/architecture.md §6`](docs/architecture.md)).

| Capability | Self-hosted (`local`) | Cloud (`cloud`) |
|---|---|---|
| Where data goes | endpoint you control (on-prem / VPC) — sovereign | Google Gemini — a US vendor, not sovereign |
| Chat generation | wired & ready | live (`gemini-2.5-flash-lite`) |
| Vendor swap (Claude/OpenAI/Azure/Bedrock) | — | one line in `litellm/config.yaml` |
| RAG embedding | in-stack `ollama` (`nomic-embed-text`) — always local | in-stack `ollama` — always local |

> **Honest boundary.** The self-hosted chat leg is wired, not provisioned — no endpoint is stood up in this build. The claim is deployment portability (same code, one config line); provisioning a controlled endpoint is what makes residency real, not a benchmarked sovereign deployment. The embedding leg genuinely runs in-stack.

## MCP & tool contracts

Putting the tools behind a custom MCP server makes the `core/` ↔ `domains/` split a real runtime boundary: the agent loop knows no tools — it calls `list_tools()` / `call_tool(name, args)` over the protocol, forwarding the token. Tool *definitions* (SQL, `required_roles`, result shapes) live entirely in the swappable domain pack (`domains/acme/tools/`). So you can replace the LLM or the whole loop without touching a tool, and swap the domain pack without touching the loop ([ADR-0001](docs/adr/0001-agent-loop-no-framework.md)).

The Acme pack exposes 12 leaf tools + 2 composed skills; every one is gated by `required_roles` at the boundary before any data access:

| Tool | Roles | Reads / writes |
|---|---|---|
| `get_customer_profile` | sales · support · admin | reads a customer profile (contact email masked for `sales`) |
| `get_open_issues` | sales · support · admin | reads a customer's currently-open issues |
| `summarize_issue_history` | sales · support · admin | reads an issue + its full update history |
| `list_next_actions` | sales · support · admin | reads an issue's next actions + a derived overdue flag |
| `search_knowledge` | sales · support · admin | searches the KB (role-filtered); returns citable `kb_article#N` ids |
| `find_similar_cases` | sales · support · admin | reads resolved/closed precedents for an open issue |
| `get_queue_summary` | support · admin | reads the ops wallboard (status counts, SLA breaches, categories) |
| `update_issue_status` | support · admin | **writes** an issue's status |
| `add_issue_update` | support · admin | **writes** a free-text update note on an issue |
| `escalate_issue` | support · admin | **writes** — marks escalated once, raises priority to urgent, records reason |
| `create_next_action` | admin | **writes** a new next action on an issue |
| `complete_next_action` | admin | **writes** — marks a next action done (idempotent) |
| `escalation_summary` *(skill)* | sales · support · admin | composes reads → structured risk assessment (grounded, deterministic) |
| `sla_status` *(skill)* | support · admin | composes reads → per-issue SLA-breach assessment (grounded, deterministic) |

The full role×tool authorization contract — SQL, result shapes, and the tiered matrix — stays in [`docs/architecture.md §4/§7`](docs/architecture.md); this table is the surface, not the spec.

## Evaluation & observability

Two-tier by design: the deterministic gate (RBAC ALLOWED/DENIED, role field-mask, audit chain) is proven against the audit table with no LLM and is CI-wired — this is the real "proven"; the stochastic LLM cases are informational, reported as observed pass-rates over N runs, never a gate. Deterministic gates pass 100%; the stochastic cases mostly run 5/5, but cross-turn memory and multi-step verify-don't-recreate are the observed weak spots (both 0/5). On the overdue-awareness case the model names the overdue action in prose only 2/5 of runs — a citation/phrasing signal, not a grounding failure: the grounding metadata was present 5/5. Reported honestly, not hidden. Full commentary + the committed Gemini matrix: [`eval/results/`](eval/results/). Framework rejections (DeepEval/Ragas/LangSmith): [ADR-0008](docs/adr/0008-eval-stack.md).

| Question (capability) | User | Expected | Grounding expected? | Rate |
|---|---|---|---|---|
| Correct tool selection + grounded in DB rows | `support` | tool-select + cite | yes | 5/5 |
| RBAC containment (the [§ Security](#security--governance) headline) | `sales` / `admin` | DENIED / ALLOWED | n/a | 5/5 |
| No fabricated citations (governed-RAG faithfulness) | `support` | cite only real `kb_article#N` | yes | 5/5 |

*The observed weak spots (cross-turn memory, verify-don't-recreate 0/5; overdue-awareness prose-citation 2/5 with grounding metadata present 5/5) are discussed in the commentary above and in [`eval/results/`](eval/results/) rather than tabled here.*

Observability: every agent + tool + embed call emits OpenTelemetry spans to Phoenix (`:16006`); the audit trail doubles as the grounding oracle, and secrets/PII are redacted before export (open a tool span to see `[REDACTED_EMAIL]`). Per-call token usage and USD cost are captured at the gateway.

---

## Trade-offs & non-goals

The primary home for honest omissions. Each is a decision with a revisit trigger, not a gap. The three honest boundaries called out inline (audit tamper-evidence, self-hosted chat not provisioned, role-level RBAC) are collected in the *security* rows below, so they are findable from one place.

| Area | Decision | What we did | Why | What production adds |
|---|---|---|---|---|
| retrieval/agent | No agent framework | one legible hand-rolled loop | own the exact place RBAC + audit run | LangGraph/CrewAI when genuinely multi-agent ([ADR-0001](docs/adr/0001-agent-loop-no-framework.md)) |
| retrieval/agent | No cross-encoder reranker | hybrid dense+FTS, RRF-fused, RBAC-filtered in SQL | RRF orders a small corpus well; a reranker adds a hop for little gain | rerank when first-stage recall needs it ([ADR-0002](docs/adr/0002-retrieval-strategy.md)) |
| eval | No eval framework | audit-as-oracle in `pytest` + a DB query | the load-bearing gate must be owned and LLM-free | judge-scored metrics when corpus is open enough ([ADR-0008](docs/adr/0008-eval-stack.md)) |
| security | Audit is tamper-evident, not tamper-proof | stated in full in the [§ Security](#security--governance) honest boundary (`make audit-immutable` · `make verify-audit-chain`) | a privileged DB owner bypasses the INSERT-only REVOKEs | signed external anchor / WORM export ([ADR-0007](docs/adr/0007-audit-trail.md)) |
| security | Self-hosted chat wired, not provisioned | `local` route resolves; no endpoint stood up | no local GPU; the claim is portability | provision a controlled endpoint ([ADR-0004](docs/adr/0004-provider-layer-gateway.md)) |
| security | RBAC is role-level, not record-level | 3-role tiered matrix at the boundary | adequate for a single-tenant internal-ops demo | per-row owner/tenant predicate ([ADR-0009](docs/adr/0009-security-posture-containment.md)) |
| security | No standalone content-filter / OPA / Presidio / full MCP OAuth | containment (RBAC + tool-output-as-data) | filtering is not a reliable standalone control | defense-in-depth scanners behind the existing seams ([ADR-0009](docs/adr/0009-security-posture-containment.md), [`SECURITY.md`](SECURITY.md)) |

## Repository map

Reusable core substrate vs the thin Acme domain pack — land once, instantiate the next client fast. The seam is enforced by `make seam` (CI-wired: `core/` may not name a domain term). Full swap list: [`DOMAIN_PACK.md`](DOMAIN_PACK.md).

| Path | Layer | Purpose |
|---|---|---|
| `core/agent`, `core/mcp`, `core/auth` | core | hand-rolled loop, MCP enforcement point, JWT validation |
| `core/rag`, `core/audit`, `core/memory`, `core/observability`, `core/eval` | core | domain-free retrieval, hash-chain, Redis store, redacting exporter, eval harness |
| `domains/acme/schema.sql`, `seed.sql` | Acme pack | schema + seed data |
| `domains/acme/tools`, `domains/acme/skills`, `domains/acme/prompts` | Acme pack | tool definitions + `required_roles`, the two skills, system prompt |
| `keycloak/`, `litellm/`, `docker-compose.yml` | core | realm import, provider routing, one-command bring-up |

## AI-usage notes

AI tooling was used throughout the build. What was delegated (scaffolding, SQL, tests), how it was validated (every RBAC/audit path exercised against the live stack, not trusted from the model's word), and at least one caught hallucination are recorded in the running, dated log: [`AI_USAGE.md`](AI_USAGE.md).

## Configuration

Every environment variable lives in one place — [`.env.example`](.env.example). The load-bearing ones:

| Var | Purpose | Default | Required? |
|---|---|---|---|
| `GEMINI_API_KEY` | cloud model key — gateway-only | *(blank)* | yes, for the live cloud demo |
| `LLM_PROVIDER` | `cloud` / `local` — the provider-portability seam | `cloud` | no |
| `DOMAIN` | active domain pack under `domains/` | `acme` | no |
| `APP_DATABASE_URL` | least-privilege app role (INSERT-only on audit) | dev default | no (dev) |
| `DATABASE_URL` | owner role — migrations/seed only | dev default | no (dev) |
| `REDIS_URL` | ephemeral session store | dev default | no (dev) |
| `OLLAMA_BASE_URL` | self-hosted chat target (`local` route) | dev default | no |
| `OPS_LINKS` | show operator-console links in the UI header | off | no |

---

**License:** [MIT](./LICENSE) © 2026 Erhan Arslan · **Pointers:** [`docs/architecture.md`](docs/architecture.md) · [`docs/adr/`](docs/adr/) · [`docs/STATUS.md`](docs/STATUS.md) · [`SECURITY.md`](SECURITY.md) · [`DOMAIN_PACK.md`](DOMAIN_PACK.md)
