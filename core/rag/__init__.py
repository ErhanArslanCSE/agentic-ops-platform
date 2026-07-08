"""core.rag — generic, domain-free hybrid retrieval (dense + lexical, RRF-fused).

The reusable retrieval substrate a domain pack binds to a concrete corpus. No domain strings
live here (the core/ seam is domain-free); the calling tool supplies the corpus identifiers and
a trusted, static visibility/scope predicate.
"""

from core.rag.hybrid import (
    DEFAULT_CANDIDATE_POOL,
    DEFAULT_LIMIT,
    DEFAULT_RRF_K,
    Corpus,
    build_hybrid_sql,
    hybrid_search,
    to_vector_literal,
)

__all__ = [
    "DEFAULT_CANDIDATE_POOL",
    "DEFAULT_LIMIT",
    "DEFAULT_RRF_K",
    "Corpus",
    "build_hybrid_sql",
    "hybrid_search",
    "to_vector_literal",
]
