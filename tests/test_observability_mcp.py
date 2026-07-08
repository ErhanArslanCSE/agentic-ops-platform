"""F22 — the MCP process is OBSERVED, and the RAG seams emit spans.

The MCP process previously emitted ZERO OTel spans: setup_tracing ran only in the app process and
the mcp compose service had no Phoenix endpoint, so the in-MCP embed + hybrid retrieval + audit
write were unobserved and two in-code docstrings ("app and MCP share one project"; "OpenInference
captures the embed span in Phoenix too") were affirmatively false. This locks in the fix:
  * the mcp compose service carries the Phoenix env (shared project);
  * core.mcp.server calls setup_tracing("mcp");
  * the RAG retrieval + query-embed seams are wrapped in named spans (no-op unless tracing is on).
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("LITELLM_BASE_URL", "http://localhost:14000")
os.environ.setdefault("LITELLM_MASTER_KEY", "dev-only-litellm-master-key-change-me")
os.environ.setdefault("DOMAIN", "acme")

import pytest  # noqa: E402
import yaml  # noqa: E402
from opentelemetry import trace  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[1]


def _install_in_memory_exporter() -> InMemorySpanExporter:
    """Attach an in-memory span exporter to the active SDK provider (installing one if the global is
    still the default no-op proxy), so the module-level ProxyTracers emit capturable spans."""
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


# --------------------------------------------------------------------------- #
# compose + source: the MCP process is configured for tracing
# --------------------------------------------------------------------------- #
def test_mcp_compose_service_has_the_phoenix_env():
    compose = yaml.safe_load((_REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    env = compose["services"]["mcp"]["environment"]
    # environment may be a dict or a list of "K=V"; normalise to a set of keys.
    keys = set(env) if isinstance(env, dict) else {e.split("=", 1)[0] for e in env}
    assert "PHOENIX_COLLECTOR_ENDPOINT" in keys, "mcp service must point at the Phoenix collector"
    assert "PHOENIX_PROJECT_NAME" in keys, "mcp must share the app's named Phoenix project"


def test_mcp_server_configures_its_own_tracing():
    src = (_REPO / "core" / "mcp" / "server.py").read_text(encoding="utf-8")
    assert 'setup_tracing("mcp")' in src, "the MCP process must call setup_tracing to emit spans"


# --------------------------------------------------------------------------- #
# span-wrap: the RAG retrieval + query-embed seams emit named spans
# --------------------------------------------------------------------------- #
def test_hybrid_search_emits_a_named_retriever_span(monkeypatch):
    import core.rag.hybrid as hybrid

    exporter = _install_in_memory_exporter()
    monkeypatch.setattr(hybrid, "fetch_all", lambda sql, params: [])
    corpus = hybrid.Corpus(
        table="issues",
        id_col="id",
        tsv_col="content_tsv",
        embedding_col="embedding",
        select_cols=("id", "subject"),
    )
    hybrid.hybrid_search(
        corpus,
        where_sql="status = 'resolved'",
        where_params=[],
        query_text="latency",
        query_vector=None,  # FTS arm — no embed call needed
    )
    spans = {s.name: s for s in exporter.get_finished_spans()}
    assert "rag.hybrid_search" in spans, "hybrid retrieval must be an observable span"
    span = spans["rag.hybrid_search"]
    assert span.attributes.get("openinference.span.kind") == "RETRIEVER"
    assert span.attributes.get("rag.corpus") == "issues"


def test_embed_query_emits_a_named_embedding_span(monkeypatch):
    import domains.acme.tools.definitions as tools

    exporter = _install_in_memory_exporter()

    class _FakeGateway:
        def embed(self, texts):
            return [[0.1, 0.2, 0.3] for _ in texts]

    monkeypatch.setattr(tools, "_get_gateway", lambda: _FakeGateway())
    vec = tools._embed_query("some symptom text")
    assert vec == [0.1, 0.2, 0.3]
    spans = {s.name: s for s in exporter.get_finished_spans()}
    assert "rag.embed_query" in spans, "the runtime query embed must be an observable span"
    assert spans["rag.embed_query"].attributes.get("openinference.span.kind") == "EMBEDDING"
