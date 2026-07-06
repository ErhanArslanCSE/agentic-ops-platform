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
