#!/usr/bin/env python
"""build-embeddings — populate the RAG vectors LOCALLY at bootstrap (migration-like step).

Connects as the DB OWNER (never the least-privilege app role), selects the rows that still need a
vector, embeds them via the gateway's local ``embed`` route (nomic-embed-text in the in-stack
``ollama`` container — the corpus never leaves the estate), writes the vectors, and ANALYZEs.

Idempotent + re-runnable: it only touches rows whose ``embedding IS NULL``, so a second run after a
new KB article or a freshly-resolved issue embeds just the delta. The owner connection is
container-internal (the ``embedder`` compose service / ``make embed``); the app + MCP keep the
SELECT-only ``acme_app`` DSN, so ``acme_app`` never gains write on the corpus.

Corpora:
  * ``kb_articles`` — embed ``title`` + ``body``.
  * ``issues`` (RESOLVED/CLOSED only) — embed ``subject`` + the concatenated update/resolution notes
    (the precedent bed for ``find_similar_cases``). Open issues are never embedded.
"""

from __future__ import annotations

import os
import sys

import psycopg

from core.llm.gateway import LLMGateway


def _owner_dsn() -> str:
    dsn = os.environ.get("OWNER_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit(
            "OWNER_DATABASE_URL / DATABASE_URL is not set — the embed step runs as the DB owner "
            "(container-internal), never the least-privilege app role."
        )
    return dsn


def _to_vector_literal(vector: list[float]) -> str:
    """pgvector text form ``[v0,v1,...]`` — bound as a plain value, cast with ``::vector`` in SQL."""
    return "[" + ",".join(str(float(x)) for x in vector) + "]"


def _embed_kb(conn: psycopg.Connection, gateway: LLMGateway) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT id, title, body FROM kb_articles WHERE embedding IS NULL ORDER BY id")
        rows = cur.fetchall()
    if not rows:
        return 0
    texts = [f"{title}\n{body}" for (_id, title, body) in rows]
    vectors = gateway.embed(texts)
    with conn.cursor() as cur:
        for (row_id, _t, _b), vector in zip(rows, vectors, strict=True):
            cur.execute(
                "UPDATE kb_articles SET embedding = %s::vector WHERE id = %s",
                (_to_vector_literal(vector), row_id),
            )
    return len(rows)


def _embed_cases(conn: psycopg.Connection, gateway: LLMGateway) -> int:
    """Embed RESOLVED/CLOSED issues (subject + their concatenated notes)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, subject FROM issues "
            "WHERE status IN ('resolved', 'closed') AND embedding IS NULL ORDER BY id"
        )
        rows = cur.fetchall()
    if not rows:
        return 0
    texts: list[str] = []
    for row_id, subject in rows:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT note FROM issue_updates WHERE issue_id = %s ORDER BY created_at, id",
                (row_id,),
            )
            notes = [r[0] for r in cur.fetchall()]
        texts.append("\n".join([subject, *notes]))
    vectors = gateway.embed(texts)
    with conn.cursor() as cur:
        for (row_id, _subj), vector in zip(rows, vectors, strict=True):
            cur.execute(
                "UPDATE issues SET embedding = %s::vector WHERE id = %s",
                (_to_vector_literal(vector), row_id),
            )
    return len(rows)


def main() -> int:
    gateway = LLMGateway()
    with psycopg.connect(_owner_dsn()) as conn:
        kb_n = _embed_kb(conn, gateway)
        case_n = _embed_cases(conn, gateway)
        with conn.cursor() as cur:
            cur.execute("ANALYZE kb_articles")
            cur.execute("ANALYZE issues")
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT count(embedding) FROM kb_articles")
            kb_total = cur.fetchone()[0]
            cur.execute(
                "SELECT count(embedding) FROM issues WHERE status IN ('resolved', 'closed')"
            )
            case_total = cur.fetchone()[0]
    print(
        f"embeddings: kb_articles embedded now={kb_n} (total non-null={kb_total}); "
        f"resolved/closed issues embedded now={case_n} (total non-null={case_total})."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
