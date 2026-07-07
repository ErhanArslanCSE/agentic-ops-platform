"""Pattern-based redaction for trace/log export — HYGIENE, not DLP.

This scrubs known secret and PII *patterns* (bearer tokens, JWTs, DB/broker connection strings,
emails) from free text. It is deliberately NOT a full DLP / NER system: a novel secret format or
an unusual PII shape can slip through. Presidio-grade NER is the designed-for upgrade (see the
WON'T-build list in nfr.md). The point is that the observability pillar does not itself leak the
data it exists to show we control — the auto-instrumentors capture raw prompts, tool arguments,
and tool RESULTS at the SDK layer, so redaction has to sit at the export boundary.

Raw rows stay UN-redacted in Postgres on purpose (audit integrity); this is for logs/traces only.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

# Order matters only where patterns could overlap; these are near-disjoint. Each maps to a
# structural replacement that keeps the trace readable (you can see a token WAS there) without
# leaking the value.
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization: Bearer <token>  /  bearer <token>
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]+=*"), "Bearer [REDACTED]"),
    # Authorization: Basic <base64>
    (re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/]+=*"), "Basic [REDACTED]"),
    # A bare JWT (header.payload.signature), even without a "Bearer" prefix. The {5,} per-segment
    # minimum is comfortably met by real Keycloak tokens (header+payload are hundreds of chars); a
    # pathologically short "eyJ.a.b" is a test-construction artifact, not a practical token.
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]+"), "[REDACTED_JWT]"),
    # Common provider API-key / token shapes with distinctive prefixes.
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9]{16,}"), "[REDACTED_KEY]"),  # OpenAI/Stripe-style
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_KEY]"),  # AWS access key id
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED_KEY]"),  # GitHub token
    # Connection strings / URIs with embedded credentials or hosts.
    (
        re.compile(r"(?i)\b(postgres(?:ql)?|redis|amqp|mongodb|mysql|https?)://[^\s\"'<>]+"),
        r"\1://[REDACTED]",
    ),
    # Email addresses (the domain's real PII; the schema carries no phone column — add a phone
    # pattern here if one is introduced).
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
)


def redact_text(value: str) -> str:
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def _redact_value(value: Any) -> Any:
    """Redact a single attribute value. Strings are scrubbed; homogeneous string sequences are
    scrubbed element-wise; everything else (ints, floats, bools, ids) is left untouched."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, (list, tuple)):
        return type(value)(_redact_value(v) for v in value)
    return value


def redact_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    """Scrub EVERY string attribute value generically — never a hardcoded attribute-name list, so
    a new or renamed instrumentor attribute (message content, tool args, tool results, …) cannot
    silently leak."""
    if not attributes:
        return {}
    return {key: _redact_value(value) for key, value in attributes.items()}
