# Security Policy

## Status

This is a **demonstration project**. It is functional and meant to be run end-to-end, but it is **not
production-hardened** and carries **no SLA**. Do not deploy it as-is to handle real customer data. The
dev-only credentials shipped in `.env.example` are placeholders for local use, not secrets.

## Reporting a vulnerability

If you find a security issue, please report it privately rather than opening a public issue:

- Use GitHub's **private vulnerability reporting** (the repository's *Security* tab → *Report a
  vulnerability*), or
- email the maintainer at the address on the GitHub profile.

Please include steps to reproduce and the impact you observed. I'll acknowledge and respond as time allows;
again, this is a demonstration project with no formal response-time commitment.

## Scope

Most relevant to this project: authentication and RBAC at the tool boundary, SQL parameterisation, secret
handling, and the audit trail. Findings on those surfaces are especially welcome.
