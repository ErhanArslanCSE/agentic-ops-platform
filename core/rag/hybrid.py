"""Generic hybrid retrieval — dense (pgvector cosine) + lexical (Postgres FTS), fused with
Reciprocal Rank Fusion (RRF). Domain-free machinery: it knows nothing about what the corpus
holds, only that a table exposes an id column, a ``tsvector`` column, an embedding column, and a
set of display columns. A domain tool binds a concrete corpus and supplies the (trusted, static)
visibility/scope predicate; this module builds ONE parameterised query and returns the fused rows.

SQL-injection posture (read before editing — this is the one hand-reviewed surface):
  * Every runtime VALUE is bound with ``%s`` and passed as a parameter — the query text, the
    query vector (as a text literal cast ``%s::vector``), the RRF constant, the candidate-pool and
    result limits, and the caller's ``where_params``. Nothing derived from a user request is ever
    formatted into the SQL string.
  * The only identifiers formatted into the SQL (table / column names, and the ORDER BY / rank
    columns) are FIXED and come from the calling tool's own corpus definition, never from input.
    Each is validated against ``_IDENT`` (a strict allowlist regex) before it is interpolated, so
    even a future caller cannot smuggle an identifier through. This mirrors the ``core.db.pool``
    contract: values are bound, identifiers are a fixed allowlist.
  * ``where_sql`` is a STATIC predicate fragment authored in the domain tool (its own ``%s``
    placeholders bound via ``where_params``). It must never be assembled from a user request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Sequence

from opentelemetry import trace as otel_trace

from core.db.pool import fetch_all

# No-op tracer until setup_tracing() runs in the host process (F22: the MCP process now configures
# it too, so this in-MCP retrieval is a visible Phoenix span, not a black box).
_tracer = otel_trace.get_tracer("rag.hybrid")
_OI_KIND = "openinference.span.kind"  # OpenInference semantic-convention span-kind key

# RRF constant (Cormack et al. 2009). A larger k flattens the contribution of top ranks; 60 is the
# widely-used default and is deliberately a FIXED literal, never input-derived.
DEFAULT_RRF_K = 60
# How many rows each arm contributes before fusion, and how many fused rows to return.
DEFAULT_CANDIDATE_POOL = 25
DEFAULT_LIMIT = 6

# A SQL identifier we are willing to interpolate: lower-snake, must start with a letter/underscore.
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def _ident(name: str) -> str:
    """Validate a fixed identifier before it is interpolated into SQL (defence in depth)."""
    if not _IDENT.match(name):
        raise ValueError(f"unsafe SQL identifier {name!r}")
    return name


@dataclass(frozen=True)
class Corpus:
    """A retrievable table: where the fixed identifiers live so the tool passes them once."""

    table: str
    id_col: str
    tsv_col: str
    embedding_col: str
    select_cols: tuple[str, ...]

    def __post_init__(self) -> None:
        for name in (self.table, self.id_col, self.tsv_col, self.embedding_col, *self.select_cols):
            _ident(name)


def to_vector_literal(vector: Sequence[float]) -> str:
    """Render a dense vector as the pgvector text form ``[v0,v1,...]`` — bound as a plain ``%s``
    value and cast with ``::vector`` in SQL, so no pgvector-psycopg adapter is required and the
    value stays inside the value-binding contract."""
    return "[" + ",".join(str(float(x)) for x in vector) + "]"


def build_hybrid_sql(corpus: Corpus, where_sql: str, *, with_vector: bool) -> str:
    """Build the parameterised hybrid-retrieval SQL for ``corpus`` under ``where_sql``.

    Extracted (and pure) so the query shape is unit-testable without a DB. The ``visible`` CTE is
    declared ``NOT MATERIALIZED`` (F9): it is referenced up to 4× in the vector path, so PostgreSQL
    would otherwise MATERIALIZE it and the dense arm would run an exact full-corpus cosine scan,
    bypassing the HNSW index (``idx_*_embedding``). Inlining lets the planner push the ANN ORDER BY
    into an Index Scan on the base table.
    """
    table = _ident(corpus.table)
    id_col = _ident(corpus.id_col)
    tsv_col = _ident(corpus.tsv_col)
    emb_col = _ident(corpus.embedding_col)
    select_list = ", ".join(_ident(c) for c in corpus.select_cols)
    qualified_select = ", ".join(f"v.{_ident(c)}" for c in corpus.select_cols)

    if with_vector:
        return (
            f"WITH visible AS NOT MATERIALIZED ("
            f"  SELECT {id_col} AS _id, {emb_col} AS _emb, {tsv_col} AS _tsv, {select_list}"
            f"  FROM {table} WHERE {where_sql}"
            f"),"
            f"q AS (SELECT plainto_tsquery('english', %s) AS tsq),"
            f"dense AS ("
            f"  SELECT _id, row_number() OVER (ORDER BY _dist) AS rnk FROM ("
            f"    SELECT _id, _emb <=> %s::vector AS _dist FROM visible"
            f"    WHERE _emb IS NOT NULL ORDER BY _dist LIMIT %s"
            f"  ) d0"
            f"),"
            f"lexical AS ("
            f"  SELECT _id, row_number() OVER (ORDER BY _rank DESC) AS rnk FROM ("
            f"    SELECT v._id, ts_rank(v._tsv, q.tsq) AS _rank FROM visible v, q"
            f"    WHERE v._tsv @@ q.tsq ORDER BY _rank DESC LIMIT %s"
            f"  ) l0"
            f"),"
            f"fused AS ("
            f"  SELECT COALESCE(d._id, l._id) AS _id,"
            f"         COALESCE(1.0 / (%s + d.rnk), 0.0) + COALESCE(1.0 / (%s + l.rnk), 0.0) AS _score"
            f"  FROM dense d FULL OUTER JOIN lexical l ON d._id = l._id"
            f") "
            f"SELECT {qualified_select}, f._score AS _score "
            f"FROM fused f JOIN visible v ON v._id = f._id "
            f"ORDER BY f._score DESC, v._id LIMIT %s"
        )

    # --- Degraded (FTS-only) path: no embed endpoint, still returns cited rows. ---
    return (
        f"WITH visible AS NOT MATERIALIZED ("
        f"  SELECT {id_col} AS _id, {tsv_col} AS _tsv, {select_list}"
        f"  FROM {table} WHERE {where_sql}"
        f"),"
        f"q AS (SELECT plainto_tsquery('english', %s) AS tsq) "
        f"SELECT {qualified_select}, ts_rank(v._tsv, q.tsq) AS _score "
        f"FROM visible v, q WHERE v._tsv @@ q.tsq "
        f"ORDER BY _score DESC, v._id LIMIT %s"
    )


def hybrid_search(
    corpus: Corpus,
    *,
    where_sql: str,
    where_params: Sequence[Any],
    query_text: str,
    query_vector: Sequence[float] | None,
    k: int = DEFAULT_RRF_K,
    limit: int = DEFAULT_LIMIT,
    candidate_pool: int = DEFAULT_CANDIDATE_POOL,
) -> list[dict[str, Any]]:
    """Run the hybrid retrieval and return the top ``limit`` fused rows (each a dict of the
    corpus display columns plus ``_score``). If ``query_vector`` is falsy (no embed endpoint /
    embedding unavailable), DEGRADE to the lexical (FTS) arm alone — still returns cited rows.

    The visibility/scope predicate (``where_sql`` + ``where_params``) is applied ONCE, in the
    ``visible`` CTE that BOTH arms draw from, so a filtered-out row can never surface through
    either arm nor through the returned ids — the RBAC filter gates bodies and ids together.
    """
    # Observe the retrieval as a named RETRIEVER span (F22) — no-op unless the host process
    # configured tracing, so this is free in tests and the app, and visible in the MCP process.
    with _tracer.start_as_current_span("rag.hybrid_search") as span:
        span.set_attribute(_OI_KIND, "RETRIEVER")
        span.set_attribute("rag.corpus", corpus.table)
        span.set_attribute("rag.arm", "hybrid" if query_vector else "fts")
        span.set_attribute("rag.limit", limit)
        if query_vector:
            sql = build_hybrid_sql(corpus, where_sql, with_vector=True)
            params = [
                *where_params,
                query_text,
                to_vector_literal(query_vector),
                candidate_pool,
                candidate_pool,
                k,
                k,
                limit,
            ]
        else:
            sql = build_hybrid_sql(corpus, where_sql, with_vector=False)
            params = [*where_params, query_text, limit]
        rows = fetch_all(sql, params)
        span.set_attribute("rag.result_count", len(rows))
        return rows
