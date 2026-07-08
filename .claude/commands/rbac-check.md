---
description: Run the RBAC matrix and print the audit rows it produced
argument-hint: ""
allowed-tools: Bash(make:*), Bash(docker compose:*), Read
---

Run the RBAC allow/deny matrix against the running stack and print the audit-log
rows it produced, so RBAC behaviour is proven by the audit table rather than
asserted.

This is wired up (step 08). It runs `make rbac-check`, which drives the full
tiered 3-role × 12-tool matrix (a tiered ALLOW/DENY matrix across the leaf
tools, NOT a flat 3×N product) through the **live MCP server** with real
Keycloak tokens (`tests/test_rbac_matrix_integration.py`) and then prints the
`audit_log` rows —
caller, role, tool, outcome (including `DENIED` and `AUTH_FAILED`), grounded
row-ids, latency — as the evidence.

Steps:

1. Ensure the stack is up (`make up`). On a machine using a local port override,
   pass the remapped URLs, e.g.
   `KC_URL=http://localhost:18080 MCP_URL=http://localhost:18001/mcp APP_DATABASE_URL=postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme make rbac-check`.
2. Otherwise just run `make rbac-check` (standard-port defaults).

Report the pytest result (all 36 role×tool cells + the deny-no-execute and
forged-token checks) and the printed audit rows. Do not fabricate rows — show
the real output.
