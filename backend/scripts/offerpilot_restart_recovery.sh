#!/usr/bin/env bash
set -euo pipefail

ALLOW_LIVE=${OFFERPILOT_RESTART_RECOVERY_ALLOW_LIVE:-}
PORT=${OFFERPILOT_RESTART_RECOVERY_PORT:-18081}
BACKEND_URL="http://127.0.0.1:$PORT"
BACKEND_PID=""
TMP_DIR=""

fail() {
  printf 'Restart recovery failed: %s\n' "$1" >&2
  exit 1
}

stop_backend() {
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill -TERM -- "-$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
  BACKEND_PID=""
}

cleanup() {
  stop_backend
  [[ -z "$TMP_DIR" ]] || rm -rf -- "$TMP_DIR"
}
trap cleanup EXIT INT TERM

[[ "$ALLOW_LIVE" == "1" ]] || fail 'set OFFERPILOT_RESTART_RECOVERY_ALLOW_LIVE=1 to authorize live configured-model calls'
[[ "$PORT" =~ ^[0-9]+$ ]] && (( PORT >= 1024 && PORT <= 65535 )) || fail 'isolated port must be an integer from 1024 through 65535'
command -v curl >/dev/null || fail 'curl is unavailable'
command -v uv >/dev/null || fail 'uv is unavailable'
python - "$PORT" <<'PY' || fail 'isolated backend port is already in use; refusing to manage a process this script did not start'
import socket, sys
with socket.socket() as probe:
    probe.bind(("127.0.0.1", int(sys.argv[1])))
PY

TMP_DIR=$(mktemp -d)
chmod 700 "$TMP_DIR"
RUN_ID=$(python - <<'PY'
import secrets
print(secrets.token_hex(8))
PY
)

request() {
  local method=$1 path=$2 output=$3 body=${4:-}
  local args=(--noproxy '*' --silent --show-error --fail --max-time 300 -X "$method" -o "$output")
  if [[ -n "$body" ]]; then
    args+=(-H 'Content-Type: application/json' --data-binary "$body")
  fi
  if [[ -n "${OFFERPILOT_API_KEY:-}" ]]; then
    printf 'header = "Authorization: Bearer %s"\n' "$OFFERPILOT_API_KEY" |
      curl --config - "${args[@]}" "$BACKEND_URL$path"
  else
    curl "${args[@]}" "$BACKEND_URL$path"
  fi
}

wait_ready() {
  for _ in $(seq 1 120); do
    if curl --noproxy '*' --silent --fail --max-time 2 "$BACKEND_URL/health/ready" >/dev/null 2>&1; then return 0; fi
    kill -0 "$BACKEND_PID" 2>/dev/null || fail 'verifier-owned backend exited before readiness'
    sleep 1
  done
  fail 'verifier-owned backend did not become ready within 120 seconds'
}

start_backend() {
  OFFERPILOT_HOST=127.0.0.1 OFFERPILOT_PORT="$PORT" OFFERPILOT_DB_PATH="$TMP_DIR/recovery.db" \
    setsid uv run python run_offerpilot.py >"$TMP_DIR/backend.log" 2>&1 &
  BACKEND_PID=$!
  wait_ready
}

start_backend
start_body=$(python - "$RUN_ID" <<'PY'
import json, sys
print(json.dumps({
    "action": "start", "clientSessionId": "restart-recovery-" + sys.argv[1],
    "config": {"focus": "mixed", "difficulty": "easy", "questionCount": 1, "language": "zh-CN", "feedbackMode": "after_each"},
    "materials": {"resume": {"name": "recovery", "text": "Python API engineer; owns transactions, idempotency, and recovery verification."}},
}, separators=(",", ":")))
PY
)
request POST /api/interview "$TMP_DIR/start.json" "$start_body"
read -r interview_id question_id < <(python - "$TMP_DIR/start.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
print(data["interviewId"], data["question"]["id"])
PY
)
answer_body=$(python - "$RUN_ID" "$interview_id" "$question_id" <<'PY'
import json, sys
print(json.dumps({
    "action": "answer", "interviewId": sys.argv[2], "questionId": sys.argv[3],
    "clientAnswerId": "restart-answer-" + sys.argv[1],
    "answer": {"text": "I define the consistency boundary and verify restart recovery with durable events.", "inputMode": "text"},
}, separators=(",", ":")))
PY
)
request POST /api/interview "$TMP_DIR/answer.json" "$answer_body"

stop_backend
start_backend
request GET "/api/v1/interviews/$interview_id" "$TMP_DIR/snapshot.json"
request GET "/api/v1/interviews/$interview_id/review" "$TMP_DIR/review.json"
request GET "/api/v1/interviews/$interview_id/events?after=0&limit=100" "$TMP_DIR/events.json"

python - "$interview_id" "$question_id" "$TMP_DIR/snapshot.json" "$TMP_DIR/review.json" "$TMP_DIR/events.json" <<'PY'
import json, sys
interview_id, question_id = sys.argv[1:3]
snapshot, review, events = [json.load(open(path, encoding="utf-8")) for path in sys.argv[3:]]
if snapshot.get("interviewId") != interview_id or review.get("interviewId") != interview_id or events.get("interviewId") != interview_id:
    raise SystemExit("recovered interview identifiers are inconsistent")
snapshot_turns, review_turns = snapshot.get("turns", []), review.get("turns", [])
if len(snapshot_turns) != 1 or len(review_turns) != 1:
    raise SystemExit("recovered turn counts are inconsistent")
if snapshot_turns[0].get("question", {}).get("id") != question_id or review_turns[0].get("question", {}).get("id") != question_id:
    raise SystemExit("recovered question identifiers are inconsistent")
event_rows = events.get("events", [])
if not event_rows or not any(row.get("type") == "answer.committed" for row in event_rows):
    raise SystemExit("recovered event stream is missing the committed answer")
if any(not isinstance(row.get("eventId"), str) or not row["eventId"] for row in event_rows):
    raise SystemExit("recovered event identifiers are invalid")
print(f"Restart recovery passed: turns=1, events={len(event_rows)}, snapshot=200, review=200, event_status=200")
PY
