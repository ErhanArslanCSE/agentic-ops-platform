# AI Usage Log

A running, dated record of how AI tooling was used to build this repository. Written continuously as the
work happens — not back-filled. Each entry records, in my own words:

- **Delegated** — what I asked the AI to do.
- **Reviewed / rewrote by hand** — what I checked, changed, or took ownership of.
- **Hallucinations or errors caught** — specific mistakes I found and corrected.

I own every claim here; the AI drafts, I edit.

---

## 2026-07-06 — Environment bootstrap

**Delegated.** Drafting the project contract (`CLAUDE.md`) from my locked decisions, and the Claude Code
environment: the committed `.claude/settings.json` permission allowlist and secret-read denylist, the
PostToolUse Python-format hook, the `/verify`, `/journal`, and `/rbac-check` slash commands, the read-only
`code-reviewer` subagent, and `RULES.md`.

**Reviewed / rewrote by hand.** Went through the whole allow/deny list line by line before saying yes — this
is the one file that decides what runs without me asking, so I wasn't going to rubber-stamp it. Made sure
nothing destructive or networked was on the allow side (no push, no rm, no sudo, no non-localhost curl), and
that reading `.env`/secrets is actually denied. Then I jumped back to `CLAUDE.md` and checked the guardrails
there still match the calls I made going in — RBAC at the tool boundary, tool output treated as data, the
human-owned surfaces. Didn't rewrite anything; the plan lined up with what I wanted. I did consciously
approve the `pre-commit` addition myself rather than let it slip in quietly.

**Hallucinations or errors caught.** No outright hallucination this step. One real correctness catch worth
logging: the permission syntax I'd sketched (`Bash(docker compose *)`) wouldn't actually have worked —
Claude Code's working form is the colon-star one, `Bash(docker compose:*)`. To be straight about it, the AI
flagged that, not me; I checked it behaved as claimed and approved the fix. The thing I deliberately didn't
take on trust was the secret guard — I confirmed the `Read(./.env*)` deny is the real protection and treated
the shell `cat` denies as best-effort only, because "don't leak secrets" isn't a surface I sign off blind.

---

## 2026-07-07 — Public-repo hygiene

**Delegated.** Drafting the public-repo hygiene set: `LICENSE` (MIT), the `README.md` skeleton,
`.gitignore`, `.editorconfig`, `.env.example` (dev-only service defaults, blank API key, `LLM_PROVIDER`
marked as the data-residency control), `.gitleaks.toml` with a custom URL-embedded-credential rule, the
pinned `.pre-commit-config.yaml` (ruff/black/gitleaks/conventional-commits/standard hooks/unit-test gate),
the no-stack `ci.yml`, `SECURITY.md`, and `CODEOWNERS`. The whole gate was verified by running
`pre-commit run --all-files` and by making the commit itself pass the hooks + conventional-commit check.

**Reviewed / rewrote by hand.** Read through the whole hygiene set before trusting it. `.env.example` is
solid — blank API key, dev-only creds labelled, and the data-residency comment on `LLM_PROVIDER` is exactly
the framing I wanted. Two things I noticed while reading though: the postgres password is written twice, in
`POSTGRES_PASSWORD` and again inside `DATABASE_URL`, so those can drift if you change one and forget the
other — want to build that URL from parts later. And `JWT_AUDIENCE` is hardcoded to `acme-app`, which only
holds if Keycloak actually puts the client id in the `aud` claim, and by default it doesn't unless you add
an audience mapper — so that's on me to get right when Keycloak lands or valid tokens get rejected. Skimmed
`SECURITY.md` and `CODEOWNERS`, both fine, CODEOWNERS scoped to just the sensitive paths like I wanted.

**Hallucinations or errors caught.** One real one in the CI. The unit-test step ran `pytest; rc=$?;
[ rc = 0 or 5 ]` so that "no tests collected" (exit 5) counts as a pass. But GitHub Actions runs steps with
`set -e` on by default, so pytest exiting 5 kills the step right there before it ever checks `rc` — meaning
CI would go red on the very first push even though the local hook passes fine (that one runs in a plain
`bash -c`, no `-e`). So the "same as local, no drift" comment wasn't actually true for that step, and it's
kind of redundant anyway since the pre-commit step above already runs the unit gate. Fixed it — dropped the
redundant step — before moving on.
