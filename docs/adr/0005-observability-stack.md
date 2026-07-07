# ADR-0005 — Observability: OpenTelemetry → Phoenix, redaction in the export path

**Status:** Accepted — decision only; the implementation is not yet in the tree (the repo is at skeleton
stage). Build status is tracked in the roadmap and status docs.

## Context

The agent and its tool calls need to be observable: tool-call logs, request/response traces, errors, and
latency. OpenTelemetry with OpenInference instrumentors plus Arize Phoenix as the viewer covers this well.

There is a sharp catch. Auto-instrumentors capture raw prompts and completions — including any PII in the
data and any secrets (bearer tokens, connection strings) that appear in a tool argument or result — at the
SDK layer, *before* any redaction on my own log lines could touch them. If redaction sat only on hand-written
logs, the tracing pillar would *enlarge* the exposure it is supposed to help control.

## Decision

Instrument with OpenTelemetry / OpenInference, view spans in Phoenix (one container), and surface LLM cost
from the LiteLLM gateway ([ADR-0004](0004-provider-layer-gateway.md)) rather than re-deriving it.

Rejected, with reasons: **LangSmith** — a hosted, closed platform, a vendor dependency at odds with the
portability goal; **Langfuse** — a capable alternative, but a second observability layer over what
OpenInference→OTel→Phoenix already gives as a single self-hostable container, so not worth the added moving
part here; **OpenLLMetry** — redundant instrumentation on top of the OpenInference path already chosen.
Phoenix is self-hostable and OTel-native, which keeps observability aligned with the same portability thesis
as the rest of the stack.

Run redaction **in the export path, before spans leave the process** — a wrapping span exporter (or the
instrumentor's trace-config masking). Deliberately *not* a `SpanProcessor.on_end` hook: by `on_end` the span
is already ended and read-only, so mutating attributes there is a silent no-op and nothing is redacted. The
scrub covers tool-call **arguments and results**, not only LLM spans, and strips
Authorization/Bearer/JWT/connection-string patterns. Raw rows stay un-redacted in Postgres on purpose (audit
integrity); the redaction is about what leaves the process to the trace viewer.

## Consequences

- The observability path does not become a new exfiltration path for PII or secrets.
- Verification is concrete: open a Phoenix span and confirm no token or PII is present.
- Phoenix is a bonus layer. If it has to be dropped, the required floor — structured logs (tool, user, role,
  latency, outcome) and latency — still stands, so this decision never blocks the core.
- The mechanism detail (export-path, not `on_end`) is the kind of thing that is easy to get wrong and silent
  when wrong, so it is pinned here and in the `secure-component` skill rather than left to memory.

---

Related: [ADR-0004](0004-provider-layer-gateway.md) (cost source),
[ADR-0006](0006-secrets-approach.md) (secrets never reaching traces),
`../../RULES.md` → Secrets, the `secure-component` skill.
