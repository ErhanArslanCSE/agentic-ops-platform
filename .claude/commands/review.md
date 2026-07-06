---
description: Tier-1 dialectic self-review of the current diff — security lens + antithesis pass, then a plain verdict
argument-hint: "[optional: path or area to focus on]"
allowed-tools: Bash(git diff:*), Read, Grep, Glob, Task
---

Run the Tier-1 structured skeptic review (see RULES.md → Working methodology) on the current working diff.
This is read-only: it flags issues and gives a verdict; the human decides.

1. Establish the diff with `git diff` and `git diff --staged`. If a focus area is given in $ARGUMENTS, scope
   to it.
2. **Security/correctness lens.** Launch the read-only `code-reviewer` subagent on the diff (RBAC/authz,
   SQL parameterisation, secret/PII leakage incl. into logs/traces, audit immutability, and
   tool-output-as-instructions).
3. **Antithesis pass (your own, independent of the subagent).** Argue the strongest case that the change is
   wrong, unsafe, or incomplete — the failure mode, the bypass, the missing deny-path, the injection vector,
   the config that drifts. Do not rubber-stamp; if there is genuinely no antithesis, say why the surface is
   low-risk.
4. Print, short:
   - **Findings** — from the subagent and the antithesis pass, each with file:line and a concrete failure
     scenario.
   - **Verdict** — one of **accept** (no blocking issues) / **fix-first** (specific issues to resolve first)
     / **needs-my-call** (a judgement or architecture question only the human should answer).

Do not edit or fix anything. Report and stop.
