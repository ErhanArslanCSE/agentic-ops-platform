---
description: Append a dated AI_USAGE.md entry, prompting the maintainer for specifics
argument-hint: "<what you delegated / reviewed or rewrote / hallucinations caught>"
allowed-tools: Read, Edit, Bash(date:*)
---

Append a new dated entry to `AI_USAGE.md`. This is the maintainer's running log;
it is only worth keeping if every entry is real and specific, so:

- Get today's date by running `date +%Y-%m-%d` — never guess it.
- Append; never rewrite or reorder existing entries.
- The entry has three fields: **Delegated**, **Reviewed / rewrote by hand**, and
  **Hallucinations or errors caught**.
- You may fill in objectively-true facts about what happened this step (e.g.
  "AI drafted file X"). You must NOT invent the maintainer's opinions, review
  notes, or wording. If the maintainer did not supply the specifics for a field,
  leave it as an explicit blank (`_(fill in)_`) for them to complete — do not
  fabricate.
- If the argument `$ARGUMENTS` is present, use it as the maintainer's own words
  for the entry. If it is empty, ask the maintainer for the specifics of each
  field before writing, and only write what they give you.

Match the format of the existing entries in `AI_USAGE.md`.
