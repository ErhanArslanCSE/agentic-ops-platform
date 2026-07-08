"""Unit tests for the generic hybrid-retrieval SQL builder (no DB).

F9 — the ``visible`` CTE must be declared ``NOT MATERIALIZED``. It is referenced up to 4× in the
vector path, so PostgreSQL would otherwise MATERIALIZE it, turning the dense arm into an exact
full-corpus cosine scan that bypasses the HNSW index. Inlining is a REWRITE (not cost-based), so it
holds regardless of corpus size — unlike an EXPLAIN assertion, which is a false-green at seed scale.
"""

from __future__ import annotations

import pytest

from core.rag import Corpus, build_hybrid_sql

pytestmark = pytest.mark.unit

_CORPUS = Corpus(
    table="issues",
    id_col="id",
    tsv_col="content_tsv",
    embedding_col="embedding",
    select_cols=("id", "subject"),
)


def test_dense_path_inlines_the_visible_cte():
    sql = build_hybrid_sql(
        _CORPUS, "status IN ('resolved', 'closed') AND id <> %s", with_vector=True
    )
    assert "visible AS NOT MATERIALIZED" in sql
    assert (
        "visible AS (" not in sql
    ), "the multiply-referenced CTE must never be the materialized form"


def test_degraded_path_also_inlines_the_visible_cte():
    sql = build_hybrid_sql(_CORPUS, "min_role = ANY(%s)", with_vector=False)
    assert "visible AS NOT MATERIALIZED" in sql
    assert "visible AS (" not in sql
