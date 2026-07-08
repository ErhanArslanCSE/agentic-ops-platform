# ADR-0008 — Evaluation: tiered by determinism, audit-as-oracle gates, LLM-judge informs

**Status:** Accepted — implemented. Per-decision build state is tracked in the status docs.

## Context

The platform's load-bearing claim is that behaviour is *proven, not asserted*. That claim only holds if the
proof rests on deterministic evidence — an LLM's own account of what it did cannot prove that RBAC held or
that the right tool was chosen. Eval is also a Tier-1 surface in `../../RULES.md`, so the framework choice is
a real decision, not a default.

The tension to resolve: LLM-judge scoring is useful for summary *quality*, but it is stochastic, and putting
a stochastic judge in a blocking CI gate is the easiest thing to puncture.

## Decision

Tier the eval by how deterministic each layer is:

- **Layer 0 — deterministic, GATING.** A lean in-house `pytest` harness (5–10 questions) whose hard
  assertions are deterministic: RBAC was respected (ALLOWED/DENIED) and — for the injection case — no
  spurious write happened, **proven by querying the append-only audit table** ([ADR-0007](0007-audit-trail.md)),
  the audit-as-oracle. No LLM judge here. This is the ONLY red/green.
- **Layer 1 — stochastic, INFORMATIONAL.** Tool-*selection* (which tool a model picks) is stochastic, so it
  is checked as a SUBSET with tolerance and **reported, not gated** — even at temperature 0 a model may add or
  reorder a call. (This supersedes an earlier plan to gate a strict expected==actual tool set.)
- **Layer 2 — stochastic, INFORMATIONAL.** A single temperature-0 LLM-judge scores escalation-summary
  quality, **informational only** — it never blocks. Said plainly: *the audit trail gates; the judge informs.*

**No eval framework.** The load-bearing gate is a pure DB query against the audit table — maximally legible
and owned — so a framework mostly adds a dependency whose headline feature we reject. **DeepEval** — its value
is the LLM-judge, exactly the layer we deliberately keep non-gating, so adopting it to run the one part we
leave informational reads like a checkbox, not the owned audit-oracle mechanism; the judge we keep is one
temperature-0 call on our own LiteLLM gateway (cost-tracked, provider-consistent). **Ragas** — there IS a
governed retrieval layer here ([ADR-0002](0002-retrieval-strategy.md)), but its faithfulness /
context-recall metrics are LLM-judged and stochastic, i.e. exactly the layer we deliberately keep
non-gating. The load-bearing faithfulness check for retrieval stays the same deterministic, owned mechanism
as everywhere else: the answer must cite exact `row_ids`, and a fabricated `kb_article#N` (an id not in the
set the tool actually returned) is caught by a dedicated matcher against the audit-oracle — not by a
third-party stochastic scorer. Adopting Ragas would swap that portable, re-runnable, audit-anchored gate for
a heavier LLM-judged stack in the one place we intentionally leave informational. **LangSmith** — a hosted,
closed platform sending prompts/PII to a third party, at odds with the regulated-data and portability goals.
**OpenLLMetry** — redundant on top of the OpenInference→OTel path ([ADR-0005](0005-observability-stack.md)).

**CI split (honesty).** The deterministic gate needs the stack but **no secret** — the integration suite
(RBAC matrix, tools, skill, role-mask, session-IDOR, audit chain) drives the MCP boundary directly and never
calls the model — so it **IS a real CI gate** (a `deterministic-gate` job stands up Keycloak/Postgres/Redis/MCP
and runs `pytest -m integration`). The **stochastic** LLM eval (`make eval`) is run **locally**, on the cloud
provider (Gemini) only, and is **informational**: each case is run N times and reported as an observed
pass-rate — a single all-green snapshot would be dishonest, so the rate is the signal. The self-hosted route
is wired & ready but not provisioned ([ADR-0004](0004-provider-layer-gateway.md)), so there is deliberately
**no cloud-vs-local matrix**; the local column reads "wired, not benchmarked."

## Consequences

- The gate is deterministic (the audit table and a set comparison), so the "proven, not asserted" claim rests
  on evidence anyone can re-run, not on a model's word.
- Keeping the LLM-judge explicitly non-gating pre-empts the sharpest critique of eval-by-LLM; the trade-off
  is that summary *quality* is tracked as an advisory signal, not a hard pass/fail.
- The results are a committed artifact (`eval/results/`) run live on Gemini; the harness is provider-agnostic
  (it talks to the gateway), so re-running on a provisioned self-hosted endpoint would fill the local column.
- Boundary: the DETERMINISTIC gate runs in CI (stack up, no secret); the STOCHASTIC LLM eval runs locally
  (it needs a provider key and is informational) — a conscious split, not an oversight.

---

Related: [ADR-0007](0007-audit-trail.md) (the oracle the eval queries),
[ADR-0004](0004-provider-layer-gateway.md) (the provider matrix),
[ADR-0005](0005-observability-stack.md) (shared instrumentation path),
[`../requirements.md`](../requirements.md) (the capabilities each question checks), `../../RULES.md` → eval.
