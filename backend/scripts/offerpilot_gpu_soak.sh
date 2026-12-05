#!/usr/bin/env bash
set -euo pipefail

BACKEND_URL=${OFFERPILOT_SOAK_BACKEND_URL:-http://127.0.0.1:18082}
MEMORY_TOLERANCE_MIB=${OFFERPILOT_GPU_MEMORY_TOLERANCE_MIB:-512}
ALLOW_LIVE=${OFFERPILOT_GPU_SOAK_ALLOW_LIVE:-}
BACKEND_PID=""
TMP_DIR=""
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

fail() {
  printf 'GPU soak failed: %s\n' "$1" >&2
  exit 1
}

cleanup() {
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill -TERM -- "-$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
  [[ -z "$TMP_DIR" ]] || rm -rf -- "$TMP_DIR"
}
trap cleanup EXIT INT TERM

if [[ "${1:-}" == "--verify" && "$#" == "3" ]]; then
  exec python "$SCRIPT_DIR/offerpilot_soak_verify.py" "$2" "$3"
fi
if [[ "${1:-}" == "--preflight" && "$#" == "1" ]]; then
  exec python "$SCRIPT_DIR/offerpilot_soak_verify.py" target "$BACKEND_URL"
fi
[[ "$#" == "0" ]] || fail 'unknown arguments'
[[ "$ALLOW_LIVE" == "1" ]] || fail 'set OFFERPILOT_GPU_SOAK_ALLOW_LIVE=1 to authorize live configured-model calls'
command -v nvidia-smi >/dev/null || fail 'nvidia-smi is unavailable'
command -v curl >/dev/null || fail 'curl is unavailable'
command -v uv >/dev/null || fail 'uv is unavailable'
[[ "$MEMORY_TOLERANCE_MIB" =~ ^[0-9]+$ ]] || fail 'memory tolerance must be a non-negative integer'
BACKEND_PORT=$(python "$SCRIPT_DIR/offerpilot_soak_verify.py" target "$BACKEND_URL")
case "${OFFERPILOT_API_KEY:-}" in
  *$'\n'*|*$'\r'*|*'"'*|*'\'*) fail 'API key cannot be safely passed to curl configuration' ;;
esac

TMP_DIR=$(mktemp -d)
chmod 700 "$TMP_DIR"

gpu_snapshot() {
  local label=$1
  local output="$TMP_DIR/gpu-$label.csv"
  nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits >"$output"
}

capture_owned_processes() {
  python "$SCRIPT_DIR/offerpilot_soak_verify.py" owned "$BACKEND_URL" "$BACKEND_PID"
  python "$SCRIPT_DIR/offerpilot_soak_verify.py" pids "$BACKEND_PID" >"$TMP_DIR/owned-pids.txt"
}

post_json() {
  local path=$1
  local body=$2
  python "$SCRIPT_DIR/offerpilot_soak_verify.py" owned "$BACKEND_URL" "$BACKEND_PID"
  if [[ -n "${OFFERPILOT_API_KEY:-}" ]]; then
    printf 'header = "Authorization: Bearer %s"\n' "$OFFERPILOT_API_KEY" |
      curl --config - --noproxy '*' --silent --show-error --fail --max-time 300 \
        -H 'Content-Type: application/json' --data-binary "$body" "$BACKEND_URL$path"
  else
    curl --noproxy '*' --silent --show-error --fail --max-time 300 \
      -H 'Content-Type: application/json' --data-binary "$body" "$BACKEND_URL$path"
  fi
}

wait_ready() {
  for _ in $(seq 1 120); do
    if curl --noproxy '*' --silent --fail --max-time 2 "$BACKEND_URL/health/ready" >"$TMP_DIR/health.json" 2>/dev/null; then
      python "$SCRIPT_DIR/offerpilot_soak_verify.py" owned "$BACKEND_URL" "$BACKEND_PID"
      python "$SCRIPT_DIR/offerpilot_soak_verify.py" health "$TMP_DIR/health.json"
      return 0
    fi
    kill -0 "$BACKEND_PID" 2>/dev/null || fail 'backend exited before readiness'
    sleep 1
  done
  fail 'backend did not become ready within 120 seconds'
}

gpu_snapshot before_startup
cd -- "$SCRIPT_DIR/.."
OFFERPILOT_HOST=127.0.0.1 OFFERPILOT_PORT="$BACKEND_PORT" OFFERPILOT_DB_PATH="$TMP_DIR/soak.db" \
  setsid uv run python run_offerpilot.py >"$TMP_DIR/backend.log" 2>&1 &
BACKEND_PID=$!
wait_ready
capture_owned_processes
gpu_snapshot initialized

RUN_ID=$(python - <<'PY'
import secrets
print(secrets.token_hex(8))
PY
)

for index in $(seq 1 10); do
  post_json /api/chat "{\"message\":\"GPU soak chat $index: explain one API reliability principle briefly.\"}" >"$TMP_DIR/chat.sse"
  python "$SCRIPT_DIR/offerpilot_soak_verify.py" chat "$TMP_DIR/chat.sse"
done
gpu_snapshot after_chat

resume='候选人参与 Python API、SQLite 事务、幂等与恢复测试，负责设计、实现和故障验证。'
for _ in $(seq 1 5); do
  post_json /api/resume/diagnose "{\"content\":\"$resume\",\"images\":[]}" >"$TMP_DIR/resume.json"
  python "$SCRIPT_DIR/offerpilot_soak_verify.py" resume "$TMP_DIR/resume.json"
done
gpu_snapshot after_resume

for index in $(seq 1 3); do
  start_file="$TMP_DIR/interview-$index-start.json"
  answer_file="$TMP_DIR/interview-$index-answer.json"
  post_json /api/interview "{\"action\":\"start\",\"clientSessionId\":\"gpu-soak-$RUN_ID-$index\",\"config\":{\"focus\":\"mixed\",\"difficulty\":\"easy\",\"questionCount\":1,\"language\":\"zh-CN\",\"feedbackMode\":\"after_each\"},\"materials\":{\"resume\":{\"name\":\"soak\",\"text\":\"$resume\"}}}" >"$start_file"
  python "$SCRIPT_DIR/offerpilot_soak_verify.py" start "$start_file"
  read -r interview_id question_id < <(python - "$start_file" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
print(data["interviewId"], data["question"]["id"])
PY
  )
  post_json /api/interview "{\"action\":\"answer\",\"interviewId\":\"$interview_id\",\"questionId\":\"$question_id\",\"clientAnswerId\":\"gpu-soak-answer-$RUN_ID-$index\",\"answer\":{\"text\":\"I owned the transaction boundary and verified recovery with fault injection.\",\"inputMode\":\"text\"}}" >"$answer_file"
  python "$SCRIPT_DIR/offerpilot_soak_verify.py" answer "$answer_file"
  post_json /api/interview "{\"action\":\"report\",\"interviewId\":\"$interview_id\"}" >"$TMP_DIR/report.json"
  python "$SCRIPT_DIR/offerpilot_soak_verify.py" report "$TMP_DIR/report.json"
done
gpu_snapshot after_interviews

capture_owned_processes
python "$SCRIPT_DIR/offerpilot_gpu_analyze.py" \
  "$TMP_DIR/gpu-before_startup.csv" "$TMP_DIR/owned-pids.txt" "$MEMORY_TOLERANCE_MIB" \
  "$TMP_DIR/gpu-initialized.csv" "$TMP_DIR/gpu-after_chat.csv" \
  "$TMP_DIR/gpu-after_resume.csv" "$TMP_DIR/gpu-after_interviews.csv"
