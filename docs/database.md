# Database

A plain column reference for the Acme schema, kept beside [`domains/acme/schema.sql`](../domains/acme/schema.sql)
— that file is the source of truth; this is the readable map of it. The schema defines **six tables** and
**four enum types**, and enables two extensions: `pg_trgm` (lexical trigram fuzzy customer-name match) and
`vector` (pgvector — dense embeddings for the governed knowledge surfaces). Postgres is the durable system of
record; Redis holds only ephemeral session state and never any of this.

## Enum types

| Type | Values | Used by |
|---|---|---|
| `issue_status` | `open`, `pending`, `resolved`, `closed` | `issues.status`; the label set for `update_issue_status` (the allowed *transitions* are enforced in the tool handler, not the enum) |
| `issue_priority` | `low`, `medium`, `high`, `urgent` | `issues.priority`; a grounded risk signal for the escalation summary and SLA policy (`urgent` is the max, so `escalate_issue` "raises if lower") |
| `issue_category` | `api-errors`, `latency`, `billing`, `auth`, `other` | `issues.category` and `kb_articles.category`; the governed taxonomy behind the deterministic top-problem-areas KPI (`GROUP BY category`) |
| `audit_outcome` | `ALLOWED`, `DENIED`, `ERROR`, `AUTH_FAILED` | `audit_log.outcome` |

> **Identity is not duplicated in the database.** A conventional schema might mirror `users` / `user_roles` tables,
> but users and roles are owned by **Keycloak** (the realm, minted on import) — the single source of truth for
> identity. Authorization is re-derived from the validated token every request, never from a DB table;
> `audit_log` references the immutable Keycloak `sub` (`user_id`) for attribution. Mirroring users/roles into
> Postgres would be a second identity source to keep in sync, so it is deliberately omitted.

## Tables

### `customers`
| Column | Type | Notes |
|---|---|---|
| `id` | `bigint` identity | primary key |
| `name` | `text` | not null; a GIN trigram index (`pg_trgm`) backs the fuzzy customer-name lookup |
| `email` | `text` | contact email — **masked** for `sales_user` in `get_customer_profile` |
| `segment` | `text` | display only |
| `created_at` | `timestamptz` | not null, defaults to `now()` |

### `issues`
| Column | Type | Notes |
|---|---|---|
| `id` | `bigint` identity | primary key |
| `customer_id` | `bigint` | not null; references `customers(id)` |
| `subject` | `text` | not null |
| `status` | `issue_status` | not null, defaults to `open` |
| `priority` | `issue_priority` | not null, defaults to `medium`; a risk signal for escalation; `escalate_issue` raises it to `urgent` |
| `opened_at` | `timestamptz` | not null, defaults to `now()`; an aging signal for escalation and SLA breach |
| `updated_at` | `timestamptz` | not null, defaults to `now()`; set by `update_issue_status` and `escalate_issue` |
| `escalated_at` | `timestamptz` | nullable; `NULL` = not escalated. `escalate_issue` sets it **once** (COALESCE keeps the first escalation time) |
| `category` | `issue_category` | not null, defaults to `other`; the governed taxonomy for the top-problem-areas KPI |
| `embedding` | `vector(768)` | dense arm of `find_similar_cases`; embedding of subject + resolution notes, populated by `make embed` for **resolved/closed** issues only. `NULL` for open issues and until the bootstrap embed step runs — a query with no embed endpoint degrades to the FTS arm |
| `content_tsv` | `tsvector` | generated (stored) from `subject`; the lexical arm of `find_similar_cases`, fused with the dense arm via RRF. GIN-indexed |

### `issue_updates`
| Column | Type | Notes |
|---|---|---|
| `id` | `bigint` identity | primary key |
| `issue_id` | `bigint` | not null; references `issues(id)` |
| `author` | `text` | `preferred_username`, display only |
| `note` | `text` | not null — **free text, treated as untrusted data** wherever it is summarised |
| `created_at` | `timestamptz` | not null, defaults to `now()` |

### `next_actions`
| Column | Type | Notes |
|---|---|---|
| `id` | `bigint` identity | primary key |
| `issue_id` | `bigint` | not null; references `issues(id)` |
| `action` | `text` | not null |
| `status` | `text` | not null, defaults to `open`; a `CHECK (status IN ('open', 'done'))` constrains the lifecycle. `complete_next_action` moves `open` → `done` |
| `due_at` | `timestamptz` | nullable; optional target date/time. `overdue` (open AND `due_at` in the past) is derived in `list_next_actions`, not stored |
| `done_at` | `timestamptz` | nullable; set by `complete_next_action` |
| `done_by` | `text` | nullable; the `preferred_username` that completed the action; display only |
| `created_by` | `text` | the acting admin's `preferred_username`, stamped by the tool; display only |
| `created_at` | `timestamptz` | not null, defaults to `now()` |

### `kb_articles`

The governed knowledge-base corpus for `search_knowledge` (curated playbooks / runbooks / FAQ). `body` is
free text and is treated as **untrusted** once retrieved into the model (nonce-fenced, cite-don't-obey — the
same discipline as an issue note). `min_role` is **role-level** visibility, enforced in the `search_knowledge`
SQL from the caller's token: it gates BOTH the returned bodies AND the cited ids, so a hidden article leaks
through neither. This is role-level, not record-level, visibility — consistent with the security posture.

| Column | Type | Notes |
|---|---|---|
| `id` | `bigint` identity | primary key; cited as `kb_article#N` |
| `title` | `text` | not null |
| `body` | `text` | not null — **free text, treated as untrusted** once retrieved |
| `category` | `issue_category` | nullable; the governed taxonomy |
| `min_role` | `text` | not null, defaults to `sales_user`; `CHECK (min_role IN ('sales_user', 'support_user', 'admin'))`. Role-level visibility floor (`sales_user` = everyone, `support_user` = support+admin, `admin` = admin-only) |
| `embedding` | `vector(768)` | dense arm; `nomic-embed-text` dim, filled at bootstrap by the local `make embed` step. `NULL` until then — a query with no embed endpoint degrades to the FTS arm |
| `content_tsv` | `tsvector` | generated (stored) from `title \|\| ' ' \|\| body`; the lexical arm of the hybrid retrieval, fused with the dense arm via RRF. GIN-indexed |
| `created_at` | `timestamptz` | not null, defaults to `now()` |

### `audit_log`
| Column | Type | Notes |
|---|---|---|
| `id` | `bigint` identity | primary key |
| `ts` | `timestamptz` | not null, defaults to `now()` |
| `user_id` | `text` | the caller's **immutable Keycloak `sub`** — the identity key (a username can be renamed/reused) |
| `user_name` | `text` | `preferred_username`, display / eval label only |
| `role` | `text` | the role the check ran against |
| `tool` | `text` | not null; the tool or skill called |
| `args_hash` | `text` | SHA-256 hex of the tool arguments (the raw args are not stored) |
| `grounded_row_ids` | `jsonb` | not null, defaults to `{}`; row-ids the answer was built from, keyed by table |
| `outcome` | `audit_outcome` | not null — `ALLOWED` / `DENIED` / `ERROR` / `AUTH_FAILED` |
| `latency_ms` | `integer` | tool-call latency |
| `prev_hash` | `text` | hash-chain link (SHA-256 of the previous row); `NULL` only for the genesis row |

## Relationships

Taken directly from the schema's foreign-key clauses:

- `issues.customer_id` → `customers.id`
- `issue_updates.issue_id` → `issues.id`
- `next_actions.issue_id` → `issues.id`
- `audit_log` has **no** foreign keys, on purpose — an audit write must never fail because a referenced row is
  missing, so `user_id` and the row-ids are recorded as plain values, not enforced references.

## The `audit_log` guarantee

Two layers, stated precisely — this is **tamper-evident, not tamper-proof.**

- **App-role immutability (DB-enforced).** The application connects as `acme_app`, a separate least-privilege
  login role that is explicitly *not* the table owner and *not* a superuser. On `audit_log` it is granted
  `INSERT` and `SELECT` only; `UPDATE`, `DELETE`, and `TRUNCATE` are revoked. The `SELECT` is what lets the
  writer read the previous row for the chain and lets the eval read the trail. Because the owner role is used
  only for migrations, the app cannot rewrite history even with a bug or a compromise. Verified by
  `make audit-immutable` (asserts the app role is non-owner, non-superuser, and cannot mutate a row).
- **Content tamper-evidence (`prev_hash` chain).** Each row carries a SHA-256 hash linking it to the previous
  one, so editing any single row forces a full-tail rewrite to stay consistent — which makes a quiet edit
  evident. Verified by `make verify-audit-chain`.

The honest boundary: a privileged **DB owner or superuser** is stopped by neither layer — it can rewrite the
whole tail, `TRUNCATE` trailing rows (there is no external length anchor), or forge timestamps. Closing that
needs a signed external chain-head anchor / WORM export outside the DB owner's control, which is designed-for,
not built (see [ADR-0007](adr/0007-audit-trail.md)).

The write grants elsewhere are deliberately minimal — `acme_app` holds the **union of the built tools' writes**,
nothing anticipatory:

- `SELECT` on the five domain tables (`customers`, `issues`, `issue_updates`, `next_actions`, `kb_articles`) —
  the reads, including the KB corpus for `search_knowledge` (per-article `min_role` visibility is a server-side
  SQL filter in the tool, not a grant).
- `UPDATE` on `issues` is **column-scoped** to `(status, priority, escalated_at, updated_at)` — exactly what
  `update_issue_status` and `escalate_issue` set. The scoping deliberately keeps `acme_app` **off**
  `issues.embedding`: the semantic corpus is owner-written at bootstrap and app-read-only.
- `INSERT` on `next_actions` (`create_next_action`) and `UPDATE` on `next_actions` (`complete_next_action`).
- `INSERT` on `issue_updates` (`add_issue_update`, and the escalation note written by `escalate_issue`).

There is no `UPDATE`/`DELETE` on `kb_articles` or `issues.embedding`: the knowledge corpus and its vectors are
written by the DB owner during the bootstrap embed step (`make embed`), never by the least-privilege app role.
