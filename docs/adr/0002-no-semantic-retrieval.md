# ADR-0002 — No semantic-retrieval layer (RAG / vector / hybrid / rerank)

**Status:** Accepted — decision only; the implementation is not yet in the tree (the repo is at skeleton
stage). Build status is tracked in the roadmap and status docs.

## Context

The domain data is structured, small, and seeded, and the questions have exact answers: a customer profile, a
customer's open issues, an issue's history. Retrieval here is a keyed lookup or a bounded relational query,
not a similarity search over an unstructured corpus.

On a handful of seeded rows, retrieval *quality* is also unmeasurable — there is no corpus large enough for
recall/precision to mean anything, so a vector layer would be a component the eval set could not score.
Current practice for this data shape argues against reaching for RAG by default.

## Decision

Build no embeddings, vector store, hybrid fusion, or reranker. Answers come from typed tools running
parameterised relational queries.

The one narrow retrieval addition that **is built**: a **lexical trigram similarity match (Postgres
`pg_trgm`), not embeddings**, inside `get_customer_profile` — an exact case-insensitive lookup first, then a
trigram fuzzy fallback for a misspelled or partial customer name. Trigram is chosen over vectors deliberately:
it is the right tool for short-string typos at this scale, and embeddings would be both overkill and
unmeasurable on a handful of rows. This is not dead code — it is exercised by the fuzzy customer-name eval
question (step 14): a partial/misspelled name must resolve to the correct customer.

`pgvector` + hybrid search + reranking are recorded as **designed-for, not built**. The trigger to build them
is real unstructured retrieval at scale — e.g. free-text issue history large enough that a keyed/relational
query no longer suffices and retrieval quality becomes measurable.

## Consequences

- Zero new infrastructure from this decision.
- Nothing is added that the eval cannot score, which keeps the "proven, not asserted" posture honest.
- The trade-off is documented rather than hidden: if the data shape changes to unstructured-at-scale, the
  decision is revisited against the trigger above, not silently.

---

Related: [`../architecture.md`](../architecture.md) §8 (memory boundary). Grounding as a quality attribute is
covered in the non-functional targets doc (linked once it lands, in the docs-system cross-reference pass).
