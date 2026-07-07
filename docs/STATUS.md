# Status

A point-in-time snapshot of what is built versus planned. This is a snapshot, not a maintained scratchpad —
for the history read the git log, for the "why" read [`adr/`](adr/).

**Stage: skeleton.** The design docs and the Claude Code environment exist; product code does not yet. The
next step is the repo skeleton (`core/` + `domains/acme/`).

| Area | Status |
|---|---|
| Design docs — architecture, ADRs 0001–0009, NFR, requirements | built |
| Claude Code environment — settings, hooks, commands, `secure-component` + `shippable-doc` skills | built |
| Public-repo hygiene — LICENSE, README, `.env.example`, pre-commit, CI, SECURITY, CODEOWNERS | built |
| Repo skeleton — `core/` + `domains/acme/` layout, the seam + grep CI check | planned |
| Keycloak realm + JWT/JWKS validation | planned |
| PostgreSQL schema + seed data | planned |
| MCP server + domain tools (RBAC at the boundary) | planned |
| Immutable audit trail | planned |
| Agent loop + LiteLLM provider gateway | planned |
| Redis session memory | planned |
| Customer Escalation Summary Skill | planned |
| Minimal Jinja + HTMX UI | planned |
| Observability — OpenTelemetry + Phoenix, redaction in the export path | planned |
| Eval harness + cloud-vs-local matrix | planned |
| `docker compose up` — full bring-up with healthchecks | planned |

Related: [`../README.md`](../README.md) (overview + setup), [`architecture.md`](architecture.md) (design).
