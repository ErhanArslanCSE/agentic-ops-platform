# Status

A point-in-time snapshot of what is built versus planned. This is a snapshot, not a maintained scratchpad —
for the history read the git log, for the "why" read [`adr/`](adr/).

**Stage: app auth.** The repo skeleton (`core/` + `domains/acme/` seam) is up, the full local stack comes up
healthy, Keycloak issues real RS256 JWTs, Postgres carries the Acme schema + seed with an INSERT-only audit
trail (non-superuser `acme_app`; `make audit-immutable` proves it), and the FastAPI app now validates bearer
tokens and exposes a protected `/whoami` — authz re-derived from a freshly validated token per request. The
RBAC *primitive* (`get_caller`/`require_roles`/`assert_roles`) is wired and demonstrated; the graded
*enforcement point* is the MCP tool boundary (step 08). The MCP container still exposes only `/health`. The
next step is DB access + domain tools (step 07).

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
| MCP server + domain tools (RBAC at the boundary) | planned |
| Agent loop + LiteLLM provider gateway | planned |
| Redis session memory | planned |
| Customer Escalation Summary Skill | planned |
| Minimal Jinja + HTMX UI | planned |
| Observability — OpenTelemetry + Phoenix, redaction in the export path | planned |
| Eval harness + cloud-vs-local matrix | planned |
| `docker compose up` — infra healthy today; app/MCP contents fill in per step | built (infra) |

Related: [`../README.md`](../README.md) (overview + setup), [`architecture.md`](architecture.md) (design).
