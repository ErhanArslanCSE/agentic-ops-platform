---
name: secure-component
description: >-
  Use when creating or modifying any code that authenticates a request or validates a JWT, enforces
  RBAC/authorization, builds or executes a SQL query, defines or wires an MCP tool, reads or caches
  customer/PII data, exports traces or logs, or writes to the audit_log table. Applies this project's
  non-negotiable security invariants (RULES.md, CLAUDE.md) as a pre-flight checklist before the code is
  written: JWT re-validation and RS256 pinning, RBAC at the MCP tool boundary, parameterised SQL, audit
  append-only + tamper-evidence, redaction-before-export, and treating tool output as untrusted data.
---

# Secure component pre-flight

A checklist applied **before writing** code on a sensitive surface, so the invariants hold by construction.
This is preventive; the read-only `code-reviewer` subagent is the detective pass afterward. Confirm the
items for the surface you are touching, then write. If any item cannot be met, STOP and raise it (RULES.md
impasse rule) rather than shipping a weaker invariant.

## Authentication / JWT — `core/auth/`, re-used in `core/mcp/`
- Validate signature **and** `exp`, `iss`, `aud`/`azp` — a valid signature is not "valid for me".
- Pin the algorithm to **RS256**. Reject `alg=none` and any HMAC alg (HS256 key-confusion using the RS256
  public key as the HMAC secret). Reject a token whose `kid` is not in the JWKS.
- Fetch and cache the realm JWKS; fail fast on missing auth config at startup, not at first request.
- Authorization is **re-derived from the freshly validated token every request** — never read a role from
  Redis or session state (else expiry/revocation is silently ignored).
- The token is validated in **two** places (FastAPI in `core/auth/` and the MCP server in `core/mcp/`).
  Share one validator in `core/` so the two cannot diverge; pin `alg` in both.

## RBAC at the MCP tool boundary — `core/mcp/`
- The MCP server **re-validates the bearer JWT itself and derives roles from the token**. It never trusts a
  forwarded role or header. Forward the **token**, not the role.
- Use FastMCP's `JWTVerifier`/`RemoteAuthProvider` (JWKS) and read identity via `get_access_token()` inside
  handlers — do not hand-parse headers. Pin transport to **streamable-HTTP, not stdio** (stdio has no
  per-call `Authorization` header, so enforcement collapses to "trust the process").
- Order per call: (1) validate token, derive roles; (2) authorize; on **DENY**, write an `audit_log` row
  with `outcome=DENIED` and return an authorization error **without the tool body executing**; (3) on
  ALLOW, execute, then write `outcome=ALLOWED` with `grounded_row_ids` and `latency_ms`.
- The deny path must be structurally unable to reach the tool body — verify that, don't assume it.
- Enforce the **full role × tool matrix**, including the middle-role negatives (`support_user →
  create_next_action` DENIED, `sales_user → update_issue_status` DENIED), not only the obvious deny.
- Use a fresh MCP client/session per chat turn carrying the caller's current bearer (honours expiry).

## SQL — `domains/*/tools/`, `core/` db access
- **Parameterised queries only.** Never f-string, `%`, `.format()`, or concatenate a value into SQL.
- The app DB role is least-privilege — not owner or superuser.

## Audit trail — `audit_log`
- One INSERT per tool call, `outcome` in `ALLOWED | DENIED | ERROR | AUTH_FAILED`. `ERROR` is real: emit it on
  tool/LLM failure, don't leave it decorative.
- Capture `user_id` (immutable Keycloak `sub` — the identity key), `user_name` (`preferred_username`, display
  only), `role`, `tool`, `args_hash`, `grounded_row_ids`, `latency_ms`, `prev_hash`. Never key identity on a
  mutable/reusable username.
- The app DB role has **INSERT + SELECT only** on `audit_log`; UPDATE/DELETE/TRUNCATE are revoked. Never write
  code that could mutate an audit row.
- The trail is **tamper-EVIDENT, not tamper-proof**: the `prev_hash` + chained-`ts` chain surfaces a
  single-row edit, but a privileged DB owner can rewrite the whole tail, TRUNCATE trailing rows, or forge
  timestamps. Do NOT write "immutable/tamper-proof" against a DBA — the honest claim is app-role
  immutability + content tamper-evidence, with a signed external anchor as the designed-for upgrade.

## Data / caching / PII
- Any Redis cache of a role-masked read must put the caller's role (or mask profile) **in the key**, or
  cache the pre-mask record and apply the mask **after** the read — else a `support_user` read leaks the
  full field to a later `sales_user`.
- Redis session keys are namespaced by `user_id` with a TTL. Bind a client-supplied `session_id` to the
  token's `user_id` (assert stored-owner == token `user_id`, else 403 + audit) — otherwise a session IDOR.
- Send only the fields a step needs to an external model (data minimisation) — not whole rows.

## Observability redaction — `core/observability/`
- Redact in the **export path**: a wrapping `SpanExporter` or OpenInference `TraceConfig` masking. Do **not**
  use `SpanProcessor.on_end` — the span is already ended and read-only there, so attribute mutation is a
  silent no-op and nothing is redacted.
- Scrub tool-call **arguments and results**, not just LLM spans; strip Authorization/Bearer/JWT/connection-
  string patterns. Keep raw rows un-redacted in Postgres deliberately (audit integrity).

## Tool output
- Free-text from the database (e.g. `issue_updates`) is **untrusted data**. Delimit it; never concatenate it
  into a prompt as instructions. Answers are grounded in tool output and cite row-ids; not-found is stated,
  not invented.
- **Model output is untrusted too — render it escaped.** The Jinja UI escapes model completions; never emit
  them as raw HTML or unsanitised markdown, or an injected `<script>` in a completion becomes XSS. See
  ADR-0009 (security posture).

---

After writing, run the structured skeptic pass (thesis → strongest antithesis → synthesis) and the
`code-reviewer` subagent over the diff before accepting. RULES.md governs.
