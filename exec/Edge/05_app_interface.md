# Edge ↔ App 연동 계약

안드로이드 앱은 **별도 제출 파트**다. 이 문서는 그 경계에서 **Edge 가 제공·기대하는
것**을 적는다. 앱 내부 구현은 App 파트 문서를 본다.

---

## 1. 연결 구조

```
  폰 (안드로이드 앱, WebView)
   │
   ├── HTTPS  :8443   ── 폰 UI(WebView) 로딩, REST 호출
   └── WSS    /ws/orin ── 이벤트 · ACK · GPS (양방향, 상시 유지)
                    │
                  Orin (Edge)
```

- Edge 가 **서버**, 앱이 **클라이언트**다
- 폰이 핫스팟을 열고 Orin 이 그 망에 붙는다
- 앱은 **IP 로 Orin 을 찾는다** — 지난번 IP 캐시 → 실패 시 서브넷 스캔(8443) →
  `GET /api/orin/pico` 로 확인. mDNS(`orin.local`)는 쓰지 않는다(폰에서 해석
  실패 이력, `docs/32`)

### 폰 UI 는 Edge 가 서빙한다

앱은 WebView 로 Edge 가 서빙하는 프론트엔드를 띄운다. 앱 자체 화면이 아니다.
빌드본은 `Edge/frontend/` 이며 Edge 연동 패치가 적용돼 있다
(`01_build_and_deploy.md` §5-5).

---

## 2. HTTPS 인증서 — 책임 분담

Edge 는 사설 CA 로 서명한 인증서를 쓴다. 공인 도메인·공인 CA 가 아니라서 폰이
그냥은 신뢰하지 않는다.

| # | 할 일 | 책임 | 산출물 |
|---|---|---|---|
| 1 | CA·서버 인증서 **생성** | **Edge** | `scripts/setup_https_cert.sh` |
| 2 | 주소 바뀔 때 **재발급** | **Edge** | 기동 스크립트 + NetworkManager 훅 |
| 3 | TLS 종단 (8443) | **Edge** | `scripts/https_tls_proxy.py` |
| 4 | CA **배포 경로** 제공 | **Edge** | `GET /api/orin/https/ca.crt` |
| 5 | CA **신뢰** | **App** | `res/raw/ilona_local_ca.crt` 번들 |

### 2-1. 앱은 CA 를 번들해서 쓴다 (사용자 수동 설치 없음)

앱은 CA 를 앱 리소스로 넣고 `network_security_config.xml` 에서 신뢰한다.

```xml
<base-config>
    <trust-anchors>
        <certificates src="system" />
        <certificates src="@raw/ilona_local_ca" />
    </trust-anchors>
</base-config>
```

`base-config` 라서 **모든 도메인에 적용된다** — 유동 IP 대응이다. 덕분에

- 사용자가 폰 설정에서 CA 를 설치하는 절차가 **없다**
- 핫스팟이 바뀌어 IP 가 달라져도 앱은 그대로 붙는다

### 2-2. ★ 그 대신 — CA 를 새로 만들면 앱을 다시 빌드해야 한다

**파트 간 가장 강한 의존이다.** 앱 안의 CA 와 Orin 의 CA 가 같아야 한다.

제출물에는 `certs/` 가 없다(CA 개인키 때문). 새 머신에서
`setup_https_cert.sh` 를 돌리면 **새 CA 가 만들어지고, 앱에 번들된 기존 CA 와
맞지 않아 HTTPS 가 전부 실패한다.**

새 환경에서 세울 때는 둘 중 하나를 한다.

| 방법 | 절차 |
|---|---|
| **A. 앱 재빌드** (권장) | Orin 에서 CA 생성 → `certs/https/ilona-local-ca.crt` 를 앱의 `app/src/main/res/raw/ilona_local_ca.crt` 로 교체 → APK 재빌드 |
| **B. 기존 CA 재사용** | 기존 `certs/` 를 그대로 옮겨 넣는다. CA 개인키를 다루므로 취급에 주의 |

CA 를 받는 경로는 Edge 가 제공한다:

```
GET /api/orin/https/ca.crt
```

### 2-3. 서버 인증서만 바뀌는 것은 앱과 무관하다

주소가 바뀌면 Edge 가 **서버 인증서만** 재발급하고 CA 는 재사용한다. 이때는
앱 재빌드가 필요 없다. 스크립트가 어느 쪽인지 출력으로 알려준다:

```
reused CA certificate: ...   (앱 그대로 사용 가능)
created CA certificate: ...  ** 앱에 번들된 CA 교체 + 재빌드 필요 **
```

## 3. 캘리브레이션

앱은 주행 시작 전 캘리브레이션을 수행한다. Edge 가 연동 지점을 제공한다.

| 메서드 | 경로 | 용도 |
|---|---|---|
| POST | `/api/calibration/ready` | 방향 전환 대기 중 사용자가 "준비됨"을 알림 |
| POST | `/api/calibration/restart` | 캘리브레이션 재시작 |

### ★ 앱은 캘리브레이션 완료 전 Edge 이벤트를 처리하지 않는다

이것이 연동에서 가장 자주 걸린 지점이다.

- **Edge 쪽에는 게이트가 없다** — 이벤트는 정상 발사되고 로그도 성공으로 남는다
- 폰이 캘리 화면에 있으면 지도·전화가 **아무 반응 없이** 무시된다
- 그래서 "Edge 가 안 보낸 것"과 "앱이 무시한 것"이 겉으로 구분되지 않는다

**운용 순서에서 캘리브레이션을 반드시 먼저 끝낸다**(`04_demo_scenario.md` §2).

> App 파트 제안 — 캘리 미완 상태에서 이벤트를 받으면 거절 ACK
> (`"error": "calibration_incomplete"`)를 주면 진단이 쉬워진다. 필수는 아니다.

---

## 4. WebSocket `/ws/orin`

상시 연결이며 앱이 재연결을 책임진다. Edge 는 접속 수를
`orin_ws_clients` 로 보고한다(0이면 앱 미접속).

### 4-1. Edge → 앱 (주요 이벤트)

| 타입 | 앱이 할 일 | 비고 |
|---|---|---|
| `rest_stop_guidance_started` | **네이버 지도 길안내 실행** | 목적지 이름·좌표·ETA 포함 |
| `emergency_call` | **전화 다이얼러 실행** | 번호 포함 |
| `drowsiness_management_started` / `_finished` | 화면 상태 전환 | 졸음 관리 세션 |
| `intervention_delivered` | 개입 단계 표시 | |
| `local_alert` | 경고 표시 | |
| `location_ack` / `location_forward_*` | GPS 중계 결과 | 진단용 |

전체 목록은 `Edge/drowsy/docs/23`(계약), `docs/26`(지도), `docs/40`(전화).

#### 지도 이벤트 페이로드

```json
{
  "type": "rest_stop_guidance_started",
  "guidance_id": "guidance-...",
  "navigation": {
    "allowed": true,
    "name": "○○휴게소",
    "spoken_name": "○○휴게소",
    "latitude": 37.0089,
    "longitude": 127.2364,
    "eta_min": 8
  }
}
```

- `allowed: false` 면 추천이 없거나 방향이 안 맞는 상태 — 지도를 열지 않는다
- `guidance_id` 는 중복 방지 키
- **음성 재생이 끝난 뒤에 발사된다.** 재생 중 지도가 뜨면 문장이 잘리기 때문에
  Edge 가 순서를 보장한다

#### 긴급 전화 페이로드

```json
{
  "type": "emergency_call",
  "phone_number": "01000000000",
  "call_id": "call-1754782491123456789",
  "reason": "level4_intervention"
}
```

- `phone_number` 는 하이픈 없는 숫자. 앱이 `tel:` 로 감싼다
- `call_id` 는 **나노초 단위**다. 초 단위였을 때 빠른 연속 요청이 앱 중복 방지에
  걸린 이력이 있다
- `reason` 은 `level4_intervention`(실개입) / `demo_console`(시연)

### 4-2. 앱 → Edge

| 타입 | 내용 |
|---|---|
| `ping` | 연결 유지 |
| `location` | GPS 좌표 (Edge 가 EC2 로 중계) |
| `rest_stop_guidance_ack` | 지도 실행 결과 (`launched`, 실패 시 `error`) |
| `emergency_call_ack` | 전화 실행 결과 (`launched`, 실패 시 `error`) |

**ACK 필드 주의** — Edge 는 `launched` 와 `placed` 를 **둘 다** 받는다. 초기에
서로 다른 이름을 쓰다가 성공을 실패로 기록할 뻔한 이력이 있어 양쪽을 수용한다.

---

## 5. GPS 중계

**Edge 에는 GPS 수신기가 없다.** 폰이 좌표를 만들고 Edge 가 EC2 로 중계한다.

```
  앱 ──(1Hz, /ws/orin 또는 POST /api/orin/location)──▶ Edge
                                                        │
                                                        ▼
                              EC2  POST /api/v1/driving/location
```

| 경로 | 용도 |
|---|---|
| `POST /api/orin/location` | 좌표 수신 (REST) |
| `GET /api/orin/location/diagnostic` | 중계 상태 진단 |

**전송 주기는 1Hz 계약이다.** 주기를 늘리면 EC2 의 방향 판정이 흔들려 휴게소
추천이 `stale` 로 떨어진다.

Orin 시계가 틀리면 좌표가 과거로 찍혀 서버가 추천을 버린다
(`01_build_and_deploy.md` §5-1).

---

## 6. 앱이 사용하는 HTTP 엔드포인트

| 메서드 | 경로 | 용도 |
|---|---|---|
| GET | `/` | 폰 UI (WebView) |
| GET | `/api/health` | 생존 확인 |
| GET | `/api/orin/status` | 감지·개입·연결 상태 전체 |
| GET | `/api/history` | 감지 이력 |
| POST | `/api/calibration/ready` | 캘리브레이션 진행 |
| POST | `/api/calibration/restart` | 캘리브레이션 재시작 |
| POST | `/api/orin/location` | GPS 좌표 |
| GET | `/api/orin/location/diagnostic` | GPS 중계 진단 |
| GET | `/api/orin/https/ca.crt` | CA 인증서 |
| POST | `/api/orin/app-bridge` | 앱 상태 보고 |

`/api/orin/debug/*` 는 개발·시연 제어용이며 앱이 호출하지 않는다.

---

## 7. 오디오는 인형이 낸다

과거에는 폰 스피커로 응답 음성을 보냈으나, **인형 스피커(Pico I2S)로 완전히
이관**했다. 현재 Edge 는 폰으로 PCM 을 보내지 않는다(`mute_phone`).

- 폰이 0대여도 경고·개입 음성은 정상 재생된다
- 관련 WebSocket(`/ws/audio`, `/ws/audio-stream`)은 코드에 남아 있으나 기본
  경로에서 쓰이지 않는다
- 경위는 `Edge/drowsy/docs/28`

---

## 8. 연동 문서 원본

`Edge/drowsy/docs/` 에 앱 팀과 주고받은 기록이 있다.

| 문서 | 내용 |
|---|---|
| `26` | 휴게소 안내·네비 연동 계약 |
| `29` | 안내가 더 이상 오디오를 기다리지 않는 변경 |
| `31` | `BASE_URL` · mDNS 문제 |
| `32` | Orin 디스커버리 |
| `40` | 긴급 전화 계약 + 캘리브레이션 전제 |
