"""A wrapping SpanExporter that redacts BEFORE the spans leave the process.

This is the load-bearing design choice (CLAUDE.md §2). Redaction must NOT be a
`SpanProcessor.on_end` hook: `on_end` receives an already-ended, read-only span, so mutating its
attributes is a silent no-op and nothing is redacted. Instead we sit in the export path — the
last hop before OTLP send — and hand the delegate exporter redacted *views* of each span
(`ReadableSpan` is immutable, so we proxy rather than mutate). Whatever Phoenix receives is
exactly what this exporter emits.

Both span attributes AND span events are scrubbed — events include recorded exceptions
(`exception.message` / `exception.stacktrace`), which can carry a connection string or a token.
"""

from __future__ import annotations

from typing import Sequence

from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import Link, Status

from core.observability.redaction import redact_attributes, redact_text


class _RedactedSpan:
    """A read-through proxy over a ReadableSpan that returns redacted views of EVERY field the
    OTLP encoder reads which can carry free text — attributes, events, links, and the status
    description — and delegates the rest to the wrapped span.

    `status.description` matters: OTel's default `set_status_on_exception` writes the raw
    `f"{type}: {exc}"` when an exception propagates out of a span's `with` block, so a DB/transport
    error carrying a DSN or token would otherwise ship to Phoenix unredacted."""

    __slots__ = ("_span", "_attributes", "_events", "_links", "_status")

    def __init__(self, span: ReadableSpan) -> None:
        self._span = span
        self._attributes = redact_attributes(span.attributes)
        self._events = tuple(
            Event(e.name, redact_attributes(e.attributes), e.timestamp) for e in (span.events or ())
        )
        self._links = tuple(
            Link(link.context, redact_attributes(link.attributes)) for link in (span.links or ())
        )
        status = span.status
        if status is not None and status.description:
            status = Status(
                status_code=status.status_code, description=redact_text(status.description)
            )
        self._status = status

    @property
    def attributes(self):
        return self._attributes

    @property
    def events(self):
        return self._events

    @property
    def links(self):
        return self._links

    @property
    def status(self):
        return self._status

    def __getattr__(self, name):
        return getattr(self._span, name)


class RedactingSpanExporter(SpanExporter):
    """Wraps a delegate exporter (e.g. OTLP) and redacts every span before it is sent."""

    def __init__(self, delegate: SpanExporter) -> None:
        self._delegate = delegate

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._delegate.export([_RedactedSpan(s) for s in spans])

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self._delegate.force_flush(timeout_millis)

    def shutdown(self) -> None:
        self._delegate.shutdown()
