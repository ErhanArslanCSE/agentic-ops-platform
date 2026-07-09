# ADR-0001 — Agent orchestration: a hand-rolled tool loop, no agent framework

**Status:** Accepted — implemented. Per-decision build state is tracked in the status docs.

## Context

The agent's job here is narrow and bounded: reason over a short conversation, pick one of a handful of typed,
RBAC-gated tools, call it, and answer from the result. That is a single dispatch loop, not a long-horizon
planning problem.

The security-critical behaviour lives *in* the orchestration: authorization runs at the tool boundary, an
audit row is written per call, and there is a hard cap on iterations. Those are exactly the parts I need to
be able to read, defend, and prove — not hand to a framework's abstractions.

Agent frameworks were considered: LangGraph (a graph engine), deepagents (a long-horizon harness with a
virtual filesystem, sub-agent swarms, and todo-planning), CrewAI (multi-agent), the Claude Agent SDK
(single-vendor), and PydanticAI (schema-validated tool args).

## Decision

Hand-roll the orchestration loop and use no agent framework. The loop is a small, explicit while-loop that
owns tool dispatch, the per-tool RBAC check, the audit write, the stop condition, and a maximum-iteration
cap. Model calls go out through the LiteLLM gateway (see [ADR-0004](0004-provider-layer-gateway.md)), which
handles provider selection and tool-call parsing; the gateway is a model gateway, not an agent framework.

Rejected, with reasons: LangGraph — graph machinery for what is one dispatch node; deepagents — long-horizon
tooling (virtual FS, sub-agent swarms) that has no job in a short RBAC-gated exchange, and whose
file-permission gates are not a row-level RBAC model; CrewAI — built for multiple cooperating agents, this is
one; Claude Agent SDK — single-vendor, which would break the provider-portability goal (kept as design
inspiration for the MCP + tool pattern only); PydanticAI — the one genuine alternative, rejected because I
own provider-switching, RBAC, and audit regardless, so its marginal value did not justify a third dependency.

## Consequences

- There is one legible file to point at for "how does the agent decide and act", and the governance-critical
  control flow is code I wrote and can defend line by line.
- I maintain the loop myself rather than inheriting a framework's maintenance — an acceptable cost given how
  small it is, and the reason the loop stays deliberately minimal.
- **Conversation history is threaded as reference, not replayed as live turns.** The loop folds prior turns
  into a single reference-only context block, and persists the real turn list separately, rather than replaying
  them as live user/assistant messages. This is a deliberate consequence of owning the loop: a small model,
  handed prior turns as live messages, tends to re-fire an earlier turn's tools or fold a denied/stale earlier
  result into the new answer (multi-turn contamination). Framing history as reference keeps follow-up
  resolution ("the other one", "that issue") working while the model acts only on the current message. A
  stronger model would need this less — it is cheap insurance the hand-rolled loop makes easy to apply.
- If the task later grew into genuine long-horizon, multi-agent work, that would be the trigger to revisit a
  graph-based framework — recorded here so the choice is bounded, not dogmatic.

---

Related: [ADR-0003](0003-rbac-enforcement-point.md) (where authorization actually happens),
[ADR-0004](0004-provider-layer-gateway.md) (the model gateway the loop calls through),
[`../architecture.md`](../architecture.md) §3.
