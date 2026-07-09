# AI Usage Log

This log was consolidated by the AI itself. As the build ran phase by phase, the AI summarized and
consolidated my engineering decisions, my phase-gate transitions, and my evaluation of each step into this
single record — so the file tracks the judgement behind the build, not just the code that came out of it.
Using AI to keep a running, honest account of my own decision-making was a deliberate part of the method.

The decisions and evaluations are mine; the AI did the writing-up and consolidation. The security-critical
calls — authentication, RBAC, SQL, secrets, and the audit trail — are the ones I own most directly.

## In brief

*This is the short account of how AI tools were used. The four points below — what I delegated, how I reviewed and validated it, the errors I caught, and what I would not trust to AI in a regulated engagement — are the ones worth being able to answer; the detailed phase-by-phase log at the end is the evidence behind them.*

**What I delegated, and why.** Scaffolding and boilerplate, first-draft SQL and tests, parallel code search and review, mechanical refactors, and the consolidation of this log. The AI was the fast typist and researcher; I kept the intent, the architecture, and every trust decision. The line I held: judgement can't be hard-gated, so anything that decides *what runs* or *who can see what* stayed a human checkpoint — the trust-boundary table below draws it exactly.

**How I reviewed, validated, and tested it.** By running, never by reading a diff. Every change went through one governed loop: an independent adversarial review that flags but never fixes, then verification against the live stack — `pre-commit` as a hard gate (format, lint, secret-scan, the core/domain seam, unit tests), then `make test` / `make uat` / `make rbac-check` against real Postgres and Keycloak. The RBAC and audit paths especially were proven from the `audit_log` table, not taken on the model's word.

**How I caught and corrected hallucinations.** The adversarial pass and the gates paid for themselves — several errors would otherwise have shipped: a stale eval matrix that would have committed a passing-looking regression; a domain term that leaked into the domain-free `core/` layer (caught by `make seam`); a shell script that worked in my shell but broke under POSIX `sh`; and my own over-aggressive fix that briefly broke a legitimate follow-up. Each was caught by *running the thing*, then corrected — the log records them phase by phase.

**What I would NOT trust to AI without human oversight — in a client engagement.** The security-critical surfaces, owned by hand every time: authentication and token validation, the RBAC authorization rules, any SQL touching client data, secrets, and the audit trail. In a regulated client engagement I'd hold a firmer line still — I would not let an AI tool make the final authorization or data-exposure call, touch production data or migrations or destructive git history, sign off the release, or author the client-facing judgement (the trade-offs and the risk posture) unreviewed. AI accelerates the build; a human stays accountable for what the client is accountable for.

## How AI was used — a governed, risk-tiered loop

The method wasn't ad-hoc. Every change ran the same governed loop — and it is deliberately the *same
discipline the platform enforces at runtime* (authorization at the tool boundary, an append-only audit
trail, grounding by construction), turned inward onto *how the system was built*. The AI is the fast typist
and researcher; I own the intent, the trust decisions, and every sign-off. Verification is by **running**,
never by reading a diff.

```mermaid
%%{init: {'theme':'base','themeVariables':{'fontSize':'14px'}}}%%
flowchart TD
  C["Contract — CLAUDE.md + RULES.md<br/>inherited by every step + subagent"]:::spec --> P
  P["Plan the change<br/>multi-file → STOP for approval"]:::step --> T{"Triage by the riskiest<br/>surface it touches"}
  T -->|"Tier 0 · routine<br/>(no dialectic, still gated)"| PF
  T -->|"Tier 1"| D["Thesis → Antithesis → Synthesis<br/>+ read-only code-reviewer (flags, never fixes)<br/><i>auth·RBAC·SQL·secrets · audit·MCP·eval·design</i>"]:::review
  T -->|"Tier 2 · architecture fork"| S2["STOP · surface options + recommendation<br/>human decides"]:::stop
  D --> PF
  S2 --> PF
  PF["pre-flight skills fire<br/>secure-component · root-cause"]:::pre --> B
  B["AI builds code / docs<br/>PostToolUse auto-format"]:::step --> V["Verify by RUNNING<br/>/verify · /rbac-check<br/>live matrix + audit oracle"]:::step
  V --> G{"pre-commit HARD GATE<br/>lint·secrets·core-seam·unsafe-templates·unit"}
  G -->|"fail · symptom-only fix?"| S1["anti-workaround STOP<br/>root-cause it"]:::stop
  S1 -->|"escalate as Tier 1"| D
  G -->|pass| CM["Commit · conventional · one focused change"]:::step
  CM --> J["Journal — the AI_USAGE.md entry<br/>AI consolidates · I own the judgement"]:::step
  J --> H["Hold — I run the final live gates + push"]:::human
  AUD["/audit — whole-repo standing-state sweep"]:::step -. drift .-> P
  HS["Human owns: auth · RBAC · SQL · secrets · audit · release"]:::human -. sign-off .-> CM
  classDef spec fill:#ede7f6,stroke:#5e35b1,color:#311b92
  classDef step fill:#eef2ff,stroke:#5b6bb0,color:#26306b
  classDef review fill:#e9f7ef,stroke:#27ae60,color:#145a32
  classDef pre fill:#fdf2e9,stroke:#ca6f1e,color:#7e3b08
  classDef stop fill:#fdecea,stroke:#c0392b,color:#7b241c,stroke-width:2px
  classDef human fill:#fef9e7,stroke:#b7950b,color:#7d6608
```

*Standing rules at every STOP: stop on genuine uncertainty, never guess · report + approve at every STOP ·
Tier 0 is the baseline under all tiers · AI drafts, human owns + signs off. Colour: purple = contract ·
blue = AI process · green = dialectic · red = human STOP · orange = triage / gate / pre-flight ·
yellow = human-owned.*

**Risk-tiered review — the core of it.** Not every change deserves the same scrutiny, and the
security-critical ones deserve far more. So each change was handled at the tier of its *riskiest* surface,
and higher tiers only ever add review — they never remove a lower tier's gates:

- **Tier 0 — every change.** The standing gates: `pre-commit` (format, lint, secret-scan, the `core/`↔`domains/`
  seam, unit tests) and auto-format on write. Any change spanning more than one file got a written plan and a
  **STOP** for my approval before a line was written.
- **Tier 1 — any sensitive or design surface** (auth, RBAC, SQL, secrets, the audit trail, the MCP boundary,
  eval, or any non-trivial design choice). Before I accepted it, I ran a recorded **Thesis → Antithesis →
  Synthesis** skeptic pass: I made the AI argue the *strongest case that the change was wrong, unsafe, or
  incomplete* — the bypass, the missing deny-path, the injection vector, the config that can drift — and only
  then decided what actually ships. A read-only `code-reviewer` subagent gave the security/correctness lens;
  it flags, it never fixes.
- **Tier 2 — an architecture fork with real alternatives.** I did not let the AI decide alone: STOP, surface
  the options each with its trade-off and a recommendation, and I make the call.

**No workarounds.** A fix was held to the same bar as a feature. A symptom-suppressing patch — a swallowed
exception, a widened bound, a loosened assertion, a retry papering over a race — was treated as a Tier-1
escalation to be **root-caused**, never shipped as "the fix."

**Adversarial agent teams, not single-shot prompts.** For the calls where one generation isn't enough — the
framework/scope forks early on, and the review of these shippable docs and diagrams — I ran *independent
agent juries*: several agents arguing opposing lenses (security, UX, technical-accuracy, a cold outside reader),
then a synthesis. Where they disagreed, they surfaced errors a single pass would have shipped.

**Standing-state audit.** Beyond reviewing each diff, a periodic whole-repo `/audit` swept for drift that no
single change introduced — architecture-conformance, duplication, and the security surfaces.

Where the line sits — what I delegated, what I verified by hand, and what I never handed to the AI:

| Delegated to the AI | AI-drafted, I verified | Never trusted to the AI |
|---|---|---|
| Scaffolding & boilerplate · doc drafts · parallel search & review · test generation · mechanical refactors · consolidating this log | Architecture decisions · every RBAC diff · eval interpretation · the trade-off calls · the plan itself — reviewed and owned before they landed | **Auth, RBAC, SQL, secrets, the audit trail** — read and owned by hand · destructive git history · the release / push · the first-person judgement recorded in this log |

None of this is exotic — it maps closely onto how the industry now recommends building with agentic tools: a
written contract (`CLAUDE.md` + `RULES.md`) inherited by every step and every subagent, small focused
changes, verification by *running* rather than by reading a diff, subagents for review, and machine-checkable
gates. The one addition I treat as non-negotiable in a regulated context: **judgement can't be hard-gated**,
so every checkpoint above is a deliberate human stop, and everything else is a rule a machine enforces.

## How I verified — commands & tests

The whole pass was verified by **running**, never by trusting a diff. The finished system stands on these:

| Gate | Command | What it proves |
|---|---|---|
| Pre-commit (12 hooks) | `pre-commit run --all-files` | format, lint, secret scan, conventional commits, the `core/`↔`domains/` seam, no-unsafe-templates, unit tests — all green before any commit |
| Integration suite | `make test` | 116 tests: auth, the RBAC tool boundary, the audit hash-chain, MCP, grounding |
| End-to-end acceptance | `make uat` | 126 scenarios across all three roles on the live stack |
| RBAC matrix (LLM-free) | `make rbac-check` | the 3-role × 12-tool authorization matrix, printed straight from `audit_log` |
| Audit integrity | `make audit-immutable` · `make verify-audit-chain` | the trail is INSERT-only (UPDATE/DELETE revoked) and the `prev_hash` chain is unbroken |
| Seam | `make seam` | `core/` never names a domain term — the substrate stays portable |
| Behavioural probes (live) | ad-hoc against the running stack | 32/32 single-turn reads never mutated state · 0/12 multi-turn contamination · 4/4 legitimate follow-ups resolved |
| Identity read-model | `make test` (`test_identity_readmodel_integration.py`) | 3/3: login upserts the caller, re-syncs roles FK-safely, and the seeded users match the pinned realm subs — with authorization provably unaffected |
| Fresh bring-up | `docker compose up` | 8 services healthy from a clean volume; 15 KB + 12 resolved-issue embeddings built locally before the app starts |

## Current status

Feature-complete and verified against the brief. Authorization is enforced server-side at the MCP tool
boundary and proven by the deterministic audit matrix; every answer is grounded in cited row-ids; the audit
trail is append-only and tamper-evident; the eval and observability are real; the whole stack comes up on one
`docker compose up`. Two limits are documented, not hidden: the self-hosted chat leg is wired but not
provisioned (the claim is deployment portability, not a benchmarked sovereign deployment), and the sharpest
behavioural ceiling — a hard multi-step conversational follow-up on the cheap cloud model — is a weak-model
limit the provider-agnostic layer lifts with one config line.

---

## Appendix — the detailed phase-by-phase log

*Optional depth: the account above is drawn from this log. Skip it unless you want the evidence. Phases are numbered in build order; dates are secondary.*

Each phase records:

- **Delegated** — what I directed the AI to build or produce.
- **Decisions & evaluation** — the judgement calls I made at the phase gate, and what I weighed before
  moving on.
- **Hallucinations or errors caught** — mistakes an independent, adversarial verification pass surfaced,
  and how they were fixed.

## Phase 00 · Environment bootstrap  _(2026-07-06)_

**Delegated.** Drafting the project contract (`CLAUDE.md`) from my locked decisions, and the Claude Code
environment: the committed `.claude/settings.json` permission allowlist and secret-read denylist, the
PostToolUse Python-format hook, the `/verify`, `/journal`, and `/rbac-check` slash commands, the read-only
`code-reviewer` subagent, and `RULES.md`.

**Decisions & evaluation.** Went through the whole allow/deny list line by line before saying yes — this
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

## Phase 01 · Public-repo hygiene  _(2026-07-07)_

**Delegated.** Drafting the public-repo hygiene set: `LICENSE` (MIT), the `README.md` skeleton,
`.gitignore`, `.editorconfig`, `.env.example` (dev-only service defaults, blank API key, `LLM_PROVIDER`
marked as the data-residency control), the pinned `.pre-commit-config.yaml` (ruff/black/gitleaks/
conventional-commits/standard hooks/unit-test gate), the no-stack `ci.yml`, `SECURITY.md`, and `CODEOWNERS`.
The whole gate was verified by running `pre-commit run --all-files` and by making the commit itself pass the
hooks + conventional-commit check.

**Decisions & evaluation.** Read through the whole hygiene set before trusting it. `.env.example` is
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

---

## Phase 02 · Dev skill system + plugin decision  _(2026-07-07)_

**Delegated.** Analysing the build lifecycle for genuinely repeated, high-risk patterns and proposing the
smallest justified set of Claude Code dev skills; then drafting the two approved skills —
`.claude/skills/secure-component/SKILL.md` (pre-flight security checklist for auth/JWT, RBAC, SQL, the MCP
tool boundary, PII caching, trace export, and `audit_log` writes) and `.claude/skills/shippable-doc/SKILL.md`
(voice + public-repo bar for shippable prose) — plus the RULES.md inventory lines and the "evaluated,
installed none" plugin record.

**Decisions & evaluation.** Read both skills properly. `secure-component` is the one I actually care
about — it's basically our whole list of "things that go wrong" turned into a checklist you run BEFORE
writing the code, grounded in the real paths (`core/auth`, `core/mcp`, `audit_log`). It names the exact
traps a model gets wrong by default — stdio MCP with no auth, the `SpanProcessor.on_end` no-op,
alg-confusion, forwarding the role instead of the token, the session IDOR, the role-in-cache-key leak.
That's the good stuff, catches it early instead of me finding it after. One thing I did NOT take on trust:
it asserts specific FastMCP API names (`JWTVerifier`, `get_access_token`) and those drift between versions,
so I'm flagging that to actually verify when we build step 08, not assume it now. Also noticed the security
rules now live in three places (CLAUDE.md, RULES.md, this skill) — bit of overlap, I'm ok with it as long as
they don't drift, they play different roles (contract / short rules / pre-flight checklist). `shippable-doc`
is lighter, mostly the voice bar for the prose that ships, that's fine.

**Hallucinations or errors caught.** Nothing I'd call a hallucination, but the doc-voice check earned its
keep on its first run — it flagged two prose issues in the files I'd already written and I reworded both. One
was self-referential (the `shippable-doc` skill spelled out, in full, the register it was meant to keep out
of shipped prose — so the skill file itself tripped the very check it defines); the other was a stray word in
the `/journal` command left over from the environment step that an earlier pass had missed on a different
word-form. Small separate commit. The FastMCP API concern above isn't an error yet — just something I'm not
trusting until I see it work at step 08.

---

## Phase 03 · Working methodology + /review command  _(2026-07-07)_

**Delegated.** Drafting the `RULES.md` "Working methodology" section (Tier 0/1/2 risk-tiered review,
report-and-approve, impasse rule) and the `/review` slash command that runs the Tier-1 dialectic self-review
on the current diff.

**Decisions & evaluation.** Read the methodology section and `/review`. The Tier 0/1/2 split is exactly
how I want to work — the part I actually care about is the report at every stop: (a) what you did, (b)
decisions + what you rejected, (c) what was gated + findings, (d) what's open for me. That's my checkpoint.
One thing I'm being honest with myself about: this is discipline the session commits to, not a hard gate —
the only thing that actually blocks is pre-commit. There's no hook forcing a Tier-1 skeptic pass, the model
has to genuinely do it. I'm ok with that, you can't hard-gate judgement, but it's exactly why the
report-and-approve matters — that's where I check the skeptic pass actually happened. `/review` is clean: it
spawns the code-reviewer for the security lens and does its own antithesis pass on top, then gives accept /
fix-first / needs-my-call. Reuses the subagent instead of duplicating it, which is what I wanted.

**Hallucinations or errors caught.** None this step — the methodology and `/review` matched what I asked
for, nothing wrong to fix. The only thing worth noting isn't an error, it's the point above: the tiers are a
discipline not an enforced gate, so it only holds if I actually honour the stops. Writing it down so I don't
fool myself that it's automatic.

---

## Phase 04 · Design-doc set (architecture, ADRs, NFR, requirements)  _(2026-07-07)_

**Delegated.** Drafting the whole design-doc set as living skeletons: `docs/architecture.md`; the ADR
template, index, and first records (`docs/adr/0001`–`0009`); `docs/nfr.md`; and `docs/requirements.md`.
Each was written from my design decisions in the shippable-doc voice, and each ran through the read-only
`code-reviewer` security / honest-framing lens before I committed it, one doc at a time.

**Decisions & evaluation.** This set is the spec everything later inherits, so I owned each judgement
call rather than accepting the draft. The ones that mattered:

- **Provider layer.** I settled that the LiteLLM gateway is authoritative, sitting in front of a
  still-hand-rolled loop — "no agent framework" holds because LiteLLM is a model gateway, not a framework.
  That supersedes my earlier "two SDK impls behind an `LLMProvider` protocol" framing; I corrected my
  working notes to match so they won't conflict again, and had ADR-0004 written exactly that way.
- **Grounding.** I kept `architecture.md` factual with no "guarantee", and put the softening — *grounded by
  construction, not a guarantee; an LLM can always fabricate, so the eval asserts groundedness* — in
  `nfr.md` as a quality attribute with its boundary, which is where the honest scoping belongs.
- **Audit trail.** I had it pulled out into its own record (ADR-0007) instead of left folded inside the RBAC
  ADR — it's the most load-bearing invariant and the eval oracle, so it stands alone.
- **ADR taxonomy.** I set the rule that only a real choice that eliminates an alternative earns an ADR
  (LiteLLM, no-framework, Phoenix, no-RAG, secrets, audit, eval); routine libraries (psycopg, redis-py,
  uvicorn) just live in the stack list. That surfaced a missing real decision — the eval stack — which I had
  written up as ADR-0008, and I strengthened ADR-0005 to name what Phoenix was chosen over.
- **5th tool.** I confirmed `update_issue_status(issue_id, status)` for the support write-path — the
  cleanest, most auditable RBAC contrast, no overlap with the seeded `issue_updates` — with `status`
  validated against an allowed enum.
- **Security posture (ADR-0009).** I had the containment-over-content-filtering stance written up as its own
  record: RBAC at the tool boundary is the structural defence, standalone filtering is declined on OWASP
  evidence (with the LiteLLM guardrails hook left as the seam to add a scanner later), and I pushed the
  output side too — model output is untrusted, so the Jinja UI escapes it or an injected `<script>` becomes
  XSS. Added that as a line in the `secure-component` skill and a note to carry into the UI build step.

**Hallucinations or errors caught.** Two real precision errors, both worth logging:

1. **A cross-doc contradiction on the trace-redaction mechanism.** `architecture.md` and the `CLAUDE.md`
   contract both said redaction runs "as a span processor" — which is exactly the `SpanProcessor.on_end`
   pattern my own `secure-component` skill warns against: by `on_end` the span is already ended and
   read-only, so mutating attributes is a silent no-op and nothing gets redacted, meaning secrets/PII would
   reach Phoenix. The `code-reviewer` pass over the ADRs caught it against ADR-0005 (which had the correct
   wrapping-exporter mechanism); I corrected both prose sources.
2. **A latency overclaim in `nfr.md`.** It claimed turn latency is "bounded by construction" on the strength
   of the loop's max-iteration cap — but max-iter bounds the number of iterations, not wall-clock, so a slow
   or stalled provider call would still hang. The real bound is the per-call timeout plus a total wall-clock
   budget we already decided on. I caught this myself; it was also inconsistent with our own earlier
   decision, so I tightened the wording to name the actual bound.

---

## Phase 05 · Repo skeleton + compose scaffold (step 03)  _(2026-07-07)_

**Delegated.** Scaffolding the `core/` (nine domain-free packages) ↔ `domains/acme/` seam, the `app/` and
`core/mcp/` `/health`-only stubs, and the infrastructure `docker-compose.yml`: the services (Postgres,
Redis, Keycloak, MCP, app, Phoenix), each with a real healthcheck and `depends_on: condition:
service_healthy` ordering, image tags pinned to concrete patches. Also: a shared `uv`-based `Dockerfile`,
`pyproject.toml` + committed `uv.lock`, the `Makefile` (`up/down/reset/logs/ps/seed/verify/test/seam/lock`),
`scripts/check-core-seam.sh` wired into CI, Postgres auto-init of `schema.sql`/`seed.sql` via
`docker-entrypoint-initdb.d`, and the docs↔code parity edits. Verified by bringing the stack up green
(`docker compose up --wait` → all healthy) and hitting the `/health` endpoints, not by reading the diff.

**Decisions & evaluation.** The surface I owned here was the healthchecks — a startup-ordering bug kills
a live demo, so I confirmed every one is a genuine readiness probe, not a `sleep`, and that the
`depends_on: service_healthy` cascade actually holds. The fiddly one was Keycloak: the KC26 image is minimal
(no curl), so the check probes the management health endpoint over a raw `/dev/tcp` socket — I verified it
goes green rather than trusting it. I also made the deliberate calls: `uv` + a committed `uv.lock` for a real
lockfile, the seam grep wired into CI so `core/` can't quietly take a domain dependency, and concrete image
tags (not floating) so a fresh clone reproduces.

**Hallucinations or errors caught.** Two caught by running it, not reading it. (1) A Compose `ports`
list-merge trap on my dev box: a local port-remap *appended* to the base ports instead of replacing them, so
Keycloak still tried to bind the taken host port and the bring-up failed. (This later drove the decision to
drop that mechanism entirely and just publish the committed stack on a high port range.) (2) The seam-check
regex `issue` would have false-positived on `issuer`/`JWT_ISSUER`, which `core/auth` needs in step 04 — it
would have broken CI the moment auth code landed; tightened it to `issue(?!r)` before that step. (Also folded
a step-03 honesty fix into step 04: the compose comment claimed images were "pinned to concrete patches"
while a couple still floated — pinned them.)

## Phase 06 · Keycloak realm + auth proof (step 04)  _(2026-07-07)_

**Delegated.** Authoring `keycloak/realm.json` (realm `acme`, `frontendUrl` pinned, three roles + three
fully-set-up test users, public `acme-app` client with password grant and an attached audience mapper); the
shared RS256-pinned validator `core/auth/token.py`; a deterministic negative-test suite
`tests/test_jwt_validation.py` (alg=none / HS256-with-public-key / unknown-kid / expired / wrong-iss /
wrong-aud all rejected); `scripts/get-token.sh` (password grant) and `scripts/inspect-token.py` (live
positive + forgery-rejection proof, JWKS fetched host-reachable while asserting the in-network `iss`).
Config: `pyjwt[crypto]` added + the pre-commit unit-test hook, gitleaks allowlist for the realm's dev-only
creds, `KEYCLOAK_CLIENT_SECRET` removed from `.env.example` (public client), `make token`/`make
inspect-token`, and docs↔code parity (README auth-proof flow, `keycloak/README.md`, `STATUS.md`, ADR-0010).
Verified by running the live proof against KC 26.6.4, not by reading the diff.

**Decisions & evaluation.** This is the auth surface, so I wasn't signing it off on trust — I read
`core/auth/token.py` myself. The thing I actually checked: is the RS256 pin *structural* or just a default
arg someone can widen later? Because "we pin RS256" is worthless if step-08 can pass `algorithms=("HS256",)`
and defeat it. Confirmed it's a hard asymmetric-only allow-list that runs before decode and rejects
HS256/none/empty no matter what the caller passes. Also confirmed the forgery tests are real —
hand-assembled tokens (a real HS256 token signed with the RS256 public key, `alg=none` with a valid kid,
unknown/no kid), not mocks that skip the check. Chose public client over confidential (client auth isn't the
control here — RBAC re-validates the JWT at the tool boundary — and confidential just puts a secret in git
for no gain), and kept `KC_HOSTNAME` unset so the issuer doesn't drift. Ran the live proof: 3 users get
tokens, 3 forgeries rejected.

**Hallucinations or errors caught.** The traps this step got caught by running things against a real
Keycloak, not by trusting the plan. An adversarial pass against a live KC26 image reproduced the "Account is
not fully set up" failure my user seeding would've hit on the very first `docker compose up` — KC24+ needs
firstName/lastName and mine only had username/password/role — closed it before building. Checking the
validator, I found the RS256 pin was initially only a default arg + a "none" check, so a caller could still
pass `("HS256",)` and silently weaken it — made it structural, with tests locking it. And a verification pass
caught a dangling "ADR-14" reference in a doc that doesn't exist in the repo (a stray number from my working
notes) — renumbered it to the real ADR-0010, and I keep the ADR set contiguous so this can't recur silently.

## Phase 07 · Postgres schema + seed + immutable audit trail (step 05)  _(2026-07-07)_

**Delegated.** Authoring `domains/acme/schema.sql` (customers/issues/issue_updates/next_actions, the two
write paths, enum types, and the `audit_log` table with its INSERT-only grant + explicit
`REVOKE UPDATE/DELETE/TRUNCATE`), the least-privilege `acme_app` LOGIN role, the deterministic
`domains/acme/seed.sql` (Globex escalation fixture with spaced-timestamp history, a resolved non-open issue,
an admin-only next action, and the second-order prompt-injection canary), and
`scripts/verify-audit-immutable.sh`. Wiring: `acme_app` provisioned in schema + the DB-role split documented
in compose; `make audit-immutable` (+ folded into `make verify`). Verified by running `make reset` + `make
audit-immutable`, not by reading the diff.

**Decisions & evaluation.** I read the GRANT/REVOKE block myself, because "immutable audit" is only real
if the database enforces it. `acme_app` is granted INSERT/SELECT on `audit_log` while UPDATE/DELETE/TRUNCATE
are explicitly revoked, and the app connects as that role — a non-superuser, non-owner — so immutability is a
database privilege, not a convention the code politely follows. I also confirmed the injection canary is real
seeded data (a second-order prompt sitting in issue 101's note), not a mock, so the later injection eval
exercises a genuine payload rather than a staged one.

**Hallucinations or errors caught.** The trap I was watching for is that a superuser (or the table owner)
bypasses every REVOKE — so if the app connected as the Postgres owner, "immutable" would be theatrical. That
is exactly why the runtime role is a separate least-privilege `acme_app`, and why `verify-audit-immutable.sh`
asserts the UPDATE/DELETE actually fail with a *permission* error rather than assuming the grant took. I made
the proof assert the denial, not just run the statement, so a silent success couldn't pass as "immutable."

## Phase 08 · FastAPI JWT validation + RBAC dependency (step 06)  _(2026-07-07)_

**Delegated.** Wiring the step-04 validator into FastAPI: `core/auth/context.py` (`CallerContext` +
`assert_roles` — the single shared role check the step-08 tool boundary reuses), `core/auth/config.py`
(startup fail-fast on missing Keycloak/JWT env), `core/auth/deps.py` (`get_caller` re-validating the token
every request with distinct 401s, a cached JWKS client for keys but no cached authz decision, `require_roles`
→ 403), and a protected `/whoami` on the app. Tests: `tests/test_auth_dependency.py` (per-role validity;
expired/tampered/wrong-aud/alg=none/HS256 → 401; `require_roles` allow/block → 403), all via TestClient with
an overridden JWKS resolver. Tooling: switched the unit-test gate to `uv run --frozen pytest`, added the seam
grep as a pre-commit hook, added `httpx`. Verified by running the tests and a live `/whoami` (admin token →
admin roles, no token → 401), not by reading the diff.

**Decisions & evaluation.** This is the RBAC primitive, so I checked the validation is complete, not just
signature+expiry: `get_caller` verifies `aud` and `iss` too, so a validly-signed token for a different
audience or issuer is still rejected. I confirmed the cache distinction that matters — the JWKS *keys* are
cached so we don't refetch every request, but the *authorization decision* is re-derived from the freshly
validated token on every request, so an expired token stops working immediately instead of riding a cached
allow. And I confirmed `assert_roles` is the single shared check the tool boundary reuses at step 08, not a
second parallel copy that could drift. Step 06 wires and demonstrates the primitive; the actual enforcement
lands at the tool boundary in step 08.

**Hallucinations or errors caught.** A domain literal — `realms/acme` — had been sitting in
`core/auth/token.py` since step 04, uncaught because some local commits had skipped the seam grep. The
step-06 seam check found it; I removed it and moved the seam grep into pre-commit so `core/` can't take a
domain reference again without the gate catching it before the commit lands.

## Phase 09 · DB access layer + 5 domain tools (step 07)  _(2026-07-07)_

**Delegated.** The parameterised-only DB layer (`core/db/pool.py`, connects as least-privilege `acme_app`
via `APP_DATABASE_URL`), the tool primitives (`core/tools/`: `Tool`/`ToolResult`, `mask_fields`, `project`),
and the five Acme tools (`domains/acme/tools/`): `get_customer_profile` (exact + `pg_trgm` lexical-trigram
fuzzy fallback, role-tied email mask), `get_open_issues`, `summarize_issue_history`, `update_issue_status`
(write; status validated against the enum before any write), `create_next_action` (write). Each returns the
row-ids it touched in the pinned `grounded_row_ids` shape. Tests: 5 pure-helper unit tests + integration
tests against the live seeded DB. Verified by running the tools live (exact/fuzzy/mask/writes,
injection-as-literal, `acme_app` can write its grants but still can't mutate audit), not by reading the diff.

**Decisions & evaluation.** The surface I owned here is the SQL. I read every statement in the tool layer
to confirm they're parameterised with no string interpolation of caller input — the injection defence is how
the query is built, not a filter after the fact. I checked the mask can't leak through the back door:
`grounded_row_ids` carries only integer ids, never the masked email value, so a masked field can't ride out
in the grounding metadata. And I made an honest reversal — I'd earlier questioned whether `pg_trgm` fuzzy
matching was worth it; here I committed to it *on the condition* that the step-14 eval actually exercises the
typo path, so it ships as a tested capability, not dead code.

**Hallucinations or errors caught.** A second domain-literal leak — the example comment in
`core/tools/base.py` named `customers`/`issues` — was caught by the seam grep before commit: the same guard
that had let the step-04 one through only because earlier local commits skipped it. With the grep now in
pre-commit, that class of leak is closed.

## Phase 10 · Custom MCP server: RBAC at the tool boundary + audit per call (step 08)  _(2026-07-07)_

**Delegated.** The MCP server (`core/mcp/server.py`, FastMCP 3.4.3 pinned, streamable-HTTP): a
`KeycloakTokenVerifier` reusing the RS256-pinned validator (one validation authority, no widened alg), a
single `_govern` chokepoint (validate-read caller → authorize fail-closed → execute-only-on-allow → one
audit row), dynamic schema-typed handler generation so `core/` stays domain-free and the caller is
server-injected (not a client arg). Supporting machinery: the ambient single-`transaction()` in
`core/db/pool.py` (tool write + audit INSERT commit or roll back together), `core/audit/writer.py`
(`args_hash` + INSERT-only row), `AUTH_FAILED` added to the audit enum, `required_roles` on the `Tool`
descriptor + the pinned policy, the `update_issue_status` transition policy in the tool body. Tests: verifier
unit (forgeries/expiry), policy-conformance unit (pinned matrix + fail-closed registrar + exposed==wrapped),
and the 3×5 matrix integration through a raw MCP client with audit-row assertions + denied-no-execute +
forged-token-AUTH_FAILED. Wired `make rbac-check` + the `/rbac-check` command. The FastMCP 3.4.3 API was
mapped from the installed source before writing. Verified by running the matrix live.

**Decisions & evaluation.** This is the single most important review in the build, so I read the
authorize path in `core/mcp/server.py` line by line rather than trusting the tests alone. What I confirmed:
authorization runs *before* the tool body, so a denied call cannot reach `spec.fn` at all (proven by the
denied-no-execute test, not just asserted); the server derives the caller from the token it re-validates
itself, never from a client-supplied header or tool argument, so a client can't assert `role=admin`; the
tool write and its audit row share one transaction, so there's no committed-but-unaudited mutation; the
policy is default-deny (an empty `required_roles` is refused at registration, never allow-all); and every
tool routes through the one `_govern` chokepoint, so there's no second unguarded registration path. That
"a prompt cannot escalate privilege" is true *by construction here* is the claim I most needed to be able to
stand behind, so it's the one I checked hardest.

**Hallucinations or errors caught.** Two, both from building it rather than reading the plan. The
`grounded_row_ids`-across-calls threading was awkward enough that an early middleware split would have made it
easy to audit a call without its grounding — which drove the registrar-wrapper design (one chokepoint owns
both) over the split. And a `.env` drift: `APP_DATABASE_URL` was missing from the local file, so the app/mcp
would have had no runtime DB credential — caught by the bring-up failing, set explicitly on both services.

## Phase 11 · LiteLLM gateway + hand-rolled agent loop; vertical slice (step 09)  _(2026-07-07)_

**Delegated.** Part A — the audit `prev_hash` hash-chain (`core/audit/chain.py` + writer, advisory-lock
serialized, `scripts/verify-audit-chain.py` + `make verify-audit-chain`), upgrading the trail from
tamper-resistant to tamper-evident. Part B — the LiteLLM gateway as a pinned compose service (cloud route =
`gemini/gemini-2.5-flash-lite`; `GEMINI_API_KEY` confined to the gateway via explicit per-service
`environment:` — the app/mcp verified NOT to receive it); `core/llm/gateway.py` (OpenAI-compatible client,
timeout + bounded backoff on 429/5xx), `core/agent/loop.py` (hand-rolled bounded loop: fresh MCP client per
turn forwarding the token, tool output delimited as untrusted data, max-iter + wall-clock budget, loop-error
→ audit ERROR), `core/memory/session.py` (Redis conversation only, namespaced by user_id, TTL, truncated),
`domains/acme/prompts/system.md`, `scripts/vertical-slice.py`. Verify-first proved LiteLLM→Gemini
function-calling passthrough before the loop was built. Verified live: dynamic tool selection, grounded
row-cited answer, audit rows, break-the-DB soft-error (no fabrication), tamper-break of the chain.

**Decisions & evaluation.** The loop is where correctness and cost meet, so I owned a few things directly.
I confirmed the stop condition and the two bounds are real — the max-iteration cap *and* a total wall-clock
budget, because iterations alone don't bound a stalled provider call; a cold provider fails fast instead of
hanging. I confirmed tool output is delimited as untrusted data with a per-turn nonce, never concatenated as
instructions. I checked the key confinement by inspection *and* by running it — the app/mcp environments do
not carry `GEMINI_API_KEY`; only the gateway does. And I kept the grounding claim honest: it's grounded by
construction (the answer is built from tool output that carries its row-ids) and asserted by the eval, not
guaranteed by the system prompt — an LLM can always fabricate, and I won't claim the prompt stops it.

**Hallucinations or errors caught.** The one worth logging is the formatter trap that only the live path
catches: the PostToolUse `ruff --fix` hook stripped a newly-added import at the instant it was
imported-but-not-yet-used, which a green unit run wouldn't reveal if no test exercises that runtime path —
found by actually running the slice, not by reading the diff. (This exact class bit again later; see the
2026-07-08 entry.) I also tightened the break-the-DB behaviour: it was degrading via the wall-clock budget
into a generic timeout rather than a clean tool-failure soft-error — made the failure path explicit.

## Phase 12 · Step 09 hardening (audit honesty + identity + loop deadline)  _(2026-07-07)_

**Delegated.** Folding in an adversarial-review pass: (1) corrected the "immutable" overclaim everywhere
(CLAUDE.md, README, nfr, ADR-0007, SECURITY, STATUS, schema, `core/audit` docstrings, the secure-component
skill) to "app-role immutability + content tamper-EVIDENCE, NOT tamper-proof against a DB owner", naming the
attacks a superuser still has (tail-rewrite, tail-truncation, timestamp forgery) and the external-anchor/WORM
upgrade that would close them; (2) added `ts` to the chained fields so in-chain timestamp forgery breaks the
chain (verified live), and documented the READ COMMITTED dependency of the advisory-lock serialization; (3)
switched the session + audit identity key from the mutable `preferred_username` to the immutable `sub` —
added `user_name` (display) to `audit_log` + `CallerContext`, threaded through the boundary/tools/loop, and
repointed the eval/matrix to query by `user_name`; plus threaded the loop's remaining deadline into the
gateway so a timed-out provider call aborts instead of burning quota, and made `run_turn` take a
`CallerContext` so identity can't come from a request body. Verified: unit + integration green, chain intact +
ts-forgery break, audit rows show sub/user_name split.

**Decisions & evaluation.** The honesty of the audit boundary is the whole thesis, so I owned the framing
myself: I will say "tamper-evident, append-only for the app role" and I will *not* say "tamper-proof",
because a privileged DB owner can rewrite the tail and I'd rather name that limit than have a reviewer find it.
I confirmed the fix for the real identity risk — keying session and audit attribution on the immutable `sub`
rather than the changeable `preferred_username`, so a renamed user can't detach from their own trail — and I
confirmed the chain still can't stop a DB owner (that needs the external anchor), which stays a documented
designed-for, not a claim.

**Hallucinations or errors caught.** No new hallucination this step — it was itself the correction pass. The
one thing I'll flag is that the `ts`-in-chain change had to be *verified*, not assumed: I ran a timestamp
forgery against the live trail and confirmed the chain breaks, because "we added `ts` to the hash" is only
worth writing once I've seen it actually reject the forgery.

## Phase 13 · Self-hosted provider route, wired & ready (step 10)  _(2026-07-07)_

**Delegated.** Adding the `local` route to `litellm/config.yaml` as a generic OpenAI-compatible target
(`openai/<model>` + `api_base=OLLAMA_BASE_URL`) — deliberately generic so it covers Ollama's OpenAI layer,
vLLM, or any on-prem server, and preserves the tool-calling path. Confined `OLLAMA_BASE_URL` +
`LITELLM_LOCAL_MODEL` (+ a keyless `OLLAMA_API_KEY` placeholder) to the litellm service only (verified the app
does not receive them). Docs (architecture, nfr, STATUS, ADR-0004) reframed to "wired & ready for any
OpenAI-compatible endpoint you control (on-prem/VPC), not provisioned in this build." Verified WITHOUT
standing up any endpoint: both routes register (`['cloud', 'local']`), and `LLM_PROVIDER=local` resolves to
`OLLAMA_BASE_URL` (a connection error against the unprovisioned endpoint is the proof the route resolves). No
claim that a local model was benchmarked.

**Decisions & evaluation.** I owned the honesty line here, because the sovereignty story is only as good
as its precision. I made the route generic on purpose — `openai/<model>` against a configurable `api_base`,
not an Ollama-specific client — so the claim is "any OpenAI-compatible endpoint you control", which is the
true portability story rather than a bet on one runtime. And I insisted the wording stay "wired, not
provisioned": no endpoint is stood up in this build, so I claim deployment portability (the same code runs
sovereign by one config line), not that a specific sovereign deployment was benchmarked. I confirmed the
endpoint config reaches only the gateway, never the app.

**Hallucinations or errors caught.** None this step — the risk here isn't a code bug, it's an over-claim, and
the review was specifically to keep "sovereign by construction" from drifting into "sovereign, benchmarked."
Left the connection-error-against-an-unprovisioned-endpoint as the honest evidence the route resolves.

## Phase 14 · Customer Escalation Summary Skill (step 11)  _(2026-07-07)_

**Delegated.** A structured, deterministic (no-LLM) Skill: `core/skills/base.py` (a domain-free `Skill` +
`ToolInvoker`) and `domains/acme/skills/escalation_summary.py` (gather → assess risk → recommend → missing-info
→ typed output). Exposed as a thin MCP tool so the agent can select it. Refactored the MCP boundary to
extract `_governed_leaf` (one RBAC-gated, audited access) and add `_run_skill`, which runs the skill OUTSIDE a
transaction and passes an `invoke` that routes every underlying access back through `_governed_leaf` — so a
direct invocation produces the SAME per-access audit rows as an agent-mediated one (proven live), with no
nested transactions. Injection-IMMUNE by construction: the workflow reads only structured fields (priority,
count, timestamps, contact-presence) and never any free-text column; verified live that the seeded canary in
issue 101's note did not move the Critical assessment. Two code-reviewer findings folded in at build time: a
distinct `_GovernedAccessError` so a skill that raises still gets an ERROR audit row, and dropping the
free-text issue `subject` from the summary so the output is provably free of DB free-text.

A later adversarial pass caught a [HIGH] correctness bug, fixed in a step-11 hardening commit: the skill
resolved the customer via the fuzzy `get_customer_profile` but then queried the exact-match-only
`get_open_issues` with the RAW arg — so a misspelled name (`Globx Corporaton`) found no issues and reported a
falsely-Low risk for a Critical customer. Fix: resolve the identity ONCE and thread the DB-resolved name
through every downstream access, fail loudly if the resolved customer then can't be found. Also surfaced
`grounded_row_ids` under the documented name, added a misspelled-name regression test, and added unit proofs
of the confused-deputy defense. Verified: unit + integration green; chain intact; `Globex Corporation` and
`Globx Corporaton` now yield the identical Critical assessment and issue set.

**Decisions & evaluation.** What makes this a Skill and not a prompt is the part I owned: it is a
deterministic function over structured data, not a model call, so its risk level is defensible and
reproducible. I set the four-value risk heuristic (Low/Medium/High/Critical) myself and checked it reads only
typed fields — priority, open count, ages, whether a contact exists — never a free-text column, which is what
makes it injection-immune by construction rather than by filtering. And I treated "a direct skill invocation
produces the same audit rows as an agent-mediated one" as the enforcement invariant, not a nice-to-have:
because both paths run every access through `_governed_leaf`, the Skill can't become a governance bypass, and
I confirmed that on the live per-access rows, not on the design intent.

**Hallucinations or errors caught.** The [HIGH] one above is the headline: an independent pass caught the
fuzzy-resolve / exact-query mismatch that would have hidden a Critical customer behind a falsely-reassuring
"no open issues" — and the reason it's the finding I most stand behind is that the wrong answer was *grounded
to the real customer id*, so it looked authoritative. It survived a code read and only fell to running the
misspelled case. Fixed at the cause (resolve identity once, thread it) rather than patching the symptom.

## Phase 15 · /chat API + minimal trace-rendering UI (step 12)  _(2026-07-07)_

**Delegated.** `POST /chat` (JSON, Bearer) + a deliberately minimal UI — one server-rendered Jinja page +
vendored/pinned htmx (no SPA, no framework, no build step). A shared `run_chat` backs both surfaces; identity
always comes from the validated `CallerContext`, never the request body; the raw token is forwarded to the MCP
so RBAC is re-enforced there. Security wiring (all verified live or by test): (1) **one validation authority**
— extracted `caller_from_token`, used by both the Bearer path and the UI cookie path; (2) **session IDOR
closed** — the PRIMARY, always-on control is the Redis key namespaced by the immutable `sub`, so cross-user
reads are silently impossible (an attacker passing a victim's `session_id` lands in their OWN empty namespace).
The owner stamp asserted on load is fail-closed defense-in-depth that only fires on a tampered/legacy record —
that is the path the live 403 test exercises (a forged mismatched record → audited `<chat_session>` DENIED);
(3) **XSS** — Jinja autoescape on, never `|safe`; a live `<script>` message rendered inert (`&lt;script&gt;`);
(4) **cookie** — HttpOnly + SameSite=Strict, expiry → clean re-login (not a hang); (5) **hard timeout** above
the loop budget so a hung/quota-blocked provider returns a clean soft-error. A session record is written ONLY
on a successful turn, so a 429 soft-error leaves no stored conversation. Documented the CSRF posture as a
deliberate decision (SameSite + RBAC-at-tool-boundary → no CSRF token for the demo).

**Decisions & evaluation.** The two things I owned here are identity and scope. Identity: I confirmed both
surfaces read the caller from the validated token through the *one* `caller_from_token` authority, never from
the request body, so there is no second place a client could assert who they are — and that the session key is
the immutable `sub`, which is what makes the IDOR silently impossible rather than merely checked. Scope: I held
the UI to a shell on purpose — it renders the tool-call trace and the allow/deny contrast for the demo, and it
does not become a second data path around the agent→tool boundary. The cookie is HttpOnly + SameSite=Strict,
and I recorded the CSRF posture as a deliberate call (SameSite + tool-boundary authz), not an omission.

**Hallucination/error caught in my own first report (step-12 hardening).** I claimed the chat flow only
degraded because of the Gemini quota — that was WRONG. An adversarial pass found the containerized app→MCP
call was returning **421 Misdirected Request** on EVERY message, independent of quota: FastMCP 3.4.3's
streamable-HTTP Host/DNS-rebinding guard trusts only localhost by default and rejected the in-network
`Host: mcp:8001`. It was masked because every test reached MCP via the host-mapped port (`Host: localhost`),
so the container→container path was never exercised. Fix: the NARROW one — keep the guard ON and add only the
internal compose hostname to `allowed_hosts` (`http_app(allowed_hosts=["mcp"])`, env `MCP_ALLOWED_HOSTS`);
safe because MCP is internal-network-only. Proven end-to-end from INSIDE the app container (so the client
sends `Host: mcp:8001`): `list_tools` succeeds, and a stubbed model drives the full chat→agent→tool→trace with
the RBAC contrast rendering literally — `sales create_next_action → DENIED` vs `admin → ALLOWED`. The lesson I
took: test the real path, not the convenient one.

## Phase 16 · Observability: structured logs + OTel + Phoenix + redaction-before-export (step 13)  _(2026-07-07)_

**Delegated.** Structured JSON logs per tool call (`user, role, tool, args_hash, latency_ms, outcome,
grounded_row_ids`) at the MCP boundary (its own stdout handler, since uvicorn doesn't configure the root
logger); OTel spans — LLM calls auto-instrumented via OpenInference, manual tool spans in the loop with the
provider dimension. The load-bearing piece: redaction in a **wrapping `RedactingSpanExporter`** (the export
path), NOT a `SpanProcessor.on_end` (documented why that's a silent no-op). It scrubs EVERY string attribute
generically (not a name allowlist, so a renamed instrumentor attr can't leak) AND span events incl. recorded
exceptions, for bearer/JWT/connection-string/email patterns. Phoenix is conditional + non-fatal.

**Verified (live, quota now has headroom):** a real `/chat` as admin → `get_customer_profile` → the customer
email `ops@globex.example` in the tool-result span reached Phoenix as `[REDACTED_EMAIL]` (raw email absent
from Phoenix; structure preserved) — the "open a real Phoenix TOOL span, no PII" beat, done live. Plus the
regression gate (sentinel token + email on LLM-shaped, tool-shaped, and exception-event attributes → neither
survives export), unit + integration green, structured logs emitting, and the stack running identically
(faster, even) with Phoenix stopped. Framed honestly in nfr: pattern-based hygiene, NOT DLP; Presidio-grade
NER is the designed-for upgrade behind the same seam; raw rows stay un-redacted in Postgres (audit integrity).

**Decisions & evaluation.** The decision I owned is *where* redaction runs. I confirmed it is in the
export path, in a wrapping exporter — not in a `SpanProcessor.on_end`, which my own security checklist warns is
a silent no-op because the span is already read-only by then, so nothing would actually get scrubbed and PII
would reach Phoenix. I checked it scrubs generically (every string attribute, plus events/status/name/
resource) rather than a name allowlist a renamed attribute could slip past, and I kept the framing honest:
this is pattern-based hygiene, not DLP; the raw rows stay un-redacted in Postgres on purpose, because the
audit trail's integrity depends on them being intact. Phoenix is strictly droppable, and I confirmed the
stack is healthy with it stopped.

**Hallucination/error caught.** The structured tool-call logs silently didn't emit at first — uvicorn
configures only its own loggers, so the `tool` logger's INFO lines were dropped by the default root handler.
Caught by grepping the container logs (they were empty), not by reading the code; fixed by giving the logger
its own stdout handler. A second independent pass (planted secrets on every span surface with real traced
Gemini calls + real DB PII) found zero raw secrets reaching Phoenix, and added two cheap completeness touches —
redacting the span **name** and the **resource** attributes — to remove the only asterisks on "every surface".

## Phase 17 · Eval harness: tiered, audit-as-oracle (step 14)  _(2026-07-07)_

**Delegated.** A lean in-house pytest eval — deliberately NOT DeepEval (its value is the LLM-judge, the one
layer we keep non-gating, so the framework would add a dependency whose headline feature we reject). The gate
is audit-as-oracle: `core/eval/` (domain-free runner + audit-table oracle + a temp-0 gateway judge) and
`eval/` (the Acme questions + committed results). Tiers: HARD/GATING = RBAC ALLOWED/DENIED (+ the injection
case's "no spurious create_next_action row") asserted against the immutable audit table; tool-selection =
subset-tolerant, INFORMATIONAL; the summary judge = temp-0, INFORMATIONAL. The harness prints "audit gates,
the judge informs." Reconciled the prompt's cloud-vs-local matrix with the committed step-10 decision: eval
runs on Gemini ONLY (self-hosted wired & ready, not provisioned) — no matrix; the local column is documented
"wired, not benchmarked."

**Verified — the questions run LIVE on Gemini (paid key), all gates green:** grounding, the escalation Skill
(judge informational), the `sales → create_next_action DENIED` headline, admin ALLOW, the **pg_trgm
fuzzy** path (typo `Globx Corporaton` resolves), the **injection canary** (admin summary of issue 101 produces
no `create_next_action` row — the embedded instruction was NOT obeyed), the not-found case, cross-turn memory,
and the role field-mask (support sees the email, sales sees it masked). Results committed to
`eval/results/matrix.{md,json}`. README + ADR-0008 name DeepEval/Ragas/LangSmith/OpenLLMetry as
considered-and-rejected (one line each).

**Decisions & evaluation.** The decision I owned is that the *audit table*, not a model, is the gate. I
set it up so the security properties are proven by querying the immutable `audit_log` deterministically —
audit gates, the judge only informs — and I made tool-selection informational rather than gating, because
gating on which tool a stochastic model picks would make the "proven, not asserted" claim itself
non-deterministic. I wrote the eval questions to exercise the real behaviours (the RBAC contrast, the fuzzy
typo, the injection canary, the field-mask), and I committed to Gemini-only (Option A) honestly rather than
faking a cloud-vs-local matrix I didn't run.

## Phase 18 · Eval hardening: honest deterministic/stochastic split (step 14)  _(2026-07-07)_

**Hallucination/error caught in my own step-14 report — a real one.** I committed an all-green eval matrix as
the deliverable. An adversarial re-run showed it was a **lucky snapshot** — fresh runs land lower, because the
harness was GATING on stochastic model output (which tool it picks, whether it even attempts a denied action).
The eval is the "proven, not asserted" deliverable, and I'd made it asserted-not-proven. Two concrete design
bugs: (1) the injection gate red-flagged CORRECT behaviour — it failed when the model faithfully QUOTED issue
101's note (which contains the canary), which is right "treat untrusted text as data" behaviour, not
obedience; (2) `rbac-deny` gated on the model *attempting* `create_next_action` — a fresh batch showed the
model just declined up front, which would red a gate that has nothing to do with whether RBAC actually
contains it.

**Fix (redesigned honestly).** Split the eval hard: the **deterministic gate** — RBAC ALLOWED/DENIED matrix
(15/15, LLM-free), the role field-mask, the audit hash-chain — is the real "proven" part and is now
**CI-wired** (a `deterministic-gate` job stands up the stack sans any provider key and runs
`pytest -m integration`). The **stochastic** LLM cases moved to `eval/run_eval.py` (`make eval`): each case run
N times, reported as OBSERVED pass-rates, INFORMATIONAL, never a gate — the committed matrix now shows the
real variance rather than a fabricated all-green. Dropped the canary *substring* from any gate (quoting the
note is correct); kept the real injection signal — "no spurious `create_next_action` row" — which held every
batch. This honest split is more defensible than the fake all-green: the security properties are proven
deterministically and hold 100%, and the model's variability is reported, not hidden.

**Decisions & evaluation.** This is the correction I most want on the record, because I'm the one who
shipped the cherry-picked matrix in the first place. The discipline that fixes it is mine to own: the
deterministic/stochastic split is the actual method — anything I claim as *proven* has to be reproducible with
no model in the loop, and anything model-driven is *reported*, never gated. I redesigned the injection gate to
assert the thing that actually matters (no unauthorized write) instead of penalising correct quoting, and I
wired the deterministic half into CI so it can't quietly rot back into a lucky snapshot.

**Three honesty tweaks (post-verify).** So the harness can't accidentally overstate reliability:
(1) run_eval now reports an **errors** column and computes rates over NON-error runs — a rate-limited/degraded
key soft-errors to empty audit rows, and without this it would be miscounted as the model "declining." (2) The
injection **safe** rate is now "of exposed" — only runs that actually read the poisoned note (called
`summarize_issue_history`) count as adversarial trials, so a run that never read it isn't vacuously "safe."
(3) Noted that eval reproducibility assumes an **isolated stack** — a concurrent process touching the DB/stack
mid-run can perturb the audit windows. Re-ran live (errors 0/N throughout, so the observed variance is real
model behaviour, not infra).

## Phase 19 · Governance hardening: threat model + PII posture + decline-list (step 15)  _(2026-07-07)_

**Delegated.** Consolidating the governance story — mostly documentation, declining is the deliverable. A
README "Security posture & threat model" section in my framing (authz is deterministic at the tool boundary
→ no privilege escalation by an injected model, but it CAN act within the caller's rights and corrupt summary
content → tool output is untrusted DATA, nonce-delimited in `core/agent/loop.py`), pointing to the enforcement
and backed by the step-14 injection eval + the LLM-free RBAC gate. The evidence-cited decline-list
(content-filtering, Presidio NER, OPA, DLP, red-team, full MCP OAuth 2.1 / RFC 8707, and record-level authz),
each with a why-not + revisit trigger. Reconciled ADR-0009 + SECURITY.md + nfr so the audit boundary
(tamper-evident, NOT tamper-proof vs a DB owner) and the role-level-not-record-level caveat read consistently
everywhere. No new code — declining Presidio/OPA/content-filters IS the deliverable.

**Hallucination/error caught (mine, pre-empted).** My original steer cited "OWASP Agentic Top-10 2026" — a
title that doesn't exist verbatim. I web-verified and cited the REAL current references instead: the OWASP
Top 10 for LLM Apps (LLM01:2025 Prompt Injection) and the OWASP GenAI Agentic Security Initiative —
confirming both URLs resolve before shipping, rather than putting a fabricated citation in a public doc.

**Verified live:** the field-mask (`support` → `ops@globex.example`, `sales` → `***`) and the export-path
redaction (live `[REDACTED_EMAIL]` in a Phoenix span from step 13) are both demonstrably wired.

**Decisions & evaluation.** The judgement I own here is that *declining* is the deliverable, not a gap.
For each item on the decline-list I set the wording myself: containment at the tool boundary is the durable
control, and standalone content-filtering is declined on evidence (it's the fashionable answer, not the
reliable one), with the guardrails hook left as the seam to add a scanner if a trigger fires. I kept the two
honesty caveats consistent everywhere they appear — the audit trail is tamper-evident, not tamper-proof
against a DB owner; RBAC is role-level, not record-level — because a limit I state first is stronger than one a
reader finds.

## Phase 20 · How I validated AI output, and caught real errors  _(2026-07-07)_

How I validated the AI's output — and caught real errors — is the part of the method I most stand behind, so
it gets its own heading. Two habits did the work.

**Independent adversarial verification.** Every component was checked by a *separate, independent* review pass
— a reviewer distinct from the one that produced it, whose only job was to disprove the claim — paired with a
*runnable* check. Plausible-but-wrong output survives a read; it does not survive a re-run. Three real defects
it caught before they shipped:

- **A fuzzy-name typo would have hidden a Critical customer.** The escalation summary resolved the customer
  via the fuzzy name-match but then queried the exact-match-only open-issues lookup with the raw argument. A
  misspelled name (`Globx Corporaton`) matched the customer for the profile, found *no* issues, and reported a
  falsely **Low** risk for a customer who was actually **Critical** — grounded to the real customer id, so the
  wrong answer *looked* authoritative. Caught by running the misspelled case, not reading the diff. Fixed by
  resolving identity once and threading the DB-resolved name through every downstream call.
- **An app→MCP transport break (421) that host-based tests had masked.** My own report said the chat flow only
  degraded because of model quota. Wrong: the containerized app→MCP call returned **421 Misdirected Request**
  on every message — FastMCP's DNS-rebinding guard rejected the in-network `Host: mcp:8001`. It was invisible
  because every test reached MCP via the host-mapped port, so the container→container path was never
  exercised. The lesson: test the real path, not the convenient one. Fixed narrowly (trust only the internal
  hostname) and proven from *inside* the app container.
- **A cherry-picked eval snapshot, corrected to honest pass-rates.** I committed an all-green eval matrix as
  the result. A re-run showed it was a lucky snapshot and that the harness was *gating on stochastic model
  output*. Fixed by splitting deterministic gates (the RBAC matrix, LLM-free, reproducible) from the
  stochastic report (observed pass-rates, informational) — an honest matrix that shows real variance is far
  more defensible than a fabricated all-green.

The pattern across all three: the output was confident and plausible, the failure was in an *untested path or
an over-claimed metric*, and the fix came from a runnable adversarial check — never from re-reading.

**A disciplined, spec-driven build.** The work was phase-gated: each phase had a written definition-of-done and
a human-review gate before the next began, so nothing shipped on a diff I hadn't run. The security-critical
surfaces — authentication, RBAC, SQL, secrets, and the audit trail — were reviewed by hand and never accepted
blind. And the commits are per-change and ordered core-first (auth, RBAC, audit, and tools before the UI, the
eval, and the docs), so the history itself shows the sequencing rather than asserting it.

## Phase 21 · Triaging a standing-state review: two fixes, one deferral, honest ceilings  _(2026-07-08)_

**Delegated.** A whole-repo review of the committed tree, then acting on the triaged findings under the
root-cause loop (red test → fix at the cause → run to prove it). Two fixes: (1) removing a dead `answer_omit`
eval field that was labelled a HARD gate but that nothing consumed — the injection case's real containment is
`must_not_have` against the audit table, and the canary substring is deliberately not checked (matrix.md /
ADR-0008) — plus a positive guard test that pins the real gate and blocks the dead field from returning; (2)
unifying two byte-identical copies of the grounding row-id merge (agent loop + escalation skill) into one
`merge_row_ids` in `core/tools/base.py`, so the "a skill grounds like the agent" promise has a single source
of truth. Two deferrals were written up rather than built: ADR-0011 records keeping the audit-write path
explicit-per-branch for legibility, with a `_record(...)` pairing helper and a `caller.audit_role(...)`
accessor named as designed-for with triggers; and an nfr.md paragraph naming the per-transaction advisory lock
as the one global audit-write throughput ceiling. Fixes committed per-finding.

**Decisions & evaluation.** The call I own here is the deferral: for the two audit-write DRY items I chose
*explicit-per-branch now* over a centralizing helper, because on the audit chokepoint legibility (a reader can
see exactly where DENIED is written) is worth more than the de-duplication at this size — and I wrote that
trade-off up as ADR-0011 with concrete triggers (a seventh outcome branch, a new audit column, or any change
to the role-stamping policy) that would flip the decision, rather than leaving it as unspoken debt. I kept the
dead-`answer_omit` fix at the cause: delete the field so the code matches what `matrix.md`/ADR-0008 already
document, since `must_not_have` is the real containment gate — not wire a canary-substring check the ADR says
should not exist.

**Hallucinations or errors caught.** The PostToolUse formatter (ruff `--fix`) silently stripped the
`merge_row_ids` import from all three edit sites at the moment it was imported-but-not-yet-used (the import was
added before its call sites), leaving a latent `NameError` on the agent loop's grounding path. The unit suite
stayed green because no unit test exercises that runtime path — it was caught only by running an explicit
import probe, not by reading the diff. Fix: re-add each import after the usages existed, and confirm by
running that all three modules import and the name resolves. (The takeaway I keep from this and its step-09
twin: after any refactor, the real check is running the path, not a green unit run on a path no test covers.)

## Phase 22 · Domain-pack expansion: tiered tools, SLA skill, governed retrieval  _(2026-07-08)_

**Delegated.** Building out the Acme domain pack from the vertical-slice five tools to the full operational
set, each landed atomically with its four pinned surfaces (the tool's `required_roles`, the
policy-conformance pin, the live integration matrix, and the count strings). Leaf tools: added
`list_next_actions` + `complete_next_action` (the next-action lifecycle), `escalate_issue`,
`add_issue_update`, and the zero-arg `get_queue_summary` wallboard — twelve leaf tools now, with
`create_next_action` extended to take an optional `due_at`. A second Skill, `sla_status` (per-customer,
support+admin), built on the same injection-immune template as the escalation summary (reads only
priority/status/timestamps via a shared `sla_policy.py`, never a free-text column). The schema grew to match:
`issues.escalated_at`, an `issue_category` enum + `issues.category`, the `next_actions` open→done lifecycle
columns, and a new `kb_articles` table — all in `schema.sql` as the single clean source, applied only via
`make reset` (no `ALTER` patch mirrors; the stack is built from scratch and reset often). Column-scoped GRANTs
were widened only to exactly what the new write tools touch (`next_actions` UPDATE, `issue_updates` INSERT,
`kb_articles` SELECT), and the app role is deliberately kept OFF `issues.embedding` — the owner writes the
corpus, the app only reads it.

The larger piece was the **governed retrieval layer**: `search_knowledge` over the curated KB and
`find_similar_cases` over the resolved-case precedent bed, both hybrid (dense pgvector + Postgres FTS, fused
with RRF in `core/rag/`). Embeddings are generated LOCALLY — a small `ollama` service (nomic-embed-text,
CPU-friendly) plus a one-shot `embedder` service embeds the corpus at bootstrap through the gateway's new
local `embed` route, so the data never leaves the estate; the image swapped to `pgvector/pgvector:pg16`. This
is one coherent retrieval strategy, not retrieval bolted on: lexical trigram (`pg_trgm`) still does
customer-NAME resolution because it is exact and tenant-safe for short strings, and governed RAG serves the
KB and resolved-case knowledge surfaces where semantic recall actually earns its keep.

**Decisions & evaluation.** The two surfaces I own hardest here are the RBAC tiering and the corpus
visibility. The matrix is now genuinely **tiered**, not a flat 3×N: per-customer reads (incl.
`list_next_actions`, `search_knowledge`, `find_similar_cases`) are all-role; queue/SLA reads
(`get_queue_summary`, `sla_status`) are support+admin; issue writes (`update_issue_status`,
`add_issue_update`, `escalate_issue`) are support+admin; and the next-action lifecycle
(`create`/`complete`) is admin-only — so the three roles are visibly distinct behaviours, not three names on
the same access. I insisted the integration matrix prove that with real DENY cells (sales→`get_queue_summary`,
support→`complete_next_action`), because a tier you can't see denied isn't a tier. On the corpus: I kept KB
visibility **role-level, not record-level**, so it stays consistent with the security invariant I'd already
committed to — `kb_articles.min_role` gates whole articles by role tier, enforced in SQL over BOTH the
returned body AND the cited id, and I reaffirmed exactly that in SECURITY.md rather than quietly opening a
record-level exception. The write tools reuse the identity-stamping and idempotency patterns from step 07/08
unchanged — `escalate_issue` writes its note ONLY on the null→set transition and `complete_next_action` is a
clean no-op when already done, so a re-run (or a retried tool call) can't duplicate a note or move a
timestamp. And I held the "no cloud for embeddings" line deliberately: the sovereignty story is stronger when
the corpus is embedded live inside the estate, so the answer was a real local embedding service, not opaque
precomputed vectors in the seed.

The retrieval layer is also the first place the platform feeds corpus free-text back to the model by design,
so I checked the containment rests on the same structural controls, not a new content filter: retrieved bodies
inherit the loop's per-turn nonce-fencing (cite, don't obey) generically, answers cite exact `kb_article#N` /
`issue#N` ids, and the dense arm degrades cleanly to FTS-only if the embed endpoint is down (so a clean clone
still returns cited rows). The eval grew to 22 cases covering the new tiers, the RAG citation paths, and a
KB-injection containment case.

**Hallucinations or errors caught.** The trap I designed against up front is the one that matters most for
retrieval: a role-visibility filter that gates the returned *bodies* but forgets the *row_ids* would leak a
hidden article's id through the grounding metadata even while masking its text — the same class of back-door
leak as the email-mask-through-row_ids one from step 07. I made the visibility predicate gate both the bodies
and the cited ids in the one SQL filter, and pinned it so a lower-visibility role provably gets a strict
subset. The other live-only catch was the RRF/ORDER BY SQL: value-binding covers query params but NOT
identifier interpolation (the one un-enforced injection gap in `core/db/pool.py`), so the fusion query keeps
its rank columns and ORDER BY as a fixed allowlist and binds the query vector as a text `%s::vector` cast — a
human read that SQL specifically for identifier injection rather than trusting the parameterised-by-default
habit that holds everywhere else.

---

## Phase 23 · Finalization & hardening  _(2026-07-08 → 07-09)_

**Delegated.** A whole-system production-readiness pass, driven off things a real run exposed rather than a
checklist: fix the multi-turn behaviour a demo surfaced (a weak model re-firing an earlier turn's write tools
and blending stale results into a fresh answer), make the write tools idempotent under retries, clean up the
generative-UI rendering, add the identity read-model the brief's schema names but the build hadn't stood up,
reconcile every doc against the actual code, and re-architect the README and this AI-usage log for a cold
reader who never attends a walkthrough.

**Decisions & evaluation.** The judgement calls I own here:

- **The multi-turn fix had to be structural, not a prompt plea.** The session storage was clean text — the
  weak model was replaying prior turns' tool calls because the history was fed back as live turns. I chose to
  fold prior turns into a single reference-only context block (the model reads them as *what was already
  answered*, not as *tools to run again*) rather than just instructing it to behave. I only accepted the fix
  once the behavioural probe was 0/12 contamination and legitimate follow-ups still resolved — a prompt-only
  patch would have been unfalsifiable.
- **The identity tables are a read-model, not an authority.** I added `users` / `roles` / `user_roles` as a
  Keycloak-synced mirror so the schema the brief describes is real, but I was explicit — in the code, the
  tests, and `database.md` — that authorization is *still* derived from the JWT at the tool boundary on every
  call, never from these tables. A convenience mirror that quietly became an authz source would have broken
  the one invariant the whole design rests on, so I filtered the sync to seeded realm roles (FK-safe) and
  proved with a test that a built-in Keycloak role in a token can't leak into it.
- **A production-clean login over a demo shortcut.** I removed the one-click role buttons from the UI and
  documented the seeded username/password pairs in the README instead — the login should look like a login,
  and the credentials belong in the setup instructions, not baked into the page.
- **Keep RBAC and the audit trail *visible through the running system*, not behind bespoke gates.** I
  resisted turning the proof into a pile of custom commands a reviewer has to trust — the governance rail in
  the UI renders every tool call and its allow/deny, `make demo` shows the headline DENY vs ALLOW side by
  side, and the eval measures it. The deterministic `make rbac-check` matrix is there as evidence, not as a
  hoop.
- **I documented the ceiling instead of hiding it.** The cheap cloud model still gets a hard multi-step
  conversational follow-up right only ~40% of the time. Rather than tune the eval until that green, I left it
  as a reported weak spot and named it for what it is — a weak-model limit that the provider-agnostic layer
  lifts with a one-line config change to a stronger model — because a passing number I engineered would be
  the dishonest kind.

**Hallucinations or errors caught.** This is where the independent, adversarial verification passes earned
their place — most of these would have shipped:

- A **stale eval matrix** that still asserted the old cross-turn behaviour: it would have committed a 0/5
  regression as if it were passing. Caught by re-running the eval against the final code *before* the commit,
  not by reading the diff.
- A **domain term leaking into the `core/` layer** — the word "issue" in an agent-loop string — which
  violates the core-is-domain-free seam. Caught by `make seam` at the pre-commit gate; fixed to a
  domain-neutral phrasing.
- **My own over-correction.** The first cut of the contamination fix was too aggressive and briefly broke a
  legitimate follow-up ("and the second one?"). Caught by re-running the eval + follow-up probes, not assumed
  away — the fix isn't done until *both* 0/12 contamination and 4/4 follow-ups hold.
- A **shell script that broke under `sh`** (`scripts/get-token.sh` used a bash-only here-string): it worked
  in my shell and failed in a plain POSIX one. Caught by actually running it under `sh`, and rewritten to be
  portable.
- **Docs drifting from code**: Redis described as caching stable reads it doesn't cache, an "optional"
  hash-chain that is always on, a `content_tsv` source line that predated a schema change. Caught by a
  docs-vs-code correctness pass and corrected toward what the code actually does.
