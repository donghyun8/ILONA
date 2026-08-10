# `dist (2).zip` Orin 통합 기록

## 배포 원본과 복구점

- 수신 파일: `/home/orin/dist (2).zip`
- ZIP SHA-256:
  `e7a41e390b5c176718cd26bcd90bac3f4347fdff2596cd6d76267fe47abfc3d7`
- 원본 스테이징:
  `/home/orin/frontend_releases/dist2_20260731_1315/dist`
- 현재 배포:
  `/home/orin/irona-frontend-dist`
- 직전 배포 백업:
  `/home/orin/backups/irona-frontend-dist_before_dist2_20260731_132239`

원본 ZIP은 그대로 보존한다. 전달받은 새 `dist`는 UI만 포함하고 Orin
WebSocket, 오디오, GPS 및 서버 API 연결이 없는 데모 빌드였다. 따라서
`scripts/patch_frontend_dist.py`를 실행해 결정론적으로 연결 코드를 주입했다.
번들 서명이 달라지면 스크립트는 임의 패치를 하지 않고 실패한다.

```bash
.venv/bin/python scripts/patch_frontend_dist.py /path/to/dist
```

패치 결과는 해당 dist의 `ILONA_PATCH_MANIFEST.json`에 기록된다.

## 현재 연결

```text
Orin 상태/제어        WS /ws/orin
완성 WAV 음성         WS /ws/audio
PCM 출력 스트리밍     WS /ws/audio-stream (실행 플래그로 활성화)
휴대폰 GPS            WS /ws/orin type=location
Orin → EC2 GPS        POST http://i15A403.p.ssafy.io:8080/api/v1/driving/location
Orin → EC2 추천       GET  http://i15A403.p.ssafy.io:8080/api/v1/driving/recommendations
```

새 프론트의 랜덤 졸음 상태 생성기는 제거했고, `/ws/orin` snapshot의 detector,
pipeline, intervention 값으로 화면을 갱신한다. 음성은 기존 ACK 계약을 유지한다.
GPS는 브라우저 `watchPosition()` 결과를 Orin에 보내며 Orin은 최신 좌표를
1초에 한 건씩 EC2로 전달한다.

교체되는 dist 밖의 안정 브리지는 다음 파일이다.

```text
frontend_pcm/frontend-bridge.js
frontend_pcm/pcm-stream-bootstrap.js
frontend_pcm/pcm-player-worklet.js
```

`orin_runtime.py`가 HTML 응답에 이 스크립트를 주입하므로 다음 dist를 받아도
출력 PCM 재생 및 휴식 장소 UI 호환 계층은 사라지지 않는다.

최신 dist의 캘리브레이션 화면은 자체 애니메이션만 실행하고 Orin 세션 시작
API를 호출하지 않았다. 안정 브리지에서 `/calibration` 최초 진입을 감지해
`POST /api/session/start`를 한 번 호출하도록 보완했다. 이 호출 이후에만
카메라 캡처와 실제 얼굴 기반 캘리브레이션이 시작되며, 얼굴 미검출/중심 이탈
프레임은 백엔드의 유효 시간에 포함되지 않는다.

세로 프리뷰의 얼굴 정렬 타원과 원형 마커는 제거했다. 모델에는 카메라 전체 프레임을 그대로
입력하며, 프레임 어느 위치에서든 MediaPipe가 얼굴을 검출하면 캘리브레이션을
진행한다. 얼굴 중심과 크기는 진단값으로만 남기고 유효성 게이트로 사용하지 않는다.
단일 프레임 검출 누락으로 화면이 흔들리지 않도록 0.75초 grace를 적용하며, 이
시간 동안은 마지막 정상 상태를 유지하되 새 EAR/MAR 지표는 계산하지 않는다.

회전 단계는 좌우·상하 범위를 모두 만족해야 했던 조건 때문에 얼굴이 정상
검출돼도 무한 재시도될 수 있었다. 좌우 12도 또는 상하 8도 중 하나를 만족하면
통과하며, 둘 다 부족해도 최대 2회만 재시도한 뒤 수집된 유효 얼굴 데이터로
진행한다. 현재 범위와 재시도 횟수는 `/api/health`의 calibration 항목에서
확인할 수 있다.

장기 위험도 EMA는 첫 유효 프레임을 즉시 0% 또는 100%로 복사하지 않고 중립
0%에서 실제 경과시간만큼 누적하도록 수정했다. 캘리브레이션 직후 한 프레임의
자세·눈썹 지표가 졸음 후보로 흔들려도 Level 3로 즉시 진입하지 않는다.

Level 2 휴식 장소 모달에서 추천값이 아직 없으면 기본 이름과 치환값이 모두
`졸음쉼터 조회 중`이었다. 같은 문자열을 다시 쓰는 DOM 변경이
`MutationObserver`를 재호출해 브라우저 메인 스레드가 무한 반복하는 문제를
수정했다. 실제 문자열이 달라질 때만 DOM을 변경하며, 이 수정은 화면·오디오·
WebSocket이 Level 2 진입 직후 함께 멈추던 현상을 차단한다.

휴식 장소 추천은 Level 1·2·3 자동 진입에서 분리했다. Level 1·2는 일반 졸음
경고 화면, Level 3은 심화 경고 화면만 표시한다. `/main`과 `/dashboard`의
`졸음쉼터 테스트` 버튼만 `POST /api/orin/rest-area/test`를 호출한다. 위치가
있으면 추천 화면으로 이동하고, 없으면 서버의 `NO_LOCATION`을 표시한다.

## 휴식 장소 추천 표시

위치 POST 응답에는 추천 결과가 없다. Orin은 위치 전달 성공 후 추천 GET을
기본 5초 간격으로 조회한다. 서버가 자동차 ETA 순으로 정렬한 최대 3개를
`location.recommended_rest_places`에 보존하고, 현재 한 곳만 표시 가능한
화면에는 `location.recommended_rest_place`의 1순위를 표시한다.

이 API는 졸음쉼터 전용이 아니다. `REST_AREA`, `DROWSINESS_SHELTER`, 주차장 등
일반 휴식 장소가 대상이며 `category=DROWSINESS_SHELTER`일 때만 졸음쉼터다.
한국도로공사 동기화 DB에 휴게소만 있으면 화면에도 휴게소만 표시될 수 있다.

프론트 호환 계층은 현재 아래 wrapper와 필드 별칭을 읽을 수 있다.

```text
wrapper:
recommended_rest_place, data, result, restArea, rest_area,
nearestRestArea, nearest_rest_area, shelter, drowsyShelter

name:
name, restAreaName, rest_area_name, shelterName

distance:
distanceText, distance_text, roadDistanceMeters, distanceMeters,
straightDistanceMeters, distance_m, distance

ETA:
etaText, eta_text, durationText, etaMinutes, durationMinutes, duration_min
```

새 경고 모달 문구는 `휴식 장소 안내`로 바꿨고 안내 버튼은 `/navigation`으로
이동하도록 연결했다. 지도
화면은 전달된 프론트 자체가 실제 지도 SDK나 경로 안내 API 없이 정적 UI이므로,
실제 턴바이턴 경로 표시는 별도 지도 계약과 소스 수정이 필요하다.

## 모바일 GPS 주의

일반 모바일 브라우저는 위치 API를 secure context에서만 허용한다.
`http://70.12.247.84:8000` 같은 IP 기반 HTTP 접속에서 GPS가 거부되면 HTTPS
프록시 또는 위치 권한을 제공하는 네이티브/WebView bridge가 필요하다.
프론트 로드 시 `/api/orin/location/diagnostic`에 브라우저 권한 및 오류를
기록하므로 `/api/orin/location`의 `client_diagnostic`에서 원인을 확인한다.

## 검증

- Python compile 통과
- 전체 단위 테스트 75개 통과
- 패치 후 `/ws/orin`, `/ws/audio`, `navigator.geolocation` 포함 확인
- 랜덤 데모 backend 제거 확인
- 새 번들 SHA-256:
  `8f73adf8ac74e2b2a02d82fd81b5a7fd0504bc6f5944d351c2d13af7fdc9704b`

Jetson에는 Node.js가 설치되어 있지 않아 `node --check` 기반 번들 구문 검증은
수행하지 못했다. 실제 브라우저 smoke test에서 콘솔 오류, GPS 권한, 상태 화면,
오디오 재생과 쉼터 응답 매핑을 최종 확인한다.
