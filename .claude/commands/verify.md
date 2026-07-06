---
description: Run the current step's acceptance check and report pass/fail
argument-hint: "[optional note about what to verify]"
allowed-tools: Bash(pre-commit run:*), Bash(ls:*), Bash(cat:*), Bash(pytest:*)
---

Run the acceptance check for the step currently in progress and report a clear
PASS or FAIL with the evidence you observed. Verify by running, not by reading.

For the current stage of the project (environment + public-repo hygiene), the
acceptance check is:

1. Run `pre-commit run --all-files` and confirm every hook passes.
2. Confirm the hygiene files exist: `README.md`, `LICENSE`, `.gitignore`,
   `.editorconfig`, `.env.example`, `.pre-commit-config.yaml`,
   `.github/workflows/ci.yml`, `CLAUDE.md`, `RULES.md`, `AI_USAGE.md`.

Report each check's result and finish with a single overall PASS/FAIL line. Do
not claim PASS on anything you did not actually run and observe.

As later steps land, this command's acceptance check becomes that step's
runnable check (for example, the RBAC matrix or the eval run). Update the check
to match the step in progress rather than leaving a stale one.
