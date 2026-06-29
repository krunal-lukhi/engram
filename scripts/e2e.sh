#!/usr/bin/env bash
# End-to-end smoke test for the Learning Assistant (Phase 0).
# Exercises the real data path (capture -> ingest -> read) and the durability
# spine (interrupt -> resume). Requires the backend running on :8000.
#
# Usage: ./scripts/e2e.sh [BACKEND_URL]
set -euo pipefail
BASE="${1:-http://localhost:8000}"
jq_or_cat() { if command -v jq >/dev/null; then jq; else python3 -m json.tool; fi; }

echo "==> 1. Health"
curl -fsS "$BASE/health" | jq_or_cat

echo; echo "==> 2. Ingest a batch (article + search + llm_chat)"
curl -fsS -X POST "$BASE/ingest" -H 'content-type: application/json' -d '{
  "events": [
    {"type":"article","url":"https://ex.com/attention","title":"Attention Is All You Need","client_id":"e2e-a-'"$RANDOM"'","payload":{"text":"Self-attention lets a model weigh all tokens in parallel.","meta":{"reading_seconds":120,"scroll_depth":0.9}}},
    {"type":"search","url":"https://www.google.com/search?q=fsrs+algorithm","client_id":"e2e-s-'"$RANDOM"'","payload":{"query":"fsrs algorithm","clicked":["https://github.com/open-spaced-repetition"]}},
    {"type":"llm_chat","url":"https://chatgpt.com/c/x","title":"spaced repetition","client_id":"e2e-c-'"$RANDOM"'","payload":{"turns":[{"role":"user","text":"what is SM-2?"},{"role":"assistant","text":"An early spaced-repetition scheduling algorithm."}]}}
  ]}' | jq_or_cat

echo; echo "==> 3. Idempotency: re-send one event (expect it in duplicates)"
curl -fsS -X POST "$BASE/ingest" -H 'content-type: application/json' -d '{
  "events":[{"type":"article","url":"https://ex.com/dup","title":"dup","client_id":"e2e-fixed","payload":{"text":"x"}}]}' | jq_or_cat
curl -fsS -X POST "$BASE/ingest" -H 'content-type: application/json' -d '{
  "events":[{"type":"article","url":"https://ex.com/dup","title":"dup","client_id":"e2e-fixed","payload":{"text":"x"}}]}' | jq_or_cat

echo; echo "==> 4. Read back recent captures (this is what the dashboard shows)"
curl -fsS "$BASE/captures" | jq_or_cat | head -40

echo; echo "==> 5. Durability: start a run -> it pauses at the human-approval gate"
START=$(curl -fsS -X POST "$BASE/demo/start" -H 'content-type: application/json' -d '{"topic":"end-to-end test"}')
echo "$START" | jq_or_cat
TID=$(echo "$START" | python3 -c 'import sys,json;print(json.load(sys.stdin)["thread_id"])')

echo; echo "==> 6. Resume the run with approve=true -> finishes from checkpoint"
curl -fsS -X POST "$BASE/demo/resume" -H 'content-type: application/json' -d "{\"thread_id\":\"$TID\",\"approve\":true}" | jq_or_cat

echo; echo "==> DONE. Open the dashboard at http://localhost:5173 to see it visually."
