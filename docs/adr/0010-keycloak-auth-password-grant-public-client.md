# ADR-0010 — Keycloak auth: Direct Access (password) grant + public client

**Status:** Accepted

## Context

The platform needs real authentication — real Keycloak, real RS256 JWTs, no mock (CLAUDE.md §2). Two shapes
are on the table for how a user obtains a token, and two for how the `acme-app` client authenticates:

- **Login flow:** OIDC authorization-code redirect vs. the Direct Access (Resource Owner Password
  Credentials) grant.
- **Client type:** confidential (client authenticates with a secret) vs. public (no secret).

Keycloak is the documented #1 time-sink of this build, and the demo must come up green on a fresh clone. The
authorization decision does *not* depend on either choice: RBAC is re-derived from a freshly validated JWT at
the MCP tool boundary (ADR-0003), regardless of how the token was minted or which client requested it.

## Decision

Use the **Direct Access (password) grant** behind a trivial form / token-paste box plus `scripts/get-token.sh`,
with `acme-app` as a **public** client (`publicClient: true`, `standardFlowEnabled: false`).

- **Rejected — OIDC auth-code redirect:** it reintroduces the issuer/hostname/redirect-URI trap and adds
  live-demo fragility on the hard-required component, for no functional benefit here. Still satisfies "real auth, no
  mock."
- **Rejected — confidential client:** the client secret would have to live in both the committed
  `keycloak/realm.json` and `.env` (a drift point and a secret in git) while adding ~zero protection, because
  client authentication is not the control here — the JWT is re-validated at the tool boundary (ADR-0003).

The issuer is pinned via the realm `frontendUrl` so `iss` is stable regardless of the host the token endpoint
is reached from; `KC_HOSTNAME` is left **unset** (setting it would override and drift the issuer).

## Consequences

- **Buys:** a reproducible, import-only realm that issues valid role-carrying RS256 tokens for all three
  roles on the first `docker compose up`, with the `iss`/`aud` traps closed and proven by
  `scripts/inspect-token.py` + `tests/test_jwt_validation.py`.
- **Costs / boundary:** the password grant (ROPC) is deprecated in OAuth 2.1 and public + password is a
  **demo-only** choice. **In production** this would be a **confidential client using authorization-code +
  PKCE**, not this grant. That is a deployment change, not a code change to the validator, which already pins
  RS256 and rejects `none`/HS256/unknown-`kid` structurally.
- Admin-console links resolve to `keycloak:8080` (the pinned `frontendUrl`), not reachable from the host
  browser — acceptable, since the realm is imported and we never drive the admin UI.
