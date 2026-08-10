# Orin 통합 MVP 실행

이 진입점 하나가 다음 흐름을 실행한다.

```text
카메라 → MediaPipe/규칙 기반 졸음 판정 → 설정형 상태머신
       ├─ 로컬 긴급 경고(항상 우선)
       ├─ 프론트 상태 WebSocket
       └─ Orin 마이크 ↔ 노트북 STT/LLM/TTS ↔ Orin 스피커
```

## 1. 노트북 음성 서버

노트북 서버는 외부 접속을 받을 수 있게 반드시 `0.0.0.0`으로 연다.

```bash
python -m uvicorn server.main:app --host 0.0.0.0 --port 8000
```

노트북 방화벽에서도 TCP 8000을 허용한다.

## 2. Orin 준비

```bash
sudo apt-get update
sudo apt-get install -y python3-venv portaudio19-dev libgl1
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Jetson의 Python/aarch64 조합에 맞는 MediaPipe wheel이 PyPI에서 제공되지 않으면
Jetson용 wheel을 별도로 설치해야 한다. 이 경우에도 나머지 Orin 런타임 코드는 그대로 쓴다.

오디오 장치는 다음으로 확인하고 `config/orin_mvp.yaml`의 `input_device`와
`output_device`에 인덱스를 넣는다.

```bash
python -c "import sounddevice as sd; print(sd.query_devices())"
```

## 3. 실행

```bash
# 레거시 음성 브리지 전용. 현재 마이크 경로는 edge2server(wake_voice)이며
# ILONA_EDGE_VOICE_WS_URL 을 쓴다. /ws/voice 는 폐기 예정 라우트다.
export ILONA_EDGE_VOICE_WS_URL=ws://노트북_LAN_IP:8000      # 경로 없이 (자동으로 /ws/voice-stream)
export ILONA_CAMERA_SOURCE=0
# 화면 클릭 없이 방향별 캘리브레이션을 연속 진행하려면:
export ILONA_CALIBRATION_AUTO_READY=1
python orin_runtime.py
```

`ILONA_CAMERA_SOURCE`는 USB 카메라 번호 또는 `gst:`로 시작하는 Jetson
GStreamer 파이프라인을 받을 수 있다. 가장 빠른 MVP는 USB UVC 웹캠의 `0`번 장치를 권장한다.

기본 포트는 8000이며 프론트와 상태 확인 API는 다음을 사용한다.

- 졸음 원본 상태: `ws://ORIN_IP:8000/ws/state`
- 개입 상태·음성 연결: `ws://ORIN_IP:8000/ws/orin`
- 통합 상태 확인: `http://ORIN_IP:8000/api/orin/status`
- 카메라/감지 헬스: `http://ORIN_IP:8000/api/health`
- 정책 다시 읽기: `POST http://ORIN_IP:8000/api/orin/policy/reload`
- GPS 상태: `GET http://ORIN_IP:8000/api/orin/location`
- 휴대폰 GPS 입력: `POST http://ORIN_IP:8000/api/orin/location`

GPS 서버 연동은 다음처럼 선택적으로 켠다.

```bash
export ILONA_LOCATION_POST_URL=http://i15A403.p.ssafy.io:8080/api/v1/driving/location
export ILONA_LOCATION_FORWARD_INTERVAL_SEC=1
export ILONA_LOCATION_WINDOW_SEC=15
```

GPS 상세 응답 스키마와 프론트 연동 계약은
`docs/12_gps_location_integration_20260731.md`에 고정해 두었다.

## 4. 상태와 액션 변경

`config/orin_mvp.yaml`은 졸음 모델의 `escalation_level`을 그대로
`LEVEL_0`~`LEVEL_3` 상태로 사용한다. 각 레벨의 진입/이탈 액션을 바꿀 수 있다.
수정 후 서버를 재시작하지 않고 `/api/orin/policy/reload`를 호출할 수 있다.

지원 조건 예:

- `risk_level_gte: 2`
- `risk_level_eq: 0`
- `state_elapsed_sec_gte: 5`
- `risk_stable_sec_gte: 3`
- `all` / `any` 조합

기본 액션:

- `local_alert`: 원격 음성을 선점하고 로컬 WAV 또는 비프음 재생
- `voice_session`: 노트북 대화를 위한 마이크 송신 활성/비활성
- `emit_event`: 프론트가 소비할 이벤트 발행
- `log`: 로그 출력

GPIO, CAN, 지도 조회 등은 `ActionRegistry.register()`로 새 액션을 추가할 수 있다.

## 5. MVP 합격 확인

1. `/api/orin/status`에서 `voice.connected=true` 확인
2. 얼굴 캘리브레이션 완료
3. 위험 1단계에서 `LEVEL_0 → LEVEL_1`, 로컬 비프음 확인
4. `LEVEL_1` 이상에서 마이크 발화가 노트북으로 전달되는지 확인
5. `LEVEL_2/3`에서 원격 음성보다 강한 로컬 경고가 먼저 나오는지 확인
6. 노트북 서버를 끈 상태에서도 로컬 비프음과 상태머신이 계속 동작하는지 확인

카메라 판정을 기다리지 않고 배선만 먼저 확인하려면 디버그 모드로 실행한다.

```bash
export ILONA_DEBUG_RISK_OVERRIDE=1
python orin_runtime.py

curl -X POST http://localhost:8000/api/orin/debug/risk \
  -H 'Content-Type: application/json' -d '{"risk_level": 1}'
curl -X POST http://localhost:8000/api/orin/debug/risk \
  -H 'Content-Type: application/json' -d '{"risk_level": 2}'
curl -X POST http://localhost:8000/api/orin/debug/risk \
  -H 'Content-Type: application/json' -d '{"risk_level": 0}'
```

`{"risk_level": null}`을 보내면 다시 실제 졸음 모델 입력으로 돌아간다.
