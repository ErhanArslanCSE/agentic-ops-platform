# Status

A point-in-time snapshot of what is built versus planned. This is a snapshot, not a maintained scratchpad —
for the history read the git log, for the "why" read [`adr/`](adr/).

**Stage: vertical slice.** The functional slice closes: token → hand-rolled agent loop → dynamic tool
selection → grounded, row-cited answer → audit rows. The loop talks to a **LiteLLM gateway** (cloud route:
Google Gemini `gemini-2.5-flash-lite`; the model-vendor key is confined to the gateway service), forwards the
caller's token to the MCP boundary on every tool call, treats tool output as untrusted data, and is bounded
by a max-iter cap + wall-clock budget. Redis holds conversation state only. The audit trail is now
tamper-evident (a verified `prev_hash` chain) on top of DB-level immutability. Proven live: dynamic
selection, a break-the-DB soft-error (no fabrication), and the tamper-break. Next: the self-hosted route
(the `local` route is wired & ready but not provisioned here). `/chat` + the minimal UI are built (step 12).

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
