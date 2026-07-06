---
description: Run the RBAC matrix and print the audit rows it produced
argument-hint: ""
allowed-tools: Bash(make:*), Bash(docker compose:*), Read
---

Run the RBAC allow/deny matrix against the running stack and print the audit-log
rows it produced, so RBAC behaviour is proven by the audit table rather than
asserted.

**Current status: not wired up yet.** The RBAC matrix, the tool boundary, and
the audit table do not exist at this stage of the build. Do NOT pretend to run a
check or print fabricated rows.

State plainly that this command is not yet operational, and name what has to
exist first: the domain tools, the MCP tool-boundary RBAC enforcement, and the
immutable `audit_log` table. Once those land, this command should:

1. Run the RBAC matrix (each role against each tool, including the deny paths).
2. Query the `audit_log` table and print the resulting rows — caller, role,
   tool, outcome (including `DENIED`) — as the evidence.

Until then, report clearly that it is a placeholder awaiting the RBAC layer.
