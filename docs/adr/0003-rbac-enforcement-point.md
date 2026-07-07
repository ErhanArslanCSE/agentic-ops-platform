# ADR-0003 — RBAC enforcement point: the MCP server re-validates the JWT

**Status:** Accepted — decision only; the implementation is not yet in the tree (the repo is at skeleton
stage). Build status is tracked in the roadmap and status docs.

## Context

Authorization has to be enforced somewhere real. The tempting shortcut is to validate the token in the
FastAPI app, derive the caller's roles there, and forward those roles to the MCP server that holds the tools.

That shortcut is a confused-deputy trap. If the MCP server trusts a role (or header, or claim) asserted by an
upstream service, then the *network* becomes the security boundary: anything that can reach the MCP container
can assert `admin`. The data access that actually needs protecting happens inside the tool handler, so that
is where the boundary has to be.

## Decision

The MCP server is its own OAuth resource server for the domain tools. On every tool call it independently
re-validates the Keycloak bearer JWT against the realm JWKS:

- verifies the signature against the realm's published keys;
- checks `exp` / `iss` / `aud` (or a consciously-chosen `azp`);
- pins the signing algorithm to **RS256** and rejects anything else, including `alg=none` and HMAC
  algorithms (which would enable a key-confusion attack using the RS256 public key as an HMAC secret).

It derives the caller's roles from the validated token and enforces the role check inside each handler,
before the tool body runs. It never trusts a forwarded role or header. The rule, stated once: **forward the
token, not the role.** Authorization is never decided by the agent or by a prompt — a prompt-only bypass
attempt fails because the check is deterministic server-side code.

The token is therefore validated in two places (the app for its own session, the MCP server for tool
access). Both share a single validator in `core/` so they cannot drift, and both pin the algorithm.

## Consequences

- The tool handler is the boundary, not the network — the enforcement point is real rather than theatrical.
- Every attempt, allowed or denied, produces an audit row — caller, role, tool, args-hash, grounded
  row-ids, outcome, latency (the row shape is in `../architecture.md` §3); denied attempts are logged with
  `outcome=DENIED` and the deny path is structurally unable to reach the tool body.
- Validating twice costs a little duplication of effort per call; sharing one validator keeps it from
  becoming a correctness risk.
- Boundary of the control: RBAC contains *privilege* escalation. It does not by itself guarantee the
  *integrity* of a summary built from injected tool text — that exposure is acknowledged separately (see
  `../architecture.md`), not claimed away here.

---

Related: [ADR-0001](0001-agent-loop-no-framework.md) (the loop that calls the tools),
[ADR-0004](0004-provider-layer-gateway.md) (why a weaker model still cannot escalate),
`../../RULES.md` → Authorization, the `secure-component` skill.
