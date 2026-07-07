"""Structured JSON logs — the REQUIRED observability, independent of Phoenix.

One structured line per tool call (CLAUDE.md §5). The fields are all structured/opaque —
`user` is the immutable `sub` (an opaque id, not PII), `args_hash` is a hash not the raw args,
row-ids are integers — so these lines carry no prompt text, PII, or secret, and need no
redaction. (Trace SPANS carry raw prompts/results and ARE redacted at the export boundary.)
"""

from __future__ import annotations

import json
import logging
import sys
import traceback

from core.observability.redaction import redact_text


# Give the tool logger its own stdout handler at INFO — uvicorn configures only its own loggers
# (not the root), so an unconfigured logger's INFO lines would otherwise be dropped. One line of
# raw JSON per record; `propagate=False` avoids any double-emit through a parent handler.
_logger = logging.getLogger("tool")
if not _logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(_handler)
    _logger.setLevel(logging.INFO)
    _logger.propagate = False


def log_tool_call(
    *,
    user: str | None,
    role: str | None,
    tool: str,
    args_hash: str | None,
    outcome: str,
    latency_ms: int | None = None,
    grounded_row_ids: dict | None = None,
) -> None:
    _logger.info(
        json.dumps(
            {
                "event": "tool_call",
                "user": user,
                "role": role,
                "tool": tool,
                "args_hash": args_hash,
                "outcome": outcome,
                "latency_ms": latency_ms,
                "grounded_row_ids": grounded_row_ids or {},
            },
            default=str,
        )
    )


class _RedactingLogFilter(logging.Filter):
    """Scrub secret/PII PATTERNS from a record's message AND any exception traceback before it is
    emitted — a defensive second layer so an `exc_info=True` near a DB/auth failure can't leak a
    DSN or token to stdout. Hygiene, not DLP (the same patterns as trace redaction)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 — never let logging redaction break logging
            message = str(record.msg)
        if record.exc_info:
            message += "\n" + "".join(traceback.format_exception(*record.exc_info))
            record.exc_info = None
            record.exc_text = None
        record.msg = redact_text(message)
        record.args = ()
        return True


def install_log_redaction(*logger_names: str) -> None:
    """Attach the redacting filter to the named loggers (which log directly via `exc_info=True`).
    Called at each service's startup; idempotent per logger."""
    log_filter = _RedactingLogFilter()
    for name in logger_names:
        logger = logging.getLogger(name)
        if not any(isinstance(f, _RedactingLogFilter) for f in logger.filters):
            logger.addFilter(log_filter)
