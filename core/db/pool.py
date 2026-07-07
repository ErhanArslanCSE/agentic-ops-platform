"""Least-privilege database access — PARAMETERISED QUERIES ONLY.

The pool connects using ``APP_DATABASE_URL``, which points at the non-superuser application
role (see the schema's grants): it may run its granted reads/writes but can never mutate the
append-only audit table. Every helper takes an SQL string plus a params sequence and hands
them straight to the driver — values are NEVER interpolated into SQL, so this layer is not an
injection surface. Callers write static SQL with ``%s`` placeholders and pass values as
params; nothing here formats a value into a statement.

CONTRACT — read before adding a tool: parameter binding covers **values only**. SQL
identifiers (table/column names, an ``ORDER BY`` target, a schema) CANNOT be bound as ``%s``
params. Any future tool that interpolates a caller-influenced identifier into SQL (e.g.
``f"ORDER BY {col}"``) reintroduces the injection surface this layer otherwise closes. If an
identifier must vary, use a fixed allowlist or ``psycopg.sql.Identifier`` — never an f-string.
This safety is a by-review contract; there is no automated check that a caller stayed within it.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
from typing import Any, Iterator, Sequence

from psycopg import Cursor
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool: ConnectionPool | None = None

# When set, an ambient single-transaction cursor that fetch_*/execute join instead of
# opening their own auto-committing connection. This is how a tool's domain write and its
# audit INSERT commit together (or roll back together) — see `transaction()`.
_ambient_cursor: contextvars.ContextVar[Cursor | None] = contextvars.ContextVar(
    "ambient_cursor", default=None
)


def get_pool() -> ConnectionPool:
    """Lazily open a shared connection pool bound to the least-privilege app role."""
    global _pool
    if _pool is None:
        url = os.environ.get("APP_DATABASE_URL")
        if not url:
            raise RuntimeError(
                "APP_DATABASE_URL is not set — the app connects as the least-privilege role."
            )
        _pool = ConnectionPool(
            url,
            min_size=1,
            max_size=5,
            # Short connect timeout so a down DB fails fast (rather than hanging a tool call),
            # and a bounded wait for a pooled connection.
            kwargs={"row_factory": dict_row, "connect_timeout": 5},
            timeout=8,
            open=False,
        )
        _pool.open()
    return _pool


@contextlib.contextmanager
def transaction() -> Iterator[Cursor]:
    """Run everything inside on ONE connection/transaction: commit once on clean exit, roll
    back on ANY exception. While active, `fetch_all`/`fetch_one`/`execute` transparently use
    this cursor, so a tool write and its audit INSERT are atomic — if the audit fails, the
    domain write is rolled back too. Not re-entrant; do not nest.
    """
    with get_pool().connection() as conn, conn.cursor() as cur:
        token = _ambient_cursor.set(cur)
        try:
            yield cur
        finally:
            _ambient_cursor.reset(token)
    # `connection()` commits here on clean exit, or rolled back if the body raised.


def fetch_all(sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    """Run a read query and return all rows as dicts. `params` is bound, never interpolated."""
    ambient = _ambient_cursor.get()
    if ambient is not None:
        ambient.execute(sql, params)
        return ambient.fetchall()
    with get_pool().connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def fetch_one(sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
    """Run a read query and return the first row (or None)."""
    ambient = _ambient_cursor.get()
    if ambient is not None:
        ambient.execute(sql, params)
        return ambient.fetchone()
    with get_pool().connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute(sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    """Run a write (INSERT/UPDATE ... RETURNING) and return the RETURNING rows.

    Standalone, the pool's ``connection()`` context commits on clean exit / rolls back on
    error. Inside a `transaction()`, it joins the ambient transaction (no separate commit).
    """
    ambient = _ambient_cursor.get()
    if ambient is not None:
        ambient.execute(sql, params)
        return ambient.fetchall() if ambient.description is not None else []
    with get_pool().connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description is not None else []
