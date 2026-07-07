---
name: root-cause
description: Use when diagnosing or fixing any defect, failing test, or unexpected
  behaviour, before changing code. Establish what the code actually does from BOTH the
  code and the docs (what / why / where / how), separate the symptom from the underlying
  cause, reproduce the problem with a failing test first, fix where the cause lives rather
  than where it surfaces, write a short note on why the defect was possible, then apply the
  single fix that best fits the project's requirements — preferring to restore a stated
  invariant over a local patch.
---

# Root-cause debugging

Applied **before changing code** when something is wrong — a failing test, a defect report, or
behaviour that doesn't match what the code claims. The goal is to fix the cause once, not to quiet
the symptom. Work the steps in order; don't skip to the edit.

## 1. Understand what the code actually does — from the code AND the docs
Read both, because either alone can mislead: the code tells you what happens, the docs tell you what
was intended, and the gap between them is often the defect. For the surface in question, answer:
- **What** — the observed behaviour vs. the intended behaviour (`docs/architecture.md`,
  `docs/data-flow.md`, `docs/database.md`, the relevant ADR, and the code's own docstrings).
- **Why** — the invariant or requirement the code is supposed to hold here (`RULES.md`, `CLAUDE.md`,
  the ADR that decided it).
- **Where** — the exact module/function and the layer it sits in (`core/` machinery vs.
  `domains/acme/` pack vs. the app/UI).
- **How** — the path that reaches the behaviour: who calls it, with what inputs, under what state.

## 2. Separate the symptom from the cause
The symptom is where it surfaced; the cause is why it was possible. Ask "why" down the chain until
you reach a systemic answer, not a local one — typically five steps: a blank screen → the fragment
was swallowed → it returned a non-2xx → the client only swaps 2xx → nobody encoded that constraint →
the response-status contract was never stated. Stop when the next "why" would leave the codebase, not
before. The last answer is what you fix.

## 3. Reproduce it first — a red test
Write a test that fails **for the reason you diagnosed**, and watch it fail, before touching the fix.
A bug you can't reproduce isn't understood yet. Prefer the cheapest level that still exercises the
real path (a unit test on the pure function; an integration test through the real boundary when the
cause lives at a seam — e.g. container-to-container, not host-to-host). The red test is the contract
the fix must satisfy and the regression guard afterward.

## 4. Note why the defect was possible
One or two sentences, for the maintainer: what made this bug reachable in the first place. It is
almost always **a missing invariant** (a rule nothing enforced) or **an abstraction gap** (two places
that had to agree and nothing made them). Name it plainly — that note is what turns one fix into a
class of bugs prevented, and it usually points at the ideal fix.

## 5. Apply the single fix that best fits the requirements
Fix where the cause lives, not where it surfaced. Prefer **restoring a stated invariant** over a
local patch: if the note above found a missing rule, encode the rule (in the shared place, so the two
sites can't diverge again) rather than special-casing the one call site that happened to break. One
change, at the right layer.

## 6. Anti-workaround STOP
If the fix you're reaching for is a **symptom suppression** — a special-case branch, a swallowed
exception, a widened bound, a skipped/loosened assertion, a retry papering over a race — STOP. That is
a Tier-1 decision, not a quiet edit: it trades a real invariant for a green result. Surface it
(RULES.md → Working methodology, impasse rule) with the cause you found and the honest fix you're
declining, and let a human decide. Never ship the suppression as if it were the fix.

---

Composes with the rest of the method (these are separate steps you invoke, not calls this skill makes):
- **secure-component** — if the surface is auth, RBAC, SQL, secrets, the MCP boundary, or `audit_log`,
  run its pre-flight before writing the fix.
- **/review** — run the diff self-review on the fix once written.
- **/verify** — prove red→green: the reproducing test now passes and the suite stays green.

(Skills are selected by the model from the description above when the situation matches; this file does
not "auto-fire" and makes no changes on its own.) RULES.md governs.
