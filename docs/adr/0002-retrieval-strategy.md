# ADR-0002 — Retrieval strategy: trigram for name resolution, governed RAG for the knowledge surfaces

**Status:** Accepted — implemented. Per-decision build state is tracked in the status docs.

## Context

The platform answers two shapes of question, and they need two different retrieval mechanisms.

Most of the domain data is structured, small, and seeded, and the questions have exact answers: a customer
profile, a customer's open issues, an issue's history, the queue summary. Retrieval there is a keyed lookup
or a bounded relational query, not a similarity search — a typed tool running a parameterised SQL statement
is both the correct and the auditable tool. The one wrinkle in that structured path is **customer-name
resolution**: a staff member types a partial or misspelled name, which is a short-string match, not a
semantic one.

Two surfaces, however, are genuinely unstructured and are the ones where operational value comes from
similarity, not from an exact key:

- an internal **knowledge base** (playbooks / runbooks / FAQ) that staff search by symptom or how-to
  question; and
- **resolved-case precedent** — the free-text subject and resolution notes of already-closed issues, mined
  to suggest a next action grounded in what actually worked before.

For those two, an exact/relational query does not answer the question a user is really asking ("what do we
know about *this kind of* problem?"). That is a retrieval problem, and it has to stay governed: role-scoped,
grounded in citable rows, and injection-safe, because the corpus text reaches the model.

## Decision

Adopt a **two-part retrieval strategy**, each part matched to the data it serves.

**1. Customer-name resolution — lexical trigram, not embeddings.** Inside `get_customer_profile`, an exact
case-insensitive lookup first, then a Postgres `pg_trgm` trigram fuzzy fallback for a misspelled or partial
name. Trigram is chosen deliberately: it is the right tool for short-string typos at this scale, it is exact
and tenant-safe (an inspectable similarity score, no opaque vector), and embeddings would be both overkill
and unmeasurable on a handful of rows. It is exercised by the fuzzy customer-name eval question — a
partial/misspelled name must resolve to the correct customer.

**2. Governed RAG for the two knowledge surfaces.** `search_knowledge` (over the `kb_articles` corpus) and
`find_similar_cases` (over resolved/closed issues and their notes) each run a **hybrid retrieval**: a dense
arm (pgvector cosine over `vector(768)` embeddings) fused with a lexical arm (Postgres FTS,
`plainto_tsquery`/`ts_rank`) via **Reciprocal Rank Fusion in SQL**. The retrieval is governed by
construction:

- **Role-level RBAC, in SQL.** `kb_articles.min_role` gates whole articles by the caller's role tier; the
  filter gates BOTH the returned bodies AND the cited `row_ids`, so a lower-visibility role can leak neither
  a body nor an id through grounding. `find_similar_cases` reads the same resolved-issue data that is already
  all-role readable. This stays role-level, not record-level — consistent with the security posture.
- **Cited, not fabricated.** Each tool returns exact `row_ids` (`kb_article#N` / `issue#N`); the answer
  cites those ids and the grounding check ties every claim to a real row.
- **Injection-fenced.** Retrieved bodies/snippets are UNTRUSTED and reach the model only inside the agent
  loop's per-turn nonce fence — *cite, don't obey* — the same containment every issue note gets.
- **Local and sovereign.** Query and corpus are embedded by a **local** nomic-embed-text model running in a
  dedicated in-stack `ollama` container, reached through the gateway's `embed` route ([ADR-0004](0004-provider-layer-gateway.md));
  the RAG corpus never leaves the estate.
- **Degrades safely.** If the embedding endpoint is unavailable the dense arm drops out and retrieval
  degrades to FTS-only, which still returns cited rows on a clean clone (FTS is built-in, needs no endpoint).

**What is rejected / deferred.** A cross-encoder **reranker** is recorded as designed-for, not built — its
trigger is a corpus large enough that RRF fusion alone loses precision; at this corpus size it would add a
component the eval set could not meaningfully score. Emergent semantic *theme-clustering* over unlabelled
open-issue text (as opposed to the deterministic `issues.category` KPI) is likewise future work.

## Consequences

- Adds **one self-hosted embedding service** (the `ollama` container) plus the `pgvector` extension and a
  one-shot corpus-embedding bootstrap — no cloud embedding dependency. The base image moves to
  `pgvector/pgvector:pg16`; schema, extension, and the embed step all land via `make reset` on a fresh
  volume.
- The sovereignty story gets stronger, not weaker: embeddings are computed on infrastructure the operator
  controls and demonstrated live, so "the data never leaves the estate" holds for the RAG path as well as
  the structured path.
- Grounding and auditability are preserved end-to-end: every retrieved answer is traceable to cited rows and
  the tool call is logged, so the "proven, not asserted" posture extends to retrieval.
- Boundary / honest trade-off: `vector(768)` is pinned to the embedding model, so switching to a
  different-dimension model needs a column change and a full re-embed — the embedding provider swap is **not**
  the one-line change the cloud *chat*-vendor swap is. The un-automated risk is the RRF fusion / dynamic
  ORDER BY SQL, which stays a fixed allowlist and is human-reviewed for identifier injection (the value-
  binding contract in `core/db/pool.py` covers values, not identifiers).

---

Related: [`../architecture.md`](../architecture.md) §8 (memory boundary),
[ADR-0004](0004-provider-layer-gateway.md) (the gateway `embed` route the RAG path uses). Grounding as a
quality attribute is covered in the non-functional targets doc.
