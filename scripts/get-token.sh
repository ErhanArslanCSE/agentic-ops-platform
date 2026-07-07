#!/usr/bin/env bash
# get-token.sh — obtain a Keycloak access token via the Direct Access (password) grant.
#
# Usage:  scripts/get-token.sh <user> [password]
#   <user>      one of: sales | support | admin   (dev test users in keycloak/realm.json)
#   [password]  optional; defaults to "<user>-dev-throwaway" (the dev-only realm creds)
#
# Env:
#   KC_URL   host-reachable Keycloak base URL. Default http://localhost:8080.
#            (On a machine where 8080 is taken, the dev override maps it — e.g.
#             KC_URL=http://localhost:18080 scripts/get-token.sh sales)
#
# Prints the raw access token to stdout (nothing else), so it composes:
#   TOKEN=$(scripts/get-token.sh sales)
#
# acme-app is a PUBLIC client (password grant, demo-only) — no client secret is sent.
set -euo pipefail

USER_NAME="${1:?usage: get-token.sh <user> [password]}"
PASSWORD="${2:-${USER_NAME}-dev-throwaway}"
KC_URL="${KC_URL:-http://localhost:8080}"
REALM="${KEYCLOAK_REALM:-acme}"
CLIENT_ID="${KEYCLOAK_CLIENT_ID:-acme-app}"

TOKEN_ENDPOINT="${KC_URL}/realms/${REALM}/protocol/openid-connect/token"

response="$(curl -fsS -X POST "$TOKEN_ENDPOINT" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'grant_type=password' \
  --data-urlencode "client_id=${CLIENT_ID}" \
  --data-urlencode "username=${USER_NAME}" \
  --data-urlencode "password=${PASSWORD}")"

# Extract access_token without assuming jq is installed.
python3 -c 'import sys, json; print(json.load(sys.stdin)["access_token"])' <<<"$response"
