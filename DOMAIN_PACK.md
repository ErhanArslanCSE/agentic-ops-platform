# Re-instantiating for a new client

The platform is not welded to Acme: the domain is a swappable pack under `domains/{DOMAIN}/`, selected by the
`DOMAIN` env var. `core/` is domain-free (a CI grep proves it). To stand up a new client `foo`, copy
`domains/acme/` → `domains/foo/`, set `DOMAIN=foo`, and swap these files — nothing in `core/` changes:

| File | What the client swaps |
|---|---|
| `domains/foo/schema.sql` | relational schema (+ the append-only `audit_log`, kept as-is), plus the governed RAG corpus tables — `kb_articles` and the `embedding vector(768)` / `content_tsv` columns on the retrievable tables (`pgvector` + `pg_trgm` extensions stay) |
| `domains/foo/seed.sql` | seed/reference data (incl. the client's `kb_articles` knowledge base + a resolved-case precedent corpus) |
| `domains/foo/tools/definitions.py` | tool bindings + each tool's `required_roles` (the RBAC matrix) — including the pack's RAG tools (`search_knowledge` / `find_similar_cases`) and their role-visibility filter |
| `domains/foo/skills/` | structured skills (e.g. the escalation summary + SLA status) |
| `domains/foo/prompts/system.md` | the grounding system prompt |
| `keycloak/realm.json` | realm: roles + test users (must match the tools' `required_roles`) |

RBAC stays explicit code at the tool boundary — it lives in the pack's `required_roles`, not a plugin
framework. The LLM is a separate swap: the route (cloud/local) is the `LLM_PROVIDER` env var, and the cloud
vendor is one line in `litellm/config.yaml` (the `model:` line). The RAG corpus is embedded LOCALLY: the
in-stack Ollama `embed` route (`nomic-embed-text`, 768-dim) and the one-shot `make embed` bootstrap are
domain-free too — a new pack reuses them as-is, so embeddings never leave the estate. (Changing the embedding
model to a different dimension is the one non-one-line swap: `vector(N)` is pinned to the model, so it needs
a column change + a full re-embed.)
