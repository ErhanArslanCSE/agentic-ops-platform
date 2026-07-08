# Database

A plain column reference for the Acme schema, kept beside [`domains/acme/schema.sql`](../domains/acme/schema.sql)
— that file is the source of truth; this is the readable map of it. The schema defines **five tables** and
**three enum types**. Postgres is the durable system of record; Redis holds only ephemeral session state and
never any of this.

## Enum types

| Type | Values | Used by |
|---|---|---|
| `issue_status` | `open`, `pending`, `resolved`, `closed` | `issues.status`; the label set for `update_issue_status` (the allowed *transitions* are enforced in the tool handler, not the enum) |
| `issue_priority` | `low`, `medium`, `high`, `urgent` | `issues.priority`; a grounded risk signal for the escalation summary |
| `audit_outcome` | `ALLOWED`, `DENIED`, `ERROR`, `AUTH_FAILED` | `audit_log.outcome` |

> **Identity is not duplicated in the database.** The case-study brief lists `users` / `user_roles` tables,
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
| `priority` | `issue_priority` | not null, defaults to `medium`; a risk signal for escalation |
| `opened_at` | `timestamptz` | not null, defaults to `now()`; an aging signal for escalation |
| `updated_at` | `timestamptz` | not null, defaults to `now()`; set by `update_issue_status` |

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
| `status` | `text` | not null, defaults to `open` |
| `created_by` | `text` | the acting admin's `preferred_username`, stamped by the tool; display only |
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

The write grants elsewhere are deliberately minimal: `acme_app` holds `SELECT` on the four domain tables,
`UPDATE` on `issues` (for `update_issue_status`) and `INSERT` on `next_actions` (for `create_next_action`) —
exactly what a built tool exercises. `issue_updates` INSERT and `next_actions` UPDATE are intentionally not
granted, since no tool writes them yet.
