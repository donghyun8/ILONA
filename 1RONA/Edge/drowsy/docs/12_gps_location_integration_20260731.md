# 휴대폰 GPS → Orin → 서버 1초 전달 연동

이 문서는 휴대폰 프론트가 측정한 GPS를 Orin에 전달하고, Orin이 외부
애플리케이션 서버로 최대 1초에 한 건씩 전달하는 고정 계약이다. **최근 15초
좌표의 저장과 진행 방향·위치 판단은 외부 서버가 담당한다.** Orin은 서버에서
최근 좌표를 GET하거나 자체 방향 판단을 하지 않는다.

## 1. 전체 흐름

```text
휴대폰 GPS 측정
→ 이동 중 watchPosition 스트림(약 1초) + 30초 주기 고정 전송
→ Orin이 입력 검증 및 최신 좌표 coalescing
→ POST http://i15A403.p.ssafy.io:8080/api/v1/driving/location
→ 서버가 최근 15초 좌표 누적
→ 서버가 차량 위치·진행 방향 판단 및 활용
```

휴대폰은 두 경로로 좌표를 보낸다. 배포된 Vue 번들은 `watchPosition` 스트림을
유지하고, `frontend-bridge.js`는 `GPS_SEND_INTERVAL_MS`(기본 30초) 주기로 한
건을 추가 전송한다. `watchPosition`은 차량이 정차하거나 브라우저가 백그라운드
탭을 스로틀링하면 첫 좌표만 전달하고 몇 분간 조용해질 수 있다. 30초 주기 전송이
그 구간에서도 Orin에 최근 좌표가 남아 있도록 보장한다.

휴대폰이 1초보다 빠르게 여러 좌표를 보내면 Orin은 아직 보내지 않은 좌표 중
최신 한 건만 남긴다. 외부 서버 전송 실패 시 좌표를 pending 상태로 유지하고
다음 주기에 재시도한다. 더 최신 좌표가 들어오면 오래된 pending 좌표 대신 최신
좌표를 보낸다.

정차 상태에서 30초 주기 전송만 동작하면 서버의 최근 15초 창에는 좌표가 한 건만
남는다. 서버가 진행 방향을 계산해야 하는 시험은 실제 주행(`watchPosition`이 약
1초 간격으로 동작하는 상태) 또는 `POST /api/orin/rest-area/test`의 경부고속도로
시뮬레이션으로 확인한다.

## 2. 확인된 외부 서버 계약

2026-07-31 실제 서버 검증 결과:

```http
POST /api/v1/driving/location
Content-Type: application/json
```

필수 요청:

```json
{
  "latitude": 37.1234567,
  "longitude": 127.1234567,
  "recordedAt": "2026-07-31T03:00:00.000Z",
  "accuracyMeters": 5.2
}
```

- `latitude`: -90~90
- `longitude`: -180~180
- `recordedAt`: ISO-8601 timestamp
- `accuracyMeters`: 휴대폰 GPS 정확도(m)

빈 요청은 `latitude`, `longitude`, `recordedAt` 필수 오류를 반환했고,
같은 경로의 GET은 `405 METHOD_NOT_ALLOWED`다. 따라서 이 기능은 POST만 사용한다.

## 3. 휴대폰 프론트 → Orin 계약

프론트는 다음 HTTP 또는 기존 `/ws/orin` WebSocket 중 하나를 사용한다.

### HTTP

```http
POST http://ORIN_IP:8000/api/orin/location
Content-Type: application/json

{
  "latitude": 37.1234567,
  "longitude": 127.1234567,
  "recordedAt": "2026-07-31T12:00:00+09:00",
  "accuracy_m": 5.2,
  "speed_mps": 12.4,
  "bearing_deg": 125.0
}
```

`recordedAt`을 생략하면 Orin 수신 시각을 사용한다. `accuracy_m`, `speed_mps`,
`bearing_deg`는 Orin 로그·진단에만 보존하며 외부 서버에는 확인된 필수 세 필드만
전송한다.

### 기존 WebSocket

```json
{
  "type": "location",
  "id": "gps-101",
  "location": {
    "latitude": 37.1234567,
    "longitude": 127.1234567,
    "recordedAt": "2026-07-31T12:00:00+09:00",
    "accuracy_m": 5.2
  }
}
```

Orin 응답:

```json
{
  "type": "location_ack",
  "id": "gps-101",
  "ok": true,
  "accepted": {
    "latitude": 37.1234567,
    "longitude": 127.1234567,
    "recordedAt": "2026-07-31T03:00:00.000Z",
    "accuracy_m": 5.2
  }
}
```

새 프론트는 이미 상태 수신에 사용하는 `/ws/orin` 연결을 재사용하는 방식을
권장한다.

## 4. 프론트 구현 기준

이동 중 스트림 예시:

```javascript
const watchId = navigator.geolocation.watchPosition(
  ({ coords, timestamp }) => {
    orinSocket.send(JSON.stringify({
      type: "location",
      id: `gps-${timestamp}`,
      location: {
        latitude: coords.latitude,
        longitude: coords.longitude,
        recordedAt: new Date(timestamp).toISOString(),
        accuracy_m: coords.accuracy,
        speed_mps: coords.speed,
        bearing_deg: coords.heading,
      },
    }));
  },
  (error) => {
    console.error("GPS unavailable", error);
  },
  {
    enableHighAccuracy: true,
    maximumAge: 1000,
    timeout: 5000,
  },
);
```

`watchPosition`만으로는 정차·백그라운드 구간에서 좌표가 끊기므로 30초 주기
전송을 함께 둔다. `frontend_pcm/frontend-bridge.js`의 `startPhoneGpsLoop()`이
이 역할을 담당한다.

- `GPS_SEND_INTERVAL_MS`: 전송 주기(기본 30000)
- 진행 중인 측위가 있으면 다음 주기를 건너뛴다. 느린 측위가 GPS 수신기에
  쌓이지 않는다.
- `visibilitychange`로 화면이 다시 켜지면 주기를 기다리지 않고 즉시 보낸다.
- 위치 권한이 거부돼도 주기 전송을 멈추지 않는다. 운전자가 도중에 권한을
  허용하면 새로고침 없이 다음 주기부터 좌표가 흐른다.
- 같은 진단(`stage`+`error_code`)은 5분에 한 번만 기록한다. 시도 횟수는
  `/api/orin/location`의 `counters`에서 확인한다.

브라우저 GPS는 일반적으로 secure context가 필요하다. 휴대폰 브라우저에서
`http://ORIN_IP`로 접속할 때 위치 권한이 차단되면 HTTPS 배포 또는 위치 권한을
제공하는 네이티브/WebView bridge가 필요하다.

`secure_context=true`인데도 `position_error`의 `error_code=1`
(`User denied Geolocation`)이 기록되면 전송 주기와 무관하게 좌표가 한 건도
오지 않는다. 이때는 휴대폰 브라우저의 사이트 위치 권한을 먼저 허용해야 한다.

## 5. Orin 실행 설정

외부 POST 주소는 현재 서버를 기본값으로 사용한다.

```bash
export ILONA_LOCATION_POST_URL=http://i15A403.p.ssafy.io:8080/api/v1/driving/location
export ILONA_REST_RECOMMENDATIONS_URL=http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations
export ILONA_LOCATION_FORWARD_INTERVAL_SEC=1
export ILONA_LOCATION_PHONE_INTERVAL_SEC=30
export ILONA_REST_RECOMMENDATION_INTERVAL_SEC=5
export ILONA_LOCATION_WINDOW_SEC=15
export ILONA_LOCATION_REQUEST_TIMEOUT_SEC=0.8
export ILONA_REST_RECOMMENDATION_TIMEOUT_SEC=5
export ILONA_LOCATION_API_TOKEN=
```

`ILONA_LOCATION_PHONE_INTERVAL_SEC`은 휴대폰이 보장하는 전송 주기를 Orin에
알려주는 값이다. `frontend-bridge.js`의 `GPS_SEND_INTERVAL_MS`와 같은 값으로
맞춘다. Orin은 이 값으로 `input_fresh` 판정 기준만 정하고, 좌표를 직접 요청하지
않는다.

일반 실행:

```bash
./start_drowsy_phone_test.sh existing
```

다른 서버를 사용할 때:

```bash
./start_drowsy_phone_test.sh existing \
  --location-url http://OTHER_SERVER/api/v1/driving/location
```

## 6. 프론트 표시용 상태

다음 경로에서 같은 `location` 상태를 확인할 수 있다.

- `GET /api/orin/status`의 `location`
- `WS /ws/orin` 통합 snapshot의 `location`
- `GET /api/orin/location`

예시:

```json
{
  "location": {
    "configured": true,
    "running": true,
    "connected": true,
    "input_fresh": true,
    "availability": "READY",
    "server_url": "http://i15A403.p.ssafy.io:8080/api/v1/driving/location",
    "send_interval_sec": 1.0,
    "phone_interval_sec": 30.0,
    "input_stale_after_sec": 45.0,
    "server_window_sec": 15.0,
    "server_computes_direction": true,
    "pending": false,
    "samples_in_window": 15,
    "latest_received": {
      "latitude": 37.1234567,
      "longitude": 127.1234567,
      "recordedAt": "2026-07-31T03:00:00.000Z"
    },
    "latest_forwarded": {
      "latitude": 37.1234567,
      "longitude": 127.1234567,
      "recordedAt": "2026-07-31T03:00:00.000Z"
    },
    "latest_server_response": {
      "ok": true
    },
    "counters": {
      "received": 15,
      "forwarded": 15,
      "failed": 0,
      "coalesced": 0
    },
    "error": null
  }
}
```

`availability`:

- `DISABLED`: 외부 POST URL 미설정
- `WAITING_FOR_GPS`: 휴대폰 좌표를 아직 받지 못함
- `PENDING`: 최신 좌표가 다음 전송을 기다리는 중
- `READY`: 최근 GPS가 서버에 전달됨
- `STALE`: 휴대폰 GPS가 `input_stale_after_sec` 이상 들어오지 않음
- `ERROR`: 외부 서버 POST 실패

`input_stale_after_sec`는
`max(3, send_interval_sec × 3, phone_interval_sec × 1.5)`다. 기본값에서는 45초다.
휴대폰이 30초 주기로 보내는 정차 상태를 1초 전달 주기 기준으로 판정하면 정상
heartbeat 사이마다 `STALE`이 뜬다. 이 값은 그 오판을 막는다.

프론트는 서버가 계산한 진행 방향을 별도 서버 API에서 받는다. Orin의
`location` 상태를 방향 결과로 사용하면 안 된다.

`latest_server_response`는 마지막 성공한 위치 POST의 저장 결과만 보존한다.
휴식 장소는 다음 별도 API에서 조회한다.

```http
GET http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations
```

서버는 휴게소, 졸음쉼터, 주차장 등 최대 3곳을 실제 자동차 ETA가 짧은 순서로
반환한다. 단순 직선거리 순위가 아니다. `category=DROWSINESS_SHELTER`일 때만
졸음쉼터이며, 현재 DB에 졸음쉼터 데이터가 없으면 휴게소만 반환될 수 있다.
Orin은 전체 결과를 `recommended_rest_places`에 보존하고 현재 한 곳만 표시하는
화면에는 `recommended_rest_place`의 1순위를 사용한다.

추천 조회는 위치 POST와 별도 스레드에서 실행한다. 자동차 경로 계산이 느리거나
추천 API가 실패해도 1초 GPS 전달 루프를 막지 않는다.

## 7. 장애 격리와 로그

외부 GPS 서버가 실패해도 다음 기능은 계속 동작한다.

- 카메라 및 졸음 분석
- 상태머신
- 로컬 경고
- 음성 서버 통신

로그:

```text
logs/drowsy_phone_test/runs/{RUN_ID}/location_events.jsonl
```

이벤트:

- `location_sample_received`
- `location_client_diagnostic`
- `location_forward_success`
- `location_forward_failed`
- `rest_area_recommendations_received`
- `rest_area_recommendations_failed`

프론트는 로드 시 secure context 여부, Geolocation API 제공 여부, 권한 상태와
위치 획득 오류를 다음 진단 API로 보낸다.

```http
POST /api/orin/location/diagnostic
```

최근 결과는 `/api/orin/location`의 `client_diagnostic`에서 확인한다. HTTP IP
접속에서 `secure_context=false`와 `position_error`가 함께 기록되면 외부 GPS
서버 문제가 아니라 모바일 브라우저가 위치 API를 차단한 것이다.

## 8. 재배포 체크리스트

1. 새 프론트에서 GPS 권한 요청 및 허용 확인
2. `/ws/orin`의 `type=location` 스트림과 30초 주기 HTTP POST 전송
3. `location_ack.ok=true` 확인
4. `/api/orin/location`에서 `latest_received` 갱신 확인
5. 1초 뒤 `latest_forwarded`와 `counters.forwarded` 증가 확인
6. 정차 상태로 60초 이상 두고 `counters.received`가 최소 2 증가하는지 확인
7. 외부 서버에 최근 15초 좌표가 누적되는지 확인
8. 서버가 계산한 위치·진행 방향 API를 프론트 기능과 연결
9. GPS와 외부 서버를 끊어도 졸음·경고가 유지되는지 확인

자동화 테스트:

```bash
python -m unittest tests.test_location tests.test_voice_server_profiles
```
