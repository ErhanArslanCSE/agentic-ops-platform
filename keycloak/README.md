# keycloak/ — realm import directory

`realm.json` is mounted into the Keycloak container at `/opt/keycloak/data/import` and
imported by `start-dev --import-realm` on container startup.

## What the realm defines

- **Realm `acme`**, with `frontendUrl` pinned to `http://keycloak:8080` so every token's
  `iss` is the in-network URL regardless of how the token endpoint is reached (host or
  in-network). This closes the classic localhost-vs-service-name `iss` trap. Because of
  this, admin-console links point at `keycloak:8080` (not resolvable from the host
  browser) — fine here, we drive everything by password grant, not the admin UI.
- **Client `acme-app`** — a **public** client with the Direct Access (password) grant
  enabled and the auth-code redirect flow **disabled** (deliberate; see ADR-0010). An
  attached `oidc-audience-mapper` puts `acme-app` into the access token's `aud`.
  > Public + password grant is a **demo-only** choice. In production this would be a
  > confidential client using auth-code + PKCE. It is safe here because client
  > authentication is not what protects data — RBAC is re-derived from a freshly
  > validated JWT at the MCP tool boundary (ADR-0003), not from how the token was minted.
- **Three realm roles** — `sales_user`, `support_user`, `admin` — and **three test
  users**, one per role.

## Test users (dev-only, throwaway)

| Username | Password | Role |
|---|---|---|
| `sales` | `sales-dev-throwaway` | `sales_user` |
| `support` | `support-dev-throwaway` | `support_user` |
| `admin` | `admin-dev-throwaway` | `admin` |

These are obviously-fake local demo credentials, not secrets (gitleaks allowlists this
file). Each user is seeded fully set up (`enabled`, `emailVerified`, first/last name, no
required actions, non-temporary password) — Keycloak 24+ otherwise fails the password
grant with `invalid_grant: Account is not fully set up`.

## Using it

```bash
make token USER=sales            # obtain a token via password grant
make inspect-token               # validate all three against JWKS + prove forgeries rejected
```

**Editing the realm:** re-import happens only on a fresh container, so after changing
`realm.json` run `make reset` (or `docker compose down -v && up`) — a plain restart will
not re-import.
