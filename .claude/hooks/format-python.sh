#!/usr/bin/env bash
# PostToolUse hook (matcher: Edit|Write).
# Reads the tool-call JSON from stdin, and if the edited file is a Python file,
# runs ruff --fix then black on that single file. It is intentionally best-effort:
# it never fails the edit, and no-ops cleanly when the tools are not installed yet.
set -euo pipefail

input="$(cat)"

# Parse tool_input.file_path with python3 (jq may not be present).
file_path="$(
  printf '%s' "$input" | python3 -c \
    'import sys, json; d = json.load(sys.stdin); print(d.get("tool_input", {}).get("file_path", ""))' \
    2>/dev/null || true
)"

# Only act on Python files that exist on disk.
case "$file_path" in
  *.py) ;;
  *) exit 0 ;;
esac
[ -f "$file_path" ] || exit 0

# Format in place; swallow errors so a missing tool or a lint finding never blocks the edit.
if command -v ruff >/dev/null 2>&1; then
  ruff check --fix "$file_path" >/dev/null 2>&1 || true
fi
if command -v black >/dev/null 2>&1; then
  black "$file_path" >/dev/null 2>&1 || true
fi

exit 0
