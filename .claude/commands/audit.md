---
description: Standing-state read-only review of the committed codebase — architecture conformance, duplication, and the security surfaces — as the whole-repo complement to /review's diff scope. Finds and ranks; never edits.
argument-hint: "[optional: path or area to focus]"
allowed-tools: Read, Grep, Glob, Bash(make:*), Bash(rg:*), Bash(git log:*), Task
---

Review the **committed codebase as it stands** — not a diff. `/review` covers the current change;
this covers the standing state, so drift and duplication that no single diff introduced still get
caught. Read-only: find and rank, never edit. If `$ARGUMENTS` names a path or area, scope to it.

Run three lenses in this session. The repo fits one context — read it directly; do **not** fan out
subagents (the one exception is the security lens below, which uses the dedicated reviewer).

1. **Architecture conformance.** Does the code obey its Accepted ADRs (`docs/adr/`) and the docs map
   (`docs/architecture.md`, `data-flow.md`, `database.md`)? Check the `core/` ↔ `domains/` seam is
   intact — nothing in `core/` names a domain — and cross-check it by running `make seam`
   (`scripts/check-core-seam.sh`). Flag code that contradicts a decision the docs or an ADR state.
2. **Duplication (DRY).** Flag only logic that **must change together** and currently doesn't share a
   home — the same rule encoded in two places that will drift. Incidental similarity (two short
   functions that happen to look alike but answer to different requirements) is **not** a finding.
3. **Security surfaces.** Delegate to the `code-reviewer` agent via Task, driven **file-scoped over
   the committed tree** (auth, RBAC, SQL, secrets, the audit trail, the MCP boundary) rather than its
   default diff mode — point it at the files, not at `git diff`.

Do **not** audit performance or scalability — this is demo-scale and that noise crowds out real
findings.

**Verify before believing.** For each candidate, argue the strongest case that it is a false positive,
and keep it only if it is **reproducible**: a red test, a seam or import violation you can point to, or
a concrete EXPLAIN plan. A candidate that survives only as a hunch is dropped.

Output, short:
- **Ranked findings** — each with `file:line`, a concrete failure scenario, the missing
  invariant or abstraction behind it, and a severity.
- **Rejected candidates** — what looked like a finding but didn't survive scrutiny, and why.
- **Disposition** — for each finding, propose **fix-now** or **defer**, with a one-line reason.

Do not edit or fix anything here. A confirmed finding is handed to the normal path — the `root-cause`
skill to fix at the cause, `/verify` to prove red→green. Report and stop.
