# Database

A plain column reference for the Acme schema, kept beside [`domains/acme/schema.sql`](../domains/acme/schema.sql)
— that file is the source of truth; this is the readable map of it. The schema defines **nine tables** and
**four enum types**, and enables two extensions: `pg_trgm` (lexical trigram fuzzy customer-name match) and
`vector` (pgvector — dense embeddings for the governed knowledge surfaces). Postgres is the durable system of
record; Redis holds only ephemeral session state and never any of this.

## Schema at a glance

```mermaid
erDiagram
    customers ||--o{ issues        : has
    issues    ||--o{ issue_updates : logs
    issues    ||--o{ next_actions  : tracks
    users     ||--o{ user_roles    : has
    roles     ||--o{ user_roles    : "assigned in"
    customers {
        bigint id PK
        text email "masked for sales_user at the tool layer"
        text segment
    }
    issues {
        bigint id PK
        bigint customer_id FK
        issue_status status "open|pending|resolved|closed"
        issue_priority priority "low|medium|high|urgent"
        timestamptz escalated_at "NULL = not escalated"
        vector embedding "768d, resolved/closed precedent (RAG dense)"
        tsvector content_tsv "generated, FTS arm"
    }
    issue_updates {
        bigint id PK
        bigint issue_id FK
        text note "free text, UNTRUSTED downstream"
    }
    next_actions {
        bigint id PK
        bigint issue_id FK
        text status "open|done"
        timestamptz due_at "overdue = open AND due_at < now()"
    }
    kb_articles {
        bigint id PK
        text min_role "ROLE-LEVEL visibility, sales<support<admin"
        vector embedding "768d, RAG dense arm"
        tsvector content_tsv "generated, FTS arm"
    }
    users {
        text sub PK "immutable Keycloak subject"
        text username
        timestamptz last_seen_at
    }
    roles {
        text role PK
        text description
    }
    user_roles {
        text user_sub FK
        text role FK
    }
    audit_log {
        bigint id PK
        text user_id "immutable Keycloak sub, no FK by design"
        text outcome "ALLOWED|DENIED|ERROR|AUTH_FAILED"
        text prev_hash "hash-chain, tamper-evident"
    }
```

`audit_log` is standalone (**no foreign keys, by design** — an audit write must never fail on a missing
referenced row). `roles` / `users` / `user_roles` are a **Keycloak-synced read-model**, not the authorization
source (see the note below).

## Enum types

| Type | Values | Used by |
|---|---|---|
| `issue_status` | `open`, `pending`, `resolved`, `closed` | `issues.status`; the label set for `update_issue_status` (the allowed *transitions* are enforced in the tool handler, not the enum) |
| `issue_priority` | `low`, `medium`, `high`, `urgent` | `issues.priority`; a grounded risk signal for the escalation summary and SLA policy (`urgent` is the max, so `escalate_issue` "raises if lower") |
| `issue_category` | `api-errors`, `latency`, `billing`, `auth`, `other` | `issues.category` and `kb_articles.category`; the governed taxonomy behind the deterministic top-problem-areas KPI (`GROUP BY category`) |
| `audit_outcome` | `ALLOWED`, `DENIED`, `ERROR`, `AUTH_FAILED` | `audit_log.outcome` |

> **Identity lives in Keycloak; the DB `users`/`roles`/`user_roles` are a read-model, not the authority.**
> Keycloak (the realm, minted on import) is the single source of truth for who exists and what roles they hold.
> The database keeps a mirror — seeded with the realm's fixtures and refreshed on login — purely for reporting
> and relational joins. **Authorization is re-derived from the validated token on every request, never from
> these tables**; if the mirror and Keycloak ever disagree, the token wins by construction. `audit_log`
> likewise references the immutable Keycloak `sub` (`user_id`) directly and takes **no** foreign key, so an
> audit write can never fail on a missing identity row. The mirror satisfies the schema's "users or user_roles"
> shape without becoming a second authorization source — the enforcement point still reads only the JWT.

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
| `embedding` | `vector(768)` | dense arm of `find_similar_cases`; embedding of subject + resolution/update notes, populated by `make embed` for **resolved/closed** issues only. `NULL` for open issues and until the bootstrap embed step runs — a query with no embed endpoint degrades to the FTS arm |
| `search_text` | `text` | nullable; owner-populated by `make embed` — the subject plus concatenated resolution/update notes for resolved/closed issues (the same evidence the dense arm embeds). `NULL` until then; the app role is SELECT-only on it |
| `content_tsv` | `tsvector` | generated (stored) from `coalesce(search_text, subject)` — subject alone until `make embed` populates `search_text`; the lexical arm of `find_similar_cases`, fused with the dense arm via RRF. GIN-indexed |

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

### Identity read-model — `roles`, `users`, `user_roles`

A login-synced **mirror** of the identities Keycloak owns — seeded with the realm's three users/roles and
refreshed by an upsert on login. **Not the authorization source**: the tool boundary re-derives roles from the
validated JWT on every call (see [ADR-0003](adr/0003-rbac-enforcement-point.md)); these tables exist only for
reporting and joins. `users.sub` matches the **pinned** Keycloak user ids in `keycloak/realm.json`, so the
login upsert refreshes rows instead of duplicating them.

#### `roles`
| Column | Type | Notes |
|---|---|---|
| `role` | `text` | primary key; the realm role name (matches the JWT `realm_access` role) |
| `description` | `text` | not null; human-readable role description |

#### `users`
| Column | Type | Notes |
|---|---|---|
| `sub` | `text` | primary key — the **immutable Keycloak subject**, the identity key |
| `username` | `text` | not null; `preferred_username` (display only; may be renamed) |
| `created_at` | `timestamptz` | not null, defaults to `now()` |
| `last_seen_at` | `timestamptz` | not null; refreshed by the login upsert |

#### `user_roles`
| Column | Type | Notes |
|---|---|---|
| `user_sub` | `text` | not null; references `users(sub)` `ON DELETE CASCADE` |
| `role` | `text` | not null; references `roles(role)` |
| — | primary key | `(user_sub, role)` — one row per user↔role assignment; re-synced from the token on login (a built-in Keycloak role not in `roles` is filtered out, keeping the FK safe) |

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
- `user_roles.user_sub` → `users.sub` (`ON DELETE CASCADE`) and `user_roles.role` → `roles.role` — the identity
  read-model's own integrity; `users`/`roles` are otherwise standalone, synced from Keycloak on login.
- `audit_log` has **no** foreign keys, on purpose — an audit write must never fail because a referenced row is
  missing, so `user_id` and the row-ids are recorded as plain values, not enforced references (it does **not**
  reference `users`, deliberately: attribution must survive even an un-mirrored identity).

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
