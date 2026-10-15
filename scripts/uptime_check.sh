#!/usr/bin/env bash
# Uptime check for the Fanap web service. Exits non-zero when the site is down.
#
# Probes two URLs:
#   - the Render origin (*.onrender.com): the app 301s it to the canonical host,
#     so a 3xx here proves the Flask app itself is serving. Checked first because
#     it bypasses the custom domain's Cloudflare bot challenges, which can serve
#     CI runners a 403 while the site is fine.
#   - the public domain: catches DNS / custom-domain breakage.
#
# A Render-suspended service answers 503 with `x-render-routing: suspend`; the
# reason (e.g. billing) is only in the Render dashboard. That went unnoticed for
# two months in 2026 because every other alert ran on the suspended platform.
#
# Usage: scripts/uptime_check.sh   (override URLs via ORIGIN_URL / PUBLIC_URL)
set -uo pipefail

ORIGIN_URL="${ORIGIN_URL:-https://fanap.onrender.com/}"
PUBLIC_URL="${PUBLIC_URL:-https://fanap.sbs/}"
ATTEMPTS="${ATTEMPTS:-3}"
RETRY_DELAY="${RETRY_DELAY:-30}"
UA="Mozilla/5.0 (compatible; fanap-uptime-check/1.0)"

report="${REPORT_FILE:-/dev/null}"
: > "$report"
failed=0

# probe URL ACCEPT_REGEX: retry up to ATTEMPTS times; succeed on a matching status.
probe() {
  local url="$1" accept="$2" code headers routing=""
  for ((i = 1; i <= ATTEMPTS; i++)); do
    headers=$(curl -sS -o /dev/null -D - -A "$UA" --max-time 30 "$url" 2>&1)
    code=$(printf '%s\n' "$headers" | awk 'toupper($1) ~ /^HTTP/ {c=$2} END {print c}')
    routing=$(printf '%s\n' "$headers" | awk -F': ' 'tolower($1)=="x-render-routing" {print $2}' | tr -d '\r')
    if [[ "$code" =~ $accept ]]; then
      echo "UP    $url -> $code"
      return 0
    fi
    echo "retry $i/$ATTEMPTS $url -> ${code:-no response}${routing:+ (x-render-routing: $routing)}"
    ((i < ATTEMPTS)) && sleep "$RETRY_DELAY"
  done
  local line="DOWN  $url -> ${code:-no response}"
  [[ -n "$routing" ]] && line+=" (x-render-routing: $routing)"
  [[ "$routing" == suspend* ]] && line+=" — Render has SUSPENDED the service; check Render dashboard > Billing"
  echo "$line" | tee -a "$report"
  return 1
}

# Origin: the app's canonical-host redirect (301) or a direct 200 both mean up.
probe "$ORIGIN_URL" '^(2|3)[0-9][0-9]$' || failed=1
# Public: 403 is tolerated (Cloudflare bot challenge to CI IPs); the origin
# probe above is the authority on whether the app is serving.
probe "$PUBLIC_URL" '^(2|3)[0-9][0-9]$|^403$' || failed=1

exit "$failed"
