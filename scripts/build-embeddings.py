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
    (the precedent bed for ``find_similar_cases``). Open issues are never embedded. The SAME text is
    also written to ``issues.search_text`` so the lexical (FTS) arm searches the same evidence the
    dense arm embeds (see schema.sql F2).

Availability (F1): the embed step is NON-FATAL. A non-transient embed failure (e.g. a missing model
or a vector-dimension mismatch) logs, leaves the corpus embeddings NULL, and exits 0 — retrieval then
degrades cleanly to the FTS arm rather than the embedder exiting non-zero and gating the whole stack
(app + mcp ``depends_on`` this service). Transient errors are already retried inside the gateway.
"""

from __future__ import annotations

import logging
import os
import sys

import psycopg

from core.llm.gateway import LLMGateway
from core.rag import to_vector_literal  # single serialization contract (F20: was a byte-dup copy)

logger = logging.getLogger("build-embeddings")


def _owner_dsn() -> str:
    dsn = os.environ.get("OWNER_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit(
            "OWNER_DATABASE_URL / DATABASE_URL is not set — the embed step runs as the DB owner "
            "(container-internal), never the least-privilege app role."
        )
    return dsn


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
                (to_vector_literal(vector), row_id),
            )
    return len(rows)


def _embed_cases(conn: psycopg.Connection, gateway: LLMGateway) -> int:
    """Embed RESOLVED/CLOSED issues (subject + their concatenated notes) and store the SAME text in
    ``search_text`` so the lexical (FTS) arm tracks the dense arm's evidence."""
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
        for (row_id, _subj), text, vector in zip(rows, texts, vectors, strict=True):
            # Write the vector AND the search_text (subject+notes) in one shot — content_tsv is a
            # generated column over search_text, so the FTS arm refreshes with the dense arm.
            cur.execute(
                "UPDATE issues SET embedding = %s::vector, search_text = %s WHERE id = %s",
                (to_vector_literal(vector), text, row_id),
            )
    return len(rows)


def main() -> int:
    gateway = LLMGateway()
    with psycopg.connect(_owner_dsn()) as conn:
        try:
            kb_n = _embed_kb(conn, gateway)
            case_n = _embed_cases(conn, gateway)
        except Exception as exc:  # noqa: BLE001 — embed failure must NOT gate the stack (F1)
            conn.rollback()
            logger.warning("embed step failed; leaving corpus embeddings NULL", exc_info=True)
            print(
                f"embeddings: SKIPPED — the embed step failed ({type(exc).__name__}: {exc}). "
                "Corpus embeddings stay NULL and retrieval will run on the FTS arm; re-run "
                "`make embed` once the embed endpoint/model is available.",
                file=sys.stderr,
            )
            return 0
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
