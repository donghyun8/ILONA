#!/usr/bin/env bash
set -u

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${DROWSY_PYTHON:-$PROJECT_ROOT/.venv/bin/python}"
RUN_ID="${DROWSY_RUNTIME_TEST_RUN_ID:-$(date +%Y%m%d_%H%M%S)}"
LOG_DIR="${DROWSY_RUNTIME_TEST_LOG_DIR:-$PROJECT_ROOT/logs/drowsy_runtime_$RUN_ID}"
PORT="${ILONA_ORIN_PORT:-8000}"

mkdir -p "$LOG_DIR"

cleanup() {
  if [[ -n "${RUNTIME_PID:-}" ]] && kill -0 "$RUNTIME_PID" 2>/dev/null; then
    kill -TERM "$RUNTIME_PID"
    wait "$RUNTIME_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

export ILONA_EDGE_VOICE_ENABLED=0
export ILONA_VOICE_WS_URL=
export ILONA_CALIBRATION_AUTO_READY=1
export ILONA_CAMERA_SOURCE="${ILONA_CAMERA_SOURCE:-0}"

"$PYTHON_BIN" "$PROJECT_ROOT/orin_runtime.py" \
  > "$LOG_DIR/runtime_stdout.log" \
  2> "$LOG_DIR/runtime_stderr.log" &
RUNTIME_PID=$!
echo "$RUNTIME_PID" > "$LOG_DIR/runtime.pid"

READY=0
for _ in $(seq 1 30); do
  if curl -fsS --max-time 1 \
    "http://127.0.0.1:$PORT/api/health" \
    > "$LOG_DIR/health.json"; then
    READY=1
    break
  fi
  sleep 1
done

if [[ "$READY" -ne 1 ]]; then
  echo "runtime API did not become ready" > "$LOG_DIR/result.txt"
  exit 1
fi

curl -fsS --max-time 2 \
  "http://127.0.0.1:$PORT/api/orin/status" \
  > "$LOG_DIR/orin_status.json"
curl -fsS --max-time 2 \
  "http://127.0.0.1:$PORT/api/orin/performance" \
  > "$LOG_DIR/orin_performance.json"

sleep "${DROWSY_RUNTIME_OBSERVE_SEC:-5}"

curl -fsS --max-time 2 \
  "http://127.0.0.1:$PORT/api/health" \
  > "$LOG_DIR/health_after.json"
curl -fsS --max-time 2 \
  "http://127.0.0.1:$PORT/api/orin/performance" \
  > "$LOG_DIR/orin_performance_after.json"

echo "ok" > "$LOG_DIR/result.txt"
echo "$LOG_DIR"
