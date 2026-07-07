# ADR-0007 — Audit trail: immutable, INSERT-only, logs DENIED, doubles as the eval oracle

**Status:** Accepted — decision only; the implementation is not yet in the tree (the repo is at skeleton
stage). Build status is tracked in the roadmap and status docs.

## Context

"Auditable" is a first-class requirement, and most of an audit trail's security value is in the
*failed-escalation* events — the attempts that were denied. For the trail to be worth anything, "immutable"
has to be true, not just a word in a document.

Separately, the eval needs something deterministic to assert against. An LLM's own account of what it did
cannot prove that RBAC held or that the right tool was chosen — a model can always narrate a clean story.
There has to be a server-side record of ground truth.

## Decision

Write exactly one INSERT-only row per tool call, capturing at least: caller, role, tool, a hash of the
arguments, the grounded row-ids the answer was built from, the outcome (`ALLOWED | DENIED | ERROR`), latency,
and timestamp. Denied attempts are logged with `outcome=DENIED` before the tool body runs (the deny path from
[ADR-0003](0003-rbac-enforcement-point.md) writes the row).

Immutability is enforced at the database, not by convention: the application DB role is granted **INSERT
only** on the audit table, with **UPDATE and DELETE revoked**, so the guarantee survives an application bug
or a compromised app. On top of that, a **`prev_hash` SHA-256 hash-chain is built** (`core.audit.chain`):
each row hashes the previous row, so content tampering by a privileged DBA is made evident (verify with
`make verify-audit-chain`). The trail is created as soon as tools exist, not late.

The trail **doubles as the eval oracle**: RBAC and tool-selection behaviour are proven by querying the audit
table, not asserted by the model. For a denied attempt, the eval asserts the `DENIED` row exists.

## Consequences

- Immutability is a database-privilege guarantee, not an application-code convention, so it holds even if the
  app is buggy or compromised.
- The security-valuable events are captured: `outcome=DENIED` for blocked escalation attempts, and
  `outcome=ERROR` for tool/LLM failures (`ERROR` is real and emitted, not decorative).
- Arguments are stored as a **hash**, not raw, so the audit row itself does not become a PII or secret sink —
  this is the audit trail's own secrets posture, distinct from trace redaction ([ADR-0005](0005-observability-stack.md)).
- Because the trail is the eval oracle, it must exist from the moment tools exist; deferring it would leave
  the eval nothing deterministic to assert against.
- Boundary of the control: two layers. (1) **Immutable-after-write** — once a row is written, the app role
  cannot alter or delete it (proven by `make audit-immutable`). (2) **Content tamper-evidence** — the
  `prev_hash` hash-chain makes a privileged DBA's edit of a past row evident (`make verify-audit-chain`),
  because repairing the chain would require recomputing every subsequent hash. What is still NOT guaranteed
  is row-content *authenticity at write time*: the app supplies `user_id`/`role`, so a compromised app could
  INSERT a row with a spoofed `user_id` — the chain makes later tampering evident, not the original write
  truthful. The trail is also not a real-time alerting system.

---

Related: [ADR-0003](0003-rbac-enforcement-point.md) (the deny path that writes the `DENIED` row),
`../architecture.md` §3 step 5 (the row shape and the INSERT-only immutability mechanism), `../../RULES.md` →
Audit trail, the `secure-component` skill.
