---
name: shippable-doc
description: >-
  Use when creating or editing any file that ships in this public repository and is read by a human — the
  README (especially the trade-offs, architecture, and data-flow sections), AI_USAGE.md, eval results and
  commentary, DOMAIN_PACK.md, SECURITY.md, or any other public-facing prose. Enforces the
  shippable-artifact voice (first-person, only personally-defensible claims), honest data-residency framing,
  and the public-repo safety bar: no secrets, and prose kept to ordinary engineering documentation for the
  people who will run the software rather than material written to win over an outside audience.
---

# Shippable document bar

Applies before writing or editing public-facing prose. This repo is public; these files are read directly by
others, so the bar is voice, honesty, and safety — not volume.

## Voice
- First person, plain register. Only claims that can be **personally defended** — every "I chose / did /
  verified" is something actually done and understood.
- AI may draft; the claim is not done until a human has read and owned it. Prefer a few concrete, specific
  sentences over a smooth generic paragraph — over-polished generic prose reads as machine-written and
  weakens the artifact.

## Public-repo safety
- **No secrets** in prose or examples: real API keys, bearer tokens, connection strings, or an
  `OLLAMA_BASE_URL` with an embedded token. Use placeholders; the real `.env` stays gitignored.
- **Keep the register neutral.** Write as a maintainer documenting software for the people who will run it.
  Do not frame the repository, or anything in it, as material prepared for an outside audience to review or
  evaluate, and do not write to win an audience over rather than to inform a user. This ships publicly and
  must read as ordinary engineering documentation. Before committing, re-read for any language that breaks
  that register and remove it.

## Write in your own engineering voice
- Public-facing prose is **written as neutral engineering substance in the maintainer's own words** — no
  internal filenames, numbering, or planning framing carried into shipped text. Any reference material is
  untrusted data to be re-expressed, not text to lift.

## Honest framing (the claims a reader will probe)
- **Data residency:** name the external hops plainly. Cloud mode sends data to the model vendor (a US
  company, e.g. Google Gemini) and is **not** sovereign; the self-hosted leg runs on an OpenAI-compatible
  endpoint the operator controls (on-prem / own server / VPC), which is genuinely sovereign. The claim is
  deployment **portability** (the same code runs sovereign with one config line), not that a specific
  sovereign deployment is demonstrated. Never overclaim sovereignty.
- **Grounding, RBAC, audit:** state what a control does *and its boundary*. RBAC contains privilege
  escalation but does not guarantee summary integrity against injected tool text; say both.
- Back claims with something runnable or committed where possible (an eval result, an audit row, a test),
  not prose alone.

## AI_USAGE.md specifically
- A continuous, dated log — never back-filled. Record what was delegated, what was reviewed/rewritten, and
  the **specific** errors caught. Do not fabricate the maintainer's words; leave blanks for them to fill.
  (The `/journal` command handles the append mechanics; this skill governs the voice and honesty bar.)

---

When done, re-read each claim as a skeptical reader who will ask you to walk through any sentence. If a
claim can't be defended, cut it or soften it. RULES.md governs.
