#!/usr/bin/env bash
set -u

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_ID="$(date +%Y%m%d_%H%M%S)"
OUTPUT_DIR="${ILONA_REPLAY_OUTPUT_DIR:-$PROJECT_ROOT/logs/intervention_voice_replay_$RUN_ID}"
GATEWAY_PORT="${VOICE_STREAM_REPLAY_PORT:-18765}"
GATEWAY_PID=""

mkdir -p "$OUTPUT_DIR"
cd "$PROJECT_ROOT"

cleanup() {
  if [[ -n "$GATEWAY_PID" ]]; then
    kill "$GATEWAY_PID" 2>/dev/null || true
    wait "$GATEWAY_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

compile_status=0
"$PROJECT_ROOT/.venv/bin/python" -m py_compile \
  "$PROJECT_ROOT/orin_runtime.py" \
  "$PROJECT_ROOT/voice_stream_gateway.py" \
  "$PROJECT_ROOT/smoke_test_edge_voice_stream_client.py" \
  "$PROJECT_ROOT/smoke_test_remote_voice_stream.py" \
  "$PROJECT_ROOT/benchmark_voice_server_ab.py" \
  "$PROJECT_ROOT/analyze_voice_ab_results.py" \
  "$PROJECT_ROOT/../edge2server/voice_stream_protocol.py" \
  "$PROJECT_ROOT/../edge2server/voice_stream_client.py" \
  "$PROJECT_ROOT/../edge2server/capture.py" \
  "$PROJECT_ROOT/../edge2server/capture_stream.py" \
  "$PROJECT_ROOT/../edge2server/test_voice_stream_contract.py" \
  > "$OUTPUT_DIR/compile.log" 2>&1 || compile_status=$?

unit_status=0
"$PROJECT_ROOT/.venv/bin/python" -m unittest discover -s tests -v \
  > "$OUTPUT_DIR/unit_tests.log" 2>&1 || unit_status=$?

edge_contract_status=0
(
  cd "$PROJECT_ROOT/../edge2server"
  "$PROJECT_ROOT/../edge2server/.venv/bin/python" -m unittest -v \
    test_voice_stream_contract.py
) > "$OUTPUT_DIR/edge_contract_tests.log" 2>&1 || edge_contract_status=$?

VOICE_STREAM_ECHO=1 \
VOICE_STREAM_PORT="$GATEWAY_PORT" \
"$PROJECT_ROOT/.venv/bin/python" "$PROJECT_ROOT/voice_stream_gateway.py" \
  > "$OUTPUT_DIR/gateway.log" 2>&1 &
GATEWAY_PID=$!

gateway_ready=0
for _ in $(seq 1 20); do
  if curl -fsS --max-time 1 \
    "http://127.0.0.1:$GATEWAY_PORT/health" \
    > "$OUTPUT_DIR/gateway_health.json" 2>/dev/null; then
    gateway_ready=1
    break
  fi
  sleep 0.25
done

client_status=0
if [[ "$gateway_ready" -eq 1 ]]; then
  VOICE_STREAM_TEST_URL="ws://127.0.0.1:$GATEWAY_PORT/ws/voice-stream" \
  /home/orin/edge2server/.venv/bin/python \
    "$PROJECT_ROOT/smoke_test_edge_voice_stream_client.py" \
    > "$OUTPUT_DIR/client_smoke.json" \
    2> "$OUTPUT_DIR/client_smoke_stderr.log" || client_status=$?
else
  client_status=97
fi

printf '%s\n' \
  "run_id=$RUN_ID" \
  "generated_at=$(date --iso-8601=seconds)" \
  "pcm_frame_ms=20" \
  "soft_endpoint_ms=100" \
  "hard_endpoint_ms=600" \
  "resume_confirmation_ms=60" \
  "initial_speech_timeout_ms=6000" \
  "max_utterance_ms=15000" \
  "control_signal_authenticated=true" \
  "disconnected_turns_replayed=false" \
  "default_voice_profile=existing" \
  "test_voice_profile_url=ws://70.12.246.33:8000/ws/voice-stream" \
  "test_voice_profile_transport=stream" \
  "test_voice_commit_sequence_mode=last_frame" \
  "test_rest_profile_url=http://70.12.246.33:8000/voice" \
  "test_rest_profile_transport=rest" \
  > "$OUTPUT_DIR/environment.txt"

sha256sum \
  "$PROJECT_ROOT/config/orin_mvp.yaml" \
  "$PROJECT_ROOT/orin_runtime.py" \
  "$PROJECT_ROOT/start_drowsy_phone_test.sh" \
  "$PROJECT_ROOT/src/orin/supervisor.py" \
  "$PROJECT_ROOT/src/orin/intervention_control.py" \
  "$PROJECT_ROOT/src/orin/level_alert.py" \
  "$PROJECT_ROOT/src/orin/edge_voice_service.py" \
  "$PROJECT_ROOT/src/orin/conversation.py" \
  "$PROJECT_ROOT/voice_stream_gateway.py" \
  "$PROJECT_ROOT/smoke_test_remote_voice_stream.py" \
  "$PROJECT_ROOT/benchmark_voice_server_ab.py" \
  "$PROJECT_ROOT/analyze_voice_ab_results.py" \
  "$PROJECT_ROOT/../edge2server/voice_stream_protocol.py" \
  "$PROJECT_ROOT/../edge2server/voice_stream_client.py" \
  "$PROJECT_ROOT/../edge2server/capture.py" \
  "$PROJECT_ROOT/../edge2server/capture_stream.py" \
  "$PROJECT_ROOT/../edge2server/test_voice_stream_contract.py" \
  "$PROJECT_ROOT/docs/8_voice_streaming_run_guide_20260730.md" \
  "$PROJECT_ROOT/docs/9_server_realtime_stt_handoff_20260730.md" \
  "$PROJECT_ROOT/docs/10_realtime_stt_orin_integration_report_20260730.md" \
  "$PROJECT_ROOT/docs/11_fixed_reply_streaming_ab_report_20260730.md" \
  > "$OUTPUT_DIR/source_sha256.txt"

"$PROJECT_ROOT/.venv/bin/python" -c \
  'import json, pathlib, sys, time
path = pathlib.Path(sys.argv[1])
compile_status, unit_status, edge_contract_status, ready, client_status = map(int, sys.argv[2:])
summary = {
    "ok": all((
        compile_status == 0,
        unit_status == 0,
        edge_contract_status == 0,
        ready == 1,
        client_status == 0,
    )),
    "generated_at_epoch": time.time(),
    "checks": {
        "compile": {"exit_code": compile_status},
        "unit_tests": {"exit_code": unit_status},
        "edge_contract_tests": {"exit_code": edge_contract_status},
        "gateway_ready": {"ok": ready == 1},
        "orin_stream_client": {"exit_code": client_status},
    },
    "protocol": {
        "pcm_frame_ms": 20,
        "soft_endpoint_ms": 100,
        "hard_endpoint_ms": 600,
        "soft_is_speculative_only": True,
        "hard_releases_reply": True,
        "control_signal_authenticated": True,
        "disconnected_turns_replayed": False,
    },
}
path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")' \
  "$OUTPUT_DIR/summary.json" \
  "$compile_status" "$unit_status" "$edge_contract_status" \
  "$gateway_ready" "$client_status"

cat "$OUTPUT_DIR/summary.json"
printf 'evidence_dir=%s\n' "$OUTPUT_DIR"

if [[ "$compile_status" -ne 0 || "$unit_status" -ne 0 || \
      "$edge_contract_status" -ne 0 || \
      "$gateway_ready" -ne 1 || "$client_status" -ne 0 ]]; then
  exit 1
fi
