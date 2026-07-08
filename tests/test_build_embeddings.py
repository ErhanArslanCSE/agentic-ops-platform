"""Unit tests for the bootstrap embed script (no DB, no gateway — everything faked).

Covers two audit findings:
  * F1 — the embedder is NON-FATAL: a non-transient embed failure must NOT propagate (which would
    exit the one-shot ``embedder`` service non-zero and gate app+mcp via depends_on). It logs,
    rolls back, and returns 0 so retrieval degrades to the FTS arm.
  * F20 — the pgvector encoder is the SHARED ``core.rag.to_vector_literal``, not a byte-duplicate
    local copy that could drift the read/write serialization contract.
"""

from __future__ import annotations

import importlib.util
import types
from pathlib import Path

import pytest

import core.rag

pytestmark = pytest.mark.unit

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build-embeddings.py"


def _load():
    spec = importlib.util.spec_from_file_location("build_embeddings", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------------- #
# F20 — one serialization contract, imported (not copied)
# --------------------------------------------------------------------------- #
def test_uses_the_shared_vector_encoder_no_local_copy():
    mod = _load()
    # The write side imports the SAME encoder the read side (core.rag.hybrid) uses.
    assert mod.to_vector_literal is core.rag.to_vector_literal
    # ...and the old byte-duplicate private copy is gone.
    assert not hasattr(mod, "_to_vector_literal")


# --------------------------------------------------------------------------- #
# F1 — a non-transient embed failure is non-fatal (returns 0, does not raise)
# --------------------------------------------------------------------------- #
class _FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a, **k):
        pass

    def fetchall(self):
        # One kb row so _embed_kb proceeds to gateway.embed (which raises).
        return [(1, "title", "body")]

    def fetchone(self):
        return (0,)


class _FakeConn:
    def __init__(self):
        self.rolled_back = False
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return _FakeCursor()

    def rollback(self):
        self.rolled_back = True

    def commit(self):
        self.committed = True


class _RaisingGateway:
    def embed(self, texts):
        # A non-transient failure (e.g. a missing model / vector-dim mismatch) — NOT a retryable
        # transient error (those are already retried inside the gateway).
        raise RuntimeError("model 'bogus-embed' not found (404)")


def test_main_is_non_fatal_on_a_non_transient_embed_failure(monkeypatch):
    mod = _load()
    conn = _FakeConn()
    monkeypatch.setenv("OWNER_DATABASE_URL", "postgresql://owner@localhost/acme")
    monkeypatch.setattr(mod, "LLMGateway", lambda: _RaisingGateway())
    monkeypatch.setattr(mod, "psycopg", types.SimpleNamespace(connect=lambda dsn: conn))

    rc = mod.main()

    assert rc == 0, "a failed embed must exit 0 so the stack is not gated (retrieval runs FTS)"
    assert conn.rolled_back, "the failed embed transaction must be rolled back, not committed"
