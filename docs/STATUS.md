# Status

A point-in-time snapshot of what is built versus planned. This is a snapshot, not a maintained scratchpad —
for the history read the git log, for the "why" read [`adr/`](adr/).

**Stage: auth proven.** The repo skeleton (`core/` + `domains/acme/` seam) is up, the full local stack comes
up healthy on `docker compose up`, and Keycloak issues real RS256 JWTs for all three roles with a validated
signature and consistent `iss`/`aud`. The app and MCP containers still expose only `/health`. The next step
is the Postgres schema + seed + immutable audit trail (step 05).

| Area | Status |
|---|---|
| Design docs — architecture, ADRs 0001–0009, NFR, requirements | built |
| Claude Code environment — settings, hooks, commands, `secure-component` + `shippable-doc` skills | built |
| Public-repo hygiene — LICENSE, README, `.env.example`, pre-commit, CI, SECURITY, CODEOWNERS | built |
| Repo skeleton — `core/` + `domains/acme/` layout, the seam + grep CI check | built |
| Compose scaffold — 6 services healthy, healthchecks + ordered startup, `/health` stubs | built |
| Keycloak realm (import, 3 roles/users, password grant) + RS256 JWKS validation + forgery-rejection proof | built |
| PostgreSQL schema + seed data | planned |
| MCP server + domain tools (RBAC at the boundary) | planned |
| Immutable audit trail | planned |
| Agent loop + LiteLLM provider gateway | planned |
| Redis session memory | planned |
| Customer Escalation Summary Skill | planned |
| Minimal Jinja + HTMX UI | planned |
| Observability — OpenTelemetry + Phoenix, redaction in the export path | planned |
| Eval harness + cloud-vs-local matrix | planned |
| `docker compose up` — infra healthy today; app/MCP contents fill in per step | built (infra) |

Related: [`../README.md`](../README.md) (overview + setup), [`architecture.md`](architecture.md) (design).
