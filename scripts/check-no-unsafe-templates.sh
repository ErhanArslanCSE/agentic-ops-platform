#!/usr/bin/env bash
# check-no-unsafe-templates.sh — the no-live-markup-channel safety gate.
#
# The load-bearing invariant of the generative-UI layer: untrusted model/tool/DB content reaches
# the browser ONLY as autoescaped, named template fields — there is no channel that emits it as
# live markup. Two things would break that, so this gate fails the build on either:
#
#   1. a `|safe` filter used in any Jinja template (app/templates/**), which marks a value as
#      already-safe and disables escaping for it. Prose that merely MENTIONS the word inside a
#      `{# ... #}` comment (e.g. "Never use |safe") is fine — comments are stripped first, so a
#      real filter use is caught even when split across lines, and comments never false-positive.
#   2. a Python-side bypass in app/ or core/: `Markup(...)` (markupsafe's escape-hatch) or an import
#      of an HTML/markdown renderer (markdown, mistune, markdown2, commonmark, bleach) — any of
#      which could turn `answer` or a component field into live markup without ever touching a
#      template. None exist today; the gate keeps it that way against future edits.
#
# Pure stdlib (python3) — no third-party import — so it runs identically on a fresh clone and in
# pre-commit (`language: system`). Exit 0 = clean; exit 1 = a channel was found (fail the build).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

python3 - "$ROOT" <<'PY'
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
failures: list[str] = []

# --- 1. `|safe` filter in any template (comment-stripped, so multi-line uses are caught) ---
comment = re.compile(r"\{#.*?#\}", re.DOTALL)          # {# ... #}, including multi-line
safe_filter = re.compile(r"\|\s*safe\b")                # `| safe` in filter position
for tpl in sorted((root / "app" / "templates").rglob("*.html")):
    stripped = comment.sub(" ", tpl.read_text(encoding="utf-8"))
    if safe_filter.search(stripped):
        rel = tpl.relative_to(root)
        failures.append(f"{rel}: applies the `|safe` filter — disables autoescape for that value")

# --- 2. Python-side markup bypass in app/ or core/ ---
markup_call = re.compile(r"\bMarkup\s*\(")
md_import = re.compile(r"^\s*(?:import|from)\s+(markdown2?|mistune|commonmark|bleach)\b", re.MULTILINE)
for pkg in ("app", "core"):
    for py in sorted((root / pkg).rglob("*.py")):
        text = py.read_text(encoding="utf-8")
        rel = py.relative_to(root)
        if markup_call.search(text):
            failures.append(f"{rel}: uses `Markup(...)` — a live-markup escape hatch")
        if md_import.search(text):
            failures.append(f"{rel}: imports an HTML/markdown renderer — a live-markup channel")

if failures:
    sys.stderr.write("FAIL: a live-markup channel was found — the no-markup-channel invariant is broken:\n")
    for f in failures:
        sys.stderr.write(f"  - {f}\n")
    sys.exit(1)

print("OK: no `|safe` filter and no Markup()/markdown channel in app/ or core/.")
PY
