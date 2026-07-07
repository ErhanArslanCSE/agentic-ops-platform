# Status

A point-in-time snapshot of what is built versus planned. This is a snapshot, not a maintained log —
for the history read the git log, for the "why" read [`adr/`](adr/).

**Stage: feature-complete for the demo.** The full path runs end-to-end: login (Keycloak password grant) →
`/chat` + a minimal HTMX UI → hand-rolled agent loop → dynamic tool selection via the MCP boundary (JWT
re-validated, RBAC enforced, one audit row per call) → grounded, row-cited answer. The loop talks to a
**LiteLLM gateway** (cloud route: Google Gemini `gemini-2.5-flash-lite`; the model-vendor key is confined to
the gateway service), forwards the caller's token to the MCP boundary on every call, treats tool output as
untrusted data, and is bounded by a max-iter cap + wall-clock budget. Redis holds conversation state only.
The audit trail is append-only + tamper-evident (a verified `prev_hash` + chained-`ts` chain) on DB-level
immutability; traces are redacted before export to Phoenix; the eval's deterministic gate is CI-wired. The
self-hosted route is wired & ready but not provisioned. Per-component build state is in the table below.

| Area | Status |
|---|---|
| Design docs — architecture, ADRs 0001–0009, NFR, requirements | built |
| Claude Code environment — settings, hooks, commands, `secure-component` + `shippable-doc` skills | built |
| Public-repo hygiene — LICENSE, README, `.env.example`, pre-commit, CI, SECURITY, CODEOWNERS | built |
| Repo skeleton — `core/` + `domains/acme/` layout, the seam + grep CI check | built |
| Compose scaffold — 6 services healthy, healthchecks + ordered startup, `/health` stubs | built |
| Keycloak realm (import, 3 roles/users, password grant) + RS256 JWKS validation + forgery-rejection proof | built |
| PostgreSQL schema + seed data (customers/issues/issue_updates/next_actions, escalation + injection fixtures) | built |
| Audit trail — `audit_log`, INSERT-only grant, non-superuser `acme_app` (app-role immutability, `make audit-immutable`) | built |
| FastAPI JWT validation + RBAC dependency (`get_caller`/`require_roles`) + protected `/whoami`, per-request authz | built |
| DB access layer (`acme_app`, parameterised) + 5 domain tools + field mask + `pg_trgm` fuzzy + grounding row-ids | built |
| MCP server (FastMCP, streamable-HTTP) — JWT re-validation + RBAC at the tool boundary + one audit row per call | built |
| Audit tamper-evidence — `prev_hash` + chained-`ts` hash-chain (`make verify-audit-chain`); not tamper-proof vs a DBA | built |
| Agent loop (hand-rolled) + LiteLLM gateway (Gemini cloud; key confined) + vertical slice | built |
| Redis session memory (conversation only, namespaced by user, never authz) | built |
| Self-hosted route — `openai/<model>` via `OLLAMA_BASE_URL`, registers + resolves; endpoint not provisioned here | wired |
| Customer Escalation Summary Skill (structured workflow, per-access RBAC+audit, injection-immune) | built |
| `/chat` API (identity from token, hard timeout) + minimal Jinja/HTMX UI (session-IDOR closed, autoescaped, RBAC trace) | built |
| Observability — structured JSON tool logs + OTel spans (tool + LLM) + Phoenix; redaction in the export path (wrapping exporter) | built |
| Eval — deterministic gate (RBAC matrix + role-mask + audit chain, LLM-free, CI-wired) + stochastic LLM cases (informational pass-rates) | built |
| `docker compose up` — infra healthy today; app/MCP contents fill in per step | built (infra) |

Related: [`../README.md`](../README.md) (overview + setup), [`architecture.md`](architecture.md) (design).
