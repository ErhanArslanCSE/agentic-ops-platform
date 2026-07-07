#!/usr/bin/env bash
# check-core-seam.sh — enforce the core/ ↔ domains/ seam (architecture.md §7, CLAUDE.md §3).
#
# core/ is domain-free: nothing under it may name a domain. A plain `import domains.{DOMAIN}`
# is the ceiling and lives in app/ or a bootstrap, never in core/. This grep proves the rule
# by construction. It is wired into CI so the seam can't quietly erode.
#
# Exit 0 = clean (no domain terms in core/). Exit 1 = a hit was found (fail the build).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Domain terms that must never appear in core/, case-insensitive. `issue(?!r)` matches
# issue / issues / issue_updates / issue_id but NOT "issuer" / "JWT_ISSUER" — a
# legitimate OIDC term core/auth will use for JWT `iss` validation (step 04). The
# negative lookahead needs PCRE (grep -P); the Linux dev box and CI (ubuntu) both have
# GNU grep, so this is portable for where the check actually runs.
PATTERN='acme|customer|issue(?!r)'

# grep exit codes: 0 = a match was found (a domain term leaked into core/ → FAIL),
# 1 = no match (clean). The `if` guards $? so `set -e` does not abort on the clean
# (exit-1) case; we fall through to the OK line. -r recursive, -n line numbers,
# -i case-insensitive, -P Perl-compatible regex, -I skip binary (compiled .pyc bytecode
# would otherwise false-positive), and skip the __pycache__ artifact dir.
if hits="$(grep -rnIiP --exclude-dir=__pycache__ "$PATTERN" "$ROOT/core" 2>/dev/null)"; then
  echo "FAIL: domain term(s) found in core/ — the seam is domain-free:" >&2
  echo "$hits" >&2
  exit 1
fi

echo "OK: core/ is domain-free (no match for /$PATTERN/i)."
