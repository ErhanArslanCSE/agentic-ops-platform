# Architecture Decision Records

One file per non-trivial architectural decision. An ADR records *why* a choice was made and what it costs,
so a decision can be defended — or revisited — later without re-litigating it from memory.

**When a new architectural decision is made, it gets a new ADR the moment it's made**, not at the end. This
is the Tier-2 rule from `../../RULES.md`: an architecture fork with real alternatives is decided in the open,
recorded here, and superseded (never silently edited) if it later changes.

## Status legend

- **Proposed** — drafted, not yet accepted.
- **Accepted** — in force; the codebase is expected to match it.
- **Superseded by ADR-XXXX** — replaced; kept for the historical record, not deleted.
- **Deprecated** — no longer relevant, but not replaced by a specific successor.

**Decision status is not build status.** An **Accepted** ADR records that the decision is made and in force;
it does not assert build state. These decisions are accepted AND implemented; per-decision build state is
tracked in the status docs.

## Index

| ADR | Title | Status |
|---|---|---|
| [0001](0001-agent-loop-no-framework.md) | Agent orchestration: a hand-rolled tool loop, no agent framework | Accepted |
| [0002](0002-retrieval-strategy.md) | Retrieval strategy: trigram for name resolution, governed RAG for the knowledge surfaces | Accepted |
| [0003](0003-rbac-enforcement-point.md) | RBAC enforcement point: the MCP server re-validates the JWT | Accepted |
| [0004](0004-provider-layer-gateway.md) | Provider layer: a LiteLLM gateway in front of the hand-rolled loop | Accepted |
| [0005](0005-observability-stack.md) | Observability: OpenTelemetry → Phoenix, redaction in the export path | Accepted |
| [0006](0006-secrets-approach.md) | Secrets: gitignored `.env`, redaction in traces, scanning at commit | Accepted |
| [0007](0007-audit-trail.md) | Audit trail: append-only + tamper-evident, INSERT-only, logs DENIED, doubles as the eval oracle | Accepted |
| [0008](0008-eval-stack.md) | Evaluation: tiered by determinism, audit-as-oracle gates, LLM-judge informs | Accepted |
| [0009](0009-security-posture-containment.md) | Security posture: containment over content-filtering | Accepted |
| [0010](0010-keycloak-auth-password-grant-public-client.md) | Keycloak auth: Direct Access (password) grant + public client | Accepted |
| [0011](0011-audit-path-centralizing-primitives.md) | Audit-path shape: explicit per-branch writes now, centralizing primitives designed-for | Accepted |

## Template

Copy this for a new ADR. Keep it short — the value is the reasoning and the rejected alternatives, not length.

```markdown
# ADR-XXXX — <short imperative title>

**Status:** Proposed | Accepted | Superseded by ADR-YYYY | Deprecated

## Context
What forces the decision — the requirement, the constraint, the alternatives on the table. Neutral facts.

## Decision
The choice, in one or two sentences, plus how it is realised. State what was rejected and why.

## Consequences
What this buys, what it costs, and its boundary — what it does *not* do. Name anything deferred as
"designed-for, not built" with the condition that would trigger building it.
```

---

Related: [`../architecture.md`](../architecture.md) (how these decisions fit together), `../../RULES.md`
(the guardrails they must not cross), `../../CLAUDE.md` (the project contract).
