# Status

A point-in-time snapshot of what is built versus planned. This is a snapshot, not a maintained scratchpad —
for the history read the git log, for the "why" read [`adr/`](adr/).

**Stage: governed tools.** The full local stack comes up healthy, Keycloak issues real RS256 JWTs, and the
five domain tools are now exposed behind the **custom MCP server — the RBAC enforcement point**. On every
tool call the MCP server re-validates the bearer JWT itself (JWKS, RS256 pinned; it never trusts a forwarded
role), authorizes against the tool's roles fail-closed, executes only on allow, and writes exactly one
`audit_log` row (DENIED with no execution, ALLOWED with grounded row-ids + latency, ERROR, or AUTH_FAILED) —
the domain write and its audit row in one transaction. Proven by the 3×5 matrix through a raw MCP client
(`make rbac-check`). Next: the LLM provider gateway + the agent loop (step 09).

| Area | Status |
|---|---|
| Design docs — architecture, ADRs 0001–0009, NFR, requirements | built |
| Claude Code environment — settings, hooks, commands, `secure-component` + `shippable-doc` skills | built |
| Public-repo hygiene — LICENSE, README, `.env.example`, pre-commit, CI, SECURITY, CODEOWNERS | built |
| Repo skeleton — `core/` + `domains/acme/` layout, the seam + grep CI check | built |
| Compose scaffold — 6 services healthy, healthchecks + ordered startup, `/health` stubs | built |
| Keycloak realm (import, 3 roles/users, password grant) + RS256 JWKS validation + forgery-rejection proof | built |
| PostgreSQL schema + seed data (customers/issues/issue_updates/next_actions, escalation + injection fixtures) | built |
| Immutable audit trail (`audit_log`, INSERT-only grant, non-superuser `acme_app`, proven by `make audit-immutable`) | built |
| FastAPI JWT validation + RBAC dependency (`get_caller`/`require_roles`) + protected `/whoami`, per-request authz | built |
| DB access layer (`acme_app`, parameterised) + 5 domain tools + field mask + `pg_trgm` fuzzy + grounding row-ids | built |
| MCP server (FastMCP, streamable-HTTP) — JWT re-validation + RBAC at the tool boundary + one audit row per call | built |
| Agent loop + LiteLLM provider gateway | planned |
| Redis session memory | planned |
| Customer Escalation Summary Skill | planned |
| Minimal Jinja + HTMX UI | planned |
| Observability — OpenTelemetry + Phoenix, redaction in the export path | planned |
| Eval harness + cloud-vs-local matrix | planned |
| `docker compose up` — infra healthy today; app/MCP contents fill in per step | built (infra) |

Related: [`../README.md`](../README.md) (overview + setup), [`architecture.md`](architecture.md) (design).
