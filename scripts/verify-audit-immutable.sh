#!/usr/bin/env bash
# verify-audit-immutable.sh — prove the audit_log immutability guarantee is REAL, not a word.
#
# It checks, against the running Postgres:
#   1. the app's configured DB user is NOT a superuser and NOT the audit_log owner — a
#      superuser or owner bypasses every REVOKE, which would make the guarantee theatrical;
#   2. that user CAN INSERT into audit_log;
#   3. that user CANNOT UPDATE / DELETE / TRUNCATE audit_log.
#
# Scope: this proves the ROLE's grants (the role named in APP_DATABASE_URL is least-privileged
# and cannot mutate audit_log). It does NOT by itself prove the running app process connects
# as that role — that holds once the app wires APP_DATABASE_URL (step 07+). psql runs inside
# the postgres container over the local socket (trust auth), so grants are what's tested,
# independent of how the app connects. Exit non-zero on any wrong outcome.
set -euo pipefail

COMPOSE="docker compose"
DB="${POSTGRES_DB:-acme}"
OWNER="${POSTGRES_USER:-acme}"

# The app user is whoever APP_DATABASE_URL is configured with (default acme_app). Parsing it
# is deliberate: if APP_DATABASE_URL were pointed at the owner, check 1 fails loudly.
APP_DB_USER="$(printf '%s' "${APP_DATABASE_URL:-}" | sed -n 's#^postgresql://\([^:]*\):.*#\1#p')"
APP_DB_USER="${APP_DB_USER:-acme_app}"

# The user is a DB role name, not end-user input, but validate it before it reaches psql -U
# or any SQL: a value outside this charset is a misconfiguration, not something to run.
if ! printf '%s' "$APP_DB_USER" | grep -qE '^[a-zA-Z_][a-zA-Z0-9_]*$'; then
  echo "FAIL: refusing to test malformed APP DB user: $APP_DB_USER" >&2
  exit 1
fi

psql_owner() { $COMPOSE exec -T postgres psql -U "$OWNER" -d "$DB" -tAc "$1"; }
psql_app() { $COMPOSE exec -T postgres psql -U "$APP_DB_USER" -d "$DB" -tAc "$1"; }

echo "App DB user under test: $APP_DB_USER"
fail=0

# 1a. non-superuser. $APP_DB_USER is safe to interpolate here: it was validated above against
# ^[a-zA-Z_][a-zA-Z0-9_]*$, so it cannot contain a quote or any SQL metacharacter. (psql -c
# does not honour :'var' interpolation, so a validated identifier is the correct approach.)
is_super="$(psql_owner "SELECT rolsuper FROM pg_roles WHERE rolname = '$APP_DB_USER'")" || {
  echo "  FAIL: could not query pg_roles as owner." >&2
  fail=1
  is_super=""
}
if [ "$is_super" = "t" ]; then
  echo "  FAIL: $APP_DB_USER is a SUPERUSER — it bypasses every REVOKE; immutability is theatrical."
  fail=1
elif [ "$is_super" = "f" ]; then
  echo "  OK: $APP_DB_USER is not a superuser."
fi

# 1b. not the audit_log owner
owner_of_audit="$(psql_owner "SELECT tableowner FROM pg_tables WHERE tablename = 'audit_log'")" || {
  echo "  FAIL: could not read audit_log owner." >&2
  fail=1
  owner_of_audit=""
}
if [ "$owner_of_audit" = "$APP_DB_USER" ]; then
  echo "  FAIL: $APP_DB_USER OWNS audit_log — an owner can ALTER/DROP it."
  fail=1
elif [ -n "$owner_of_audit" ]; then
  echo "  OK: $APP_DB_USER does not own audit_log (owner: $owner_of_audit)."
fi

# 2. INSERT must succeed
if psql_app "INSERT INTO audit_log (user_id, role, tool, outcome) VALUES ('probe','probe','verify_audit_immutable','ALLOWED')" >/dev/null 2>&1; then
  echo "  OK: INSERT into audit_log succeeded."
else
  echo "  FAIL: INSERT into audit_log was denied — the app cannot write the trail."
  fail=1
fi

# 3. UPDATE / DELETE / TRUNCATE must all be denied — and specifically by a PERMISSION error,
#    so a connection/other failure can't masquerade as "denied".
assert_denied() {
  local what="$1" sql="$2" out
  if out="$(psql_app "$sql" 2>&1)"; then
    echo "  FAIL: $what on audit_log SUCCEEDED — the audit trail is mutable!"
    fail=1
  elif printf '%s' "$out" | grep -qiE 'permission denied|must be owner'; then
    echo "  OK: $what on audit_log denied (permission)."
  else
    echo "  FAIL: $what on audit_log failed for a NON-permission reason: $out"
    fail=1
  fi
}
assert_denied "UPDATE" "UPDATE audit_log SET outcome = 'DENIED' WHERE tool = 'verify_audit_immutable'"
assert_denied "DELETE" "DELETE FROM audit_log WHERE tool = 'verify_audit_immutable'"
assert_denied "TRUNCATE" "TRUNCATE audit_log"

# Housekeeping: remove the probe row as the owner (the DBA can; the app role cannot — that
# asymmetry is exactly the guarantee). Keeps the check idempotent.
psql_owner "DELETE FROM audit_log WHERE tool = 'verify_audit_immutable'" >/dev/null 2>&1 || true

if [ "$fail" -ne 0 ]; then
  echo "AUDIT IMMUTABILITY: FAILED"
  exit 1
fi
echo "AUDIT IMMUTABILITY: PASSED"
