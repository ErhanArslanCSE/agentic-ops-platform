# ADR-0004 — Provider layer: a LiteLLM gateway in front of the hand-rolled loop

**Status:** Accepted — implemented. Per-decision build state is tracked in the status docs.

## Context

The platform has to be provider-agnostic: the same agent must run against a cloud model (Google Gemini in
this build) or a self-hosted, OpenAI-compatible model, switched by configuration, so the deployment can meet
a regulated client's data-residency constraint without a code change.

An earlier design put two SDK implementations (the official Anthropic SDK and an OpenAI-compatible SDK)
behind a hand-written `LLMProvider` protocol inside the application. That works, but it means owning
provider-routing, per-call token/cost accounting, and retry/fallback in application code for every provider.

## Decision

The application talks to a single LiteLLM gateway endpoint. **LiteLLM is the provider abstraction**: it
routes to the configured provider (selected by the `LLM_PROVIDER` environment variable), captures per-call
token and cost, and handles retries/fallback. This supersedes the two-SDK-implementations-behind-a-protocol
approach.

The agent loop stays hand-rolled ([ADR-0001](0001-agent-loop-no-framework.md)): tool dispatch, the RBAC
check, the audit write, and the stop condition are all still code I own. **LiteLLM is a model gateway, not an
agent framework** — it sits in front of the loop and carries the model calls; it does not orchestrate the
agent. So "no agent framework" (ADR-0001) and "one gateway for all model calls" hold together, not in
tension.

## Consequences

- Provider switch is a configuration change, not a code change; adding a further provider is gateway config.
- Token and cost are captured at one place (the gateway), the same way for every provider, which is also
  where observability reads cost from ([ADR-0005](0005-observability-stack.md)).
- The gateway carries **embeddings too, not just chat.** A third route, `model_name: embed`, maps to a
  **local** nomic-embed-text model in a dedicated in-stack `ollama` container, and `gateway.embed(texts)`
  calls it through the same client, auth (master key), and bounded-retry discipline as `chat()`. It is a
  plain `.embeddings.create()`, so OpenInference captures the embed call as its own span on the same
  OTel→Phoenix path — embeddings are an observed LLM surface, not a blind spot. Unlike the self-hosted
  *chat* route (wired, not provisioned here), this local *embed* model **is** provisioned in-stack and runs
  live: it powers the governed RAG corpus/query embedding ([ADR-0002](0002-retrieval-strategy.md)) so the
  retrieval data never leaves the estate. Honesty on the seam: `vector(768)` is pinned to this model, so an
  embedding-model swap to a different dimension is a schema + re-embed change, not the one-line vendor swap
  the cloud chat route is.
- The `LLM_PROVIDER` flag *is* the data-residency control, and the claim around it is deliberately precise:
  in cloud mode, data goes to Google (Gemini, a US model vendor) and is **not** sovereign; in self-hosted
  mode, the LLM is an OpenAI-compatible endpoint the operator controls (on-prem / own server / VPC) —
  genuinely sovereign, no third-party GPU. The claim is deployment **portability** (the same code runs
  sovereign with one config line), not that a specific sovereign deployment is demonstrated in this build,
  which exercises the cloud (Gemini) route live and **wires the self-hosted route** (`openai/<model>` via
  `OLLAMA_BASE_URL`) — it registers in the gateway and `LLM_PROVIDER=local` resolves to it, but no endpoint is
  provisioned here, so generation against a controlled endpoint is the operator's to run. Partial data
  minimisation applies on top: tools return projected column sets (not `SELECT *`) with sensitive fields
  role-masked, so a bounded projection reaches the model — dynamic per-call field-minimization is designed-for,
  not built.
- Boundary of the control: routing model calls through a gateway does not weaken authorization. A worse or
  compromised model cannot escalate privilege, because authorization is deterministic and server-side at the
  tool boundary ([ADR-0003](0003-rbac-enforcement-point.md)) and is independent of which provider answered.
- The trade-off accepted: a dependency on the gateway process in the request path. Its failure degrades the
  chat, not the security guarantees.

---

Related: [ADR-0001](0001-agent-loop-no-framework.md), [ADR-0002](0002-retrieval-strategy.md) (the RAG
path that uses the `embed` route), [ADR-0003](0003-rbac-enforcement-point.md),
[ADR-0005](0005-observability-stack.md), [`../architecture.md`](../architecture.md) §6.
