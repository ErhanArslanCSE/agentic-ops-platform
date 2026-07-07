# ADR-0006 — Secrets: gitignored `.env`, redaction in traces, scanning at commit

**Status:** Accepted — decision only; the implementation is not yet in the tree (the repo is at skeleton
stage). Build status is tracked in the roadmap and status docs.

## Context

Real credentials — model API keys, the database connection string, the self-hosted endpoint URL (which may
carry an embedded token) — must never enter git history, logs, or traces. This is a public repository, so a
committed secret is not just a bug; it is published and has to be assumed compromised.

## Decision

- Real credentials live only in a **gitignored `.env`**. A committed `.env.example` carries placeholders and
  dev-only, non-sensitive service defaults, so a fresh clone knows the shape without ever holding a real
  secret.
- Secret scanning runs at commit time (gitleaks in the pre-commit hooks), including a rule for
  URL-embedded credentials, so a key cannot slip in through a config value or a pasted endpoint.
- Secrets are kept out of traces by redacting in the export path
  ([ADR-0005](0005-observability-stack.md)), and out of logs by structured logging that never emits a
  credential field.
- No dedicated **secret manager** is built. A managed secret store (e.g. Vault or a cloud KMS) with rotation
  is recorded as **designed-for, not built**; the trigger is any real deployment beyond a single-operator
  demo, where shared access and rotation make a plain `.env` insufficient.

## Consequences

- The `.env` is the single source of real secrets, and it is never committed; `.env.example` is the shape a
  new operator fills in.
- Two independent controls keep secrets out of the repo — the ignore rule and the commit-time scan — so a
  single slip does not publish a key.
- Boundary of the control: this protects the repository, logs, and traces. It does not provide rotation,
  shared-team access, or an audit of secret *reads* — those are the secret-manager's job, deferred with the
  trigger above.

---

Related: [ADR-0005](0005-observability-stack.md) (redaction path), `../../RULES.md` → Secrets,
the `secure-component` skill. The not-built production concerns (a secret manager, rotation) are collected in
the non-functional targets doc, linked once it lands.
