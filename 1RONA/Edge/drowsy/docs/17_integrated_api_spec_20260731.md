# Irona Orin 통합 서비스 API 명세

> 2026-08-04 변경: 졸음 대응의 내부 `Level 1/2/3` 상태는
> `management_active`·`intervention_count`·`recovery_clear_count` 기반 관리
> 세션으로 대체됐다. 이 문서에 남은 `accepted_level`/`LEVEL_N`은 기존 프론트와
> 캐시 WAV 호환 출력이다. 최신 상태·이벤트 계약은
> `docs/22_drowsiness_management_session_20260804.md`를 우선한다.

작성일: 2026-07-31  
대상 런타임: `/home/orin/ilona-drowsy/orin_runtime.py`  
현재 Base URL: `http://70.12.247.84:8000`

이 문서는 현재 Orin 통합 프로그램에서 실제로 확인되는 인터페이스를 다음 세
종류로 나눠 정리한다.

1. 휴대폰·테스트 도구가 Orin에 호출하는 HTTP API
2. 휴대폰이 Orin에 연결하는 WebSocket API
3. Orin이 음성 서버·애플리케이션 서버에 호출하는 외부 API

현재 사용자 인증이나 세션 쿠키는 없다. `/api/orin/edge-voice/**` 내부 콜백만
런타임이 생성한 `X-Ilona-Token`으로 보호된다. 따라서 8000번 포트를 인터넷에
그대로 공개하면 안 된다.

## 1. 전체 요약

### 1.1 HTTP API

| 구분 | Method | Path | 용도 |
|---|---|---|---|
| 감지 | GET | `/api/health` | 카메라·감지·캘리브레이션 상태 |
| 감지 | POST | `/api/session/start` | 새 운전자 세션 및 캘리브레이션 시작 |
| 영상 | GET | `/api/video_feed` | MJPEG 카메라 스트림 |
| 차량 | GET | `/api/speed` | 현재 속도 및 주행 여부 |
| 차량 | POST | `/api/speed` | 테스트/센서 속도 입력 |
| 캘리브레이션 | POST | `/api/calibration/restart` | 정차 중 재캘리브레이션 |
| 캘리브레이션 | POST | `/api/calibration/ready` | 방향 전환 단계 준비 완료 |
| 기록 | GET | `/api/history` | 현재 세션 졸음 상태 타임라인 |
| 통합 | GET | `/api/orin/status` | 전체 Orin 통합 상태 |
| GPS | GET | `/api/orin/location` | GPS 전달·추천 상태 |
| GPS | POST | `/api/orin/location` | 휴대폰 GPS 한 건 입력 |
| GPS | POST | `/api/orin/location/diagnostic` | 브라우저 GPS 권한·오류 기록 |
| 휴식 장소 | POST | `/api/orin/rest-area/test` | 경부고속도로 남행 GPS 테스트 시작 |
| 휴식 장소 | GET | `/api/orin/rest-area/test` | GPS 테스트 진행·추천 결과 조회 |
| 성능 | GET | `/api/orin/performance` | 감지·음성·GPS 성능 상태 |
| 제어 | POST | `/api/orin/state/reset` | 감독 상태 초기화 |
| 제어 | POST | `/api/orin/policy/reload` | 상태머신 정책 재로드 |
| 디버그 | POST | `/api/orin/debug/risk` | 위험 Level 강제 입력 |
| 음성 | POST | `/api/orin/voice/manual` | 수동 음성 Listen 상태 전환 |
| 대화 | POST | `/api/orin/conversation` | 연속 대화 모드 시작·종료 |
| 디버그 | POST | `/api/orin/debug/level1-warning` | Level 1 경고→Listen 통합 시험 |
| 내부 음성 | POST | `/api/orin/edge-voice/event` | Edge 음성 이벤트 콜백 |
| 내부 음성 | POST | `/api/orin/edge-voice/stream/start` | 동적 TTS PCM 시작 |
| 내부 음성 | POST | `/api/orin/edge-voice/stream/chunk` | 동적 TTS PCM 청크 |
| 내부 음성 | POST | `/api/orin/edge-voice/stream/end` | 동적 TTS PCM 종료 |
| 내부 음성 | POST | `/api/orin/edge-voice/stream/cancel` | 동적 TTS PCM 취소 |
| 내부 음성 | POST | `/api/orin/edge-voice/reply` | 완성 WAV 응답 전달 |
| 음성 | GET | `/api/orin/voice/latest.wav` | 마지막 완성 WAV 다운로드 |

OpenAPI에 등록된 HTTP 작업은 총 27개다. `/video`, `/conversation`, 정적
프론트 경로는 OpenAPI에서 제외되며 아래에서 별도로 설명한다.

### 1.2 WebSocket API

| Path | 방향 | 용도 |
|---|---|---|
| `/ws/state` | Orin → 클라이언트 | 감지 상태 10Hz 전송 |
| `/ws/orin` | 양방향 | 전체 snapshot·이벤트·GPS·오디오 ACK |
| `/ws/audio` | 주로 Orin → 휴대폰 | 완성 WAV 경고/응답 전송 |
| `/ws/audio-stream` | 양방향 | 동적 답변 raw PCM 스트리밍 및 재생 계측 |

### 1.3 외부 연동

| 대상 | Method/Protocol | URL | 용도 |
|---|---|---|---|
| 기존 음성 서버 | WebSocket | `ws://70.12.246.24:8000/ws/voice-stream` | PCM 입력→STT·LLM·TTS |
| 애플리케이션 서버 | POST | `http://i15A403.p.ssafy.io:8080/api/v1/driving/location` | GPS 좌표 전달 |
| 애플리케이션 서버 | GET | `http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations` | ETA 기준 휴식 장소 조회 |

## 2. 공통 규칙

### 2.1 Content-Type

- 일반 JSON: `application/json`
- 완성 음성: `audio/wav`
- PCM 청크: `audio/pcm`, signed PCM16LE
- 카메라: `multipart/x-mixed-replace; boundary=frame`
- WebSocket JSON: UTF-8 text frame
- WebSocket 음성: binary frame

### 2.2 시간

- `timestamp`: Unix epoch seconds
- `recordedAt`: ISO-8601, 서버 전달 시 UTC `Z`로 정규화
- `*_monotonic_ns`: 장치 내부 지연 측정용 monotonic nanoseconds
- 서로 다른 장치의 monotonic 값을 절대 시각처럼 직접 비교하면 안 된다.

### 2.3 일반 오류

FastAPI Pydantic 검증 실패는 HTTP 422를 반환한다.

```json
{
  "detail": [
    {
      "loc": ["body", "latitude"],
      "msg": "Field required",
      "type": "missing"
    }
  ]
}
```

내부 음성 콜백에 올바른 `X-Ilona-Token`이 없으면:

```http
HTTP/1.1 403 Forbidden
```

```json
{"detail":"invalid edge voice callback token"}
```

## 3. 감지·세션·영상 API

### 3.1 `GET /api/health`

카메라 추론 스레드, 세션, 캘리브레이션의 가벼운 상태를 반환한다.

응답 예시:

```json
{
  "detector_running": true,
  "detector_error": null,
  "mode": "monitoring",
  "session_id": "session-...",
  "camera_source": 0,
  "status_ready": true,
  "hand_tracking": {
    "enabled": false,
    "mode": "disabled"
  },
  "monitoring_video_enabled": true,
  "calibration": {
    "done": true,
    "step": 2,
    "total_steps": 2
  },
  "escalation_level": 1
}
```

### 3.2 `POST /api/session/start`

Body 없음. 새 세션을 만들고 상태머신·음성 액션을 초기화한 뒤 캘리브레이션
대기 상태로 진입한다.

```json
{
  "ok": true,
  "session_id": "session-...",
  "mode": "calibration_pending"
}
```

주의: 실행 중 경고·대화·PCM 큐도 새 세션 기준으로 취소된다.

### 3.3 `GET /api/video_feed`

카메라 JPEG를 MJPEG 형식으로 계속 반환한다.

```http
Content-Type: multipart/x-mixed-replace; boundary=frame
```

각 part:

```text
--frame
Content-Type: image/jpeg

<JPEG bytes>
```

연결 종료 전까지 응답이 끝나지 않는 스트리밍 API다.

### 3.4 `GET /video`

배포 프론트 호환용 별칭이며 `/api/video_feed`와 같다. OpenAPI 문서에서는
숨겨져 있다.

## 4. 속도·캘리브레이션·기록 API

### 4.1 `POST /api/speed`

현재는 차량 센서 대신 테스트 또는 외부 센서가 속도를 넣는 API다.

요청:

```json
{"speed_kmh":60.0}
```

음수는 0으로 보정한다.

응답:

```json
{
  "speed_kmh": 60.0,
  "is_driving": true
}
```

### 4.2 `GET /api/speed`

```json
{
  "speed_kmh": 60.0,
  "is_driving": true,
  "min_driving_kmh": 5.0
}
```

`min_driving_kmh`는 정책 설정값에 따라 달라질 수 있다.

### 4.3 `POST /api/calibration/restart`

Body 없음. 정차 중에만 새 세션과 캘리브레이션을 시작한다.

성공:

```json
{"ok":true,"session_id":"session-..."}
```

주행 중:

```http
HTTP/1.1 409 Conflict
```

```json
{"detail":"주행 중에는 재캘리브레이션을 할 수 없습니다."}
```

### 4.4 `POST /api/calibration/ready`

Body 없음. 원형/고개 회전 캘리브레이션에서 사용자가 준비됐음을 알린다.

```json
{"ok":true}
```

### 4.5 `GET /api/history`

현재 세션에서 상태가 바뀐 지점과 구간별 비율을 반환한다.

```json
{
  "timeline": [
    {
      "state": "normal",
      "start_offset_sec": 0.0,
      "seconds": 12.5
    },
    {
      "state": "level1",
      "start_offset_sec": 12.5,
      "seconds": 3.2
    }
  ],
  "stats": {
    "total_seconds": 15.7,
    "counts_pct": {
      "normal": 79.6,
      "level1": 20.4,
      "level2": 0.0,
      "level3": 0.0
    },
    "detection_count": 1,
    "max_level": 1
  }
}
```

이벤트가 없으면 `timeline=[]`, 모든 비율과 횟수는 0이다.

## 5. Orin 통합 상태·성능 API

### 5.1 `GET /api/orin/status`

휴대폰 메인 화면과 `/ws/orin`이 사용하는 전체 snapshot이다.

주요 최상위 필드:

| 필드 | 의미 |
|---|---|
| `intervention` | 현재 `LEVEL_0`~`LEVEL_3` 상태 |
| `control` | model/accepted Level, active action, recovery, debounce |
| `detector` | 최신 얼굴·졸음 원시/단기 지표 |
| `recent_events` | 최근 상태머신 및 외부 이벤트 |
| `performance` | 감독 루프 지연 통계 |
| `pipeline` | 카메라·캘리브레이션·추론 파이프라인 |
| `frontend` | 배포 dist 경로·존재 여부 |
| `wake_voice` | Edge VAD/시동어/음성 서버 연결 |
| `phone_audio` | 완성 WAV 휴대폰 연결·마지막 응답 |
| `phone_pcm` | PCM 스트리밍 사용 여부·연결·active stream |
| `voice_latency` | 마지막 음성 지연 레코드 |
| `location` | GPS 전달·휴식 장소 추천 상태 |
| `level1_alert` | Level별 경고 WAV·쿨다운·pending action |
| `conversation` | 대화 세션·턴·전달 watchdog |
| `runtime` | run ID와 로그 경로 |
| `debug` | 위험 Level override 사용 여부 |

상태 조회는 시스템을 변경하지 않는다.

### 5.2 `GET /api/orin/performance`

성능 측정에 필요한 환경과 누적 지표를 반환한다.

```json
{
  "captured_at_epoch": 1785476000.0,
  "environment": {
    "platform": "Linux-...",
    "machine": "aarch64",
    "python": "3.x",
    "opencv": "4.x",
    "mediapipe": "0.x",
    "camera_source": 0,
    "policy_path": ".../orin_mvp.yaml",
    "supervisor_poll_interval_ms": 50.0,
    "phone_snapshot_interval_ms": 200,
    "monitoring_video_enabled": true
  },
  "pipeline": {},
  "hand_tracking": {},
  "supervisor": {},
  "voice": {},
  "wake_voice": {},
  "phone_audio": {},
  "voice_latency": {},
  "location": {}
}
```

실제 stage 통계는 카메라 세션과 음성 턴이 실행된 뒤 채워진다.

## 6. GPS·휴식 장소 API

### 6.1 `POST /api/orin/location`

휴대폰 GPS 한 건을 Orin에 넣는다.

요청:

```json
{
  "latitude": 37.459930,
  "longitude": 127.039700,
  "recordedAt": "2026-07-31T05:00:00.000Z",
  "accuracy_m": 5.0,
  "speed_mps": 12.4,
  "bearing_deg": 125.0
}
```

| 필드 | 필수 | 규칙 |
|---|---|---|
| `latitude` | O | -90~90 |
| `longitude` | O | -180~180 |
| `recordedAt` | X | ISO-8601 또는 epoch; 없으면 Orin 수신 시각 |
| `recorded_at` | X | `recordedAt` 별칭 |
| `accuracy_m` | X | GPS 정확도(m) |
| `speed_mps` | X | 휴대폰 측정 속도 |
| `bearing_deg` | X | 휴대폰 측정 방위 |

성공:

```json
{
  "ok": true,
  "accepted": {
    "latitude": 37.45993,
    "longitude": 127.0397,
    "recordedAt": "2026-07-31T05:00:00.000Z",
    "accuracy_m": 5.0,
    "speed_mps": 12.4,
    "bearing_deg": 125.0
  },
  "location": {
    "availability": "PENDING",
    "pending": true
  }
}
```

중요: HTTP 200과 `ok=true`는 Orin 입력 큐에 수락됐다는 뜻이다. 외부
애플리케이션 서버 저장 성공은 약 1초 뒤 `latest_forwarded`,
`counters.forwarded`, `location_forward_success`로 확인해야 한다.

### 6.2 `GET /api/orin/location`

GPS 입력, 외부 전달, 추천 조회 상태를 반환한다.

핵심 필드:

```json
{
  "configured": true,
  "running": true,
  "connected": true,
  "input_fresh": true,
  "availability": "READY",
  "server_url": "http://i15A403.p.ssafy.io:8080/api/v1/driving/location",
  "recommendations_url": "http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations",
  "send_interval_sec": 1.0,
  "server_window_sec": 15.0,
  "last_receive_at": 1785476000.0,
  "last_success_at": 1785476001.0,
  "pending": false,
  "samples_in_window": 15,
  "latest_received": {},
  "latest_forwarded": {},
  "latest_server_response": {},
  "client_diagnostic": {},
  "recommended_rest_place": {},
  "recommended_rest_places": [],
  "recommendations": {
    "status": "READY",
    "response": {},
    "error": null
  },
  "counters": {
    "received": 15,
    "forwarded": 15,
    "failed": 0,
    "coalesced": 0,
    "client_diagnostics": 1
  },
  "error": null
}
```

`availability`:

- `DISABLED`: 외부 GPS POST URL 미설정
- `WAITING_FOR_GPS`: 휴대폰 좌표를 아직 못 받음
- `PENDING`: 최신 좌표 전달 대기
- `READY`: 최근 좌표가 외부 서버에 전달됨
- `STALE`: 휴대폰 좌표 입력이 오래됨
- `ERROR`: 외부 서버 POST 실패

### 6.3 `POST /api/orin/location/diagnostic`

좌표가 아니라 브라우저 GPS 실행 조건과 오류를 로그에 남긴다.

요청 예시:

```json
{
  "stage": "position_error",
  "page_url": "http://70.12.247.84:8000/main",
  "secure_context": false,
  "geolocation_available": true,
  "permission_state": "denied",
  "error_code": 1,
  "error_message": "Only secure origins are allowed",
  "user_agent": "Mozilla/5.0 ..."
}
```

허용 필드 외 값은 저장하지 않는다. 좌표 수신 카운터는 증가하지 않는다.

응답:

```json
{
  "ok": true,
  "location": {
    "availability": "WAITING_FOR_GPS",
    "client_diagnostic": {
      "stage": "position_error",
      "secure_context": false
    }
  }
}
```

### 6.4 `POST /api/orin/rest-area/test`

Body 없음. 기흥휴게소 진입 전 경부고속도로 남행 경로를 약 76km/h로 이동하는
GPS 좌표 16개를 1초 간격으로 시작한다. 좌표는 외부 위치 POST API에 그대로
전달되며, 약 15초 동안 방향 문맥을 쌓은 다음 추천 GET을 실행한다.

```json
{
  "ok": true,
  "simulation": {
    "running": true,
    "route_id": "gyeongbu_giheung_southbound",
    "route_name": "경부고속도로 기흥휴게소 부근 남행",
    "direction": "BUSAN_BOUND",
    "sample_index": 1,
    "total_samples": 16,
    "interval_sec": 1.0
  },
  "location": {
    "availability": "READY"
  }
}
```

테스트 중 휴대폰 실 GPS 입력은 테스트 경로를 덮어쓰지 않도록 보류한다.
테스트 완료 후에는 자동으로 실 GPS 입력을 다시 받는다.

### 6.5 `GET /api/orin/rest-area/test`

테스트 버튼은 이 API를 1초마다 조회해 `sample_index / total_samples`를
표시한다. `simulation.running=false`, `completed=true`가 되면
`recommended_rest_place`를 사용한다.

```json
{
  "ok": true,
  "simulation": {
    "running": false,
    "completed": true,
    "sample_index": 16,
    "total_samples": 16,
    "recommendation_status": "READY",
    "recommended_rest_place": {
      "name": "기흥휴게소",
      "category": "REST_AREA"
    },
    "error": null
  },
  "location": {}
}
```

## 7. 상태머신·정책·디버그 API

### 7.1 `POST /api/orin/state/reset`

Body 없음. 설정 기반 `ConfigurableStateMachine`을 마지막 detector context로
reset하고 `state_machine_reset` 이벤트를 기록한다.

```json
{
  "ok": true,
  "intervention": {
    "state": "LEVEL_0 또는 마지막 detector context에 따른 상태"
  }
}
```

주의: 이 API는 `InterventionControl`의 debounce evidence, active action,
경고/대화 큐를 전부 새로 만드는 완전 초기화 API가 아니다. 운전자 교체나 전체
세션 초기화에는 `/api/session/start`를 사용한다. 새 카메라 캘리브레이션
세션도 이 API만으로는 만들지 않는다.

### 7.2 `POST /api/orin/policy/reload`

Body 없음. `config/orin_mvp.yaml`을 다시 읽어 `ConfigurableStateMachine`을
새 정책으로 다시 만든다. 오디오와 네트워크 연결은 유지한다.

```json
{
  "ok": true,
  "intervention": {
    "state": "새 정책으로 시작된 상태"
  }
}
```

기존 `InterventionControl` evidence와 이미 진행 중인 외부 경고 action을
완전히 재생성하는 API는 아니다. 잘못된 정책 파일은 서버 오류로 이어질 수
있으므로 운영 중 임의 호출하지 않는다.

### 7.3 `POST /api/orin/debug/risk`

요청:

```json
{"risk_level":3}
```

해제:

```json
{"risk_level":null}
```

`risk_level`은 0, 1, 2, 3 또는 null이다.

성공:

```json
{"ok":true,"risk_level":3}
```

- `ILONA_DEBUG_RISK_OVERRIDE=1`이 아니면 403
- 범위를 벗어나면 422

이 API는 모델 출력을 대체하는 디버그 기능이며 실제 운전자 시험에서는 꺼야 한다.

### 7.4 `POST /api/orin/debug/level1-warning`

Body 없음. 현재 모델 Level과 관계없이 다음 경로를 시험한다.

```text
Level 1 WAV → 휴대폰 재생 → audio_ended → 강제 LISTEN
```

성공 예시:

```json
{
  "ok": true,
  "event_id": 101,
  "reply_id": 12,
  "wav_path": ".../assets/warnings/level1.wav",
  "duration_sec": 3.2,
  "priority": 101,
  "interrupt": true
}
```

Edge 음성 프로세스 또는 휴대폰 오디오가 없으면 503이다.

## 8. 음성·대화 제어 API

### 8.1 `POST /api/orin/voice/manual`

요청:

```json
{"enabled":true}
```

이 API는 정책 컴포넌트의 **legacy `VoiceBridge` 마이크 송신만** 켜고 끈다.
현재 실제 시동어·VAD·`/ws/voice-stream` 경로를 담당하는
`EdgeVoiceProcess`의 강제 Listen API가 아니다.

```json
{
  "ok": true,
  "voice": {
    "enabled": true
  }
}
```

현재 표준 실행은 legacy bridge를 비활성화하므로 보통
`available=false`, `connected=false`다. 실제 사용자 대화 시작은
`POST /api/orin/conversation`, Level 1 경고 후 자동 Listen 또는 시동어를
사용한다.

### 8.2 `POST /api/orin/conversation`

대화 모드 시작:

```json
{"enabled":true}
```

종료:

```json
{"enabled":false}
```

성공 응답 주요 필드:

```json
{
  "ok": true,
  "enabled": true,
  "session_id": "conversation-...",
  "turn_index": 1
}
```

음성 프로세스를 제어하지 못하면 503이다. 종료 시 휴대폰에 남은 동적 PCM
응답도 취소한다.

### 8.3 `GET /api/orin/voice/latest.wav`

가장 최근 완성 WAV를 반환한다.

```http
Content-Type: audio/wav
Cache-Control: no-store
X-Voice-Reply-Id: 12
```

아직 완성 WAV가 없으면:

```http
HTTP/1.1 404 Not Found
```

```json
{"detail":"no voice reply received"}
```

PCM 스트리밍 모드의 청크만 수신한 턴은 이 API의 완성 WAV 대상이 아니다.

## 9. Edge 음성 내부 콜백 API

아래 API는 `/home/orin/edge2server` 프로세스만 호출한다. 모든 요청에 다음
헤더가 필요하다.

```http
X-Ilona-Token: <runtime-generated-token>
```

토큰은 Orin 런타임 재시작 때마다 바뀌고 외부에 공개하지 않는다.

### 9.1 `POST /api/orin/edge-voice/event`

Edge 캡처·VAD·음성 서버 이벤트를 Orin 이벤트 로그로 전달한다.

최소 요청:

```json
{"type":"wake_voice_ready","timestamp":1785476000.0}
```

대표 `type`:

- `wake_voice_ready`, `wake_voice_paused`, `wake_voice_resumed`
- `voice_stream_connected`, `session_ready`, `voice_stream_disconnected`
- `voice_recording_started`
- `voice_soft_endpoint`, `voice_soft_endpoint_cancelled`
- `voice_hard_endpoint`, `voice_utterance_captured`
- `stt_partial`, `stt_final`, `llm_result`
- `voice_server_response_received`, `voice_reply_ready`
- `audio_integrity`, `empty_transcript`, `pipeline_failed`

응답:

```json
{"ok":true,"event_id":123}
```

`type`이 없거나 문자열이 아니면 422다.

### 9.2 `POST /api/orin/edge-voice/stream/start`

서버의 `reply_start`를 Edge가 변환해 Orin으로 전달한다.

필수 요청:

```json
{
  "stream_id": "reply-101",
  "trace_id": "trace-101",
  "utterance_id": "uuid",
  "generation_id": 6,
  "audio_version": 4,
  "sample_rate": 32000,
  "channels": 1,
  "sample_format": "s16le"
}
```

선택 계측 필드:

- `utterance_end_monotonic_ns`
- `vad_end_confirmation_ms`
- `soft_endpoint_to_request_ms`
- `server_roundtrip_ms`
- `hard_endpoint_to_reply_ms`
- `last_pcm_to_reply_ms`
- `timing_ms`

검증:

- `stream_id`, `utterance_id` 필수
- `sample_rate > 0`
- `channels == 1`
- `sample_format == "s16le"`
- `ILONA_PCM_REPLY_ENABLED=0`이면 409

응답에는 Orin `event_id`, `initial_buffer_ms`, 연결된 PCM 휴대폰 수가 추가된다.

### 9.3 `POST /api/orin/edge-voice/stream/chunk`

Body는 raw signed PCM16LE다.

필수 헤더:

```http
Content-Type: audio/pcm
X-Ilona-Token: ...
X-Voice-Stream-Id: reply-101
X-Voice-Chunk-Sequence: 0
X-Voice-Utterance-Id: uuid
X-Voice-Generation-Id: 6
X-Voice-Audio-Version: 4
```

규칙:

- sequence는 0부터 연속 증가
- PCM byte 길이는 2의 배수
- active stream의 4중 identity와 정확히 일치
- 청크 한 개 최대 1 MiB

성공:

```json
{
  "ok": true,
  "type": "pcm_stream_chunk",
  "stream_id": "reply-101",
  "sequence": 0,
  "bytes": 6400,
  "received_bytes": 6400,
  "received_chunks": 1
}
```

크기 초과는 413, 순서·identity 오류는 stream 취소 후 409다.

### 9.4 `POST /api/orin/edge-voice/stream/end`

```json
{
  "stream_id": "reply-101",
  "utterance_id": "uuid",
  "generation_id": 6,
  "audio_version": 4,
  "total_bytes": 123456,
  "total_chunks": 12
}
```

선언한 합계가 실제 수신값과 다르면 stream 취소 후 409다.

성공:

```json
{
  "ok": true,
  "type": "pcm_stream_end",
  "stream_id": "reply-101",
  "total_bytes": 123456,
  "total_chunks": 12
}
```

### 9.5 `POST /api/orin/edge-voice/stream/cancel`

```json
{
  "stream_id": "reply-101",
  "reason": "utterance_cancelled"
}
```

```json
{
  "ok": true,
  "cancelled": {
    "type": "pcm_stream_cancel",
    "stream_id": "reply-101",
    "reason": "utterance_cancelled"
  }
}
```

active stream이 없거나 ID가 다르면 `cancelled=null`이다.

### 9.6 `POST /api/orin/edge-voice/reply`

완성 WAV 폴백 경로다.

```http
Content-Type: audio/wav
X-Ilona-Token: ...
X-Voice-Trace-Id: trace-101

<RIFF WAV bytes>
```

선택 계측 헤더:

- `X-Voice-Utterance-End-Monotonic-Ns`
- `X-Voice-Vad-End-Confirmation-Ms`
- `X-Voice-Preprocess-Ms`
- `X-Voice-Multipart-Build-Ms`
- `X-Voice-End-To-Request-Ms`
- `X-Voice-Http-Ttfb-Ms`
- `X-Voice-Http-Download-Ms`
- `X-Voice-Roundtrip-Ms`
- `X-Voice-End-To-Response-Ms`
- `X-Voice-Server-Timing`
- `X-Voice-Hard-Endpoint-To-STT-Final-Ms`
- `X-Voice-Hard-Endpoint-To-Reply-Ms`
- `X-Voice-Last-PCM-To-Reply-Ms`

검증:

- 최대 32 MiB
- byte 0~3이 `RIFF`
- byte 8~11이 `WAVE`

잘못된 WAV는 422, 크기 초과는 413이다.

성공 응답은 생성한 `voice_audio` metadata와 현재 완성 WAV 휴대폰 연결 수를
포함한다.

```json
{
  "ok": true,
  "type": "voice_audio",
  "reply_id": 12,
  "event_id": 101,
  "kind": "voice_reply",
  "priority": 10,
  "interrupt": true,
  "queue_policy": "replace_same_kind",
  "bytes": 152364,
  "delivered_clients": 1,
  "connected_clients": 1
}
```

## 10. WebSocket 명세

### 10.1 `WS /ws/state`

연결 직후부터 100ms마다 서버가 다음 JSON text frame을 보낸다.

```json
{
  "mode": "monitoring",
  "calibration": {},
  "status": {
    "face_found": true,
    "ear": 0.25,
    "mar": 0.3,
    "perclos": 0.1,
    "escalation_level": 1
  }
}
```

클라이언트→서버 메시지는 정의돼 있지 않다. 통합 프론트는 더 풍부한
`/ws/orin` 사용을 권장한다.

### 10.2 `WS /ws/orin`

연결 즉시 `/api/orin/status`와 같은 snapshot을 한 번 보내고 이후 200ms마다
갱신한다. 상태 이벤트는 별도로 즉시 보낸다.

서버→휴대폰 이벤트:

```json
{
  "type": "event",
  "event": {
    "type": "system_level_accepted",
    "from": 1,
    "to": 2,
    "event_id": 100,
    "timestamp": 1785476000.0
  }
}
```

휴대폰→서버 지원 메시지:

#### ping

```json
{"type":"ping","id":"p-1","client_send_ms":12345.6}
```

```json
{
  "type": "pong",
  "id": "p-1",
  "client_send_ms": 12345.6,
  "server_monotonic_ns": 123456789
}
```

#### GPS

```json
{
  "type": "location",
  "id": "gps-101",
  "location": {
    "latitude": 37.45993,
    "longitude": 127.0397,
    "recordedAt": "2026-07-31T05:00:00.000Z",
    "accuracy_m": 5.0
  }
}
```

성공 ACK:

```json
{
  "type": "location_ack",
  "ok": true,
  "id": "gps-101",
  "accepted": {}
}
```

실패 ACK:

```json
{
  "type": "location_ack",
  "ok": false,
  "id": "gps-101",
  "error": "latitude must be between -90 and 90"
}
```

#### 이벤트/완성 WAV 재생 ACK

| type | 필수/주요 필드 | 의미 |
|---|---|---|
| `event_ack` | `event_id` | 상태 이벤트 수신 |
| `audio_received` | `event_id`, `kind`, `trace_id` | WAV byte 수신 |
| `audio_decoded` | 위 필드 + `phone_queue_wait_ms`, `phone_decode_ms` | WAV decode 완료 |
| `audio_ack` | 위 필드 + `phone_received_to_play_start_ms` | 실제 재생 시작 |
| `audio_ended` | `event_id`, `kind`, `interrupted` | 재생 종료/선점 |

`kind` 대표값:

- `level1_warning`, `level2_warning`, `level3_warning`
- `voice_reply`

Level 경고의 `audio_ended.interrupted=false`가 와야 경고 action이 정상 완료된다.
상위 경고 선점은 `interrupted=true`로 보낸다.

### 10.3 `WS /ws/audio`

완성 WAV 전송 경로다.

연결 직후:

```json
{"type":"audio_ready"}
```

한 음성의 전송 순서:

```text
1. voice_audio JSON text frame
2. RIFF WAV binary frame
```

metadata 예시:

```json
{
  "type": "voice_audio",
  "reply_id": 12,
  "event_id": 101,
  "kind": "level3_warning",
  "priority": 103,
  "interrupt": true,
  "queue_policy": "fifo",
  "supersedes_reply_id": null,
  "bytes": 143212,
  "server_roundtrip_ms": null,
  "trace_id": null,
  "conversation_session_id": null,
  "conversation_turn_index": null,
  "delivery_attempt": 1,
  "timestamp": 1785476000.0,
  "delivered_clients": 1
}
```

동적 완성 WAV는 `queue_policy=replace_same_kind`로 이전 대기 답변을 교체한다.
Level 경고는 우선순위 101~103이며 `interrupt=true`다.

재생 ACK는 이 소켓이 아니라 `/ws/orin`으로 보낸다.

### 10.4 `WS /ws/audio-stream`

동적 LLM 답변의 raw PCM 전송 경로다.

연결 직후:

```json
{
  "type": "pcm_audio_ready",
  "enabled": true,
  "binary_header": "!4sI",
  "binary_magic": "IPC1"
}
```

비활성화 상태면 `enabled=false`를 보낸 뒤 정상 종료한다.

한 응답의 서버→휴대폰 순서:

```text
1. pcm_stream_start JSON
2. IPC1 binary frame 반복
3. pcm_stream_end JSON
```

시작:

```json
{
  "type": "pcm_stream_start",
  "stream_id": "reply-101",
  "event_id": 101,
  "utterance_id": "uuid",
  "generation_id": 6,
  "audio_version": 4,
  "sample_rate": 32000,
  "channels": 1,
  "sample_format": "s16le",
  "initial_buffer_ms": 150,
  "interrupt": true
}
```

binary frame:

```text
0..3   magic      ASCII "IPC1"
4..7   sequence   uint32 big-endian
8..N   PCM        signed PCM16LE mono
```

종료:

```json
{
  "type": "pcm_stream_end",
  "stream_id": "reply-101",
  "total_bytes": 123456,
  "total_chunks": 12
}
```

취소:

```json
{
  "type": "pcm_stream_cancel",
  "stream_id": "reply-101",
  "reason": "superseded_by_new_stream"
}
```

휴대폰→Orin 계측 메시지:

| type | 주요 필드 |
|---|---|
| `pcm_stream_received` | `event_id`, `stream_id`, `trace_id` |
| `pcm_stream_buffer_ready` | 위 필드 + `buffered_ms`, `buffer_fill_ms` |
| `pcm_stream_play_started` | 위 필드 + `buffered_ms`, `first_chunk_to_play_ms` |
| `pcm_stream_underrun` | 위 필드 + `underrun_count`, `queued_samples` |
| `pcm_stream_ended` | 위 필드 + `interrupted`, `underrun_count` |

휴대폰 송신 큐가 256개를 넘으면 해당 stream을
`phone_websocket_queue_overflow`로 취소한다.

## 11. 외부 음성 서버 WebSocket

현재 기본 주소:

```text
ws://70.12.246.24:8000/ws/voice-stream
```

테스트 서버를 선택하면 주소가 달라질 수 있으며 실행 상태의 정확한 주소는
`GET /api/orin/status`의 `wake_voice.server_url`에서 확인한다.

### 11.1 연결·capability 협상

Edge→서버:

```json
{
  "type": "session_start",
  "protocol_version": 1,
  "session_id": "UUID",
  "sample_rate": 16000,
  "channels": 1,
  "sample_format": "s16le",
  "frame_ms": 20,
  "reply_audio_modes": ["pcm_stream", "wav_complete"],
  "timestamp": 1785476000.0
}
```

서버→Edge:

```json
{
  "type": "session_ready",
  "session_id": "같은 UUID",
  "selected_reply_audio_mode": "pcm_stream",
  "commit_sequence_supported": true
}
```

`session_ready`를 받기 전 PCM은 보내지 않는다.

### 11.2 발화 제어 JSON

모든 이벤트는 공통으로 `protocol_version`, `session_id`, `utterance_id`,
`generation_id`, `audio_version`, `timestamp`를 포함한다.

#### utterance_started

```json
{
  "type": "utterance_started",
  "sample_rate": 16000,
  "channels": 1,
  "sample_format": "s16le",
  "frame_ms": 20,
  "vad_frame_ms": 32
}
```

#### soft_endpoint

100ms 무음에서 speculative STT를 요청한다.

```json
{
  "type": "soft_endpoint",
  "sequence": 100,
  "last_sequence": 95,
  "commit_sequence": 100,
  "commit_sequence_mode": "trimmed"
}
```

#### soft_endpoint_cancelled

600ms 전에 발화가 재개되면 같은 `utterance_id`를 유지하고
`generation_id/audio_version`을 증가시킨다.

```json
{
  "type": "soft_endpoint_cancelled",
  "generation_id": 7,
  "audio_version": 5,
  "cancelled_generation_id": 6,
  "cancelled_audio_version": 4,
  "reason": "speech_resumed"
}
```

#### hard_endpoint

600ms 무음 또는 최대 15초에서 최종 커밋한다.

```json
{
  "type": "hard_endpoint",
  "sequence": 150,
  "last_sequence": 145,
  "commit_sequence": 150,
  "commit_sequence_mode": "trimmed",
  "reason": "silence",
  "actual_silence_ms": 600
}
```

#### utterance_cancelled

상위 경고 선점, 대화 종료, 연결 상태 변경 시 사용한다.

```json
{
  "type": "utterance_cancelled",
  "reason": "preempted_by_level_3"
}
```

### 11.3 입력 PCM binary: ILV1

각 WebSocket binary message는 60-byte big-endian header와 20ms PCM으로
구성된다.

```text
struct: !4s16s16sIIQQ

0..3    magic                  "ILV1"
4..19   session_id             UUID 16 bytes
20..35  utterance_id           UUID 16 bytes
36..39  generation_id          uint32
40..43  audio_version          uint32
44..51  sequence               uint64
52..59  captured_monotonic_ns  uint64
60..N   PCM                    16kHz mono signed PCM16LE
```

20ms PCM은 320 samples, 640 bytes다. 정상 frame 전체 크기는 700 bytes다.
같은 발화의 sequence는 0부터 연속 증가한다. soft 취소 후에도 sequence를
리셋하지 않는다.

현재 `existing` 음성 프로필은 `commit_sequence_mode=trimmed`를 사용하고,
테스트 서버의 `last_frame` 모드는 profile 선택에 따라 사용할 수 있다.
정확한 실행값은 `/api/orin/status`의 `wake_voice.last_event`에서 확인한다.

### 11.4 서버 응답

대표 text frame:

- `stt_partial`: 중간 인식, 표시·진단용
- `stt_final`: hard endpoint 최종 인식
- `llm_result`: 생성 문장과 LLM timing
- `reply_start`: 뒤따를 binary 음성 metadata
- `reply_end`: 음성 합계와 전체 timing
- `error`: `audio_integrity`, `empty_transcript`, `pipeline_failed`

PCM 응답 시작:

```json
{
  "type": "reply_start",
  "session_id": "UUID",
  "utterance_id": "UUID",
  "generation_id": 7,
  "audio_version": 5,
  "content_type": "audio/pcm",
  "sample_rate": 32000,
  "channels": 1,
  "sample_format": "s16le"
}
```

이후 binary raw PCM 청크가 반복되고:

```json
{
  "type": "reply_end",
  "session_id": "UUID",
  "utterance_id": "UUID",
  "generation_id": 7,
  "audio_version": 5,
  "total_bytes": 123456,
  "total_chunks": 12,
  "hard_endpoint_to_reply_ms": 3000.0,
  "last_pcm_to_reply_ms": 3500.0,
  "timing_ms": {
    "hard_endpoint_to_stt_final": 1000.0,
    "hard_endpoint_to_reply": 3000.0
  }
}
```

`wav_complete` 선택 시 binary는 완성 RIFF WAV 한 메시지이며
`reply_end`까지 수신한 뒤 휴대폰 `/ws/audio`로 전달한다.

generation/version이 최신 발화 상태와 다르면 Edge가 stale 응답으로 폐기한다.

## 12. 외부 GPS 애플리케이션 서버

### 12.1 `POST /api/v1/driving/location`

전체 URL:

```text
http://i15A403.p.ssafy.io:8080/api/v1/driving/location
```

Orin이 최대 1초에 최신 한 건을 전송한다.

```json
{
  "latitude": 37.459930,
  "longitude": 127.039700,
  "recordedAt": "2026-07-31T05:00:00.000Z",
  "accuracyMeters": 5.0
}
```

응답:

```json
{
  "success": true,
  "data": {
    "accepted": true,
    "bufferedLocationCount": 1
  },
  "error": null
}
```

이 API 응답에는 휴식 장소가 없다. 서버가 최근 15초 좌표를 누적해 위치·진행
방향 판단에 사용한다.

`ILONA_LOCATION_API_TOKEN`이 설정된 경우:

```http
Authorization: Bearer <token>
```

### 12.2 `GET /api/v1/driving/recommendations`

전체 URL:

```text
http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations
```

Body 없음. GPS가 먼저 서버에 전달돼 있어야 한다.

성공:

```json
{
  "status": "READY",
  "generatedAt": "2026-07-31T05:00:00Z",
  "directionContextAvailable": true,
  "directionApplied": true,
  "searchedCandidateCount": 7,
  "preRoutingCandidateCount": 5,
  "routingRequestedCount": 5,
  "routingSuccessCount": 4,
  "routingFailureCount": 1,
  "recommendations": [
    {
      "rank": 1,
      "placeId": 1,
      "name": "서울만남(부산)휴게소",
      "category": "REST_AREA",
      "source": "KOREA_EXPRESSWAY",
      "latitude": 37.45994,
      "longitude": 127.04251,
      "straightDistanceMeters": 1250.4,
      "roadDistanceMeters": 3845,
      "etaSeconds": 682,
      "etaMinutes": 12,
      "directionBand": "FORWARD",
      "reasons": [
        "자동차로 약 12분 거리",
        "현재 진행 방향과 가까움"
      ]
    }
  ]
}
```

GPS 없음:

```json
{
  "status": "NO_LOCATION",
  "directionContextAvailable": false,
  "directionApplied": false,
  "recommendations": []
}
```

최대 3개를 실제 자동차 ETA가 짧은 순으로 반환한다.

`category`:

- `REST_AREA`: 휴게소
- `DROWSINESS_SHELTER`: 졸음쉼터
- 기타 서버 DB에 등록된 휴식 장소 분류

현재 한국도로공사 기본 동기화 데이터가 휴게소만 포함하면
`DROWSINESS_SHELTER`가 반환되지 않을 수 있다.

## 13. 프론트·문서·정적 경로

다음은 JSON API가 아니지만 서비스에서 노출된다.

| Path | 형식 | 용도 |
|---|---|---|
| `/` 및 SPA 경로 | HTML | 최신 Vue 프론트 |
| `/conversation` | HTML | 음성 대화 시험 화면 |
| `/video` | MJPEG | 프론트 호환 영상 |
| `/assets/**` | JS/CSS/image | Vue dist 정적 파일 |
| `/frontend-bridge.js` | JavaScript | GPS·휴식 장소 안정 bridge |
| `/pcm-stream-bootstrap.js` | JavaScript | 휴대폰 PCM 연결·AudioWorklet |
| `/pcm-player-worklet.js` | JavaScript | PCM ring buffer player |
| `/favicon.svg` | SVG | 아이콘 |
| `/docs` | HTML | FastAPI Swagger UI |
| `/redoc` | HTML | FastAPI ReDoc |
| `/openapi.json` | JSON | HTTP OpenAPI 3.1 |
| `/{frontend_path:path}` | HTML/404 | Vue SPA fallback |

SPA fallback은 `api/`, `ws/`, `assets/`로 시작하는 미등록 경로를 HTML로
돌리지 않고 404 처리한다.

## 14. API별 권장 사용 주체

| 주체 | 사용 API |
|---|---|
| 최신 휴대폰 프론트 | `/api/session/start`, `/api/health`, `/video`, `/ws/orin`, `/ws/audio`, `/ws/audio-stream`, GPS 진단 |
| 간이 대화 화면 | `/api/orin/conversation`, `/ws/orin`, `/ws/audio`, `/ws/audio-stream` |
| 테스트/운영 확인 | `/api/orin/status`, `/api/orin/performance`, `/api/history`, `/api/orin/location` |
| Edge 음성 프로세스 | `/api/orin/edge-voice/**` |
| 외부 차량 센서 | `/api/speed` |
| Orin LocationForwarder | 외부 `/api/v1/driving/location`, `/api/v1/driving/recommendations` |

## 15. 보안·운영 주의

1. `/api/orin/edge-voice/**` 외 API와 WebSocket에는 현재 인증이 없다.
2. `/api/orin/debug/level1-warning`, 상태 reset, policy reload는 LAN에서도
   시스템 동작을 바꾸므로 외부 공개 시 차단해야 한다.
3. `/api/orin/debug/risk`는 환경 플래그로 막혀 있지만 시연 종료 후 플래그가
   꺼졌는지 확인한다.
4. HTTPS 전환 시 모든 휴대폰 WebSocket은 자동으로 `wss://`가 되므로
   `/ws/orin`, `/ws/audio`, `/ws/audio-stream` Upgrade 프록시가 필요하다.
5. 음성 서버·GPS 서버 장애가 카메라 분석과 로컬 상태머신을 중단시키면 안 된다.
6. 외부 GPS API의 HTTP 200과 실제 추천 `READY`는 서로 다른 상태다.

## 16. 확인 명령

HTTP OpenAPI:

```bash
curl http://127.0.0.1:8000/openapi.json
```

전체 상태:

```bash
curl http://127.0.0.1:8000/api/orin/status
```

GPS 상태:

```bash
curl http://127.0.0.1:8000/api/orin/location
```

자동화 테스트:

```bash
cd /home/orin/ilona-drowsy
.venv/bin/python -m unittest discover -s tests
```

## 17. 구현 근거 파일

- `dashboard_server.py`: 감지·캘리브레이션·영상·속도·history
- `orin_runtime.py`: 통합 HTTP/WS 및 Edge callback
- `src/orin/location.py`: GPS 전달·추천 조회
- `src/orin/phone_audio.py`: 완성 WAV metadata와 queue policy
- `src/orin/phone_pcm.py`: PCM stream identity·sequence 검증
- `/home/orin/edge2server/voice_stream_protocol.py`: ILV1 및 VAD endpoint
- `/home/orin/edge2server/voice_stream_client.py`: 음성 서버 WebSocket 계약
- `/home/orin/edge2server/capture_stream.py`: 음성 서버↔Orin relay
