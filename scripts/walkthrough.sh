#!/usr/bin/env bash
# Walk through the check API with curl against a running `veto serve`.
# Usage: make run   (in another terminal), then: scripts/walkthrough.sh
set -euo pipefail

URL="${VETO_URL:-http://127.0.0.1:8080}"
RUN="walkthrough-$(date +%s)"

post() {
  echo "POST $1  $2" >&2
  curl -sS -H 'Content-Type: application/json' -d "$2" "$URL$1"
}

field() {  # field <json> <name>: print a top-level string field without jq
  python3 -c 'import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])' "$1" "$2"
}

echo "1. Look up order A-1001"
lookup=$(post /v1/check "{\"run_id\":\"$RUN\",\"tool\":\"lookup_order\",\"args\":{\"order_id\":\"A-1001\"}}")
echo "$lookup"; echo "   decision: $(field "$lookup" decision)"; echo

echo "2. Report that the lookup succeeded"
code=$(curl -sS -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
  -d '{"status":"succeeded","result":{"order_id":"A-1001","total":42.5}}' \
  "$URL/v1/calls/$(field "$lookup" call_id)/result")
echo "   status: $code"; echo

echo "3. Refund 42.5 on the same order"
refund=$(post /v1/check "{\"run_id\":\"$RUN\",\"tool\":\"issue_refund\",\"args\":{\"order_id\":\"A-1001\",\"amount\":42.5}}")
echo "$refund"; echo "   decision: $(field "$refund" decision)"; echo

echo "4. Refund in a fresh run, with no lookup first"
blocked=$(post /v1/check "{\"run_id\":\"$RUN-fresh\",\"tool\":\"issue_refund\",\"args\":{\"order_id\":\"A-1001\",\"amount\":42.5}}")
echo "$blocked"; echo "   decision: $(field "$blocked" decision)"; echo

echo "5. The run so far"
curl -sS "$URL/v1/runs/$RUN"; echo

[ "$(field "$blocked" decision)" = "block" ] || { echo "expected block" >&2; exit 1; }
echo "ok: allow, $code, allow, block"
