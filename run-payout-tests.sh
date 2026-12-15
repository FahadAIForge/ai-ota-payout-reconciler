#!/bin/bash
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
URL="${PAYOUT_URL:-http://localhost:5678/webhook/payout-check}"
run_one() {
  local key="$1"; local payload="$DIR/tests/test-${key}.json"; local out="$DIR/tests/test-${key}-response.json"
  echo "=== TEST $key $(TZ=America/Los_Angeles date '+%H:%M:%S PST') ==="
  local code start end elapsed
  start=$(date +%s)
  code=$(curl -s -o "$out" -w "%{http_code}" --max-time 240 -X POST "$URL" -H "Content-Type: application/json" --data @"$payload")
  end=$(date +%s); elapsed=$((end - start))
  echo "HTTP $code in ${elapsed}s"
  if [ "$code" = "200" ]; then python3 - "$out" <<'PYEOF'
import json, sys
d = json.load(open(sys.argv[1]))
print("ranking:", d.get("ranking"), "counts:", d.get("counts"), "owed:", d.get("total_money_owed"), "clawback:", d.get("total_clawback_risk"))
for b in d.get("bookings", []):
    print(" ", b["booking_id"], "room", b.get("room_amount"), "tax", b.get("tax_amount"), b.get("commission_pct"), "% exp", b.get("expected_payout"), "recv", b.get("payout_received"), "owed", b.get("amount_owed"), "claw", b.get("clawback_amount"), b.get("tier"), "rank", b.get("rank"), "| note:", (b.get("dispute_note") or "-")[:220])
PYEOF
  else echo "FAILED - see $out"; head -c 500 "$out"; echo; fi
}
if [ $# -gt 0 ]; then for k in "$@"; do run_one "$k"; done; else
run_one T2; sleep 75; run_one T1; sleep 75; run_one T3; sleep 75; run_one T4; sleep 75; run_one T5
fi
