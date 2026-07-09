# Example queries

A quick way to explore the assistant across its three roles. Sign in as `sales`, `support`, or
`admin` (the login screen has one-click buttons for each) and paste any line below into the chat.

The point of grouping by role: **the same question behaves differently depending on who asks it.**
Reads are broad, but writes are gated server-side at the tool boundary — so a query that changes
data succeeds for an entitled role and is denied for everyone else. Every tool call, ALLOWED or
DENIED, is shown live in the **Governance / audit** rail on the right, and every answer cites the
database rows it rests on.

The phrasing here is deliberately loose and conversational — the way someone actually types, not a
rigid command syntax — because the LLM resolves intent, customer names (including typos and
ambiguous names), and follow-up references. The note in parentheses names the capability each line
exercises; it is not part of the message.

All queries run against the seeded demo data. For a clean walkthrough, reseed first:

```bash
make reset      # pristine seed
make embed      # rebuild the retrieval embeddings
```

---

## `sales` — reads across all customers; every write is denied

Sales can read customer and issue data (with the contact email **masked** as a field-level PII
control) but cannot change anything. Write attempts are refused at the tool boundary, not by asking
the model nicely.

```
can you pull up meridian retail group for me
```
(customer profile — note the contact email shows as `***` for sales)
```
what's open for brightpath right now
```
(open-issue list for a customer)
```
give me an escalation summary for meridian
```
(escalation-risk summary — a reusable skill)
```
there's a customer called cascade, what's going on with them
```
(ambiguous name — the assistant asks you to pick *Cascade Industries* or *Cascade Industrial* rather than guessing)
```
issue 106 is checkout 500s at brightpath, have we fixed anything like this before
```
(resolved-case precedent search — returns cited past cases)
```
what's our policy on refund escalations
```
(knowledge-base search — sales-tier articles)
```
list the next actions on issue 101
```
(next-action list)
```
walk me through the history on issue 102
```
(issue update history)

**Governance contrast** — denied server-side for `sales` (you will see a DENIED row in the audit rail and no data changes):

```
escalate issue 106 for me, it's blowing up
```
(escalation is a `support`/`admin` action)
```
what's the sla status for meridian
```
(SLA status is a `support`/`admin` read)

---

## `support` — reads plus issue writes (status, escalate, note); admin-only actions denied

```
morning, show me the ops queue
```
(operations queue wallboard — counts, priority mix, SLA breaches, category breakdown)
```
pull the open issues for voss
```
(ambiguous name — *Voss Retail Group* vs *Voss Analytics*)
```
issue 108 is an sso login bounce, how do we usually handle these
```
(knowledge base + resolved-case precedent)
```
add a note to 108: confirmed it's saml clock skew, waiting on their idp team
```
(append an update note)
```
108 is getting worse, escalate it, a lot of users are locked out
```
(escalate — raises priority to urgent and records a single escalation note)
```
move issue 102 to pending, we're waiting on meridian
```
(status change — validated against the allowed transitions)
```
what's the sla looking like for brightpath
```
(per-customer SLA status — a reusable skill)
```
any runbook on checkout 500s
```
(knowledge-base search — support-tier articles)
```
did that pending change on 102 actually go through
```
(verification — the assistant **re-reads** the record and reports; it does not repeat the write)

**Governance contrast** — admin-only, denied for `support`:

```
mark next action 5002 as done
```
(completing an action is `admin`-only)
```
create a next action on 101 to schedule a call with meridian
```
(creating an action is `admin`-only)

---

## `admin` — full access

```
show me the whole board
```
(operations queue wallboard)
```
escalation summary for meridian please
```
(escalation-risk summary, with a governed action button under it)
```
create a next action on 101: chase meridian for the p95 slo sign-off, due next friday
```
(create an action with a due date — an invalid date is rejected cleanly before any write)
```
list the actions on 101
```
(next-action list — each open row gets a "Mark done" button)
```
mark action 5002 as done
```
(complete an action)
```
escalate 106, brightpath checkout is down
```
(escalate an issue)
```
add a note to 101: canary confirmed the latency spike at peak load
```
(append an update note)
```
set issue 108 to resolved
```
(status change)
```
pull up the admin runbook on incident comms
```
(knowledge-base search — admin-tier articles that `sales` and `support` cannot see or cite)
```
have we closed anything like the anvil sso loop before? issue 131
```
(resolved-case precedent over a closed issue)
```
wait, did i already add that canary note to 101, i don't want it twice
```
(re-adding the identical note is a no-op — "already the latest, nothing added" — writes are idempotent on identical content)

---

Across all three roles this exercises every tool and skill, the three-tier RBAC boundary, the
field-level PII mask, ambiguous-name disambiguation, retrieval-grounded knowledge and precedent, and
the read-vs-write discipline — each one visible and auditable in the Governance / audit rail.
