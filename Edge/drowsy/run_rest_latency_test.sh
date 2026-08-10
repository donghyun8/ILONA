#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="/home/orin/ilona-drowsy"
WARNING_WAV="/home/orin/edge2server/turns/20260729_043544_reply.wav"
VOICE_SERVER_BASE="http://70.12.246.24:8000"
LATENCY_LOG="${ILONA_VOICE_LATENCY_LOG:-$PROJECT_ROOT/logs/voice_latency_rest_run.jsonl}"
CONVERSATION_LOG="${ILONA_CONVERSATION_LOG:-$PROJECT_ROOT/logs/conversation_turns.jsonl}"

if [[ ! -r "$WARNING_WAV" ]]; then
  echo "[실행 중단] Level 1 경고 WAV를 읽을 수 없습니다: $WARNING_WAV" >&2
  exit 1
fi

if [[ ! -f "$PROJECT_ROOT/orin_runtime.py" ]]; then
  echo "[실행 중단] Orin runtime을 찾을 수 없습니다: $PROJECT_ROOT" >&2
  exit 1
fi

cd "$PROJECT_ROOT"
source "$PROJECT_ROOT/.venv/bin/activate"

python -c \
  "import wave; p='$WARNING_WAV'; w=wave.open(p, 'rb'); print('[경고 WAV]', p, f'{w.getframerate()}Hz', f'{w.getnchannels()}ch', f'{w.getsampwidth()*8}bit', f'{w.getnframes()/w.getframerate():.2f}s'); w.close()"

# Level 1 테스트 경고음
export ILONA_LEVEL1_WAV="$WARNING_WAV"
export ILONA_LEVEL1_CANCEL_ON_STATE_CHANGE=0

# edge2server는 기존 REST POST /voice 경로를 사용한다.
export ILONA_EDGE_VOICE_ENABLED=1
export ILONA_EDGE_VOICE_ROOT="/home/orin/edge2server"
export ILONA_EDGE_VOICE_SERVER_URL="$VOICE_SERVER_BASE"
export ILONA_EDGE_VOICE_SERVER_PATH="/voice"
export SERVER_TIMEOUT_S="${SERVER_TIMEOUT_S:-30}"
export SAVE_REPLY="${SAVE_REPLY:-0}"
export END_SILENCE_MS="${END_SILENCE_MS:-450}"
export VAD_TRIM_PADDING_MS="${VAD_TRIM_PADDING_MS:-96}"
export MAX_UTTERANCE_MS="${MAX_UTTERANCE_MS:-60000}"

# USB 재연결로 PortAudio 인덱스가 바뀌어도 capture.py가 실행 시점의 장치 목록에서
# 웹캠/USB 마이크를 다시 찾는다. INPUT_DEVICE를 지정하면 그 값이 우선한다.
export AUTO_INPUT_DEVICE="${AUTO_INPUT_DEVICE:-1}"
export ILONA_AUDIO_INPUT_MATCH="${ILONA_AUDIO_INPUT_MATCH:-Brio 100,Brio,Webcam,USB Audio,USB}"

# 지연 baseline에서는 Hand와 모니터링 영상 전송을 제외한다.
export ILONA_CAMERA_SOURCE="${ILONA_CAMERA_SOURCE:-0}"
export ILONA_CALIBRATION_AUTO_READY="${ILONA_CALIBRATION_AUTO_READY:-0}"
export ILONA_MONITORING_VIDEO="${ILONA_MONITORING_VIDEO:-0}"
export ILONA_HAND_INFERENCE="${ILONA_HAND_INFERENCE:-0}"
export ILONA_DEBUG_RISK_OVERRIDE="${ILONA_DEBUG_RISK_OVERRIDE:-1}"

export ILONA_VOICE_LATENCY_LOG="$LATENCY_LOG"
export ILONA_CONVERSATION_LOG="$CONVERSATION_LOG"

echo "[REST 지연 테스트]"
echo "  warning : $ILONA_LEVEL1_WAV"
echo "  server  : $ILONA_EDGE_VOICE_SERVER_URL$ILONA_EDGE_VOICE_SERVER_PATH"
echo "  log     : $ILONA_VOICE_LATENCY_LOG"
echo "  turns   : $ILONA_CONVERSATION_LOG"
echo "  input   : ${INPUT_DEVICE:-자동 ($ILONA_AUDIO_INPUT_MATCH)}"
echo "  endpoint: 마지막 음성 + ${END_SILENCE_MS}ms 무음, 꼬리 ${VAD_TRIM_PADDING_MS}ms 유지"
echo "  max talk: ${MAX_UTTERANCE_MS}ms"
echo
echo "기존 프론트의 Test 화면을 연 뒤 'Level 1 전체 테스트'를 실행하세요."
echo "연속 대화: http://ORIN_IP:8000/conversation"
echo "직접 호출: curl -X POST http://127.0.0.1:8000/api/orin/debug/level1-warning"

exec python orin_runtime.py
