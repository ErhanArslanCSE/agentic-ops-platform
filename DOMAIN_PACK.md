# Re-instantiating for a new client

The platform is not welded to Acme: the domain is a swappable pack under `domains/{DOMAIN}/`, selected by the
`DOMAIN` env var. `core/` is domain-free (a CI grep proves it). To stand up a new client `foo`, copy
`domains/acme/` → `domains/foo/`, set `DOMAIN=foo`, and swap these files — nothing in `core/` changes:

| File | What the client swaps |
|---|---|
| `domains/foo/schema.sql` | relational schema (+ the append-only `audit_log`, kept as-is) |
| `domains/foo/seed.sql` | seed/reference data |
| `domains/foo/tools/definitions.py` | tool bindings + each tool's `required_roles` (the RBAC matrix) |
| `domains/foo/skills/` | structured skills (e.g. the escalation summary) |
| `domains/foo/prompts/system.md` | the grounding system prompt |
| `keycloak/realm.json` | realm: roles + test users (must match the tools' `required_roles`) |

RBAC stays explicit code at the tool boundary — it lives in the pack's `required_roles`, not a plugin
framework. The LLM is a separate swap: the route (cloud/local) is the `LLM_PROVIDER` env var, and the cloud
vendor is one line in `litellm/config.yaml` (the `model:` line).
