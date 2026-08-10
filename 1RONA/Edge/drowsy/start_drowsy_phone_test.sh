#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_DIR="$PROJECT_ROOT/logs/drowsy_phone_test"
PID_FILE="$RUN_DIR/orin_runtime.pid"

VOICE_PROFILE="${ILONA_VOICE_PROFILE:-}"
VOICE_TRANSPORT="${ILONA_VOICE_TRANSPORT:-}"
VOICE_URL="${ILONA_VOICE_URL:-}"
VOICE_COMMIT_MODE="${ILONA_VOICE_COMMIT_SEQUENCE_MODE:-}"
GPU_SERVER_URL="${GPU_SERVER_URL:-https://i15a403.p.ssafy.io:8989}"
LOCATION_POST_URL="${ILONA_LOCATION_POST_URL:-http://i15A403.p.ssafy.io:8080/api/v1/driving/location}"
REST_RECOMMENDATIONS_URL="${ILONA_REST_RECOMMENDATIONS_URL:-http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations}"
LOCATION_FORWARD_INTERVAL_SEC="${ILONA_LOCATION_FORWARD_INTERVAL_SEC:-1}"
LOCATION_PHONE_INTERVAL_SEC="${ILONA_LOCATION_PHONE_INTERVAL_SEC:-1}"
LOCATION_WINDOW_SEC="${ILONA_LOCATION_WINDOW_SEC:-15}"
REST_RECOMMENDATION_INTERVAL_SEC="${ILONA_REST_RECOMMENDATION_INTERVAL_SEC:-5}"
HTTPS_ENABLED="${ILONA_HTTPS_ENABLED:-1}"
HTTPS_PORT="${ILONA_HTTPS_PORT:-8443}"
HTTPS_PUBLIC_HOST="${ILONA_HTTPS_PUBLIC_HOST:-70.12.247.84}"
HTTPS_CERT_DIR="${ILONA_HTTPS_CERT_DIR:-$PROJECT_ROOT/certs/https}"
STARTUP_TIMEOUT_SEC="${ILONA_STARTUP_TIMEOUT_SEC:-90}"
DRY_RUN=0
NON_INTERACTIVE=0

usage() {
  cat <<'EOF'
사용법:
  ./start_drowsy_phone_test.sh [existing|test|test-rest|custom|off] [옵션]

음성 서버 프로필:
  existing  기존 WebSocket 스트리밍 서버
            ws://70.12.246.24:8000/ws/voice-stream
  gpu       EC2 역터널 외부 GPU 서버
            https://i15a403.p.ssafy.io:8989
            (wss://.../ws/voice-stream으로 정규화)
  test      신규 실시간 STT WebSocket 서버
            ws://70.12.246.33:8000/ws/voice-stream
  test-rest 신규 서버의 REST WAV 폴백
            http://70.12.246.33:8000/voice
  custom    --voice-url로 직접 지정
  off       음성 캡처 프로세스를 실행하지 않음

옵션:
  --voice-profile PROFILE
  --voice-url URL
  --voice-transport stream|rest
  --location-url URL         GPS 좌표 전달 POST API
  --recommendations-url URL  ETA 기준 휴식 장소 추천 GET API
  --https-port PORT          휴대폰용 HTTPS 포트 (기본 8443)
  --no-https                 HTTPS 프록시를 실행하지 않음
  --non-interactive
  --dry-run                 선택 결과만 출력하고 실행하지 않음
  -h, --help

예:
  ./start_drowsy_phone_test.sh
  ./start_drowsy_phone_test.sh test
  ./start_drowsy_phone_test.sh --voice-profile existing
  ./start_drowsy_phone_test.sh custom \
    --voice-transport rest \
    --voice-url http://192.168.0.10:8000/voice
  ./start_drowsy_phone_test.sh existing \
    --location-url http://i15A403.p.ssafy.io:8080/api/v1/driving/location
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    existing|gpu|test|test-stream|test-rest|custom|off)
      VOICE_PROFILE="$1"
      shift
      ;;
    --voice-profile)
      [[ $# -ge 2 ]] || {
        echo "--voice-profile 값이 필요합니다." >&2
        exit 2
      }
      VOICE_PROFILE="$2"
      shift 2
      ;;
    --voice-url)
      [[ $# -ge 2 ]] || {
        echo "--voice-url 값이 필요합니다." >&2
        exit 2
      }
      VOICE_URL="$2"
      shift 2
      ;;
    --voice-transport)
      [[ $# -ge 2 ]] || {
        echo "--voice-transport 값이 필요합니다." >&2
        exit 2
      }
      VOICE_TRANSPORT="$2"
      shift 2
      ;;
    --location-url)
      [[ $# -ge 2 ]] || {
        echo "--location-url 값이 필요합니다." >&2
        exit 2
      }
      LOCATION_POST_URL="$2"
      shift 2
      ;;
    --recommendations-url)
      [[ $# -ge 2 ]] || {
        echo "--recommendations-url 값이 필요합니다." >&2
        exit 2
      }
      REST_RECOMMENDATIONS_URL="$2"
      shift 2
      ;;
    --https-port)
      [[ $# -ge 2 ]] || {
        echo "--https-port 값이 필요합니다." >&2
        exit 2
      }
      HTTPS_PORT="$2"
      shift 2
      ;;
    --no-https)
      HTTPS_ENABLED=0
      shift
      ;;
    --non-interactive)
      NON_INTERACTIVE=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      NON_INTERACTIVE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "알 수 없는 인자: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

mkdir -p "$RUN_DIR"

if [[ "$DRY_RUN" -eq 0 && -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE")"
  if kill -0 "$OLD_PID" 2>/dev/null; then
    echo "already running: pid=$OLD_PID"
    echo "다른 음성 서버를 선택하려면 먼저 ./stop_drowsy_phone_test.sh 를 실행하세요."
    exit 0
  fi
fi

if [[ -z "$VOICE_PROFILE" ]]; then
  if [[ "$NON_INTERACTIVE" -eq 0 && -t 0 ]]; then
    echo "음성 서버를 선택하세요."
    echo "  1) 기존 스트리밍  ws://70.12.246.24:8000/ws/voice-stream"
    echo "  2) 외부 GPU       $GPU_SERVER_URL"
    echo "  3) 신규 Streaming ws://70.12.246.33:8000/ws/voice-stream"
    echo "  4) 신규 REST 폴백 http://70.12.246.33:8000/voice"
    echo "  5) 직접 입력"
    echo "  6) 음성 끄기"
    read -r -p "선택 [1]: " PROFILE_CHOICE
    case "${PROFILE_CHOICE:-1}" in
      1) VOICE_PROFILE="existing" ;;
      2) VOICE_PROFILE="gpu" ;;
      3) VOICE_PROFILE="test" ;;
      4) VOICE_PROFILE="test-rest" ;;
      5) VOICE_PROFILE="custom" ;;
      6) VOICE_PROFILE="off" ;;
      *)
        echo "잘못된 선택입니다: $PROFILE_CHOICE" >&2
        exit 2
        ;;
    esac
  else
    VOICE_PROFILE="existing"
  fi
fi

case "$VOICE_PROFILE" in
  1|existing|streaming)
    VOICE_PROFILE="existing"
    VOICE_TRANSPORT="${VOICE_TRANSPORT:-stream}"
    VOICE_URL="${VOICE_URL:-${ILONA_EDGE_VOICE_WS_URL:-ws://70.12.246.24:8000/ws/voice-stream}}"
    VOICE_COMMIT_MODE="${VOICE_COMMIT_MODE:-trimmed}"
    ;;
  gpu|external-gpu)
    VOICE_PROFILE="gpu"
    VOICE_TRANSPORT="${VOICE_TRANSPORT:-stream}"
    VOICE_URL="${VOICE_URL:-$GPU_SERVER_URL}"
    VOICE_COMMIT_MODE="${VOICE_COMMIT_MODE:-trimmed}"
    ;;
  2|test|test-stream|realtime)
    VOICE_PROFILE="test"
    VOICE_TRANSPORT="${VOICE_TRANSPORT:-stream}"
    VOICE_URL="${VOICE_URL:-ws://70.12.246.33:8000/ws/voice-stream}"
    VOICE_COMMIT_MODE="${VOICE_COMMIT_MODE:-last_frame}"
    ;;
  3|test-rest|rest-fallback)
    VOICE_PROFILE="test-rest"
    VOICE_TRANSPORT="${VOICE_TRANSPORT:-rest}"
    VOICE_URL="${VOICE_URL:-http://70.12.246.33:8000/voice}"
    VOICE_COMMIT_MODE="none"
    ;;
  4|custom)
    VOICE_PROFILE="custom"
    if [[ -z "$VOICE_URL" && "$NON_INTERACTIVE" -eq 0 && -t 0 ]]; then
      read -r -p "음성 서버 URL: " VOICE_URL
    fi
    if [[ -z "$VOICE_URL" ]]; then
      echo "custom 프로필에는 --voice-url이 필요합니다." >&2
      exit 2
    fi
    if [[ -z "$VOICE_TRANSPORT" ]]; then
      case "$VOICE_URL" in
        ws://*|wss://*) VOICE_TRANSPORT="stream" ;;
        http://*|https://*) VOICE_TRANSPORT="rest" ;;
        *)
          echo "URL에서 전송 방식을 판단할 수 없습니다. --voice-transport를 지정하세요." >&2
          exit 2
          ;;
      esac
    fi
    if [[ "$VOICE_TRANSPORT" == "stream" ]]; then
      VOICE_COMMIT_MODE="${VOICE_COMMIT_MODE:-last_frame}"
    else
      VOICE_COMMIT_MODE="none"
    fi
    ;;
  5|off|disabled)
    VOICE_PROFILE="off"
    VOICE_TRANSPORT="off"
    VOICE_URL=""
    VOICE_COMMIT_MODE="none"
    ;;
  *)
    echo "지원하지 않는 음성 프로필: $VOICE_PROFILE" >&2
    exit 2
    ;;
esac

case "$VOICE_TRANSPORT" in
  stream|streaming|websocket|ws)
    VOICE_TRANSPORT="stream"
    case "$VOICE_URL" in
      ws://*|wss://*|http://*|https://*) ;;
      *)
        echo "스트리밍 서버 URL 형식이 잘못됐습니다: $VOICE_URL" >&2
        exit 2
        ;;
    esac
    ;;
  rest|http|wav)
    VOICE_TRANSPORT="rest"
    case "$VOICE_URL" in
      http://*|https://*) ;;
      *)
        echo "REST 서버는 http(s) URL이어야 합니다: $VOICE_URL" >&2
        exit 2
        ;;
    esac
    ;;
  off) ;;
  *)
    echo "지원하지 않는 전송 방식: $VOICE_TRANSPORT" >&2
    exit 2
    ;;
esac

if [[ "$VOICE_TRANSPORT" == "stream" ]]; then
  VOICE_COMMIT_MODE="${VOICE_COMMIT_MODE:-last_frame}"
  case "$VOICE_COMMIT_MODE" in
    last_frame|trimmed) ;;
    *)
      echo "지원하지 않는 commit sequence 방식: $VOICE_COMMIT_MODE" >&2
      exit 2
      ;;
  esac
else
  VOICE_COMMIT_MODE="none"
fi

case "${HTTPS_ENABLED,,}" in
  1|true|yes|on) HTTPS_ENABLED=1 ;;
  *) HTTPS_ENABLED=0 ;;
esac

if ! [[ "$HTTPS_PORT" =~ ^[0-9]+$ ]] || (( HTTPS_PORT < 1024 || HTTPS_PORT > 65535 )); then
  echo "HTTPS 포트는 1024~65535 범위여야 합니다: $HTTPS_PORT" >&2
  exit 2
fi

if ! [[ "$STARTUP_TIMEOUT_SEC" =~ ^[0-9]+$ ]] \
  || (( STARTUP_TIMEOUT_SEC < 10 || STARTUP_TIMEOUT_SEC > 300 )); then
  echo "시작 대기시간은 10~300초 범위여야 합니다: $STARTUP_TIMEOUT_SEC" >&2
  exit 2
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  printf 'profile=%s\n' "$VOICE_PROFILE"
  printf 'transport=%s\n' "$VOICE_TRANSPORT"
  printf 'server_url=%s\n' "$VOICE_URL"
  printf 'commit_sequence_mode=%s\n' "$VOICE_COMMIT_MODE"
  printf 'location_post_url=%s\n' "$LOCATION_POST_URL"
  printf 'rest_recommendations_url=%s\n' "$REST_RECOMMENDATIONS_URL"
  printf 'rest_recommendation_interval_sec=%s\n' "$REST_RECOMMENDATION_INTERVAL_SEC"
  printf 'location_forward_interval_sec=%s\n' "$LOCATION_FORWARD_INTERVAL_SEC"
  printf 'location_phone_interval_sec=%s\n' "$LOCATION_PHONE_INTERVAL_SEC"
  printf 'location_sim_route=%s\n' "${ILONA_LOCATION_SIM_ROUTE-approach}"
  printf 'location_window_sec=%s\n' "$LOCATION_WINDOW_SEC"
  printf 'pcm_reply_enabled=%s\n' "${ILONA_PCM_REPLY_ENABLED:-1}"
  printf 'https_enabled=%s\n' "$HTTPS_ENABLED"
  printf 'https_port=%s\n' "$HTTPS_PORT"
  printf 'https_public_host=%s\n' "$HTTPS_PUBLIC_HOST"
  exit 0
fi

if [[ "$HTTPS_ENABLED" -eq 1 ]]; then
  ILONA_HTTPS_CERT_DIR="$HTTPS_CERT_DIR" \
    "$PROJECT_ROOT/scripts/setup_https_cert.sh" "$HTTPS_PUBLIC_HOST"
fi

RUN_ID="$(date +%Y%m%d_%H%M%S)"
SESSION_RUN_DIR="$RUN_DIR/runs/$RUN_ID"
mkdir -p "$SESSION_RUN_DIR"
printf '%s\n' "$SESSION_RUN_DIR" > "$RUN_DIR/current_run.txt"
{
  printf 'profile=%s\n' "$VOICE_PROFILE"
  printf 'transport=%s\n' "$VOICE_TRANSPORT"
  printf 'server_url=%s\n' "$VOICE_URL"
  printf 'commit_sequence_mode=%s\n' "$VOICE_COMMIT_MODE"
  printf 'location_post_url=%s\n' "$LOCATION_POST_URL"
  printf 'rest_recommendations_url=%s\n' "$REST_RECOMMENDATIONS_URL"
  printf 'rest_recommendation_interval_sec=%s\n' "$REST_RECOMMENDATION_INTERVAL_SEC"
  printf 'location_forward_interval_sec=%s\n' "$LOCATION_FORWARD_INTERVAL_SEC"
  printf 'location_phone_interval_sec=%s\n' "$LOCATION_PHONE_INTERVAL_SEC"
  printf 'location_sim_route=%s\n' "${ILONA_LOCATION_SIM_ROUTE-approach}"
  printf 'location_window_sec=%s\n' "$LOCATION_WINDOW_SEC"
  printf 'pcm_reply_enabled=%s\n' "${ILONA_PCM_REPLY_ENABLED:-1}"
  printf 'https_enabled=%s\n' "$HTTPS_ENABLED"
  printf 'https_port=%s\n' "$HTTPS_PORT"
  printf 'https_public_host=%s\n' "$HTTPS_PUBLIC_HOST"
  printf 'selected_at=%s\n' "$(date --iso-8601=seconds)"
} > "$SESSION_RUN_DIR/voice_server_selection.txt"

export ILONA_ORIN_HOST=0.0.0.0
export ILONA_ORIN_PORT=8000
export ILONA_CAMERA_SOURCE="${ILONA_CAMERA_SOURCE:-0}"
export ILONA_FRONTEND_DIST=/home/orin/irona-frontend-dist
export ILONA_LEVEL1_WAV="${ILONA_LEVEL1_WAV:-$PROJECT_ROOT/assets/warnings/level1.wav}"
export ILONA_LEVEL2_WAV="${ILONA_LEVEL2_WAV:-$PROJECT_ROOT/assets/warnings/level2.wav}"
export ILONA_LEVEL3_WAV="${ILONA_LEVEL3_WAV:-$PROJECT_ROOT/assets/warnings/level3.wav}"
export ILONA_PCM_REPLY_ENABLED="${ILONA_PCM_REPLY_ENABLED:-1}"
case "${ILONA_PCM_REPLY_ENABLED,,}" in
  1|true|yes|on)
    export VOICE_REPLY_AUDIO_MODES="pcm_stream,wav_complete"
    ;;
  *)
    export VOICE_REPLY_AUDIO_MODES="wav_complete"
    ;;
esac
export VOICE_PCM_FORWARD_QUEUE_SIZE="${VOICE_PCM_FORWARD_QUEUE_SIZE:-128}"
export ILONA_PCM_INITIAL_BUFFER_MS="${ILONA_PCM_INITIAL_BUFFER_MS:-150}"
export ILONA_CALIBRATION_AUTO_READY="${ILONA_CALIBRATION_AUTO_READY:-0}"
export ILONA_CALIBRATION_MIN_YAW_RANGE_DEG="${ILONA_CALIBRATION_MIN_YAW_RANGE_DEG:-12}"
export ILONA_CALIBRATION_MIN_PITCH_RANGE_DEG="${ILONA_CALIBRATION_MIN_PITCH_RANGE_DEG:-8}"
export ILONA_CALIBRATION_CIRCULAR_MAX_RETRIES="${ILONA_CALIBRATION_CIRCULAR_MAX_RETRIES:-2}"
export ILONA_FACE_DETECTION_CONFIDENCE="${ILONA_FACE_DETECTION_CONFIDENCE:-0.25}"
export ILONA_FACE_TRACKING_CONFIDENCE="${ILONA_FACE_TRACKING_CONFIDENCE:-0.25}"
export ILONA_FACE_ABSENCE_GRACE_SEC="${ILONA_FACE_ABSENCE_GRACE_SEC:-3.0}"
export ILONA_DRIVER_ROI_ENABLED="${ILONA_DRIVER_ROI_ENABLED:-1}"
export ILONA_DRIVER_ROI_X_MIN="${ILONA_DRIVER_ROI_X_MIN:-0.0}"
export ILONA_DRIVER_ROI_Y_MIN="${ILONA_DRIVER_ROI_Y_MIN:-0.0}"
export ILONA_DRIVER_ROI_X_MAX="${ILONA_DRIVER_ROI_X_MAX:-1.0}"
export ILONA_DRIVER_ROI_Y_MAX="${ILONA_DRIVER_ROI_Y_MAX:-1.0}"
export ILONA_DRIVER_ROI_FULL_FRAME_FALLBACK="${ILONA_DRIVER_ROI_FULL_FRAME_FALLBACK:-1}"
export ILONA_DRIVER_ROI_FALLBACK_INTERVAL_FRAMES="${ILONA_DRIVER_ROI_FALLBACK_INTERVAL_FRAMES:-1}"
export ILONA_MONITORING_VIDEO=1
export ILONA_HAND_INFERENCE=0
export ILONA_VOICE_PROFILE="$VOICE_PROFILE"
export ILONA_VOICE_TRANSPORT="$VOICE_TRANSPORT"
export ILONA_VOICE_URL="$VOICE_URL"
export ILONA_VOICE_COMMIT_SEQUENCE_MODE="$VOICE_COMMIT_MODE"
export ILONA_LOCATION_POST_URL="$LOCATION_POST_URL"
export ILONA_REST_RECOMMENDATIONS_URL="$REST_RECOMMENDATIONS_URL"
export ILONA_LOCATION_FORWARD_INTERVAL_SEC="$LOCATION_FORWARD_INTERVAL_SEC"
export ILONA_LOCATION_PHONE_INTERVAL_SEC="$LOCATION_PHONE_INTERVAL_SEC"
export ILONA_LOCATION_WINDOW_SEC="$LOCATION_WINDOW_SEC"
export ILONA_LOCATION_MAX_ACCURACY_M="${ILONA_LOCATION_MAX_ACCURACY_M:-50}"
# 데모는 실제 폰 GPS 대신 기흥복합휴게소 접근 경로를 상시 재생한다.
# 실주행 시험에서는 ILONA_LOCATION_SIM_ROUTE= (빈 값)으로 끈다.
export ILONA_LOCATION_SIM_ROUTE="${ILONA_LOCATION_SIM_ROUTE-approach}"
export ILONA_LOCATION_SIM_DURATION_SEC="${ILONA_LOCATION_SIM_DURATION_SEC:-0}"
export ILONA_REST_RECOMMENDATION_INTERVAL_SEC="$REST_RECOMMENDATION_INTERVAL_SEC"
export ILONA_HTTPS_CA_CERT="$HTTPS_CERT_DIR/ilona-local-ca.crt"
export ILONA_LOCATION_REQUEST_TIMEOUT_SEC="${ILONA_LOCATION_REQUEST_TIMEOUT_SEC:-0.8}"
export ILONA_REST_RECOMMENDATION_TIMEOUT_SEC="${ILONA_REST_RECOMMENDATION_TIMEOUT_SEC:-5}"
export ILONA_EDGE_VOICE_ENABLED=1
export ILONA_EDGE_VOICE_SERVER_PATH=/voice
export ILONA_EDGE_VOICE_WS_PATH=/ws/voice-stream
case "$VOICE_TRANSPORT" in
  stream)
    export ILONA_EDGE_VOICE_STREAMING=1
    export ILONA_EDGE_VOICE_WS_URL="$VOICE_URL"
    export ILONA_EDGE_VOICE_SERVER_URL="$VOICE_URL"
    export VOICE_STREAM_COMMIT_SEQUENCE_MODE="$VOICE_COMMIT_MODE"
    ;;
  rest)
    export ILONA_EDGE_VOICE_STREAMING=0
    export ILONA_EDGE_VOICE_WS_URL=
    export ILONA_EDGE_VOICE_SERVER_URL="$VOICE_URL"
    ;;
  off)
    export ILONA_EDGE_VOICE_ENABLED=0
    export ILONA_EDGE_VOICE_STREAMING=0
    export ILONA_EDGE_VOICE_WS_URL=
    export ILONA_EDGE_VOICE_SERVER_URL=
    ;;
esac
export AUTO_INPUT_DEVICE=1
export ILONA_AUDIO_INPUT_MATCH="Brio 100,Brio,Webcam,USB Audio,USB"
export SOFT_ENDPOINT_MS=100
export HARD_ENDPOINT_MS=600
export VOICE_STREAM_FRAME_MS=20
export START_VOICED_MS=160
export RESUME_VOICED_CHUNKS=3
export SILERO_START_THRESHOLD=0.65
export SILERO_CONTINUE_THRESHOLD=0.50
export SPEECH_RMS_MIN=0.006
export SPEECH_NOISE_RATIO=1.35
export END_SILENCE_MS=600
export VAD_TRIM_PADDING_MS=96
export MAX_UTTERANCE_MS=15000
export LISTEN_TIMEOUT_MS=6000
export ILONA_WARNING_RETRY_INTERVAL_SEC=1
export ILONA_WARNING_RETRY_MAX_SEC=30
export ILONA_RUNTIME_RUN_ID="$RUN_ID"
export ILONA_VOICE_LATENCY_LOG="$SESSION_RUN_DIR/voice_latency.jsonl"
export ILONA_CONVERSATION_LOG="$SESSION_RUN_DIR/conversation_turns.jsonl"
export ILONA_INTERVENTION_EVENT_LOG="$SESSION_RUN_DIR/intervention_events.jsonl"
export ILONA_LOCATION_LOG="$SESSION_RUN_DIR/location_events.jsonl"
export ILONA_VOICE_WS_URL=

setsid "$PROJECT_ROOT/.venv/bin/python" "$PROJECT_ROOT/orin_runtime.py" \
  > "$RUN_DIR/runtime_stdout.log" \
  2> "$RUN_DIR/runtime_stderr.log" \
  < /dev/null &
RUNTIME_PID=$!
echo "$RUNTIME_PID" > "$PID_FILE"

HTTPS_PROXY_PID=""
if [[ "$HTTPS_ENABLED" -eq 1 ]]; then
  setsid "$PROJECT_ROOT/.venv/bin/python" "$PROJECT_ROOT/scripts/https_tls_proxy.py" \
    --listen-host 0.0.0.0 \
    --listen-port "$HTTPS_PORT" \
    --upstream-host 127.0.0.1 \
    --upstream-port 8000 \
    --cert-file "$HTTPS_CERT_DIR/orin-https.crt" \
    --key-file "$HTTPS_CERT_DIR/orin-https.key" \
    > "$RUN_DIR/https_proxy_stdout.log" \
    2> "$RUN_DIR/https_proxy_stderr.log" \
    < /dev/null &
  HTTPS_PROXY_PID=$!
  echo "$HTTPS_PROXY_PID" > "$RUN_DIR/https_proxy.pid"
fi

setsid "$PROJECT_ROOT/log_drowsy_phone_status.sh" \
  > "$RUN_DIR/status_logger_stdout.log" \
  2> "$RUN_DIR/status_logger_stderr.log" \
  < /dev/null &
STATUS_LOGGER_PID=$!
echo "$STATUS_LOGGER_PID" > "$RUN_DIR/status_logger.pid"

STARTUP_DEADLINE=$((SECONDS + STARTUP_TIMEOUT_SEC))
while (( SECONDS < STARTUP_DEADLINE )); do
  if ! kill -0 "$RUNTIME_PID" 2>/dev/null; then
    echo "runtime exited before becoming ready" >&2
    kill -TERM "$STATUS_LOGGER_PID" 2>/dev/null || true
    [[ -z "$HTTPS_PROXY_PID" ]] || kill -TERM -- "-$HTTPS_PROXY_PID" 2>/dev/null || true
    rm -f "$PID_FILE" "$RUN_DIR/status_logger.pid" "$RUN_DIR/https_proxy.pid"
    exit 1
  fi
  HTTPS_READY=1
  if [[ "$HTTPS_ENABLED" -eq 1 ]]; then
    if ! kill -0 "$HTTPS_PROXY_PID" 2>/dev/null \
      || ! curl -fsS --noproxy '*' --max-time 2 \
        --cacert "$HTTPS_CERT_DIR/ilona-local-ca.crt" \
        "https://127.0.0.1:$HTTPS_PORT/api/health" >/dev/null; then
      HTTPS_READY=0
    fi
  fi
  if curl -fsS --max-time 1 \
    "http://127.0.0.1:8000/api/orin/status" \
    > "$RUN_DIR/status_start.json" \
    && grep -q "\"run_id\":\"$RUN_ID\"" "$RUN_DIR/status_start.json" \
    && [[ "$HTTPS_READY" -eq 1 ]] \
    && kill -0 "$RUNTIME_PID" 2>/dev/null; then
    cp "$RUN_DIR/status_start.json" "$RUN_DIR/health_start.json"
    echo "started: pid=$RUNTIME_PID"
    echo "video:  http://70.12.247.84:8000/api/video_feed"
    echo "app:    http://70.12.247.84:8000/"
    if [[ "$HTTPS_ENABLED" -eq 1 ]]; then
      echo "https:  https://$HTTPS_PUBLIC_HOST:$HTTPS_PORT/"
      echo "ca:     http://$HTTPS_PUBLIC_HOST:8000/api/orin/https/ca.crt"
      echo "pwa:    HTTPS 접속 후 '앱으로 설치' 또는 브라우저의 홈 화면 추가"
    fi
    echo "health: http://70.12.247.84:8000/api/health"
    echo "status: http://70.12.247.84:8000/api/orin/status"
    echo "voice:  profile=$VOICE_PROFILE transport=$VOICE_TRANSPORT"
    echo "server: ${VOICE_URL:-disabled}"
    echo "gps:    phone -> Orin -> ${LOCATION_POST_URL:-disabled}"
    echo "logs:   $SESSION_RUN_DIR"
    exit 0
  fi
  sleep 1
done

echo "runtime did not become ready within ${STARTUP_TIMEOUT_SEC}s" >&2
kill -TERM "$RUNTIME_PID" 2>/dev/null || true
kill -TERM "$STATUS_LOGGER_PID" 2>/dev/null || true
[[ -z "$HTTPS_PROXY_PID" ]] || kill -TERM -- "-$HTTPS_PROXY_PID" 2>/dev/null || true
rm -f "$PID_FILE" "$RUN_DIR/status_logger.pid" "$RUN_DIR/https_proxy.pid"
exit 1
