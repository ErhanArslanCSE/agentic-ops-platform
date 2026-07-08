# Non-functional targets

The quality attributes this platform is held to, and — as honestly — the ones it is *designed for but does
not build* at this stage. This is a living document: each target names what it means, how it is met or
measured, and its boundary (what it does *not* promise). Where something isn't built yet, it says so.

For the decisions behind these targets, see [`adr/`](adr/); for how the pieces fit, see
[`architecture.md`](architecture.md).

**Repo state.** These components are built and run end-to-end; each target below states how it is met and its
boundary. Where something is deliberately *designed-for but not built*, it says so explicitly (see *Production
concerns*) — that is the only "not built here" in this document.

---

## Security

**Target.** Authorization is a deterministic, server-side check at the tool boundary — never decided by the
agent or by a prompt. The MCP server re-validates the Keycloak JWT itself (RS256 pinned, `exp`/`iss`/`aud`
checked), derives roles from the token, and enforces the role check before the tool body runs. SQL is
parameterised only. Secrets live in a gitignored `.env` and are kept out of logs and traces.

**How it's checked.** A prompt-only bypass attempt must fail; the RBAC matrix (including the middle-role
denials) is exercised by the eval against the audit table (the LLM-free deterministic gate). See [ADR-0003](adr/0003-rbac-enforcement-point.md),
[ADR-0006](adr/0006-secrets-approach.md).

**Boundary.** RBAC contains *privilege* escalation. It does not by itself guarantee the *integrity* of a
summary built from injected free-text in the data — a model acting within the caller's own permissions can
still be steered by malicious tool content. That exposure is acknowledged, not claimed away.

**UI and session security (the `/chat` API + the minimal UI).** Identity/roles always come from the validated
token (`get_caller` / the cookie), never a request body. Both surfaces validate through the SAME authority
(`caller_from_token` → the RS256-pinned validator). The UI token is an **HttpOnly, SameSite=Strict** cookie —
HttpOnly so XSS cannot read it, SameSite=Strict so cross-site POSTs don't carry it; an expired cookie drops to
a clean re-login, never a hang. The `Secure` flag is env-gated (`COOKIE_SECURE`, default off for the local
http demo); trigger to set `COOKIE_SECURE=true`: any deployment served over TLS (i.e. every real one). Model output *and* tool/DB content are rendered with Jinja **autoescape on**
(never `|safe`), so an injected `<script>` is inert text. The **session IDOR** is closed primarily by keying
Redis on the immutable `sub`: an attacker passing a victim's `session_id` reaches only their own namespace, so
cross-user reads are *silently* impossible (no error is raised — organic probing just sees an empty session).
An owner stamp asserted on load is fail-closed defense-in-depth that fires only on a tampered or legacy record
(→ 403, audited). A conversation is stored only on a successful turn, so a degraded (429) turn leaves nothing.

**CSRF posture — a deliberate decision, not an omission.** No separate CSRF token is used for this demo, and
that is defensible: (1) `SameSite=Strict` already blocks the cross-site POST that CSRF needs; (2) every
state-changing action still goes agent → MCP → **deterministic RBAC at the tool boundary**, so even a
hypothetical forged request is authorization-gated and cannot escalate — the worst case is an action the
caller was *already* entitled to. Trigger to add a CSRF token (double-submit / synchroniser): a real
multi-user deployment, or relaxing the cookie's SameSite for a cross-site embedding.

## Auditability

**Target.** One append-only, INSERT-only audit row per tool call — including denied attempts
(`outcome=DENIED`). App-role immutability is a database-privilege guarantee (app role INSERT-only; UPDATE/DELETE
revoked), not an app convention. The trail doubles as the eval oracle.

**How it's checked.** The eval asserts the expected audit rows exist — an allowed call's row, and a
denied attempt's `DENIED` row — rather than trusting the model's account. See [ADR-0007](adr/0007-audit-trail.md).

**Boundary — precise, not "immutable/tamper-proof".** Two layers, both built. (1) **Immutable-after-write for
the app role** — once written, the app role cannot UPDATE/DELETE/TRUNCATE a row (`make audit-immutable`).
(2) **Content tamper-evidence** — a `prev_hash` + chained-`ts` hash-chain makes editing any single row
evident, since hiding it forces a full-tail rewrite (`make verify-audit-chain`). A **privileged DB
owner/superuser defeats both**: it can rewrite the whole tail, silently TRUNCATE/DELETE trailing rows
(nothing anchors the chain length), or forge timestamps on a rewrite. Also not guaranteed: write-time content
*authenticity* (the app supplies the fields). Closing the owner attacks needs a **signed external chain-head
anchor / WORM export the DB owner doesn't control** — designed-for, not built. Also not a real-time alerter.

## Observability

**Target.** The required observability — per-tool-call structured JSON logs (`user, role, tool, args_hash,
latency_ms, outcome, grounded_row_ids`), plus OTel spans on each tool call and each LLM call (provider,
latency, outcome) — stands on its own. Arize Phoenix is a **bonus** single-pane, cross-provider trace view,
strictly droppable: tracing init is conditional and non-fatal, spans are batched off the request path, and
stopping Phoenix leaves logs + latency + the audit trail intact (verified live).

**Redaction — in the export path, hygiene not DLP.** The auto-instrumentors capture raw prompts, completions,
tool arguments AND tool results at the SDK layer, so redaction runs in a **wrapping `SpanExporter`** — the last
hop before OTLP send — NOT a `SpanProcessor.on_end` (which gets a read-only, already-ended span, so mutation is
a silent no-op). It scrubs *every* string span attribute AND span events (incl. recorded exceptions'
`message`/`stacktrace`) for secret/PII **patterns** — bearer tokens, JWTs, connection strings, emails.
Verified live (a real customer email in a tool-result span reaches Phoenix as `[REDACTED_EMAIL]`) and by a
regression gate (sentinel token + email on LLM-shaped, tool-shaped, and exception-event attributes → neither
survives export).

**Boundary — stated honestly.** This is pattern-based **hygiene, not DLP**: it catches known secret/PII shapes
by regex and can miss a novel format or an unusual PII shape. Presidio-grade NER is the designed-for upgrade
(see *Production concerns*). And redaction is for **logs/traces only** — raw rows stay **un-redacted in
Postgres deliberately** (audit integrity: the audit trail and the eval oracle need the real values).

## Data residency

**Target.** The deployment can meet a data-residency constraint by configuration alone: the `LLM_PROVIDER`
flag routes model calls to a cloud provider or a self-hosted one with no code change. Partial data
minimisation: tools return projected column sets (not `SELECT *`) with sensitive fields role-masked, so a
bounded projection — not raw tables — reaches the model. Dynamic per-call field-minimization is designed-for,
not built (see *Production concerns*).

**Boundary — stated precisely, not overclaimed.** In cloud mode, data goes to Google (Gemini, a US model
vendor) and is **not** sovereign. In self-hosted mode, the LLM is any OpenAI-compatible endpoint the operator
controls (on-prem, their own server, or their VPC) — genuinely sovereign, no third-party GPU. This build
wires and exercises the cloud (Gemini) route live for **chat**; the self-hosted *chat* route is the same code
path pointed at a controlled endpoint via `OLLAMA_BASE_URL` — WIRED & READY (the route registers and resolves),
but not provisioned here. The **embedding** leg, by contrast, IS provisioned and exercised live: a self-hosted
`nomic-embed-text` service runs in-stack and the governed RAG corpus is embedded locally at bootstrap, so that
model surface is genuinely sovereign in this build (the embeddings never leave the estate). The claim is
deployment **portability** — the same code runs sovereign with one config line — plus a live self-hosted
embedding path, not that a specific sovereign *chat* deployment is demonstrated here. See
[ADR-0004](adr/0004-provider-layer-gateway.md).

**Provider operational caveats (cloud route).** The cloud model is pinned to
`gemini-2.5-flash-lite` — it does correct function-calling and, unlike `gemini-2.5-flash` /
`2.0-flash`, is not quota-blocked on this project's key. Two transient conditions are expected
and handled: (1) **429 quota** under heavy use (e.g. a full eval run) and (2) occasional **503
"high demand"**. The agent loop's bounded backoff-retry absorbs brief instances; on persistent
exhaustion it returns a clean soft-error (no hang, no fabrication) rather than failing hard.
The self-hosted route (wired, not provisioned) is the quota-free alternative for eval reruns once an
endpoint is stood up.

## Grounding

**Target.** The agent's only knowledge source is tool output. Answers cite the row-ids they were built from,
and a not-found result is stated, not invented.

**Boundary — grounded by construction, not a guarantee.** An LLM can always fabricate, so this is a design
constraint plus a check, not a promise: the agent is given no knowledge source other than the tools, and the
eval *reports a faithfulness rate* — whether an answer actually cites its grounded row-ids, and whether a
not-found answer invents none — rather than trusting the model to be honest.
Calling it a "guarantee" to anyone would be an overclaim; "grounded by construction, verified by the eval" is
the defensible statement.

**Retrieval stays under the same discipline.** Two knowledge surfaces are served by **governed semantic
retrieval** — `search_knowledge` over the `kb_articles` corpus and `find_similar_cases` over resolved-case
precedent — and neither loosens grounding. Both use hybrid dense (pgvector) + lexical (Postgres FTS) retrieval
fused with RRF, and each stays governed the same way every other tool is: results are **cited exact rows**
(`kb_article#N` / `issue#N`, never fuzzy chunks), **RBAC-filtered** (the KB `min_role` visibility filter gates
both the returned bodies and the cited ids, so a hidden article leaks through neither), and **injection-fenced**
(retrieved bodies are nonce-fenced by the loop — cite, don't obey). Embeddings are generated **locally** (a
self-hosted `nomic-embed-text` service in-stack), so the corpus never leaves the estate; if the embed endpoint
is unreachable, retrieval degrades cleanly to the lexical arm and still cites rows. Customer-**name** resolution
deliberately stays **lexical trigram** (`pg_trgm`), not embeddings — an exact/tenant-safe class where a wrong
match must never resolve to another tenant. This is the coherent retrieval strategy of
[ADR-0002](adr/0002-retrieval-strategy.md).

## Latency

**Target.** Interactive chat latency, kept bounded by construction. Two limits bound a turn: a per-call
timeout on each model/tool call, so a slow or stalled provider fails fast rather than hanging, and a total
wall-clock budget on the turn. The agent loop's hard maximum-iteration cap bounds the *number* of iterations,
not time — the timeout and the budget are what bound time. End-to-end time is dominated by the model calls;
the self-hosted model is honestly slower than the cloud one, which is part of the cloud-vs-local trade-off,
not a defect to hide.

**How it's measured.** Per-call latency is recorded on the audit row (`latency_ms`) and on the OpenTelemetry
tool spans; the eval matrix carries the average per case.

**Boundary.** There is no hard latency SLO or error budget (see *Production concerns* below).

## Cost

**Target.** Per-call token and cost are captured at the LiteLLM gateway, the same way for every provider, and
surfaced in observability rather than re-derived. The eval matrix carries per-case latency; a cloud-vs-local
cost comparison would fill the local column once a self-hosted endpoint is provisioned (deliberately not here).

**Boundary.** Per-token cost is meaningful for the cloud provider; the self-hosted leg's real cost is
GPU-time, not per-token, so the two are compared honestly, not as like-for-like.

---

## Production concerns — designed for, not built

Named honestly so the gap is a documented decision, not a silent omission. Each carries the condition that
would trigger building it.

- **SLOs and error budgets.** No formal latency/availability SLO is defined. Trigger: a real service
  commitment to users, where "interactive enough" has to become a number with an error budget.
- **Monitoring and alerting.** Traces and structured logs exist; there is no alerting on them (no on-call, no
  dashboards-with-thresholds). Trigger: an environment where a failure must page someone rather than be found
  by reading a trace.
- **NER-grade trace redaction.** Export-path redaction is pattern-based hygiene (bearer/JWT/connection-string/
  email regexes), not semantic DLP; a novel secret format or unusual PII shape can slip through. Trigger:
  sensitive data whose shapes aren't reliably regex-matchable — swap in a Presidio-grade NER scrubber behind
  the same wrapping-exporter seam.
- **Record/row-level (tenant) authorization.** RBAC is role-level: it gates which *tools* a caller may use,
  not which *records* within a tool's scope (a `sales_user` can read any customer, not only assigned
  accounts). Trigger: multi-tenant data or a need-to-know requirement — add a per-row owner/tenant predicate
  to the tool queries. See [ADR-0009](adr/0009-security-posture-containment.md).
- **Dynamic per-call field-minimization to the external model.** Today tools return a fixed projected column
  set (not `SELECT *`) and role-mask sensitive fields, but the whole projection goes into the LLM context —
  there's no per-call "send only the fields THIS step needs." Trigger: a stricter data-residency/PII posture
  toward the cloud vendor — project the tool result to the minimal field set before the gateway call.
- **A secret manager.** Secrets are a gitignored `.env` plus commit-time scanning; there is no managed secret
  store with rotation. Trigger: any deployment beyond a single operator, where shared access and rotation
  make a flat file insufficient. See [ADR-0006](adr/0006-secrets-approach.md).
- **High availability, horizontal scaling, backup/DR.** The stack is a single-command local bring-up, not a
  resilient topology. Trigger: production traffic and a durability commitment for the Postgres system of
  record and its audit trail.
- **Audit-write throughput.** Each audit write takes a per-transaction Postgres advisory lock on a fixed key
  (`core/audit/writer.py`) so the read-last-row-then-INSERT that builds the `prev_hash` chain is atomic and the
  hash-chain cannot fork under concurrency. This is correct and necessary at demo scale, and it is the one
  genuine *global* concurrency ceiling: all audit writes serialize on that single lock regardless of how many
  app replicas run, so audit-write throughput does not scale horizontally. It bounds only the audit INSERT, not
  reads or tool execution. Trigger to revisit: real write load where that serialization becomes the
  bottleneck — at which point the fork-safety currently held by the lock would move to a per-writer chaining
  scheme (or a monotonic sequence with periodic anchoring), and the signed external chain-head anchor
  ([ADR-0007](adr/0007-audit-trail.md)) is the related lever for keeping audit integrity intact as that scheme
  changes. Not a defect — a designed-for ceiling and the first audit-path thing to revisit under load.

---

Related: [`architecture.md`](architecture.md), [`adr/`](adr/), `../RULES.md`, `../CLAUDE.md`.
