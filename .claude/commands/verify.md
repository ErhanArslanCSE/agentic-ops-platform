---
description: Run the current step's acceptance check and report pass/fail
argument-hint: "[optional note about what to verify]"
allowed-tools: Bash(pre-commit run:*), Bash(pytest:*), Bash(make:*), Bash(rg:*)
---

Run the acceptance check for the change currently in progress and report a clear
PASS or FAIL with the evidence you observed. Verify by running, not by reading —
never claim PASS on anything you did not actually run and watch.

The standing acceptance check is:

1. Run `pre-commit run --all-files` and confirm every hook passes (format, lint,
   secret scan, conventional-commit, the domain-seam grep, the unit-test gate).
2. Run `pytest` and confirm the suite is green. The fast unit tests run without
   the stack; the integration markers need the live stack (`make up`) — if the
   stack isn't up, say so and report the unit result rather than a false FAIL.

Report each check's result and finish with a single overall PASS/FAIL line.

This is the cheap, current-step gate. The heavier live-stack proofs — the RBAC
matrix and the audit oracle — live in `/rbac-check` and `make rbac-check`; do not
fold them in here. If the change in progress has a more specific runnable check
(a reproducing test for a fix, a new eval case), run that too and name it.
