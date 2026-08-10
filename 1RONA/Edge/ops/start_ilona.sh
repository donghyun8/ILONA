#!/usr/bin/env bash
# ILONA 기동 자동화 — 시연 구성 그대로 한 번에 올린다.
#
#   ~/start_ilona.sh              시작(이미 떠 있으면 재시작). SSH 끊겨도 산다
#   ~/start_ilona.sh --status     상태만 본다 (아무것도 건드리지 않는다)
#   ~/start_ilona.sh --stop       내린다
#   ~/start_ilona.sh --fg         포그라운드로 (로그를 눈으로 보며 디버깅할 때)
#   ~/start_ilona.sh --vad        시동어 없이 상시 발화감지
#   ~/start_ilona.sh --no-pico    인형 스피커 끄고 폰 오디오로 되돌린다
#
# 환경변수로 덮어쓸 수 있다. 예:
#   ILONA_VOICE_WS_URL=ws://192.168.0.5:8000 ~/start_ilona.sh
#   ILONA_PICO_VOLUME=0.55 ~/start_ilona.sh
#
# 이 스크립트가 담고 있는 값은 전부 실측으로 정한 것이다. 근거는 각 항목 주석과
# docs/34_porting_manual_20260807.md 6절에 있다.

set -uo pipefail

# 홈 기준 상대 경로. systemd 유닛(User=orin)에서도 HOME 이 설정되는 것을 확인했고,
# 혹시 비어 있어도 기존 경로로 떨어지게 둔다.
HOME_DIR="${HOME:-/home/orin}"
PROJECT_ROOT="${ILONA_PROJECT_ROOT:-$HOME_DIR/ilona-drowsy}"
EDGE_ROOT="${ILONA_EDGE_VOICE_ROOT:-$HOME_DIR/edge2server}"
VENV_PY="$PROJECT_ROOT/.venv/bin/python"
HTTP_PORT="${ILONA_ORIN_PORT:-8000}"
HTTPS_PORT="${ILONA_HTTPS_PORT:-8443}"

MODE="start"
FOREGROUND=0
for arg in "$@"; do
  case "$arg" in
    --status) MODE="status" ;;
    --stop)   MODE="stop" ;;
    --fg|--foreground) FOREGROUND=1 ;;
    --vad)     export ILONA_VOICE_NO_WAKE=1 ;;
    --no-pico) export ILONA_PICO_STREAM=0 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "모르는 인자: $arg (--help 참고)"; exit 2 ;;
  esac
done

say()  { printf '%s\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$*"; }

# ---------------------------------------------------------------- 상태 조회 ---
show_status() {
  local status_raw pico_raw
  status_raw="$(curl -s --max-time 8 "http://127.0.0.1:$HTTP_PORT/api/orin/status" 2>/dev/null)"
  if [[ -z "$status_raw" ]]; then
    bad "런타임이 응답하지 않는다 (포트 $HTTP_PORT)"
    return 1
  fi
  # 음량과 직렬 상태는 /api/orin/pico 에만 있다.
  pico_raw="$(curl -s --max-time 8 "http://127.0.0.1:$HTTP_PORT/api/orin/pico" 2>/dev/null)"
  ILONA_STATUS_JSON="$status_raw" ILONA_PICO_JSON="${pico_raw:-{\}}" "$VENV_PY" - <<'PY'
import json, os, unicodedata

status = json.loads(os.environ["ILONA_STATUS_JSON"])
try:
    pico = json.loads(os.environ["ILONA_PICO_JSON"])
except Exception:
    pico = {}


def dig(tree, path, default=None):
    cur = tree
    for key in path.split("."):
        if not isinstance(cur, dict):
            return default
        cur = cur.get(key)
    return default if cur is None else cur


def get(path, default=None):
    return dig(status, path, default)


def width(text):
    """한글은 터미널에서 두 칸을 차지한다. len() 으로 맞추면 열이 어긋난다."""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def pad(text, target=16):
    return text + " " * max(1, target - width(text))


wake = "끔 (상시 발화감지)" if os.environ.get("ILONA_VOICE_NO_WAKE") == "1" else "켬"
last = dig(pico, "stream.last_result", {}) or {}

# 직렬 포트는 첫 재생 때 연다(지연 연결). 그래서 기동 직후에는 device 가 비어
# 있는데, 그것과 "규칙이 없어서 장치가 아예 없다"를 구별해 준다.
device = dig(pico, "pico.device")
if not device:
    ready = [
        candidate["path"]
        for candidate in dig(pico, "pico.candidates", []) or []
        if candidate.get("exists") and candidate.get("writable")
    ]
    if dig(pico, "pico.permission_blocked"):
        device = "권한 거부 — udev 규칙/그룹 확인"
    elif ready:
        device = f"{ready[0]} (첫 재생 때 연결)"
    else:
        device = "없음 — udev 규칙 미설치이거나 미연결"

rows = [
    ("개입 상태", get("intervention.state")),
    ("파이프라인", get("pipeline.mode")),
    ("캘리브레이션", "완료" if get("pipeline.mode") in ("stabilizing", "monitoring") else "대기"),
    ("인형 스피커", "사용" if get("pico_stream.enabled") else "꺼짐 (폰 오디오)"),
    ("  장치", device),
    ("  음량", dig(pico, "pico.volume", "?")),
    ("  writer", "살아있음" if get("pico_stream.writer_alive") else "죽음"),
    ("  재생 누적", f'wav {get("pico_stream.wavs_played", 0)} / '
                    f'stream {get("pico_stream.streams_played", 0)} / '
                    f'실패 {get("pico_stream.wavs_failed", 0) + get("pico_stream.streams_failed", 0)}'),
    ("음성 캡처", "동작 중" if get("wake_voice.running") else "정지"),
    ("  서버 연결", "연결됨" if get("wake_voice.server_connected") else "끊김"),
    ("  서버 주소", get("wake_voice.server_url", "?")),
    ("  시동어", wake),
    ("위치/GPS", get("location.availability")),
    ("프론트엔드", "있음" if get("frontend.available") else "없음"),
    ("앱 접속", f'{get("orin_websocket.connected_clients", 0)}대'),
    ("run_id", get("runtime.run_id")),
]
for name, value in rows:
    print(f"  {pad(name)}{value}")

if last.get("acks"):
    # 보낸 바이트와 받은 바이트가 같아야 한다. 다르면 중간에 잘렸다는 뜻이다.
    print(f'  {pad("마지막 재생")}{last.get("label")} — {last["acks"][-1]}, '
          f'first_audio {last.get("first_audio_ms")}ms')

# 로그가 서로 다른 run 을 가리키면 알려준다. 예전 restart 스크립트가 이벤트
# 로그만 새 run 으로 바꿔서 여러 run 의 기록이 섞였다.
run_id = str(get("runtime.run_id") or "")
for label, path in (("voice_latency", get("voice_latency.log_path", "")),
                    ("conversation", get("conversation.log_path", ""))):
    if run_id and path and run_id not in path:
        print(f"  [경고] {label} 로그가 다른 run 을 가리킨다 → {path}")
PY
}

# ------------------------------------------------------------------ 종료 ------
stop_all() {
  local killed=0
  for port in "$HTTP_PORT" "$HTTPS_PORT"; do
    # 패턴 매칭으로 죽이지 않는다. 느슨한 패턴은 그 문자열을 포함한 다른 셸
    # 명령까지 매치해서 호출자(이 스크립트)를 죽였고(실측 exit 144), 앵커로
    # 묶으면 절대경로/상대경로 차이로 아무것도 못 죽여 포트가 안 비었다
    # (실측 "address already in use", exit 3). 포트를 실제로 쥔 pid 를 찾는다.
    local pids
    pids="$(ss -ltnpH "sport = :$port" 2>/dev/null \
            | grep -oP 'pid=\K[0-9]+' | sort -u)"
    for pid in $pids; do
      kill "$pid" 2>/dev/null && killed=1
    done
  done
  [[ "$killed" -eq 1 ]] || { ok "이미 내려가 있다"; return 0; }

  # 포트가 실제로 비는 것까지 기다린다. 카메라와 직렬 포트도 같이 풀려야
  # 다음 기동에서 다시 열 수 있다.
  for _ in $(seq 1 40); do
    if ! ss -ltnH "sport = :$HTTP_PORT" 2>/dev/null | grep -q .; then
      ok "포트 $HTTP_PORT/$HTTPS_PORT 해제"
      sleep 1   # 커널이 /dev/video*, /dev/pico_audio 를 놓을 여유
      return 0
    fi
    sleep 0.25
  done
  warn "포트가 아직 잡혀 있다. 강제 종료한다"
  for port in "$HTTP_PORT" "$HTTPS_PORT"; do
    ss -ltnpH "sport = :$port" 2>/dev/null | grep -oP 'pid=\K[0-9]+' \
      | sort -u | xargs -r kill -9 2>/dev/null
  done
  sleep 1
}

case "$MODE" in
  status) say "── ILONA 상태 ──"; show_status; exit $? ;;
  stop)   say "── ILONA 종료 ──"; stop_all;   exit 0  ;;
esac

# ============================== 여기서부터 기동 ==============================
say "── ILONA 기동 ──"

# ---- 1. 사전 점검 ------------------------------------------------------------
say ""
say "[1/6] 사전 점검"

# 시계. 이 보드는 RTC 배터리가 없어 부팅하면 시계가 과거로 간다. 그러면 HTTPS
# 인증서가 not yet valid 로 거부되고(폰이 못 붙는다) GPS 타임스탬프도 EC2 가
# 버린다. 한 번만 sudo bash scripts/fix_ntp_once.sh 를 돌려두면 자동으로 맞는다.
if [[ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" == "yes" ]]; then
  ok "시계 동기화됨 ($(date '+%m-%d %H:%M'))"
else
  bad "시계가 동기화되지 않았다 — 폰 접속(HTTPS)과 GPS 가 깨진다"
  warn "sudo bash $PROJECT_ROOT/scripts/fix_ntp_once.sh 를 한 번 실행할 것"
fi

# 카메라. /dev/videoN 번호는 USB 재연결마다 밀린다(실측: 폰 USB 테더링 착탈 후
# video0 -> video1). by-id 는 카메라 시리얼에 묶여 있어 안 바뀐다. 시리얼을
# 박아두면 카메라를 바꿀 때 조용히 실패하므로 여기서 찾아낸다.
if [[ -z "${ILONA_CAMERA_SOURCE:-}" ]]; then
  CAM="$(ls /dev/v4l/by-id/*-video-index0 2>/dev/null | head -1)"
  if [[ -n "$CAM" ]]; then
    export ILONA_CAMERA_SOURCE="$CAM"
    ok "카메라 $(basename "$CAM")"
  else
    export ILONA_CAMERA_SOURCE="0"
    warn "by-id 경로가 없다 — /dev/video0 으로 시도한다 (재연결 시 밀릴 수 있다)"
  fi
else
  ok "카메라 (지정됨) $ILONA_CAMERA_SOURCE"
fi

# 인형 스피커. udev 규칙이 /dev/pico_audio 심볼릭 링크를 만든다. 없으면 런타임이
# 폰 오디오 경로로 우회하므로 기동 자체는 된다.
if [[ "${ILONA_PICO_STREAM:-1}" == "0" ]]; then
  warn "인형 스피커 끔 (--no-pico) — 음성이 폰으로 나간다"
elif [[ -e /dev/pico_audio ]]; then
  ok "인형 스피커 /dev/pico_audio"
else
  warn "/dev/pico_audio 가 없다 — 폰 오디오로 우회한다"
  warn "  sudo cp $PROJECT_ROOT/scripts/99-pico-audio.rules /etc/udev/rules.d/ 후"
  warn "  sudo udevadm control --reload-rules && sudo udevadm trigger --action=add"
fi

MY_IP="$(hostname -I | tr ' ' '\n' | grep -Ev '^(127\.|172\.17\.)' | head -1)"
ok "주소 ${MY_IP:-?}  → 폰은 https://${MY_IP:-?}:$HTTPS_PORT"

# ---- 2. 음성 서버 선택 -------------------------------------------------------
say ""
say "[2/6] 음성 서버 선택"

# 음성 서버는 노트북에서 로컬 실행한다. 직결이 EC2 역터널 경유보다 빠르다
# (실측 핸드셰이크 18~32ms 대 95ms). 다만 Orin 이 폰 테더링에 있으면 사내망
# 노트북에 못 가므로 그때는 역터널로 넘어가야 한다. 그래서 후보를 순서대로 찔러
# 보고 먼저 되는 것을 쓴다 — 주소를 박아두지 않으려는 것이다.
#
# 2026-08-07: 노트북 주소를 .24 로 확정했다(.33 은 쓰지 않는다). .24 로 전체
# 왕복을 실측 확인했다 — session_ready -> stt_final -> llm_result -> reply_end,
# 응답 WAV 312KB/32kHz.
#
# 노트북 IP 가 바뀌면 이 목록을 고치거나 ILONA_VOICE_WS_URL 로 직접 준다.
VOICE_CANDIDATES="${ILONA_VOICE_CANDIDATES:-ws://70.12.246.24:8000 wss://i15a403.p.ssafy.io:8989}"

probe_ws() {
  # 포트만 열려 있는 것으로는 부족하다. 예전에 TLS 는 붙는데 WebSocket 업그레이드가
  # 타임아웃되는 상태가 있었다. 101 을 실제로 받아야 통과로 본다.
  #
  # 업그레이드까지만 하고 곧바로 닫는다. session_start 를 보내지 않는다 —
  # 음성 서버는 한 번에 한 세션만 받는다(실측 2026-08-07: 런타임이 붙어 있는데
  # smoke_test_remote_voice_stream.py 를 돌리자 런타임 세션이 timed out 으로
  # 떨어지고 voice_stream_connection_failed 가 반복됐다. 결국 서버가 응답을
  # 멈춰 노트북 쪽 재시작이 필요했다).
  #
  # 그래서 왕복 시험은 런타임을 내린 뒤에 할 것:
  #   ~/start_ilona.sh --stop
  #   ~/edge2server/.venv/bin/python \
  #     ~/ilona-drowsy/smoke_test_remote_voice_stream.py --url <URL>
  #   ~/start_ilona.sh
  "$VENV_PY" - "$1" <<'PY' 2>/dev/null
import base64, os, socket, ssl, sys
from urllib.parse import urlsplit

url = sys.argv[1]
parts = urlsplit(url)
secure = parts.scheme == "wss"
host = parts.hostname
port = parts.port or (443 if secure else 80)
path = parts.path or "/ws/voice-stream"
try:
    sock = socket.create_connection((host, port), timeout=4)
    if secure:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        sock = ctx.wrap_socket(sock, server_hostname=host)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall(
        f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
        f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
    )
    sock.settimeout(5)
    status = sock.recv(120).decode("latin1").split("\r\n")[0]
    sock.close()
    sys.exit(0 if "101" in status else 1)
except Exception:
    sys.exit(1)
PY
}

if [[ -n "${ILONA_VOICE_WS_URL:-}" ]]; then
  VOICE_URL="$ILONA_VOICE_WS_URL"
  ok "지정된 주소를 쓴다: $VOICE_URL"
else
  VOICE_URL=""
  for candidate in $VOICE_CANDIDATES; do
    if probe_ws "$candidate/ws/voice-stream"; then
      VOICE_URL="$candidate"
      ok "$candidate (WebSocket 101 확인)"
      break
    fi
    warn "$candidate 응답 없음"
  done
  if [[ -z "$VOICE_URL" ]]; then
    VOICE_URL="$(echo "$VOICE_CANDIDATES" | awk '{print $NF}')"
    bad "후보 전부 실패 — $VOICE_URL 로 두고 계속한다"
    warn "음성 서버 없이도 캐시 경고 WAV 는 나온다. 대화만 안 된다"
  fi
fi

# 경로를 붙이지 말 것. 정규화가 /ws/voice-stream 을 자동으로 붙인다. /ws/voice 를
# 넣으면 구 프로토콜로 조용히 연결된다(폐기 대상 라우트).
export ILONA_EDGE_VOICE_WS_URL="$VOICE_URL"
export ILONA_EDGE_VOICE_SERVER_URL="$VOICE_URL"
export ILONA_VOICE_URL="$VOICE_URL"
export ILONA_EDGE_VOICE_WS_PATH='/ws/voice-stream'

# ---- 3. 기존 프로세스 종료 ---------------------------------------------------
say ""
say "[3/6] 기존 프로세스 종료"
stop_all

# ---- 4. 설정 ----------------------------------------------------------------
say ""
say "[4/6] 설정"

export ILONA_ORIN_HOST='0.0.0.0'
export ILONA_ORIN_PORT="$HTTP_PORT"
export ILONA_HTTPS_ENABLED='1'
export ILONA_HTTPS_PORT="$HTTPS_PORT"
export ILONA_HTTPS_PUBLIC_HOST="${ILONA_HTTPS_PUBLIC_HOST:-$MY_IP}"
export ILONA_HTTPS_CA_CERT="$PROJECT_ROOT/certs/https/ilona-local-ca.crt"

# 프론트엔드. 기본값이 /tmp/irona-dist 라 재부팅에 날아간다. 영구 경로로 둔다.
export ILONA_FRONTEND_DIST="${ILONA_FRONTEND_DIST:-$HOME_DIR/irona-frontend-dist}"

# --- 인형 스피커 ---
export ILONA_PICO_STREAM="${ILONA_PICO_STREAM:-1}"
export ILONA_PICO_MUTE_PHONE="${ILONA_PICO_MUTE_PHONE:-1}"
# 0.4 = 약 -8dB. 인형 몸통에 넣은 상태에서 청취로 정했다(1.0 -> 0.7 -> 0.55 -> 0.4
# 순으로 비교, 2026-08-06). 0.3 아래로 내리면 int16 하위 비트를 버려 양자화
# 잡음이 생기므로 물리적 감쇠(솜, 직렬 저항)가 음질에 유리하다. 재시작 없이 바꾸려면
#   curl -X POST "http://127.0.0.1:8000/api/orin/pico/volume?level=0.5"
export ILONA_PICO_VOLUME="${ILONA_PICO_VOLUME:-1.0}"

# --- 개입 사다리 ---
# 서버 응답이 안 오면 캐시 WAV 로 넘어가는 시간. 기본 8초는 너무 길다 — 연결이
# 죽어 있으면 8초를 통째로 기다렸다가 소리가 났다(실측 2026-08-07 개입 #3:
# llm_result 는 212ms 에 나왔는데 재생은 8.27초). 캐시 WAV 는 이미 준비돼 있으니
# 기다릴 이유가 없다. 4초면 정상 응답(실측 1.1초)은 넉넉히 통과한다.
export ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC="${ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC:-4}"
# 경고가 끝나기 전에 마이크를 미리 여는 기능. 폰이 재생할 때는 운전자의 즉답을
# 놓치지 않으려는 장치였지만, 인형이 마이크 옆에서 말하는 지금은 자기 목소리를
# 듣는 창을 일부러 만드는 셈이다.
export ILONA_WARNING_EARLY_LISTEN_SEC="${ILONA_WARNING_EARLY_LISTEN_SEC:-0}"
export ILONA_WARNING_RETRY_INTERVAL_SEC='1'
export ILONA_WARNING_RETRY_MAX_SEC='30'
# EC2 가 stale 로 표시한 휴게소 추천도 방향이 확인된 것만 안내에 쓴다. 시계를
# 맞춘 뒤에도 30분 전 캐시를 stale 로 돌려주는 경우가 있어 남겨둔다.
export ILONA_REST_AREA_ALLOW_STALE="${ILONA_REST_AREA_ALLOW_STALE:-1}"
export ILONA_REST_RECOMMENDATION_INTERVAL_SEC='5'
export ILONA_REST_RECOMMENDATION_TIMEOUT_SEC='5'

# --- 음성 캡처 ---
export ILONA_EDGE_VOICE_ENABLED='1'
export ILONA_EDGE_VOICE_STREAMING='1'
export ILONA_EDGE_VOICE_ROOT="$EDGE_ROOT"
export ILONA_VOICE_TRANSPORT='stream'
export ILONA_VOICE_PROFILE="${ILONA_VOICE_PROFILE:-test}"
export ILONA_VOICE_COMMIT_SEQUENCE_MODE='last_frame'
# 시동어 모드. 1 이면 시동어 없이 상시 발화감지(VAD)로 돈다. 상시 감지는 주변
# 소음·발표자 말까지 턴으로 잡아서 시연에서 불안정하다. --vad 로 바꿀 수 있다.
export ILONA_VOICE_NO_WAKE="${ILONA_VOICE_NO_WAKE:-0}"
# 응답 오디오를 PCM 청크 스트리밍으로 받는다 (2026-08-08 서버팀 요청).
# wav_complete 는 122~186KB(실측)를 전부 받은 뒤에야 재생이 시작돼 회선이
# 느릴수록 그 시간이 통째로 체감 지연에 더해진다. pcm_stream 은 첫 청크부터
# 재생한다. 순서 중요 - 서버가 앞의 것부터 고르고, 뒤의 wav_complete 는 협상
# 실패 시 자동 폴백이다. 인형 경로는 허브 구독(orin_runtime.py:229)과
# 리샘플(pico_stream.py ratecv)이 이미 받치고 있다.
export VOICE_REPLY_AUDIO_MODES="${VOICE_REPLY_AUDIO_MODES:-pcm_stream,wav_complete}"
# TCP 는 상대가 죽어도 이쪽에서 쓸 때까지 모른다. 실측 15분에 재연결 10회, 그중
# 7건이 server_disconnected_during_utterance — 유휴 중 죽어 있다가 발화 시점에
# 발각된 것이다. PING 이 그 구간을 메운다.
export ILONA_VOICE_WS_KEEPALIVE_SEC="${ILONA_VOICE_WS_KEEPALIVE_SEC:-15}"
export ILONA_AUDIO_INPUT_MATCH="${ILONA_AUDIO_INPUT_MATCH:-Brio 100,Brio,Webcam,USB Audio,USB}"
export ILONA_AUDIO_INPUT_SAMPLE_RATE='16000'

# --- 감지·캘리브레이션 ---
# MediaPipe 기본 0.5 는 실내 조명에서 얼굴을 놓쳤다.
export ILONA_FACE_DETECTION_CONFIDENCE='0.25'
export ILONA_FACE_TRACKING_CONFIDENCE='0.25'
export ILONA_FACE_ABSENCE_GRACE_SEC='3.0'
export ILONA_CALIBRATION_AUTO_READY='0'
export ILONA_CALIBRATION_MIN_YAW_RANGE_DEG='12'
export ILONA_CALIBRATION_MIN_PITCH_RANGE_DEG='8'
export ILONA_CALIBRATION_CIRCULAR_MAX_RETRIES='2'
export ILONA_DRIVER_ROI_ENABLED='1'
export ILONA_DRIVER_ROI_FULL_FRAME_FALLBACK='1'
export ILONA_DRIVER_ROI_FALLBACK_INTERVAL_FRAMES='1'
export ILONA_DRIVER_ROI_X_MIN='0.0'; export ILONA_DRIVER_ROI_X_MAX='1.0'
export ILONA_DRIVER_ROI_Y_MIN='0.0'; export ILONA_DRIVER_ROI_Y_MAX='1.0'
export ILONA_HAND_INFERENCE='0'
export ILONA_MONITORING_VIDEO='1'
# 캘리브레이션 화면에는 EAR·색 변화 오버레이를 그리지 않는다.
export ILONA_OVERLAY_ONLY_WHILE_MONITORING='1'
export ILONA_MEDIAPIPE_SKIP_SOUNDDEVICE='1'

# --- 위치/GPS ---
# EDGE_INTEGRATION §4: 1Hz 보다 느리면 서버가 COLLECTING 에서 못 나온다.
export ILONA_LOCATION_PHONE_INTERVAL_SEC='1'
export ILONA_LOCATION_FORWARD_INTERVAL_SEC='1'
export ILONA_LOCATION_MAX_ACCURACY_M='50'
export ILONA_LOCATION_WINDOW_SEC='15'
export ILONA_LOCATION_REQUEST_TIMEOUT_SEC='0.8'
export ILONA_LOCATION_POST_URL="${ILONA_LOCATION_POST_URL:-http://i15A403.p.ssafy.io:8080/api/v1/driving/location}"
export ILONA_REST_RECOMMENDATIONS_URL="${ILONA_REST_RECOMMENDATIONS_URL:-http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations}"

# --- 폰 PCM (인형이 재생하므로 뮤트되지만 경로는 살려 둔다) ---
export ILONA_PCM_REPLY_ENABLED='1'
export ILONA_PCM_INITIAL_BUFFER_MS='150'
export ILONA_WS_PING_INTERVAL_SEC='30'
export ILONA_WS_PING_TIMEOUT_SEC='300'

# --- 경고 WAV ---
export ILONA_LEVEL1_WAV="$PROJECT_ROOT/assets/warnings/level1.wav"
export ILONA_LEVEL2_WAV="$PROJECT_ROOT/assets/warnings/level2.wav"
export ILONA_LEVEL3_WAV="$PROJECT_ROOT/assets/warnings/level3.wav"

# --- 비상 통화 (기본 꺼짐. 켜려면 번호를 주고 index 를 1~4 로) ---
# 4차 개입(REST_STOP_GUIDANCE)에서 비상 연락처로 전화한다. 앱이
# emergency_call 이벤트를 받아 CALL_PHONE 으로 즉시 발신한다(2026-08-09 계약).
export ILONA_EMERGENCY_CALL_INDEX="${ILONA_EMERGENCY_CALL_INDEX:-4}"
# 배포 시 실제 번호로 지정한다:  export ILONA_EMERGENCY_CALL_NUMBER=01000000000
export ILONA_EMERGENCY_CALL_NUMBER="${ILONA_EMERGENCY_CALL_NUMBER:-010-xxxx-xxxx}"
export ILONA_EMERGENCY_CALL_MODE="${ILONA_EMERGENCY_CALL_MODE:-dial}"

# --- 로그 ---
# 네 로그를 모두 같은 run_id 로 맞춘다. 예전 restart 스크립트는 이벤트 로그만
# 새 run 으로 바꾸고 conversation/location/voice_latency 는 옛 run 디렉터리를
# 계속 가리켜서, 여러 run 의 기록이 한 곳에 섞였다.
export ILONA_RUNTIME_RUN_ID="$(date +%Y%m%d_%H%M%S)"
RUN_DIR="$PROJECT_ROOT/logs/drowsy_phone_test/runs/$ILONA_RUNTIME_RUN_ID"
mkdir -p "$RUN_DIR"
export ILONA_INTERVENTION_EVENT_LOG="$RUN_DIR/intervention_events.jsonl"
export ILONA_CONVERSATION_LOG="$RUN_DIR/conversation_turns.jsonl"
export ILONA_LOCATION_LOG="$RUN_DIR/location_events.jsonl"
export ILONA_VOICE_LATENCY_LOG="$RUN_DIR/voice_latency.jsonl"

ok "run_id $ILONA_RUNTIME_RUN_ID"
ok "인형 음량 $ILONA_PICO_VOLUME / 폴백 ${ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC}초 / keepalive ${ILONA_VOICE_WS_KEEPALIVE_SEC}초"
if [[ "$ILONA_VOICE_NO_WAKE" == "1" ]]; then
  ok "시동어 끔 — 상시 발화감지"
else
  ok "시동어 켬"
fi
if [[ "$ILONA_EMERGENCY_CALL_INDEX" != "0" && -n "$ILONA_EMERGENCY_CALL_NUMBER" ]]; then
  ok "비상 통화 ${ILONA_EMERGENCY_CALL_INDEX}차 개입, ...${ILONA_EMERGENCY_CALL_NUMBER: -4} ($ILONA_EMERGENCY_CALL_MODE)"
fi

# ---- 5. 인증서 + HTTPS 종단 --------------------------------------------------
say ""
say "[5/6] 인증서 · HTTPS 종단"

# 주소가 바뀌면 서버 인증서를 다시 발급한다. CA 는 재사용하므로 폰에 CA 를 다시
# 설치할 필요가 없다. 핫스팟/테더링으로 옮겼다면 '붙은 뒤에' 실행해야 그 주소가
# SAN 에 들어간다 — 그래서 이 단계가 런타임 기동 직전에 있다.
if bash "$PROJECT_ROOT/scripts/setup_https_cert.sh" "$ILONA_HTTPS_PUBLIC_HOST" 2>&1 | tail -2 | sed 's/^/  /'; then
  ok "인증서 준비"
else
  warn "인증서 스크립트가 실패했다 — 폰 접속(HTTPS)이 안 될 수 있다"
fi

# orin_runtime.py 는 평문 8000 만 연다. 이 프록시가 없으면 폰이 secure context 를
# 못 얻어 GPS(geolocation)가 죽는다.
mkdir -p "$PROJECT_ROOT/logs/https_proxy"
setsid "$VENV_PY" "$PROJECT_ROOT/scripts/https_tls_proxy.py" \
  --listen-host 0.0.0.0 --listen-port "$HTTPS_PORT" \
  --upstream-host 127.0.0.1 --upstream-port "$HTTP_PORT" \
  --cert-file "$PROJECT_ROOT/certs/https/orin-https.crt" \
  --key-file  "$PROJECT_ROOT/certs/https/orin-https.key" \
  > "$PROJECT_ROOT/logs/https_proxy/stdout.log" \
  2> "$PROJECT_ROOT/logs/https_proxy/stderr.log" < /dev/null &
ok "HTTPS 종단 $HTTPS_PORT → $HTTP_PORT"

# ---- 6. 런타임 --------------------------------------------------------------
say ""
say "[6/6] 런타임"

if [[ "$FOREGROUND" -eq 1 ]]; then
  ok "포그라운드로 실행한다 (Ctrl-C 로 종료)"
  say ""
  exec "$VENV_PY" "$PROJECT_ROOT/orin_runtime.py"
fi

# setsid 로 세션을 끊어 둔다. exec 로 포그라운드에 두면 SSH 가 끊길 때 런타임도
# 같이 죽는다 — 이 보드에서 SSH 가 끊긴 이력이 있어 기본을 분리 실행으로 둔다.
setsid "$VENV_PY" "$PROJECT_ROOT/orin_runtime.py" \
  > "$RUN_DIR/runtime_stdout.log" \
  2> "$RUN_DIR/runtime_stderr.log" < /dev/null &

# 기동을 기다린다. MediaPipe 모델 로드와 카메라 열기에 시간이 걸린다.
printf '  기동 대기'
UP=0
for _ in $(seq 1 60); do
  if curl -s --max-time 2 "http://127.0.0.1:$HTTP_PORT/api/orin/status" >/dev/null 2>&1; then
    UP=1; break
  fi
  printf '.'; sleep 1
done
printf '\n'

if [[ "$UP" -eq 0 ]]; then
  bad "런타임이 60초 안에 응답하지 않았다"
  warn "로그: tail -40 $RUN_DIR/runtime_stderr.log"
  tail -15 "$RUN_DIR/runtime_stderr.log" 2>/dev/null | sed 's/^/    /'
  exit 1
fi
ok "런타임 응답 (포트 $HTTP_PORT)"

say ""
say "── 상태 ──"
show_status

say ""
say "── 다음 ──"
say "  폰 접속     https://${MY_IP:-?}:$HTTPS_PORT"
say "  인형 시험   curl -X POST 'http://127.0.0.1:$HTTP_PORT/api/orin/pico/test?level=1'"
say "  경고 시험   curl -X POST 'http://127.0.0.1:$HTTP_PORT/api/orin/debug/level1-warning'"
say "  상태        ~/start_ilona.sh --status"
say "  종료        ~/start_ilona.sh --stop"
say "  로그        tail -f $RUN_DIR/runtime_stderr.log"
