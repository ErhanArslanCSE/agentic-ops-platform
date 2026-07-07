# ADR-0008 — Evaluation: tiered by determinism, audit-as-oracle gates, LLM-judge informs

**Status:** Accepted — decision only; the implementation is not yet in the tree (the repo is at skeleton
stage). Build status is tracked in the roadmap and status docs.

## Context

The platform's load-bearing claim is that behaviour is *proven, not asserted*. That claim only holds if the
proof rests on deterministic evidence — an LLM's own account of what it did cannot prove that RBAC held or
that the right tool was chosen. Eval is also a Tier-1 surface in `../../RULES.md`, so the framework choice is
a real decision, not a default.

The tension to resolve: LLM-judge scoring is useful for summary *quality*, but it is stochastic, and putting
a stochastic judge in a blocking CI gate is the easiest thing for a reviewer to puncture.

## Decision

Tier the eval by how deterministic each layer is:

- **Layer 0 — deterministic, gating.** A plain `pytest` eval (5–10 questions) whose hard assertions are
  deterministic: the correct tool was selected, and RBAC was respected — both proven by querying the
  append-only audit table ([ADR-0007](0007-audit-trail.md)), the audit-as-oracle. No LLM judge here.
- **Layer 1 — deterministic, gating.** DeepEval **Tool Correctness** — a set comparison of expected vs actual
  tool calls, deterministic and safe to gate.
- **Layer 2 — stochastic, non-gating.** DeepEval **G-Eval** LLM-judge for escalation-summary quality, run
  low-temperature and seeded, **informational only**. It never blocks. The line, said plainly: *the audit
  trail gates; the judge informs.*

The harness is parametrised by provider, so running it against the cloud model (Gemini) and the self-hosted model produces the
cloud-vs-local comparison matrix ([ADR-0004](0004-provider-layer-gateway.md)) as a by-product. It runs as a
local `deepeval test run`, not as a live CI action — a green Action would need the full stack (Keycloak,
Postgres, Redis) plus provider keys, which is not a demonstration-scale dependency.

Rejected, with reasons: **Ragas** — built for RAG pipelines, and there is no retrieval layer here
([ADR-0002](0002-no-semantic-retrieval.md)); **LangSmith** — a hosted, closed platform, a vendor dependency
at odds with the portability goal, and gating on it would couple CI to a third party; **OpenLLMetry** —
redundant instrumentation on top of the OpenInference→OTel path already chosen for observability
([ADR-0005](0005-observability-stack.md)).

## Consequences

- The gate is deterministic (the audit table and a set comparison), so the "proven, not asserted" claim rests
  on evidence a reviewer can re-run, not on a model's word.
- Keeping the LLM-judge explicitly non-gating pre-empts the sharpest critique of eval-by-LLM; the trade-off
  is that summary *quality* is tracked as an advisory signal, not a hard pass/fail.
- The provider matrix falls out of the parametrised harness rather than being a separate artifact to build.
- Boundary: the eval runs locally, not as a live CI action; that is a conscious scope choice, not an
  oversight — wiring it into CI with the full stack is future work.

---

Related: [ADR-0007](0007-audit-trail.md) (the oracle the eval queries),
[ADR-0004](0004-provider-layer-gateway.md) (the provider matrix),
[ADR-0005](0005-observability-stack.md) (shared instrumentation path),
[`../requirements.md`](../requirements.md) (the capabilities each question checks), `../../RULES.md` → eval.
