#!/usr/bin/env bash
# 현재 실행 중이던 orin_runtime(pid 222981, run_id 20260805_162035)의 환경을
# 그대로 보존해 재시작한다. 인형 스피커 스트리밍만 새로 켠다.
# 되돌리려면 ILONA_PICO_STREAM=0 으로 두거나 실행 후
#   curl -X POST 'http://127.0.0.1:8000/api/orin/pico/stream?enabled=false'
set -euo pipefail
cd /home/orin/ilona-drowsy

# 패턴 매칭으로 죽이지 않는다. 느슨한 패턴은 그 문자열을 포함한 다른 셸 명령까지
# 매치해서 호출자를 죽이고(실측 exit 144), 앵커로 묶으면 절대경로/상대경로 차이로
# 아무것도 못 죽여 포트가 안 비었다(실측 "address already in use", exit 3).
# 8000번을 실제로 붙잡고 있는 프로세스를 찾아 끝낸다.
holder="$(ss -H -ltnp 'sport = :8000' 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1 || true)"
if [ -n "${holder:-}" ]; then
  echo "포트 8000 점유 프로세스 $holder 종료"
  kill "$holder" 2>/dev/null || true
  for _ in $(seq 1 30); do
    kill -0 "$holder" 2>/dev/null || break
    sleep 0.5
  done
  kill -9 "$holder" 2>/dev/null || true
fi

# 포트가 실제로 비었는지 확인한다. 카메라와 직렬 포트도 같이 풀려야 한다.
for _ in $(seq 1 20); do
  ss -H -ltn 'sport = :8000' 2>/dev/null | grep -q . || break
  sleep 0.5
done

export ILONA_AUDIO_INPUT_MATCH='Brio 100,Brio,Webcam,USB Audio,USB'
export ILONA_CALIBRATION_AUTO_READY='0'
export ILONA_CALIBRATION_CIRCULAR_MAX_RETRIES='2'
export ILONA_CALIBRATION_MIN_PITCH_RANGE_DEG='8'
export ILONA_CALIBRATION_MIN_YAW_RANGE_DEG='12'
# USB 재연결마다 /dev/videoN 번호가 밀린다(실측: 폰 USB 테더링 착탈 후
# video0 -> video1). by-id 심볼릭 링크는 카메라 시리얼에 묶여 있어 안 바뀐다.
export ILONA_CAMERA_SOURCE=/dev/v4l/by-id/usb-046d_Brio_100_2515ZBG0WB88-video-index0
export ILONA_CONVERSATION_LOG='/home/orin/ilona-drowsy/logs/drowsy_phone_test/runs/20260805_162035/conversation_turns.jsonl'
export ILONA_DRIVER_ROI_ENABLED='1'
export ILONA_DRIVER_ROI_FALLBACK_INTERVAL_FRAMES='1'
export ILONA_DRIVER_ROI_FULL_FRAME_FALLBACK='1'
export ILONA_DRIVER_ROI_X_MAX='1.0'
export ILONA_DRIVER_ROI_X_MIN='0.0'
export ILONA_DRIVER_ROI_Y_MAX='1.0'
export ILONA_DRIVER_ROI_Y_MIN='0.0'
export ILONA_EDGE_VOICE_ENABLED='1'
export ILONA_EDGE_VOICE_SERVER_PATH='/voice'
export ILONA_EDGE_VOICE_SERVER_URL='ws://70.12.246.33:8000/ws/voice-stream'
export ILONA_EDGE_VOICE_STREAMING='1'
export ILONA_EDGE_VOICE_WS_PATH='/ws/voice-stream'
export ILONA_EDGE_VOICE_WS_URL='ws://70.12.246.33:8000/ws/voice-stream'
export ILONA_FACE_ABSENCE_GRACE_SEC='3.0'
export ILONA_FACE_DETECTION_CONFIDENCE='0.25'
export ILONA_FACE_TRACKING_CONFIDENCE='0.25'
export ILONA_FRONTEND_DIST='/home/orin/irona-frontend-dist'
export ILONA_HAND_INFERENCE='0'
export ILONA_HTTPS_CA_CERT='/home/orin/ilona-drowsy/certs/https/ilona-local-ca.crt'
export ILONA_INTERVENTION_EVENT_LOG='/home/orin/ilona-drowsy/logs/drowsy_phone_test/runs/20260805_162035/intervention_events.jsonl'
export ILONA_LEVEL1_WAV='/home/orin/ilona-drowsy/assets/warnings/level1.wav'
export ILONA_LEVEL2_WAV='/home/orin/ilona-drowsy/assets/warnings/level2.wav'
export ILONA_LEVEL3_WAV='/home/orin/ilona-drowsy/assets/warnings/level3.wav'
export ILONA_LOCATION_FORWARD_INTERVAL_SEC='1'
export ILONA_LOCATION_LOG='/home/orin/ilona-drowsy/logs/drowsy_phone_test/runs/20260805_162035/location_events.jsonl'
export ILONA_LOCATION_MAX_ACCURACY_M='50'
export ILONA_LOCATION_PHONE_INTERVAL_SEC='1'
export ILONA_LOCATION_POST_URL='http://i15A403.p.ssafy.io:8080/api/v1/driving/location'
export ILONA_LOCATION_REQUEST_TIMEOUT_SEC='0.8'
export ILONA_LOCATION_SIM_DURATION_SEC='0'
export ILONA_LOCATION_SIM_ROUTE='approach'
export ILONA_LOCATION_WINDOW_SEC='15'
export ILONA_MONITORING_VIDEO='1'
export ILONA_ORIN_HOST='0.0.0.0'
export ILONA_ORIN_PORT='8000'
export ILONA_PCM_INITIAL_BUFFER_MS='150'
export ILONA_PCM_REPLY_ENABLED='1'
export ILONA_REST_RECOMMENDATIONS_URL='http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations'
export ILONA_REST_RECOMMENDATION_INTERVAL_SEC='5'
export ILONA_REST_RECOMMENDATION_TIMEOUT_SEC='5'
export ILONA_RUNTIME_RUN_ID='20260805_162035'
export ILONA_VOICE_COMMIT_SEQUENCE_MODE='last_frame'
export ILONA_VOICE_LATENCY_LOG='/home/orin/ilona-drowsy/logs/drowsy_phone_test/runs/20260805_162035/voice_latency.jsonl'
export ILONA_VOICE_PROFILE='test'
export ILONA_VOICE_TRANSPORT='stream'
export ILONA_VOICE_URL='ws://70.12.246.33:8000/ws/voice-stream'
export ILONA_VOICE_WS_URL=''
export ILONA_WARNING_RETRY_INTERVAL_SEC='1'
export ILONA_WARNING_RETRY_MAX_SEC='30'

# 새 run_id로 로그를 분리한다. 기존 run의 이벤트 로그를 덮어쓰지 않는다.
export ILONA_RUNTIME_RUN_ID="$(date +%Y%m%d_%H%M%S)"
export ILONA_INTERVENTION_EVENT_LOG="/home/orin/ilona-drowsy/logs/drowsy_phone_test/runs/${ILONA_RUNTIME_RUN_ID}/intervention_events.jsonl"
mkdir -p "$(dirname "$ILONA_INTERVENTION_EVENT_LOG")"

# 인형 스피커로 음성 출력을 옮긴다.
export ILONA_PICO_STREAM=1
export ILONA_PICO_MUTE_PHONE=1
# 서버 응답이 안 오면 캐시 WAV로 넘어가는 시간. 기본 8초는 너무 길다 -- 연결이
# 죽어 있으면 8초를 통째로 기다렸다가 소리가 난다(실측 2026-08-07 개입 #3:
# llm_result 는 212ms 에 나왔는데 재생은 8.27초). 캐시 WAV 는 이미 준비돼 있으니
# 기다릴 이유가 없다. 4초면 정상 응답(실측 1.1초)은 넉넉히 통과한다.
export ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC=4

# 음성 서버 WebSocket 유휴 keepalive(초). TCP 는 상대가 죽어도 쓸 때까지 모른다.
# 실측: 15분에 재연결 10회, 7건이 server_disconnected_during_utterance --
# 유휴 중 죽어 있다가 발화 때 발각된 것이다. PING 이 그 구간을 메운다.
export ILONA_VOICE_WS_KEEPALIVE_SEC=15

# 출력 음량. 0.4 = 약 -8dB. 인형 몸통에 넣은 상태에서 청취로 정한 값이다
# (2026-08-06, 1.0 -> 0.7 -> 0.55 -> 0.4 순으로 비교). 재시작 없이 바꾸려면:
#   curl -X POST "http://127.0.0.1:8000/api/orin/pico/volume?level=0.5"
# 0.3 아래로 더 내려야 하면 int16 하위 비트를 버려 양자화 잡음이 생기므로
# 소프트웨어 감쇠보다 물리적 감쇠(솜, 직렬 저항)가 음질에 유리하다.
export ILONA_PICO_VOLUME=0.4

# 시동어("헤이 자비스")를 요구하지 않고 항상 듣는다. 기본 openWakeWord 모델을
# 아직 우리 시동어로 학습시키지 않아서, 테스트/시연에서는 자유 대화 턴으로 돈다.
# 학습된 모델이 준비되면 이 줄을 지우면 시동어 모드로 돌아간다.
# 시동어 모드. 1 이면 시동어 없이 상시 발화감지(VAD)로 돌아간다.
# 상시 감지는 주변 소음·발표자 말까지 턴으로 잡아서 시연에서 불안정하다.
# capture_stream.py:79 의 NO_WAKE 가 이 값을 읽는다.
export ILONA_VOICE_NO_WAKE=0

# 경고가 끝나기 전에 마이크를 미리 여는 기능을 끈다. 폰이 재생할 때는 운전자의
# 즉답을 놓치지 않으려는 장치였지만, 인형이 마이크 옆에서 말하는 지금은 자기
# 목소리를 듣는 창을 일부러 만드는 셈이다.
export ILONA_WARNING_EARLY_LISTEN_SEC=0

# Orin 이 폰 테더링에 있으면 사내망 노트북(70.12.246.33)에 직접 못 간다.
# EC2 역터널 경유로 붙는다. 경로를 붙이지 말 것 - 정규화가 /ws/voice-stream 을
# 자동으로 붙인다. /ws/voice 를 넣으면 구 프로토콜로 조용히 연결된다.
# 무조건 덮어쓴다. 이 스크립트는 위에서 기존 프로세스의 ILONA_* 를 전부 복원하는데,
# 거기에 옛 LAN 주소가 들어 있어 ${VAR:-기본값} 으로는 절대 바뀌지 않는다(실측).
# 사내망에서 노트북 직결로 되돌리려면 이 두 줄을 그 주소로 바꾼다.
export ILONA_EDGE_VOICE_WS_URL="wss://i15a403.p.ssafy.io:8989"
export ILONA_EDGE_VOICE_SERVER_URL="wss://i15a403.p.ssafy.io:8989"

# EC2가 stale로 표시한 휴게소 추천도 안내에 쓴다(방향 확인된 것만).
# 시계를 sudo date -s로 맞춘 뒤에도 EC2가 30분 전 캐시를 stale로 돌려주는 경우가
# 있어 남겨둔다. 완전히 신선해지면 지워도 된다.
export ILONA_REST_AREA_ALLOW_STALE=1

# 인증서를 현재 주소로 맞춘다. 핫스팟/테더링으로 옮기면 주소가 바뀌므로
# 붙은 뒤에 실행해야 그 주소가 SAN 에 들어간다.
bash /home/orin/ilona-drowsy/scripts/setup_https_cert.sh "${ILONA_HTTPS_PUBLIC_HOST:-$(hostname -I | awk '{print $1}')}" || true

# 폰용 HTTPS 종단. orin_runtime.py 는 평문 8000 만 연다. 이게 없으면 폰이
# secure context 를 못 얻어 GPS 가 죽는다. 예전에는 start_drowsy_phone_test.sh
# 에만 있어서, 이 스크립트로 재시작하면 8443 이 조용히 비어 있었다.
pkill -f "https_tls_proxy.py" 2>/dev/null || true
mkdir -p /home/orin/ilona-drowsy/logs/https_proxy
setsid /home/orin/ilona-drowsy/.venv/bin/python \
  /home/orin/ilona-drowsy/scripts/https_tls_proxy.py \
  --listen-host 0.0.0.0 --listen-port 8443 \
  --upstream-host 127.0.0.1 --upstream-port 8000 \
  --cert-file /home/orin/ilona-drowsy/certs/https/orin-https.crt \
  --key-file /home/orin/ilona-drowsy/certs/https/orin-https.key \
  > /home/orin/ilona-drowsy/logs/https_proxy/stdout.log \
  2> /home/orin/ilona-drowsy/logs/https_proxy/stderr.log < /dev/null &
echo "HTTPS 프록시 시작 (8443)"

exec /home/orin/ilona-drowsy/.venv/bin/python /home/orin/ilona-drowsy/orin_runtime.py
