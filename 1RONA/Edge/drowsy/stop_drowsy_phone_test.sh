#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="$PROJECT_ROOT/logs/drowsy_phone_test/orin_runtime.pid"
LOGGER_PID_FILE="$PROJECT_ROOT/logs/drowsy_phone_test/status_logger.pid"
HTTPS_PID_FILE="$PROJECT_ROOT/logs/drowsy_phone_test/https_proxy.pid"

stop_pid_file() {
  local pid_file="$1"
  local label="$2"
  [[ -f "$pid_file" ]] || return 0
  local process_pid
  process_pid="$(cat "$pid_file")"
  if kill -0 "$process_pid" 2>/dev/null; then
    kill -TERM -- "-$process_pid" 2>/dev/null \
      || kill -TERM "$process_pid" 2>/dev/null \
      || true
  fi
  rm -f "$pid_file"
  echo "$label stopped: pid=$process_pid"
}

# Runtime PID가 유실돼도 TLS 프록시와 상태 로거가 남지 않도록 먼저 정리한다.
stop_pid_file "$HTTPS_PID_FILE" "https proxy"

if [[ ! -f "$PID_FILE" ]]; then
  stop_pid_file "$LOGGER_PID_FILE" "status logger"
  echo "not running"
  exit 0
fi

RUNTIME_PID="$(cat "$PID_FILE")"
if kill -0 "$RUNTIME_PID" 2>/dev/null; then
  kill -TERM -- "-$RUNTIME_PID" 2>/dev/null \
    || kill -TERM "$RUNTIME_PID"
  for _ in $(seq 1 20); do
    if ! kill -0 "$RUNTIME_PID" 2>/dev/null; then
      break
    fi
    sleep 0.25
  done
  if kill -0 "$RUNTIME_PID" 2>/dev/null; then
    echo "graceful shutdown timed out; forcing process group: pid=$RUNTIME_PID" >&2
    kill -KILL -- "-$RUNTIME_PID" 2>/dev/null \
      || kill -KILL "$RUNTIME_PID"
    for _ in $(seq 1 20); do
      if ! kill -0 "$RUNTIME_PID" 2>/dev/null; then
        break
      fi
      sleep 0.1
    done
  fi
  if kill -0 "$RUNTIME_PID" 2>/dev/null; then
    echo "failed to stop runtime: pid=$RUNTIME_PID" >&2
    exit 1
  fi
fi

rm -f "$PID_FILE"
if [[ -f "$LOGGER_PID_FILE" ]]; then
  LOGGER_PID="$(cat "$LOGGER_PID_FILE")"
  kill -TERM "$LOGGER_PID" 2>/dev/null || true
  rm -f "$LOGGER_PID_FILE"
fi
echo "stopped: pid=$RUNTIME_PID"
