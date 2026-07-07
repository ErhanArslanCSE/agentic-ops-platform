"""Redaction regression gate — the runnable proof that no secret/PII reaches the exporter.

Builds real OTel spans, sends them through RedactingSpanExporter(InMemorySpanExporter), and
asserts the EXPORTED span carries neither a sentinel bearer/JWT token nor a sentinel email — on
an LLM-shaped attribute (input.value), a TOOL-shaped attribute (output.value), AND a recorded
exception event (exception.message / exception.stacktrace). This is the gate; opening a real
Phoenix span stays the manual demo beat.
"""

from __future__ import annotations

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from core.observability.exporter import RedactingSpanExporter
from core.observability.redaction import redact_text

pytestmark = pytest.mark.unit

SENTINEL_JWT = "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.c2VudGluZWxwYXlsb2Fk.c2VudGluZWxzaWc"
SENTINEL_EMAIL = "victim.secret@example.com"


def _export(attrs: dict | None = None, exc_text: str | None = None):
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(RedactingSpanExporter(memory)))
    span = provider.get_tracer("test").start_span("tool.get_customer_profile")
    for key, value in (attrs or {}).items():
        span.set_attribute(key, value)
    if exc_text is not None:
        try:
            raise ValueError(exc_text)
        except ValueError as exc:
            span.record_exception(exc)
    span.end()
    provider.force_flush()
    return memory.get_finished_spans()[0]


def test_redact_text_scrubs_each_secret_and_pii_pattern():
    assert "[REDACTED_JWT]" in redact_text(f"token={SENTINEL_JWT}")
    assert "Bearer [REDACTED]" in redact_text(f"Authorization: Bearer {SENTINEL_JWT}")
    assert SENTINEL_EMAIL not in redact_text(f"contact {SENTINEL_EMAIL} now")
    assert "postgresql://[REDACTED]" in redact_text("postgresql://user:pw@db:5432/acme")


def test_llm_and_tool_span_attributes_are_redacted_on_export():
    span = _export(
        {
            "input.value": f"summarise for {SENTINEL_EMAIL}",  # LLM-shaped
            "output.value": f'{{"email": "{SENTINEL_EMAIL}"}}',  # TOOL result-shaped
            "http.header": f"Bearer {SENTINEL_JWT}",
            "grounded.row_ids": '{"customers": [1]}',  # non-secret free text survives
        }
    )
    blob = repr(dict(span.attributes))
    assert SENTINEL_EMAIL not in blob
    assert "c2VudGluZWxwYXlsb2Fk" not in blob  # the JWT payload segment
    assert "[REDACTED_EMAIL]" in blob and "customers" in blob  # PII gone, structure kept


def test_recorded_exception_event_is_redacted_on_export():
    span = _export(exc_text=f"DB error connecting postgresql://u:p@db/acme for {SENTINEL_EMAIL}")
    events_blob = repr([(e.name, dict(e.attributes)) for e in span.events])
    assert SENTINEL_EMAIL not in events_blob  # scrubbed from exception.message + .stacktrace
    assert "postgresql://[REDACTED]" in events_blob


def test_status_description_from_a_propagated_exception_is_redacted_on_export():
    """An exception escaping a span's `with` block lands in status.description as raw str(exc) —
    it must be redacted on export, not just the recorded event."""
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(RedactingSpanExporter(memory)))
    try:
        with provider.get_tracer("test").start_as_current_span("tool.x"):
            raise RuntimeError(f"connect postgresql://u:pw@db/acme failed for {SENTINEL_EMAIL}")
    except RuntimeError:
        pass
    provider.force_flush()
    desc = memory.get_finished_spans()[0].status.description or ""
    assert SENTINEL_EMAIL not in desc
    assert "postgresql://[REDACTED]" in desc


def test_span_name_and_resource_attributes_are_redacted_on_export():
    """Every free-text surface, incl. the span name and resource attributes (safe today, covered
    so a future refactor interpolating an argument into either can't leak)."""
    from opentelemetry.sdk.resources import Resource

    memory = InMemorySpanExporter()
    provider = TracerProvider(
        resource=Resource.create({"service.name": "app", "note": SENTINEL_EMAIL})
    )
    provider.add_span_processor(SimpleSpanProcessor(RedactingSpanExporter(memory)))
    span = provider.get_tracer("test").start_span(f"tool.for.{SENTINEL_EMAIL}")
    span.end()
    provider.force_flush()
    exported = memory.get_finished_spans()[0]
    assert SENTINEL_EMAIL not in exported.name and "[REDACTED_EMAIL]" in exported.name
    assert SENTINEL_EMAIL not in repr(dict(exported.resource.attributes))


def test_log_filter_scrubs_message_args_and_exception_traceback():
    """The defensive log-side filter: message %-args and any exc_info traceback are scrubbed."""
    import logging
    import sys

    from core.observability.logs import _RedactingLogFilter

    log_filter = _RedactingLogFilter()

    rec = logging.LogRecord(
        "t", logging.ERROR, __file__, 1, "connect %s", ("redis://x:pw@r/0",), None
    )
    log_filter.filter(rec)
    assert "redis://[REDACTED]" in rec.getMessage()

    try:
        raise ValueError(f"bad token Bearer {SENTINEL_JWT} for {SENTINEL_EMAIL}")
    except ValueError:
        rec2 = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    log_filter.filter(rec2)
    text = rec2.getMessage()
    assert SENTINEL_JWT not in text and SENTINEL_EMAIL not in text
    assert rec2.exc_info is None  # traceback folded in + scrubbed, not left to the formatter
