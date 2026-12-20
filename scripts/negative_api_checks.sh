#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${1:-http://127.0.0.1:8000}"
PASSWORD="${STUDIO_PASSWORD:-}"
CHECK_CAP="${CHECK_DAILY_CAP:-0}"

if [[ "$BASE_URL" == */ ]]; then
  BASE_URL="${BASE_URL%/}"
fi

pass_count=0
fail_count=0

say() { printf '%s\n' "$*"; }
pass() { pass_count=$((pass_count + 1)); say "✅ $*"; }
fail() { fail_count=$((fail_count + 1)); say "❌ $*"; }

request() {
  # usage: request METHOD PATH [JSON_BODY] [AUTH_MODE]
  # AUTH_MODE: with|without|auto (default auto)
  local method="$1"
  local path="$2"
  local body="${3:-}"
  local auth_mode="${4:-auto}"
  local tmp
  tmp="$(mktemp)"

  local -a headers
  headers=("-H" "Content-Type: application/json")

  if [[ "$auth_mode" == "with" ]]; then
    headers+=("-H" "X-Studio-Password: ${PASSWORD}")
  elif [[ "$auth_mode" == "auto" && -n "$PASSWORD" ]]; then
    headers+=("-H" "X-Studio-Password: ${PASSWORD}")
  fi

  local code
  if [[ -n "$body" ]]; then
    code="$(curl -sS -o "$tmp" -w '%{http_code}' -X "$method" "${BASE_URL}${path}" "${headers[@]}" -d "$body")"
  else
    code="$(curl -sS -o "$tmp" -w '%{http_code}' -X "$method" "${BASE_URL}${path}" "${headers[@]}")"
  fi

  printf '%s\n%s\n' "$code" "$tmp"
}

expect_status() {
  local name="$1"
  local got="$2"
  local want="$3"
  local body_file="$4"
  if [[ "$got" == "$want" ]]; then
    pass "$name (status $got)"
  else
    fail "$name (expected $want, got $got)"
    say "   body: $(cat "$body_file")"
  fi
}

say "Running negative API checks against ${BASE_URL}"

# 0) Server reachable
read -r code body < <(request GET "/")
if [[ "$code" == "200" ]]; then
  pass "Server reachable"
else
  fail "Server reachable (expected 200, got $code)"
  say "   body: $(cat "$body")"
  say "\nSummary: ${pass_count} passed, ${fail_count} failed"
  exit 1
fi

# 1) Auth behavior
if [[ -n "$PASSWORD" ]]; then
  read -r code body < <(request GET "/api/runs" "" without)
  expect_status "Missing password should be rejected" "$code" "401" "$body"

  read -r code body < <(request GET "/api/runs" "" with)
  expect_status "Valid password should be accepted" "$code" "200" "$body"
else
  read -r code body < <(request GET "/api/runs" "" without)
  expect_status "Open mode allows /api/runs without password" "$code" "200" "$body"
fi

# 2) Invalid brief (empty product)
read -r code body < <(request POST "/api/runs" '{"product":""}')
expect_status "Invalid brief rejected" "$code" "422" "$body"

# 3) Invalid run id format / missing
read -r code body < <(request GET "/api/runs/doesnotexist")
expect_status "Unknown run id rejected" "$code" "404" "$body"

# 4) Path traversal guard
read -r code body < <(request GET "/files/../secret.txt")
expect_status "Path traversal blocked" "$code" "404" "$body"

# 5) Delete while running should conflict (best-effort)
run_payload='{"product":"Delete Conflict Probe","goal":"negative test","target_audience":"qa","tone":"neutral","channels":["instagram"],"constraints":[]}'
read -r code body < <(request POST "/api/runs" "$run_payload")
if [[ "$code" == "202" ]]; then
  run_id="$(sed -n 's/.*"id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$body" | head -1)"
  if [[ -n "$run_id" ]]; then
    read -r dcode dbody < <(request DELETE "/api/runs/${run_id}")
    if [[ "$dcode" == "409" ]]; then
      pass "Deleting running campaign rejected (409)"
    else
      fail "Deleting running campaign rejected (expected 409, got ${dcode})"
      say "   body: $(cat "$dbody")"
    fi
  else
    fail "Delete-running check could not parse run id"
  fi
elif [[ "$code" == "429" ]]; then
  pass "Delete-running check skipped (daily cap already reached)"
else
  fail "Delete-running setup failed (expected 202 or 429, got ${code})"
  say "   body: $(cat "$body")"
fi

# 6) Optional daily cap check (requires cap already near/at limit)
if [[ "$CHECK_CAP" == "1" ]]; then
  cap_payload='{"product":"Daily Cap Probe","goal":"negative test","target_audience":"qa","tone":"neutral","channels":["instagram"],"constraints":[]}'
  read -r code body < <(request POST "/api/runs" "$cap_payload")
  if [[ "$code" == "429" ]]; then
    pass "Daily cap enforced (429)"
  else
    fail "Daily cap not enforced in this attempt (expected 429, got ${code})"
    say "   body: $(cat "$body")"
  fi
fi

say ""
say "Summary: ${pass_count} passed, ${fail_count} failed"
if [[ "$fail_count" -gt 0 ]]; then
  exit 1
fi
