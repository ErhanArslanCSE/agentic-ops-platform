# Architecture

This is a living document. I write the parts that are already decided and mark the rest as it lands, so the
structure is stable but the detail fills in with the code. When a section says **planned**, the shape is
committed but the implementation isn't in the tree yet.

Status legend used below:
- **built** — in the tree and verified by running it.
- **planned** — decided, not yet implemented; the section holds the intent so it can't drift.

---

## 1. What this is

A provider-agnostic agentic platform for regulated enterprises, first instantiated for a single client,
Acme Operations. Internal staff (sales, support, ops) ask operational questions across customer and issue
data; the assistant answers by selecting and calling typed tools, and every call is authorized server-side
and written to an append-only, tamper-evident audit trail.

Two design intents shape everything here:
- The domain is a **swappable pack**, not welded into the core. Schema, seed data, tool bindings, roles, and
  prompts for Acme live under `domains/acme/`; the reusable machinery lives under `core/`.
- The LLM provider is a **swappable backend** behind one gateway endpoint, so the same stack runs against a
  cloud model or a self-hosted one without touching application code.

---

## 2. Services

The target is that everything comes up with a single `docker compose up` — each service one container with a
healthcheck, startup ordered so dependents wait for their dependencies to be healthy. The compose file exists
and the six local services below **come up healthy** as of the skeleton step; their *contents* are still
being built (the app and MCP containers currently expose only `/health`), so each row is marked for its
implementation state, not its container state.

| Service | Role | Status |
|---|---|---|
| **App (FastAPI)** | HTTP surface, session handling, the agent orchestration loop, and the server-rendered UI. | planned |
| **MCP server (FastMCP)** | The domain tools, in their own container. This is the RBAC enforcement point (see §4). | planned |
| **PostgreSQL** | Durable system of record: all relational domain data and the audit trail. | planned |
| **Redis** | Ephemeral speed layer: conversation/session state and TTL'd cached reads. Never an authorization decision. | planned |
| **Keycloak** | Real authentication. Realm imported from config with three roles and test users. | planned |
| **LiteLLM gateway** | One endpoint the app talks to; routes to the configured provider. Captures per-call token and cost. | planned |
| **Arize Phoenix** | Trace viewer for the OpenTelemetry spans emitted by the agent and tool calls. | planned |
| **Self-hosted LLM (remote)** | An OpenAI-compatible endpoint (Ollama/vLLM) the operator controls. Not part of the local compose set — reached over the network when `LLM_PROVIDER` selects it. | planned |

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
   an application bug or compromise. An optional `prev_hash` chain makes tampering evident.
6. **Answer.** The model composes a final answer grounded in the tool output, citing the row-ids it was
   built from. The answer and updated session state go back through the app to the UI.
7. **Observe.** Throughout, the agent and tool calls emit OpenTelemetry spans. Redaction runs in the export
   path before spans reach Phoenix (see §5).

> **Diagram slot.** A component-and-data-flow diagram belongs here, showing the seven steps above with the
> trust boundary drawn at the MCP tool handler and the two external hops (Google Gemini in cloud mode; the
> rented GPU in self-hosted mode) marked explicitly. *To be added.*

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

Role-to-tool mapping (**built** — enforced at the MCP boundary, proven by the 3×5 matrix via `make
rbac-check`):

| Role | Access |
|---|---|
| `sales_user` | read-only: customer and issue data (contact email masked) |
| `support_user` | reads + `update_issue_status` |
| `admin` | full, including `create_next_action` |

Each tool declares its `required_roles`; the boundary fail-closes (an unknown tool or empty policy DENIES),
writes one `audit_log` row per call (including `DENIED` with no execution and `AUTH_FAILED` for a forged
token), and injects the caller identity from the validated token so `created_by`/audit `user_id` cannot be
spoofed.

---

## 5. Observability

The agent and tool calls are instrumented with OpenTelemetry and viewed in Arize Phoenix (one container).
LLM cost is surfaced from the LiteLLM gateway rather than re-derived.

The load-bearing detail: **redaction runs in the export path, before spans leave the process for Phoenix** —
a wrapping span exporter (or the instrumentor's trace-config masking), *not* a `SpanProcessor.on_end` hook.
By `on_end` the span is already ended and read-only, so mutating its attributes there is a silent no-op and
nothing is redacted. Auto-instrumentors capture raw prompts and completions — including any secrets or PII in
them — at the SDK layer, before any hand-written log-line redaction could touch them. If redaction sat only
on my own log lines, the tracing pillar would *enlarge* the exposure it claims to help control. Putting the
scrub in the export path — on tool-call arguments and results, not only LLM spans — is what makes the
observability story defensible. Once it ships, the intended verification is to open a Phoenix span and
confirm no token or PII is present. See [ADR-0005](adr/0005-observability-stack.md).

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

Per-call token and cost tracking is captured at the gateway, so it works the same regardless of provider.

**Honest framing of what leaves where.** The `LLM_PROVIDER` flag is the data-residency control, and I want to
be precise about it rather than overclaim:

- In **cloud mode**, customer data goes to Google (Gemini) — a US model vendor. This is explicitly *not*
  sovereign. (Data minimisation applies: only the fields a call needs are sent, via `core.tools.projection`.)
- In **self-hosted mode**, data goes to an endpoint the operator controls — on-prem, their own server, or
  their VPC — which is **genuinely sovereign** (no third-party GPU). The claim is deployment **portability**:
  the same code runs against a controlled endpoint with one config line. This build exercises the cloud
  (Gemini) route live; the self-hosted route is the same path against a controlled `OLLAMA_BASE_URL` (step
  10), so what is demonstrated is the seam, not a specific sovereign deployment.

Data minimisation applies on top: send only the fields a call needs to any external model, not whole rows.

---

## 7. The seam: `core/` vs `domains/`

The reusability story is a **seam, not a plugin framework.**

- `core/` is domain-free: the agent loop, the LLM provider interface, the RBAC/auth machinery, the skill
  runner, eval, and observability.
- `domains/acme/` holds everything client-specific: schema, seed data, tool bindings, roles, and prompts.
  The active domain is selected by the `DOMAIN` environment variable.

**Hard rule:** nothing in `core/` imports or hardcodes a domain string. A plain `import domains.{DOMAIN}` is
the ceiling — no loader, no registry, no speculative second pack. RBAC stays as explicit code at the tool
boundary, outside the pack.

This is enforced, not just asserted: `scripts/check-core-seam.sh` greps `core/` for domain terms and fails
the build on any hit, wired into CI (**built**), plus a short document listing the handful of files a new
client swaps (planned). The point is restraint proven by construction rather than abstraction built for an
audience of one.

---

## 8. Memory: Redis vs Postgres

- **Postgres** is the durable system of record — all relational domain data and the audit trail.
- **Redis** is an ephemeral speed layer for conversation/session state and TTL'd cached stable reads.

**Redis never holds an authorization decision.** Authorization is re-derived from a freshly validated JWT on
every request, so token expiry and revocation are always honoured. Caching is limited to stable reads, or
uses write-through / TTL invalidation, so a read right after a write can't serve a stale row. Losing Redis
loses convenience, never truth and never an access-control guarantee.

---

## 9. Where the detail lives

- Per-decision rationale and the rejected alternatives: `docs/adr/`.
- Non-functional targets and the designed-for-not-built list: `docs/nfr.md`.
- Functional capabilities and their acceptance checks: `docs/requirements.md`.
- The project contract every step inherits: `CLAUDE.md`. The imperative guardrails: `RULES.md`.
