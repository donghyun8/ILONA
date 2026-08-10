# Edge — 외부 서비스 정보

Edge(Jetson Orin Nano)가 연동하는 저장소 밖 서비스 전부다.

**가입·결제·API 키가 필요한 상용 서비스는 없다.** 소셜 인증, 클라우드 게임 서버,
코드 컴파일 서비스 등은 사용하지 않는다.

---

## 1. 팀 자체 구축 서비스

### 1-1. EC2 백엔드 (주행/휴게소)

| | |
|---|---|
| 주소 | `http://server.example.com:8080` |
| 인프라 | SSAFY 제공 EC2 |
| 인증 | 없음 (팀 내부망 용도) |
| 담당 | EC2 파트 제출물 참고 |

Edge 가 호출하는 엔드포인트:

| 메서드 | 경로 | 용도 | 주기 |
|---|---|---|---|
| POST | `/api/v1/driving/location` | 현재 GPS 좌표 전송 | 1Hz |
| GET | `/api/v1/driving/recommendations` | 진행 방향 기준 휴게소 추천 | 개입 시 |

**GPS 는 폰이 만들고 Edge 가 중계한다.** Edge 에는 GPS 수신기가 없다.

주의 — 응답의 `stale` 플래그를 Edge 가 검사한다. Orin 시계가 틀리면 서버가
좌표를 과거 것으로 보고 추천을 `stale` 로 준다. 방향이 확인된 추천만 예외로
허용하려면 `ILONA_REST_AREA_ALLOW_STALE=1`.

### 1-2. 음성 서버 (대화 LLM + TTS)

| | |
|---|---|
| 주소 | 실행 위치에 따라 다름. `ILONA_VOICE_WS_URL` 로 지정 |
| 프로토콜 | WebSocket (`/ws/voice-stream`) |
| 인증 | 없음 |
| 담당 | 서버 파트 제출물 참고 |

Edge → 서버로 마이크 PCM 을 스트리밍하고, 서버가 STT → LLM → TTS 를 거쳐 응답
오디오를 돌려준다. Edge 는 그 오디오를 인형 스피커로 재생한다.

**배포 형태가 두 가지다.**

| 형태 | 주소 예 | 특징 |
|---|---|---|
| 노트북 로컬 | `ws://<노트북IP>:8000` | 같은 망 직결. 지연이 가장 낮다 |
| EC2 경유 | `wss://server.example.com:8989` | 외부망에서 접근 가능. 역터널 경유 |

**동시 세션을 하나만 받는다.** 런타임이 붙어 있는 동안 진단 스크립트를 돌리면
런타임 세션이 밀려난다.

주소를 코드에 박지 않는다 — `ILONA_VOICE_WS_URL` / `ILONA_EDGE_VOICE_SERVER_URL`
환경변수, 또는 `--voice-url` 인자로 준다.

### 1-3. 안드로이드 앱

| | |
|---|---|
| 연결 | Edge 가 여는 WebSocket `/ws/orin` 에 앱이 접속 |
| 방향 | 양방향 (Edge → 이벤트, 앱 → ACK·GPS) |
| 담당 | 앱 파트 제출물 참고 |

Edge 가 보내는 주요 이벤트:

| 이벤트 | 앱 동작 |
|---|---|
| `rest_stop_guidance_started` | 네이버 지도 길안내 실행 |
| `emergency_call` | 전화 다이얼러 실행 |
| 감지·개입 상태 | 화면 표시 |

**앱은 캘리브레이션이 끝나야 Edge 이벤트를 처리한다.** 캘리 화면에 머무르면
이벤트는 정상 발사되지만 아무 반응이 없다. 시연 순서에서 중요하다.

---

## 2. 외부 앱 연동 (앱 파트에서 실행)

### 2-1. 네이버 지도

앱이 **안드로이드 인텐트**로 실행한다. Edge 는 목적지 이름·좌표만 넘긴다.

- API 키·SDK·가입 **불필요** (인텐트 실행 방식)
- 지도 앱이 폰에 설치돼 있어야 한다
- Edge 가 넘기는 값: `name`, `latitude`, `longitude`, `eta_min`

### 2-2. 전화 (다이얼러)

앱이 `tel:` 인텐트로 실행한다. Edge 는 번호만 넘긴다.
번호는 `ILONA_EMERGENCY_CALL_NUMBER` 로 설정한다(`03_db_and_accounts.md` 참고).

---

## 3. 공용 인프라

### 3-1. NTP

Orin 에 RTC 배터리가 없어 부팅 시 시계가 과거로 간다. 공개 NTP 서버를 쓴다.

`scripts/fix_ntp_once.sh` 가 응답하는 서버를 실제로 찔러 보고 살아 있는 것만
`/etc/systemd/timesyncd.conf.d/zz-ilona-ntp.conf` 에 기록한다.

가입·키 불필요. 인터넷만 되면 된다.

### 3-2. mDNS (avahi)

`orin.local` 이름 해석용. 로컬 네트워크 전용이라 외부 서비스가 아니다.

폰에서 `.local` 해석이 실패한 이력이 있어 앱 `BASE_URL` 은 IP 권장.

---

## 4. 오픈소스 모델·라이브러리

전부 **계정·키 불필요**하고 모델 파일은 저장소에 포함돼 있다(런타임 다운로드 없음).

| | 출처 | 라이선스 | 용도 |
|---|---|---|---|
| MediaPipe FaceLandmarker | Google | Apache-2.0 | 얼굴 랜드마크 추출 |
| openWakeWord | dscripka | Apache-2.0 | 시동어("일어나 로나") 감지 |
| Silero VAD (ONNX) | snakers4 | MIT | 발화 구간 검출 |
| onnxruntime | Microsoft | MIT | 위 ONNX 실행 (CPU) |

**인터넷 없이도 감지·경고는 동작한다.** 외부 연결이 필요한 것은 대화(음성 서버),
휴게소 추천(EC2), 지도·전화(앱)뿐이다.

---

## 5. 네트워크 구성

시연·개발 시 실제 구성:

```
  폰 (핫스팟 + 앱)
   │  Wi-Fi
   ├──────────────  Orin (Edge)  ──── USB ──── Pico (인형)
   │                    │
   │                    ├── EC2 백엔드      (휴게소 추천)
   │                    └── 음성 서버        (대화)
   └── 네이버 지도 / 전화 (인텐트)
```

- 폰이 핫스팟, Orin 이 클라이언트
- 5GHz 는 ch149 에서 정상 접속 확인(780/527Mbps)
- 폰이 ch165 를 고르면 온보드 칩이 못 붙는 이력이 있어 USB 동글(RTL88x2BU)을
  보험으로 준비했다
