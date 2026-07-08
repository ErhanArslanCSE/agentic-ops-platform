# ADR-0011 — Audit-path shape: explicit per-branch writes now, centralizing primitives designed-for

**Status:** Accepted

## Context

Two small repetitions sit on the audit-write path, both by construction rather than by accident, and the
question is whether to factor each into a shared primitive now or keep the explicit form and record the
trade-off.

1. **Write + log pairing, per outcome.** The MCP governance chokepoint (`core/mcp/server.py`) records every
   tool and skill call by pairing an `audit_log` INSERT (`write_audit`) with a structured log line
   (`log_tool_call`) carrying the same core facts. That pair appears once per outcome branch — DENIED,
   ALLOWED, ERROR — in both `_governed_leaf` and `_run_skill`, so the same shape is written in roughly six
   places (the two DENIED branches are identical). The audit trail is a hand-reviewed guardrail
   (`../../RULES.md`), so a change to the record contract — a new `write_audit` column, a changed deny tag —
   has to land in every branch in step, with nothing but review keeping them aligned.

2. **Single-role-for-the-row selection.** An audit row records one `role`, but a caller can hold several.
   The authoritative tool-call rows pick it via `_audit_role(caller, required)` — the *matched* role, the one
   that granted access. The peripheral, non-tool rows (`<agent_loop>`, `<chat_session>`) and the OpenTelemetry
   span attribute instead use the raw `sorted(caller.roles)[0]` idiom at four sites (`core/agent/loop.py`,
   `app/main.py`), which differ cosmetically between themselves (`else ""` vs `else None`, alphabetical vs
   matched pick).

## Decision

Keep both explicit for now, and define the centralizing primitives as designed-for, not built — each with the
condition that would build it.

- **Explicit is deliberate at this chokepoint.** The value of `core/mcp/server.py` is that the authorization
  decision (`if not _authorize(...)` → write DENIED and return, tool body never reached) and the record that
  follows it are both legible in one place per branch. While the branch count is small and stable, that
  legibility is worth more than removing a few identical lines — this is the same "explicit code at the tool
  boundary" posture the RBAC design already takes.

- **For (1) — a private `_record(outcome, …)` helper** that pairs the `write_audit` INSERT with its
  `log_tool_call` line so the two cannot drift, while the authorization decision stays fully visible at the
  branch. Not built now. **Trigger:** a seventh outcome branch, or a new `write_audit` column — either raises
  the cost of keeping the branches in step above the cost of the helper.

- **For (2) — a `caller.audit_role(required=…)` accessor** that centralizes "which single role to stamp on the
  audit row," so the matched-vs-alphabetical and `""`-vs-`None` differences cannot diverge further. Not built
  now, because the divergence is presently dormant and cosmetic: the authoritative tool-call rows already use
  `_audit_role` (the matched role — correct), the eval oracle reads only `(tool, outcome)` and never the
  `role` column, and the raw idiom only labels the peripheral non-tool rows plus one span attribute. Those
  peripheral rows may, if the realm emits Keycloak default composite roles into the token, carry an
  alphabetically-picked composite label instead of the app role — a cosmetic effect on non-authoritative rows,
  not verified against a live token here. **Trigger:** any change to the role-stamping policy (e.g. "stamp the
  highest-privilege role" or "stamp all held roles"), so the policy is centralized before it is changed.

## Consequences

- The audit chokepoint stays maximally legible per branch, which is the property that makes it
  hand-reviewable — at the cost of a few identical write+log pairs and a role-pick idiom kept in step by
  review rather than by an abstraction, until a trigger fires.
- Both primitives are named with explicit triggers, so the debt is a recorded decision, not a silent one: the
  next change that crosses a trigger builds the primitive as part of that change rather than re-deciding it
  from scratch.
- This ADR changes no behaviour; it records intent. `_audit_role` remains the correct path for the
  authoritative rows, and the peripheral idiom's differences stay confined to non-tool rows and a span
  attribute.

---

Related: [ADR-0007](0007-audit-trail.md) (the audit trail this shapes),
[ADR-0003](0003-rbac-enforcement-point.md) (the deny path that writes the `DENIED` row),
`../architecture.md` §4, `../../RULES.md` → Audit trail, the `secure-component` skill.
