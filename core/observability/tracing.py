"""OpenTelemetry setup — Phoenix is STRICTLY DROPPABLE.

If `PHOENIX_COLLECTOR_ENDPOINT` is unset, tracing is a no-op and the required observability
(structured JSON logs + latency + the audit trail) is untouched. If it is set, spans are batched
(async — export never sits in the request path) through the wrapping `RedactingSpanExporter`, so
a slow or down Phoenix degrades the demo pane, never the core. Setup is best-effort: any failure
logs a warning and the app keeps running.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("observability")
_CONFIGURED = False


def setup_tracing(service_name: str) -> bool:
    """Configure OTel → RedactingSpanExporter → OTLP/HTTP → Phoenix. Idempotent; returns whether
    tracing is active."""
    global _CONFIGURED
    if _CONFIGURED:
        return True

    endpoint = os.environ.get("PHOENIX_COLLECTOR_ENDPOINT")
    if not endpoint:
        logger.info("tracing disabled: PHOENIX_COLLECTOR_ENDPOINT unset (logs + latency remain)")
        return False

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        from core.observability.exporter import RedactingSpanExporter

        traces_url = endpoint.rstrip("/")
        if not traces_url.endswith("/v1/traces"):
            traces_url = f"{traces_url}/v1/traces"

        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": service_name,
                    # Phoenix groups traces by this — a NAMED project (not "default"). The app AND
                    # the MCP process both call setup_tracing() with the same PHOENIX_PROJECT_NAME, so
                    # they share ONE project, distinguished within it by service.name ("app"/"mcp").
                    "openinference.project.name": os.environ.get(
                        "PHOENIX_PROJECT_NAME", "agentic-ops-platform"
                    ),
                }
            )
        )
        # Redaction sits in the EXPORT path — the last hop before OTLP send.
        provider.add_span_processor(
            BatchSpanProcessor(RedactingSpanExporter(OTLPSpanExporter(endpoint=traces_url)))
        )
        trace.set_tracer_provider(provider)

        # Auto-instrument the OpenAI-compatible client (the LiteLLM gateway) -> LLM spans with
        # raw prompts/completions; the wrapping exporter scrubs them before they reach Phoenix.
        try:
            from openinference.instrumentation.openai import OpenAIInstrumentor

            OpenAIInstrumentor().instrument(tracer_provider=provider)
        except Exception:  # noqa: BLE001 — instrumentor optional; tool spans + logs still work
            logger.warning("OpenAI instrumentor not enabled", exc_info=True)

        _CONFIGURED = True
        logger.info("tracing enabled -> %s (redaction in export path)", traces_url)
        return True
    except Exception:  # noqa: BLE001 — Phoenix is a bonus; never let it block startup
        logger.warning("tracing setup failed; continuing without Phoenix", exc_info=True)
        return False
