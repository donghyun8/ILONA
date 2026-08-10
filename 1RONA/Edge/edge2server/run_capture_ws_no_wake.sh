#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

export WS_URL="${WS_URL:-ws://70.12.246.24:8000/ws/voice}"
export INPUT_DEVICE="${INPUT_DEVICE:-Brio}"
export LISTEN_TIMEOUT_MS="${LISTEN_TIMEOUT_MS:-30000}"
export SAVE_TURNS="${SAVE_TURNS:-1}"

mkdir -p "$SCRIPT_DIR/turns"

echo "[TEST] server=$WS_URL"
echo "[TEST] input=$INPUT_DEVICE, listen_timeout=${LISTEN_TIMEOUT_MS}ms"
echo "[TEST] 시동어 없이 반복 LISTEN을 시작합니다. 종료: Ctrl+C"

exec sudo docker run --rm -it \
  --device /dev/snd \
  -e INPUT_DEVICE="$INPUT_DEVICE" \
  -e LISTEN_TIMEOUT_MS="$LISTEN_TIMEOUT_MS" \
  -e SAVE_TURNS="$SAVE_TURNS" \
  -e WS_URL="$WS_URL" \
  -v "$SCRIPT_DIR/capture.py:/app/capture.py:ro" \
  -v "$SCRIPT_DIR/capture_ws.py:/app/capture_ws.py:ro" \
  -v "$SCRIPT_DIR/capture_ws_no_wake.py:/app/capture_ws_no_wake.py:ro" \
  -v "$SCRIPT_DIR/turns:/app/turns" \
  s2s-capture python capture_ws_no_wake.py
