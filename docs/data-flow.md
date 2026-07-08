# Data flow

One request, end to end — both the happy path and the deny path in a single diagram, because the deny
path is the point of the design, not an afterthought. The trust boundary is drawn where it actually
lives: at the MCP tool handler, which re-validates the caller's token itself. Everything to the right of
that boundary runs only after re-validation. See [`architecture.md`](architecture.md) §3–§4 for the prose
and [`database.md`](database.md) for the `audit_log` row each call writes.

```mermaid
sequenceDiagram
    autonumber
    actor Staff as Staff browser
    participant App as FastAPI app + agent loop
    participant GW as LiteLLM gateway
    participant Model as Model (Gemini / self-hosted)
    participant MCP as MCP server — ENFORCEMENT POINT
    participant KC as Keycloak (JWKS)
    participant PG as PostgreSQL

    Staff->>App: question + bearer token (HttpOnly cookie)
    App->>GW: conversation + tool specs
    GW->>Model: prompt
    Model-->>App: "call tool T(args)"

    Note over App,MCP: the app forwards the TOKEN, not the role

    App->>MCP: call T(args) + bearer token
    MCP->>KC: fetch JWKS · verify signature, exp/iss/aud, alg=RS256
    Note over MCP,PG: trust boundary — nothing past here runs until the token re-validates

    alt token invalid / expired / forged
        MCP->>PG: INSERT audit row (outcome = AUTH_FAILED)
        MCP-->>App: 401 — the tool body never runs
    else token valid
        MCP->>MCP: derive roles from the token; is role in required_roles?
        alt authorized
            opt retrieval tool (search_knowledge / find_similar_cases)
                MCP->>GW: embed query (local `embed` route → in-stack Ollama)
                Note right of MCP: dense (pgvector) + FTS arms, fused by RRF in SQL;<br/>RBAC-filtered; degrades to FTS-only if embed is down
            end
            MCP->>PG: parameterised SQL (read / write)
            MCP->>PG: INSERT audit row (outcome = ALLOWED · grounded_row_ids · latency)
            MCP-->>App: tool result (row-ids)
            App->>GW: tool result as UNTRUSTED data (delimited, not instructions)
            GW->>Model: grounded context
            Model-->>App: final answer, citing row-ids
            App-->>Staff: answer + tool-call trace
        else denied
            MCP->>PG: INSERT audit row (outcome = DENIED)
            Note right of MCP: the tool body never executes;<br/>the args never reach a query
            MCP-->>App: authorization error
            App-->>Staff: refusal surfaced — the DENIED row is the evidence
        end
    end
```

## The happy path

The app runs a hand-rolled agent loop: it sends the conversation and the available tool specs through the
one LiteLLM gateway endpoint, and the model replies with either a tool call or a final answer. When it asks
for a tool, the app calls the MCP server and **forwards the bearer token, not a role.** The MCP server
re-validates that token against the Keycloak JWKS (signature, `exp`/`iss`/`aud`, algorithm pinned to RS256),
derives the caller's roles from it, authorizes against the tool's `required_roles`, runs parameterised SQL,
and writes one `audit_log` row before returning. The result comes back to the loop as **untrusted data** —
delimited, never concatenated into the prompt as instructions — and the model composes an answer grounded in
it, citing the row-ids it was built from.

## The deny path — why this shape

If the role check fails, the tool body never executes: the MCP server writes a `DENIED` audit row and
returns an authorization error, and the request arguments never reach a query. If the token itself is bad —
expired, unsigned, or forged — the server writes an `AUTH_FAILED` row and returns 401 before any tool logic
runs at all. Two things are load-bearing here:

- **The boundary is the handler, not the network.** Because the MCP server re-validates the token itself,
  reaching the container is not enough to act — an upstream service cannot assert `admin` by forwarding a
  header. This is what avoids the confused-deputy problem.
- **A refusal is recorded, not silent.** Every denied or failed attempt leaves an append-only audit row, so
  the trail is the same oracle for what was *blocked* as for what was *allowed*. `make rbac-check` drives the
  full role × tool matrix through the live server and prints exactly these rows.

Authorization is never decided by the model or by a prompt: the check is deterministic server-side code that
runs regardless of what the model says, so a prompt-only bypass attempt simply produces a `DENIED` row.

## Retrieval (RAG) tools — the same path, plus a local embed hop

Two tools — `search_knowledge` (the curated knowledge base) and `find_similar_cases` (resolved-case
precedent) — run a hybrid retrieval step *inside* the authorized branch above, after RBAC and before the
audit row. The MCP server embeds the query **locally** through the gateway's `embed` route (the in-stack
`nomic-embed-text` model), then runs a pgvector cosine arm and a Postgres full-text arm and fuses them with
reciprocal-rank fusion in SQL. Three properties keep it inside the same trust model as every other tool:

- **RBAC-filtered in SQL.** `search_knowledge` applies the caller's role tier as a `min_role` filter that
  gates both the returned bodies *and* the cited ids, so a lower-tier role gets a strict subset — a hidden
  article can leak through neither the answer nor grounding. `find_similar_cases` is scoped to resolved/closed
  issues (already all-role readable) and excludes the query issue.
- **Cited, not fabricated.** The tool returns exact `row_ids` (`kb_articles` / `issues`); the model cites
  `kb_article#N` / `issue#N` and cannot invent a source.
- **Cite, don't obey.** Retrieved bodies are untrusted free text, nonce-delimited by the loop exactly like an
  issue note — grounding to cite, never instructions to follow. If the embed endpoint is unreachable the
  dense arm drops and retrieval **degrades to full-text only**, still returning cited rows.

## Bootstrap — embedding the corpus before the app serves

Retrieval needs vectors, and they are built once at startup, not at query time. On `docker compose up` (or
`make reset`): Postgres initdb applies `schema.sql` + `seed.sql` (rows without embeddings) → the `ollama`
service comes up healthy with the model present → a one-shot `embedder` job runs `scripts/build-embeddings.py`
(embedding `kb_articles` and the resolved-issue notes via the local `embed` route, writing the vectors, then
`ANALYZE`) and exits 0 → only then do the app and MCP start, so a plain start yields a fully-embedded stack.
The embed step runs as the DB **owner** inside the container; the app and MCP keep their least-privilege
`acme_app` role (SELECT on the corpus, never write to the embedding columns). No cloud call, no manual step,
no opaque precomputed vectors in the seed — the embeddings are generated on the operator's own hardware.
