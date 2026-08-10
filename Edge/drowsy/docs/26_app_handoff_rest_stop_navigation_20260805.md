# 앱 전달사항 — 휴게소 자동 내비게이션 연동 (2026-08-05)

> Orin 쪽 작업은 완료됐고 이벤트가 이미 나가고 있다. 앱에서 고칠 것 세 가지와
> 확인 요청 두 가지를 정리한다. 관련: `25_rest_stop_alert_and_severe_off_20260805.md`

## 결론 — 합의 완료 (2026-08-05 최종)

초기 스펙에 전제 오류 두 개와 매칭 불일치 하나가 있었고, 양쪽 조치로 모두
해소됐다.

```text
① 중계 서버는 없다        Orin이 곧 그 서버다.        → 해소 (오해 정정)
② type 매칭 불일치        최상위 type은 "event"다.     → 해소 (앱 수정 완료)
③ 좌표 안전 검사          방향 미확인 = 운전자 뒤       → 해소 (Orin이 판정)
④ 실행 결과 ACK           내비 실행 확인 경로 없음      → 해소 (양쪽 구현 완료)
```

③은 앱에 검사를 요구하는 대신 **Orin이 판정해서 좌표 자체를 주지 않는 방식**으로
바꿨다. 앱은 `navigation.allowed` 하나만 본다.

최종 매칭 규칙:

```text
필터   msg.type === "event"
분기   msg.event.type === "rest_stop_guidance_started"
조건   msg.event.navigation.allowed === true
목적지 msg.event.navigation.{name, latitude, longitude}
ACK    msg.event.guidance_id
```

---

## 1. 아키텍처 정정 — 중계 서버는 없다

받은 문서의 4단계 구조:

```text
Orin → 중계 서버(WebSocket) → 앱 → 네이버지도
```

실제 구조는 3단계다.

```text
Orin(= WebSocket 서버) → 앱 → 네이버지도
```

`wss://70.12.247.84:8443`은 **Orin 자신**이다. `70.12.247.84`가 Orin의 IP이고,
8443은 Orin에서 실행되는 HTTPS TLS 프록시(`scripts/https_tls_proxy.py`)가
내부 8000번으로 넘겨주는 포트다.

따라서 받은 문서의 Action Item 1 — "Orin Nano도 앱과 동일한 중계 서버에
WebSocket 클라이언트로 접속해야 한다" — 은 **해당 사항이 없다.** Orin은 클라이언트로
접속할 대상이 없고, 이미 서버로서 `/ws/orin`을 서빙하고 있다. 앱이 그 소켓에
붙어 있다는 것도 로그로 확인된다.

Action Item 3 — "Orin이 DB에서 가장 가까운 휴게소를 조회해 넣어야 한다" — 도
이미 충족돼 있다. Orin에 DB는 없고, EC2 추천 API
(`/api/v1/driving/recommendations`)가 방향까지 판정해 돌려준 값을 그대로 싣는다.
지금 이 순간 실제 값:

```json
{"name": "기흥복합휴게소", "latitude": 37.235102, "longitude": 127.105204,
 "etaMinutes": 14.0, "distanceMeters": 8578.0, "directionBand": "FORWARD"}
```

---

## 2. [필수] type 매칭 — 지금 구현으로는 절대 안 걸린다

`/ws/orin`은 **두 종류의 메시지**를 보내고, 이벤트는 한 겹 감싸여 있다.

실측(8초간 36건 수신)으로 확인한 형태:

### (a) 상태 스냅샷 — 0.2초마다, `type` 필드가 아예 없다

```json
{
  "control": { "...": "..." },
  "conversation": { "...": "..." },
  "detector": { "...": "..." },
  "location": { "...": "..." },
  "intervention": { "...": "..." },
  "phone_pcm": { "...": "..." },
  "...": "..."
}
```

초당 약 5건이다. 백그라운드 서비스가 이 트래픽을 견뎌야 하고, `type`이 없으므로
`msg.type`으로 분기하면 `undefined`가 된다.

### (b) 이벤트 — `type: "event"`로 감싸여 있다

```json
{
  "type": "event",
  "event": {
    "type": "rest_stop_guidance_started",
    "guidance_id": "guidance-12-3",
    "management_session_id": 12,
    "intervention_index": 3,
    "required_action": "STRONG_REST_RECOMMENDATION",

    "navigation": {
      "allowed": true,
      "name": "기흥복합휴게소",
      "latitude": 37.235102,
      "longitude": 127.105204,
      "eta_min": 14.0
    },

    "rest_area": {
      "available": true,
      "name": "기흥복합휴게소",
      "eta_min": 14.0,
      "distance_m": 8578.0,
      "latitude": 37.235102,
      "longitude": 127.105204,
      "direction_band": "FORWARD",
      "direction_confirmed": true,
      "stale": false
    },
    "timestamp": 1785920000.123,
    "event_id": 123
  }
}
```

`navigation`이 앱이 읽을 유일한 블록이다. `rest_area`는 진단·로그용이므로 앱이
참조할 필요가 없다.

### 앱이 고쳐야 할 매칭 조건

```text
받은 스펙:  msg.type === "DROWSINESS_ALERT"        → 영원히 false
실제 필요:  msg.type === "event"
            && msg.event.type === "rest_stop_guidance_started"
```

필드명도 다르다.

| 받은 스펙 | 실제 | 비고 |
|---|---|---|
| `type: "DROWSINESS_ALERT"` | `event.type: "rest_stop_guidance_started"` | 최상위는 `"event"` |
| `eventId` | `event.guidance_id` | 중복 방지용, 아래 4절 |
| `timestamp` | `event.timestamp` | epoch 초, float |
| `restArea` | `event.rest_area` | snake_case |
| `restArea.name` | `event.rest_area.name` | 동일 |
| `restArea.latitude` | `event.rest_area.latitude` | 동일 |
| `restArea.longitude` | `event.rest_area.longitude` | 동일 |
| (없음) | `event.rest_area.available` | **필수 확인, 3절** |
| (없음) | `event.rest_area.eta_min` | 음성 문구와 동일한 값 |

Orin의 이벤트 스트림은 앱 외에 대시보드와 프론트엔드도 함께 소비하고, 레포
전체가 snake_case 이벤트 규약을 쓴다. 그래서 **필드명을 앱 스펙에 맞춰 바꾸지
않고 그대로 두는 것을 권한다.** 앱에서 매핑 한 겹만 두면 된다.

앱 쪽에서 정말 바꾸기 어렵다면 Orin이 별칭 필드를 추가로 실어줄 수는 있다.
필요하면 알려달라.

---

## 3. 좌표 안전 검사 — Orin이 판정한다

`ADR-021 §3-4`: EC2 추천이 **진행 방향을 적용하지 못한 결과**를 돌려줄 수 있고,
그 경우 휴게소가 **운전자 뒤에 있을 수 있다.** 졸음 운전자에게 뒤로 돌아가라고
안내하는 셈이 된다.

초기 스펙에 "현재 앱은 전달받은 좌표로만 작동함"이라고 적혀 있어서, 앱에 검사를
요구하는 대신 **Orin이 판정하고 좌표를 아예 주지 않는 방식**으로 정리했다.

```json
"navigation": { "allowed": false, "blocked_reason": "direction_not_confirmed" }
```

`allowed: false`면 `name`도 `latitude`도 `longitude`도 **필드가 존재하지 않는다.**
앱이 `allowed` 검사를 빼먹어도 잘못된 목적지로 안내할 수단이 없다.

차단 사유 5종:

| `blocked_reason` | 의미 |
|---|---|
| `unavailable` | 추천 API가 사용 가능 상태를 내렸다 |
| `direction_not_confirmed` | 진행 방향 미적용 — 뒤에 있을 수 있다 |
| `stale_recommendation` | 추천 스냅샷이 낡았다 |
| `name_missing` | 이름이 비어 있다 |
| `coordinates_missing` | 이름은 있으나 좌표가 없다 |
| `rest_area_missing` | 추천 자체가 없다 |

ACK의 `reason`에 이 값을 그대로 실어도 된다.

음성 경로도 같은 판정을 쓴다(`src/orin/rest_area.py` 단일 기준). 차단 상태면
휴게소 이름을 말하지 않고 일반 문구("안전한 곳에서 잠시 쉬어 주세요")로
대체하므로, **음성과 내비가 어긋나는 상황이 구조적으로 생기지 않는다.**

---

## 4. [필수] guidance_id로 중복 실행 막기

`guidance_id`는 `guidance-{관리세션ID}-{개입순번}` 형태의 **결정론적** 값이다.
랜덤이 아니다.

```text
guidance-12-3
```

WebSocket이 끊겼다 붙으면 앱이 같은 이벤트를 다시 받을 수 있고, 그때도 값이
같다. 이미 처리한 `guidance_id`면 무시하면 된다.

Orin 쪽 보장:

- **관리 세션당 1회만** 발행한다. 4차·5차 개입에서는 다시 나오지 않는다.
- 회복 판정으로 세션이 닫히고 새 졸음 세션이 열리면 새 ID로 다시 1회 발행된다.
- 발행 시점은 **3차 경고가 휴대폰에서 재생 시작된 것이 확인된 뒤**다. 경고
  전달이 실패하면 이벤트도 나가지 않는다.

---

## 5. 발생 시점 — 3차 개입

졸음 1회 감지로 바로 나오지 않는다. 사다리를 타고 올라간다.

```text
trigger (2초 창, 유효 4프레임+, span 1.5초+, drowsy 비율 0.65+)
  → 1차 INITIAL_ALERT              로컬 level1.wav
  → 4초 윈도우 재평가 (drowsy 0.5+)
  → 2차 DIRECT_REMINDER            서버 생성 문장
  → 4초 윈도우 재평가
  → 3차 STRONG_REST_RECOMMENDATION 서버 문장 + ★ rest_stop_guidance_started ★
  → clear 윈도우 3연속이면 세션 종료
```

trigger부터 3차까지 **대략 12~16초**다. 실측(run 20260805_170922)에서는
17:10:30(1차) → 17:10:53(3차)로 23초였다.

같은 순간 음성도 나간다. 실측 문장:

```text
17:10:53  "16분만 가면 기흥복합휴게소 나와, 들렀다 가자."
17:24:06  "14분 뒤에 기흥복합휴게소 있어, 잠깐 쉬자."
```

즉 **경고 음성이 재생되는 동시에 내비가 떠야 한다.** 이벤트 발행과 음성 재생
시작이 같은 시점이므로 별도 동기화는 필요 없다.

바꾸고 싶으면 `config/orin_mvp.yaml`의
`intervention_control.rest_stop_guidance_index`(기본 3)로 조정한다. 3차보다
이르게 하려면 알려달라.

---

## 6. GPS — 시연에서는 가짜 좌표로 이미 돌고 있다

이동이 없는 시연 환경이라 Orin이 녹화된 고속도로 경로를 1Hz로 재생한다. 앱이
GPS를 보내지 않아도 EC2 추천이 갱신된다.

현재 실행 상태:

```text
GPS 시뮬레이터  running=true, 25.0 m/s, bearing 167.8°
Orin → EC2      1Hz 전송, input_fresh=true
EC2 → Orin      availability=READY, direction_applied=true, stale=false
추천 결과       기흥복합휴게소 ETA 14분, 8,578m, FORWARD
```

등록된 경로:

| route_id | 내용 | 속도 | 길이 |
|---|---|---|---|
| `gyeongbu_giheung_southbound` | 기흥휴게소 부근 남행 | 75.6km/h | 16초 |
| `gyeongbu_giheung_approach` | 기흥복합휴게소 8km 전 접근 | 90.0km/h | 180초, loop |
| `gyeongbu_giheung_arrival` | 기흥복합휴게소 진입 250m | 30.0km/h | 31초, loop |
| `gyeongbu_cheonan_southbound` | 천안 망향휴게소 부근 남행 | — | — |

제어 API:

```text
POST /api/orin/gps-sim/start    route, duration_sec, interval_sec, loop
POST /api/orin/gps-sim/arrival  휴게소 진입 지점으로 점프
POST /api/orin/gps-sim/stop
GET  /api/orin/gps-sim          경로 목록과 진행 상태
GET  /api/orin/rest-area/test   시뮬레이션 + 추천 결과 동시 확인
```

받은 문서의 "출발지가 특정 좌표로 고정" 항목은 앱 쪽 사안이다. 다만 Orin이
현재 좌표를 매초 갱신하고 있으니, 출발지를 고정할 필요 없이 **네이버지도에
목적지만 넘기고 출발지는 생략**하면 앱이 기기 GPS를 쓴다. 시연 장소와 가상
경로가 다르므로 출발지를 Orin의 가상 좌표로 넘기면 오히려 어긋난다.

---

## 7. 접속 정보

```text
WebSocket   wss://70.12.247.84:8443/ws/orin
HTTP 확인   https://70.12.247.84:8443/api/orin/status
CA 인증서   http://70.12.247.84:8000/api/orin/https/ca.crt
```

사설 인증서다. 안드로이드에서 `wss://`를 쓰려면 CA를 신뢰하거나 해당 호스트에
대한 예외를 `network_security_config.xml`에 넣어야 한다. 평문 `ws://70.12.247.84:8000/ws/orin`도
열려 있으므로 시연에서는 그쪽이 간단할 수 있다. 단 평문을 쓰면 앱의
`usesCleartextTraffic` 설정이 필요하다.

Orin IP는 Wi-Fi DHCP라 바뀔 수 있다. **하드코딩하지 말고 설정값으로 빼둘 것을
권한다.**

---

## 8. Orin 측에 요청할 것 — 없음

받은 문서의 담당자 확인 사항 중 Orin 항목은 이미 충족됐다.

```text
[x] Orin에서 WebSocket 메시지 전송 로직   구현·실측 완료 (guidance-1-3 발행 확인)
[x] 휴게소 정보 조회 및 전달              EC2 추천값 그대로 전달, 좌표·ETA·방향 포함
[x] 방향 판정                             EC2가 수행, direction_confirmed로 전달
```

추가 개발이 필요한 항목이 현재 없다. 앱에서 2·3·4절만 반영하면 연결된다.

---

## 9. 앱 쪽에 확인·요청하는 것

### 요청 1 — 실행 결과 ACK · 양쪽 구현 완료

앱이 `/ws/orin`으로 보내고 Orin이 이벤트 로그에 기록한다.

```json
{
  "type": "rest_stop_guidance_ack",
  "guidance_id": "guidance-12-3",
  "launched": true,
  "reason": "success"
}
```

Orin이 남기는 이벤트:

```text
launched: true  → rest_stop_guidance_launched
launched: false → rest_stop_guidance_launch_failed  (reason 포함)
```

앱이 쓰는 `reason` 값: `success` / `permission_denied` / `app_not_found`.
Orin은 문자열을 그대로 기록하므로 값이 늘어나도 코드 변경이 필요 없다.

시연 중 내비가 안 뜨면 `intervention_events.jsonl`에서
`rest_stop_guidance_launch_failed`의 `reason`만 보면 원인이 즉시 나온다.

### 요청 2 — nmap URI에 appname이 필요한지 확인

네이버지도 URI 스킴은 보통 호출 앱 패키지명을 요구한다.

```text
nmap://navigation?dlat=37.235102&dlng=127.105204&dname=기흥복합휴게소&appname=<패키지명>
```

`appname`이 빠지면 무시되거나 앱스토어로 튀는 사례가 있다. 현재 구현에 들어가
있는지 확인 부탁한다. `dname`은 URL 인코딩이 필요하다.

### 확인 3 — 스냅샷 트래픽 처리

`/ws/orin`은 상태 스냅샷을 **초당 약 5건** 보낸다. 백그라운드 서비스가 이걸
파싱하다 배터리를 태우거나 GC 압박을 받지 않는지 확인 부탁한다. 이벤트만
필요하다면 `type` 필드가 있는 메시지만 파싱하고 나머지는 즉시 버리는 게 좋다.

스냅샷이 부담이면 Orin에 이벤트 전용 소켓을 하나 더 열어줄 수 있다. 필요하면
알려달라.

### 확인 4 — 오버레이 권한 미승인 시 동작

'다른 앱 위에 표시' 권한이 없으면 백그라운드 자동 실행이 안 된다고 했다. 그
경우 **조용히 실패하지 말고 최소한 알림(Notification)이라도 띄워달라.** 졸음
경고 음성은 이미 재생됐는데 내비만 안 뜨면 운전자가 무슨 일이 일어났는지 모른다.
