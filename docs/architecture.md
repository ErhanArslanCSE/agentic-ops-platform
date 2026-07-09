# Architecture

This describes the stack as built: it comes up with a single `docker compose up`, and every component below
is in the tree and exercised by the tests. Per-decision rationale and the rejected alternatives live in
[`adr/`](adr/); the end-to-end request path (happy and deny) is in [`data-flow.md`](data-flow.md); the schema
is in [`database.md`](database.md).

---

## 1. What this is

A provider-agnostic agentic platform for regulated enterprises, first instantiated for a single client,
Acme Operations. Internal staff (sales, support, ops) ask operational questions across customer, issue,
and knowledge-base data; the assistant answers by selecting and calling typed tools, and every call is
authorized server-side and written to an append-only, tamper-evident audit trail.

Two design intents shape everything here:
- The domain is a **swappable pack**, not welded into the core. Schema, seed data, tool bindings, roles, and
  prompts for Acme live under `domains/acme/`; the reusable machinery lives under `core/`.
- The LLM provider is a **swappable backend** behind one gateway endpoint, so the same stack runs against a
  cloud model or a self-hosted one without touching application code.

---

## 2. Services

Everything comes up with a single `docker compose up` — each service one container with a healthcheck,
startup ordered so dependents wait for their dependencies to be healthy.

| Service | Role |
|---|---|
| **App (FastAPI)** | HTTP surface, session handling, the agent orchestration loop, and the server-rendered UI. |
| **MCP server (FastMCP)** | The domain tools, in their own container. This is the RBAC enforcement point (see §4). |
| **PostgreSQL (pgvector)** | Durable system of record: all relational domain data, the audit trail, and the governed RAG corpus (`kb_articles` + resolved-case embeddings). The image is `pgvector/pgvector:pg16` so semantic retrieval needs no separate vector store. |
| **Redis** | Ephemeral speed layer: conversation/session state only (no tool-read cache at this scale). Never an authorization decision. |
| **Keycloak** | Real authentication. Realm imported from config with three roles and test users. |
| **LiteLLM gateway** | One endpoint the app talks to; routes chat to the configured provider and exposes a local `embed` route for the RAG corpus. Captures per-call token and cost. |
| **Ollama (embedding)** | In-stack, CPU-friendly `nomic-embed-text` model. Embeds the governed RAG corpus **locally** so the data never leaves the estate — the sovereignty story, live. Distinct from the chat LLM, which is a network hop. |
| **Embedder (one-shot)** | Bootstrap job: on `docker compose up` / `make reset` it embeds the corpus once (via the gateway's local `embed` route) and exits 0; app and MCP wait for it so retrieval has vectors on a plain start. Re-runnable with `make embed`. |
| **Arize Phoenix** | Trace viewer for the OpenTelemetry spans emitted by the agent and tool calls. |
| **Self-hosted LLM (remote)** | An OpenAI-compatible **chat** endpoint (Ollama/vLLM) the operator controls. Not part of the local compose set — reached over the network when `LLM_PROVIDER` selects it. (The embedding model above *is* in-stack; the chat leg is the remote one.) |

The self-hosted model is deliberately *not* a local compose service: there's no local GPU, so the
self-hosted leg is a remote OpenAI-compatible endpoint the operator controls (on-prem / own server / VPC).
What has to be portable is the topology, not the box's location — the same configuration points at a
controlled endpoint with no code change. See §6 on data residency.

---

## 3. Data flow (happy path)

A user question flows through the system like this:

1. **Authenticate.** The user obtains a Keycloak token via the direct-access (password) grant — a trivial
   form / token-paste box plus a helper script, not a full OIDC redirect. The token is a real RS256-signed
   JWT carrying the caller's roles.
2. **Ask.** The browser posts the question (with the bearer token) to the FastAPI app. Session/conversation
   state is read from Redis.
3. **Reason.** The app runs the agent loop: it sends the conversation and the available tool specs to the
   LLM through the LiteLLM gateway and gets back either a tool call or a final answer. The loop is
   hand-rolled — a bounded while-loop with a max-iteration cap — not a framework.
4. **Call a tool.** When the model asks for a tool, the app calls the MCP server, **forwarding the token,
   not the role.** The MCP server re-validates the JWT itself, derives the caller's roles from it, and
   enforces RBAC in the tool handler before any data access (see §4). Allowed calls run parameterised SQL
   against Postgres; denied calls return an authorization error the agent surfaces.
5. **Audit.** Every tool call — allowed or denied — writes exactly one INSERT-only row to the audit trail:
   caller, role, tool, a hash of the arguments, the grounded row-ids, the outcome (including `DENIED`),
   latency, and timestamp. App-role immutability is enforced at the database, not by convention: the application DB
   role is granted INSERT only, with UPDATE and DELETE revoked on the audit table, so the guarantee survives
   an application bug or compromise. A `prev_hash` chain, written on every row, makes tampering evident.
6. **Answer.** The model composes a final answer grounded in the tool output, citing the row-ids it was
   built from. The answer and updated session state go back through the app to the UI.
7. **Observe.** Throughout, the agent and tool calls emit OpenTelemetry spans. Redaction runs in the export
   path before spans reach Phoenix (see §5).

**Retrieval (RAG) tools.** Two tools add a hybrid retrieval step *inside* the tool call: `search_knowledge`
(the curated knowledge base) and `find_similar_cases` (resolved-case precedent). The MCP server embeds the
query locally — through the gateway's `embed` route to the in-stack Ollama model — runs a pgvector cosine
(dense) arm and a Postgres full-text (lexical) arm, and fuses them with reciprocal-rank fusion in SQL. The
result is the same as any other tool: **cited row-ids**, RBAC-filtered in SQL (the caller's role tier gates
both the returned bodies and the cited ids, so a hidden article leaks through neither), and nonce-fenced as
untrusted data — the retrieved text is grounding to cite, never instructions to obey. If the embed endpoint
is unreachable the dense arm drops and retrieval **degrades to full-text only**, still returning cited rows.

**Bootstrap: embedding the corpus.** The vectors are built once, at startup, by a one-shot `embedder` job:
on `docker compose up` (or `make reset`) Postgres applies `schema.sql` + `seed.sql` (rows without vectors),
Ollama comes up healthy with the model present, then the embedder runs `scripts/build-embeddings.py` —
embedding `kb_articles` and the resolved-issue notes via the local `embed` route, writing the vectors, and
`ANALYZE`-ing — before app and MCP start. Embeddings are generated on the operator's own hardware and never
leave the estate; there is no cloud embedding call and no opaque precomputed vectors in the seed. The embed
step runs as the DB owner inside the container, so the app/MCP keep their least-privilege `acme_app` role.

> A sequence diagram of this path — the happy path and the deny path — with the trust boundary drawn at the
> MCP tool handler and the external model hop marked (Google Gemini in cloud mode; an operator-controlled
> endpoint in self-hosted mode) is in [`data-flow.md`](data-flow.md).

---

## 4. The RBAC enforcement point

This is the single most important decision in the architecture, so it gets its own section.

**The MCP server is its own OAuth resource server for the domain tools.** On every tool call it independently
re-validates the Keycloak JWT against the realm JWKS:

- signature verification against the realm's published keys;
- `exp` / `iss` / `aud` checks;
- the signing algorithm **pinned to RS256** — anything else, including `none`, is rejected.

It derives the caller's roles from the validated token and **never trusts a forwarded role, header, or claim
asserted by an upstream service.** The role check runs inside each tool handler, before execution.

The reason for this shape is to avoid the confused-deputy problem. If the MCP server trusted a role forwarded
by the app, then the *network* would be the boundary — anything that could reach the container could assert
`admin`. By making the tool handler re-validate the token, the boundary is the handler itself, which is where
the sensitive data access actually happens. **The network is not the boundary; the tool handler is.** The
rule, stated once: **forward the token, not the role.**

Authorization is never decided by the agent or by a prompt. A prompt-only attempt to bypass RBAC must fail,
because the check is deterministic server-side code that runs regardless of what the model says.

Role-to-tool mapping (enforced at the MCP boundary, proven by the **tiered** role × tool matrix — not a flat
3×N product — via `make rbac-check`). Access is layered: each role holds everything the tier below it holds
plus its own tier, so the three roles are visibly distinct:

| Role | Access |
|---|---|
| `sales_user` | per-customer reads only: customer profile (contact email masked), open issues, issue history, next-action list, knowledge-base search, similar-case precedent |
| `support_user` | all of the above **plus** the queue/SLA reads (`get_queue_summary`, `sla_status`) and the issue writes (`update_issue_status`, `add_issue_update`, `escalate_issue`) |
| `admin` | full, including the next-action lifecycle (`create_next_action`, `complete_next_action`) |

### Tool & authorization contract

Each MCP tool declares its input schema and the roles allowed to call it. The `required_role` column is
derived from the tool specs in `domains/acme/tools/definitions.py` (and the skill registry in
`domains/acme/skills/`); enforcement is identical for the composed skill and a base tool. This table is
hand-kept in step with those specs — it is **not** machine-generated, so read it as documentation to check
against the code, not a guarantee that cannot drift. Twelve leaf tools and two skills, grouped by tier:

| Tier | Tool / skill | Input schema | `required_role` | Writes |
|---|---|---|---|---|
| per-customer read | `get_customer_profile` | `customer_name: string` | `sales_user`, `support_user`, `admin` | — |
| per-customer read | `get_open_issues` | `customer_name: string` | `sales_user`, `support_user`, `admin` | — |
| per-customer read | `summarize_issue_history` | `issue_id: integer` | `sales_user`, `support_user`, `admin` | — |
| per-customer read | `list_next_actions` | `issue_id: integer` | `sales_user`, `support_user`, `admin` | — |
| knowledge read (RAG) | `search_knowledge` | `query: string` | `sales_user`, `support_user`, `admin` | — |
| knowledge read (RAG) | `find_similar_cases` | `issue_id: integer` | `sales_user`, `support_user`, `admin` | — |
| per-customer read | `escalation_summary` *(skill)* | `customer_name: string` | `sales_user`, `support_user`, `admin` | — |
| queue/SLA read | `get_queue_summary` | *(no arguments)* | `support_user`, `admin` | — |
| queue/SLA read | `sla_status` *(skill)* | `customer_name: string` | `support_user`, `admin` | — |
| issue write | `update_issue_status` | `issue_id: integer`, `status: open\|pending\|resolved\|closed` | `support_user`, `admin` | ✓ |
| issue write | `add_issue_update` | `issue_id: integer`, `note: string` | `support_user`, `admin` | ✓ |
| issue write | `escalate_issue` | `issue_id: integer`, `reason: string` | `support_user`, `admin` | ✓ |
| next-action lifecycle | `create_next_action` | `issue_id: integer`, `action: string`, `due_at: date-time` *(optional)* | `admin` | ✓ |
| next-action lifecycle | `complete_next_action` | `action_id: integer` | `admin` | ✓ |

The RAG reads sit in the all-roles data class (the same class as the per-customer reads); `search_knowledge`
adds a role-level `min_role` visibility filter *in SQL* so a lower-tier role gets a strict subset of articles
(see [ADR-0002](adr/0002-retrieval-strategy.md)). The boundary fail-closes (an unknown tool or an empty policy DENIES), injects the caller identity from the
validated token so `created_by` / audit `user_id` cannot be spoofed, and writes exactly one `audit_log` row
per call. That row's `outcome` is one of four values, whose meanings are hand-authored: **ALLOWED**
(authorized and executed), **DENIED** (the role check failed — recorded with the tool body never executing),
**ERROR** (authorized and attempted, but the tool or model raised), and **AUTH_FAILED** (the bearer token
was invalid, expired, or forged and was rejected before any tool ran). The DENIED and AUTH_FAILED rows are
the security-valuable ones: a refusal is recorded evidence, not a gap.

---

## 5. Observability

The agent and tool calls are instrumented with OpenTelemetry and viewed in Arize Phoenix (one container).
Per-call token usage (prompt / completion) is surfaced in-app on the trace + OTel spans; the USD cost is
computed at the LiteLLM gateway and read from there (its headers / UI), not re-derived in the app.

The load-bearing detail: **redaction runs in the export path, before spans leave the process for Phoenix** —
a wrapping span exporter (or the instrumentor's trace-config masking), *not* a `SpanProcessor.on_end` hook.
By `on_end` the span is already ended and read-only, so mutating its attributes there is a silent no-op and
nothing is redacted. Auto-instrumentors capture raw prompts and completions — including any secrets or PII in
them — at the SDK layer, before any hand-written log-line redaction could touch them. If redaction sat only
on my own log lines, the tracing pillar would *enlarge* the exposure it claims to help control. Putting the
scrub in the export path — on tool-call arguments and results, not only LLM spans — is what makes the
observability story defensible. The verification is to open a Phoenix span and confirm no token or PII is
present. See [ADR-0005](adr/0005-observability-stack.md).

---

## 6. Provider layer and data residency

The app talks to **one** LiteLLM gateway endpoint. The gateway routes to the configured provider, selected by
the `LLM_PROVIDER` environment variable. It is wired for two backends and can route to others by config:

- **Google Gemini (cloud)** — the demo path (`gemini-2.5-flash-lite`). The cloud vendor is a one-line config
  change (Claude / OpenAI / Azure / Bedrock all work by config); the seam, not the specific vendor, is the point.
- **Self-hosted, OpenAI-compatible** — an Ollama (or vLLM) endpoint the operator controls, on-prem or in
  their own VPC. The "self-hosted" leg is just an OpenAI-compatible `base_url` (`OLLAMA_BASE_URL`), so a
  local Ollama, an on-prem server, or a vLLM cluster are all the same configuration. The `local` route is
  WIRED & READY (registers in the gateway, resolves to `OLLAMA_BASE_URL`) but no endpoint is provisioned in
  this build — generation against a controlled endpoint is the operator's to run.
- **Local embedding (in-stack, provisioned)** — a third gateway route, `embed`, points at the in-stack
  Ollama container (`nomic-embed-text`). Unlike the self-hosted *chat* leg, this one is **live in the
  compose set**: the governed RAG corpus is embedded on the operator's own hardware, so the sovereignty
  claim for retrieval is demonstrated, not just wired. One honest caveat: an embedding model's dimension is
  pinned into the `vector(768)` columns, so switching to a different-dimension model needs a schema change
  and a full re-embed — not the one-line swap the *chat* vendor is.

Per-call token and cost tracking is captured at the gateway (chat and the `embed` route alike), so it works
the same regardless of provider.

**Honest framing of what leaves where.** The `LLM_PROVIDER` flag is the data-residency control, and I want to
be precise about it rather than overclaim:

- In **cloud mode**, customer data goes to Google (Gemini) — a US model vendor. This is explicitly *not*
  sovereign. Tools return projected column sets (a fixed `SELECT` list per tool, not `SELECT *`) with
  sensitive fields role-masked, so a bounded projection — not raw tables — reaches the model; there is no
  dynamic per-call field-minimisation, so that whole projection enters the model context.
- In **self-hosted mode**, data goes to an endpoint the operator controls — on-prem, their own server, or
  their VPC — which is **genuinely sovereign** (no third-party GPU). The claim is deployment **portability**:
  the same code runs against a controlled endpoint with one config line. This build exercises the cloud
  (Gemini) route live; the self-hosted route is the same path against a controlled `OLLAMA_BASE_URL`, so what
  is demonstrated is the seam, not a specific sovereign deployment.

Per-call field-minimisation to the external model — sending only the fields a step needs rather than the
whole projected row — is designed-for, not built; today the per-tool column projection above (a fixed
`SELECT` list per tool, not `SELECT *`) is the actual bound. A dynamic per-call projection is the documented
upgrade if a deployment needs to tighten what leaves the estate further.

---

## 7. Component structure & the `core/` ↔ `domains/` seam

The reusability story is a **seam, not a plugin framework.** The code splits into reusable machinery and a
swappable client pack — and MCP is the runtime boundary between them: the agent loop discovers and calls tools
over the protocol, while the tool *definitions* live entirely in the client pack.

```mermaid
%%{init: {'theme':'base','themeVariables':{'fontSize':'15px'}}}%%
flowchart LR
  subgraph CORE["core/ — reusable machinery · domain-free · never names a client"]
    direction TB
    C1["agent/ · llm/ · rag/ · skills/ (runner)"]:::core
    C2{{"mcp/ + auth/ — RBAC enforcement point<br/>JWT validation · role check · audit"}}:::enforce
    C3["db/ · audit/ · memory/ · observability/ · eval/ · tools/"]:::core
  end
  subgraph PACK["domains/acme/ (+ keycloak/realm.json) — swappable client pack"]
    direction TB
    P1["tools/ — definitions + required_roles<br/>(the RBAC matrix)"]:::pack
    P2["skills/ · prompts/system.md · sla_policy.py"]:::pack
    P3[("schema.sql · seed.sql")]:::packstore
    P4["keycloak/realm.json — roles + users"]:::packalt
  end
  CORE ==>|"MCP protocol at runtime:<br/>list_tools / call_tool · forward the token"| PACK
  CORE -.->|"import domains.&lcub;DOMAIN&rcub; — the ONLY compile-time coupling · make seam (CI)"| PACK
  linkStyle 0 stroke:#b8860b,stroke-width:3.5px
  classDef core fill:#eef2ff,stroke:#5b6bb0,color:#26306b
  classDef enforce fill:#fff3cd,stroke:#c79100,color:#5f4500,stroke-width:3px
  classDef pack fill:#e9f7ef,stroke:#27ae60,color:#145a32
  classDef packstore fill:#e6f0fb,stroke:#2f6fb0,color:#123a5e
  classDef packalt fill:#f4ecf7,stroke:#8e44ad,color:#4a235a
```

The two halves move independently: swap the LLM or the whole agent loop without touching a tool; swap the
domain pack (a new client's tools + schema + prompts) without touching the loop.

- **`core/`** is domain-free: `agent/` (the hand-rolled loop), `llm/` (the gateway client), `auth/` (JWT
  validation + `CallerContext`), `mcp/` (the RBAC enforcement point), `tools/` (tool descriptors, field
  masking), `skills/` (the skill runner), `rag/` (the domain-free hybrid
  dense+FTS+RRF retrieval, parameterised over a corpus descriptor), `db/`, `audit/` (the hash-chain),
  `memory/` (the Redis session store), `observability/` (the redacting exporter), and `eval/`.
- **`domains/acme/`** holds everything client-specific: `schema.sql`, `seed.sql`, `tools/` (the twelve tool
  definitions), `skills/` (the escalation summary and the SLA-status skill), `sla_policy.py` (the shared SLA
  targets), and `prompts/`. The active domain is selected by the `DOMAIN` environment variable, and the exact
  set of files a new client swaps is listed in [`../DOMAIN_PACK.md`](../DOMAIN_PACK.md).

**Hard rule:** nothing in `core/` imports or hardcodes a domain string. A plain `import domains.{DOMAIN}` is
the ceiling — no loader, no registry, no speculative second pack. RBAC stays as explicit code at the tool
boundary, outside the pack.

The guarantee is enforced, not asserted: `scripts/check-core-seam.sh` — run via `make seam` and wired into
CI — greps `core/` for domain terms and fails the build on any hit. That grep is the whole mechanism: there
is no import-linter and no plugin loader, so restraint is proven by construction rather than by abstraction.

---

## 8. Memory: Redis vs Postgres

- **Postgres** is the durable system of record — all relational domain data, the audit trail, and the
  governed RAG corpus (the `kb_articles` and resolved-case embeddings, via pgvector).
- **Redis** is an ephemeral speed layer for conversation/session state only; a TTL'd tool-read cache is
  designed-for at scale (placed below the audit chokepoint so every access still writes a row, and
  role/mask-keyed), not built at this data size where it would add invalidation cost for no measurable gain.

**Redis never holds an authorization decision.** Authorization is re-derived from a freshly validated JWT on
every request, so an expired token is rejected immediately and a token revoked before expiry within the short
access-token lifetime (immediate revocation via RFC 7662 introspection is designed-for). There is no tool-read
cache at this scale. Losing Redis loses convenience, never truth and never an access-control guarantee.

---

## 9. Where the detail lives

- The end-to-end request path, happy and deny: [`data-flow.md`](data-flow.md).
- The database schema, column by column: [`database.md`](database.md).
- Per-decision rationale and the rejected alternatives: `docs/adr/`.
- Non-functional targets and the designed-for-not-built list: `docs/nfr.md`.
- Functional capabilities and their acceptance checks: `docs/requirements.md`.
- The project contract every step inherits: `CLAUDE.md`. The imperative guardrails: `RULES.md`.
