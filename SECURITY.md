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

## Precise claims and accepted dev-scope limitations

I'd rather state these exactly than have them read as overclaims:

- **What "every call is audited" means, precisely.** Every **authorization decision** at the tool boundary
  is audited — ALLOWED, DENIED, and ERROR each write exactly one `audit_log` row, and a forged/expired token
  writes an `AUTH_FAILED` row. A request that is **schema-invalid** (e.g. an unknown/extra tool argument) is
  rejected by the MCP layer's input validation *before* it reaches the authorization chokepoint, so it
  creates **no** audit row — and also causes **no** data mutation. It is a rejected malformed request, not an
  un-audited authorization decision.
- **Audit: tamper-EVIDENT, not tamper-proof.** Two layers, both built. (1) The app role has `INSERT`+`SELECT`
  only on `audit_log`, with `UPDATE`/`DELETE`/`TRUNCATE` revoked (verified by `make audit-immutable`). (2) A
  `prev_hash` + chained-`ts` hash-chain makes editing any one row evident, since hiding it forces a full-tail
  rewrite (`make verify-audit-chain`). A **privileged DB owner/superuser defeats both** — it can rewrite the
  whole tail, silently TRUNCATE/DELETE trailing rows (no external length anchor), or forge timestamps; and
  write-time content authenticity isn't guaranteed (the app supplies the fields). The designed-for upgrade
  that closes the owner attacks is a **signed external chain-head anchor / WORM export** the DB owner doesn't
  control. We do not claim "immutable" or "tamper-proof" against a DBA.
- **`AUTH_FAILED` write amplification (accepted here).** Each unauthenticated/forged bearer triggers one
  `AUTH_FAILED` INSERT, unthrottled, so an anonymous attacker could grow `audit_log` without bound. Accepted
  for this local demo. In production this belongs behind edge rate-limiting, or pre-auth failures route to a
  bounded/separate sink rather than the primary trail.
- **RBAC is ROLE-level, not record-level.** The role check gates *which tools* a caller may use; it does not
  restrict *which records* within a tool's scope — a `sales_user` can read any customer, not only assigned
  accounts. Adequate for a single-tenant internal-ops demo; record/tenant-level authorization (a per-row
  owner/tenant predicate) is the trigger-documented upgrade. The knowledge-base search (`search_knowledge`)
  stays on the *same* side of this line: each `kb_articles` row carries a `min_role` tier
  (`sales_user < support_user < admin`) and the query filters `min_role = ANY(...)` **in SQL** to the tiers
  the caller holds, gating BOTH the returned article body AND its cited id (a hidden article leaks through
  neither grounding nor citation). That is ROLE-level visibility of whole articles — consistent with the
  invariant above, an *extension* of it, not a record-level owner/tenant predicate. The resolved-case
  precedent search (`find_similar_cases`) reads only resolved/closed issues, which are already all-role
  readable, so it adds no data-level filter at all.
- **Posture: containment over content-filtering.** The primary control against prompt injection is
  deterministic RBAC at the tool boundary plus treating tool output as untrusted data (nonce-delimited), NOT a
  content filter — declined on OWASP evidence. Full rationale + the threat model + the evidence-cited
  decline-list live in the README ("Security posture & threat model") and [ADR-0009](docs/adr/0009-security-posture-containment.md).
