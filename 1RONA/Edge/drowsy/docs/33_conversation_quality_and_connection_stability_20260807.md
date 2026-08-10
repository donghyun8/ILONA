# 대화 품질 · 연결 안정성 · UI 재구성 — 2026-08-07 작업 기록

작성 2026-08-07 / Jetson Orin 담당
같은 날 문서: `docs/30`(인프라 회신), `docs/32`(앱 주소 탐색)

인형 스피커 이관(`docs/28`) 이후 실사용에서 드러난 결함 3건, 외부 네트워크 전환 뒤
생긴 지연 문제 1건, UI 재구성 1건을 기록한다. 전부 실측 로그로 원인을 확정한 뒤
고쳤고, 각 항목에 회귀 테스트가 붙어 있다.

작업 후 테스트 348개 통과.

---

## 1. 같은 답변이 두 번 나온다 — 내가 만든 회귀

### 증상

대화 응답이 3~4초 간격으로 두 번 재생됐다.

```
event_id 645  voice_reply  재생 2회, 간격 3.963초
event_id 727  voice_reply  재생 2회, 간격 3.124초
event_id 882, 1369 도 동일
```

`intervention_dynamic`(경고)은 한 번도 겹치지 않고 `voice_reply`(대화)만 겹쳤다.

### 원인

`conversation.py` 의 배달 감시견이다.

```python
delivery_ack_timeout_sec = 1.0
# 취소 조건: note_turn_completed() <- 폰이 phone_play_started 를 보고해야 함
```

폰 오디오를 음소거한 뒤(`docs/28`) **폰은 그 ACK 를 영원히 보내지 않는다.** 1초 뒤
감시견이 재전송하고, 인형이 같은 문장을 다시 재생한다. 로그가 그대로 보여준다:

```
17:32:43.84  phone_audio_delivery_retried  event_id=645  delivered=true  attempt=2
17:32:44.85  phone_audio_delivery_failed   event_id=645
```

`delivered: true` 인데 곧바로 `delivery_failed` 다 — 인형은 잘 받았는데 감시견은
폰 ACK 만 인정한다.

`intervention_dynamic` 이 무사했던 이유: `if not dynamic_intervention:` 로 감시견을
걸지 않는다.

### 조치

`_report_pico_playback("started")` 가 폰의 `audio_ack` 와 같은 단계를 밟게 했다.

```python
supervisor.record_phone_ack(event_id, "audio_scheduled")
latency_record = voice_latency.phone_stage(event_id, "phone_play_started", {...})
conversation.note_turn_completed(latency_record)
```

`note_turn_completed` 는 감시견 취소만 하는 것이 아니라 **`_pending_reply_event_id`
도 설정한다.** 그것 없이는 `reply_ended()` 가 거부되어 대화 턴이 끝나지 않는다.
중복만 막고 이것을 놓치면 후속 청취가 열리지 않는다.

`phone_queue_wait_ms`/`phone_decode_ms` 에는 0.0 을 넣는다. 인형에는 폰의 큐/디코드
단계가 없다. 실제 재생 지연은 `pico_wav_finished` 의 `first_audio_ms`(3~9ms)에 있다.

### 검증

```
event_id 5  재생 1회,  phone_audio_delivery_retried 0건
```

테스트: `tests/test_conversation_context_and_delivery.py::LocalPlaybackConfirmsDeliveryTest`

---

## 2. 회복한 뒤에도 경고 톤으로 답한다

### 증상

| 내 말 | 답 |
|---|---|
| "내 말 들려?" | "위험하다고 느끼면 무조건 멈춰야 돼." |
| "내 말 들리냐고" | "위험하면 세우고 쉬어야 해." |
| "자꾸 중복해서 나오는 거야" | "중복되면 위험하니까 잠깐 세우고 쉬자." |

### 원인 — 서버가 아니라 우리가 보낸 맥락

`conversation_drowsiness_context_sent` 페이로드 하나가 자기모순이었다.

```json
{
  "management_active": false,          // 세션 끝남
  "drowsy": false, "drowsy_ratio": 0.0, "perclos": 0.0,
  "recovery_state": "RECOVERED",       // 회복 완료

  "event": "DROWSINESS_MANAGEMENT",           // 그런데 남아 있다
  "required_action": "REST_STOP_GUIDANCE",    // 마지막 개입이 그대로
  "risk_summary": "졸음 관리 세션 진행 중",     // 거짓
  "fallback_speech_text": "계속 운전하기 위험해 보여요. 가까운 쉼터를 안내할게요.",
  "recent_assistant_utterances": [경고문 3개],
  "speech_constraints": {"tone": "firm_but_calm"},
  "rest_area": {...}, "rest_place": {...}
}
```

누출 경로는 **`next_required_action`** 이다. 세션이 끝나도 남아 있어서
`required_action` 이 계속 채워졌다.

서버 팀이 독립적으로 같은 결론에 도달했고 `_episode_active()` 게이트를 넣어 방어했다.
다만 근본은 클라이언트라고 지적했고, 그것이 맞다.

### 조치 — 세션이 없으면 지시성 필드를 비운다

| 필드 | 관리 중 | 평상 대화 |
|---|---|---|
| `event` | `DROWSINESS_MANAGEMENT` / `_RECONFIRMED` | `NORMAL_CONVERSATION` |
| `required_action` | 현재 액션 | **null** |
| `risk_summary` | "졸음 관리 세션 진행 중" | "졸음 징후 없음. 평상 대화." |
| `fallback_speech_text` | 경고 문장 | **null** (required_action 에서 파생) |
| `speech_constraints.tone` | `firm_but_calm` | `warm_casual` |
| `rest_place` | EC2 레코드 | **null** |

`rest_place` 를 뺀 이유: 그 레코드의 용도는 휴게소 안내뿐인데 들어 있으면 모델이
묻지도 않은 휴게소를 권한다.

> **서버에 알릴 것**: `NORMAL_CONVERSATION` 은 `docs/23~24` 계약에 없는 세 번째
> `event` 값이다. 서버가 `event` 로 분기한다면 확인이 필요하다. 다만
> `required_action: null` + 중립 `risk_summary` + `fallback_speech_text: null` 이라
> 그 값을 몰라도 경고 톤으로 끌려갈 근거는 없앴다.

### 함께 고친 것 — 맥락이 아예 안 가는 턴

서버가 "`management_active=None` 으로 보인다"고 했는데, 값이 `false` 인 것이 아니라
**필드 자체가 안 간 턴**이 있었다.

```
('listen', 컨텍스트있음)  11
('listen', 컨텍스트없음)   2   <- level_alert 가 인자 없이 호출
('wake',  컨텍스트없음)    5   <- capture_stream 이 wake 에서 지움
```

경로 두 개였다.

**A.** `level_alert` 가 `intervention_context_provider` 를 갖고 있는데 6곳에서 안
썼다 — early listen, followup listen, dynamic fallback, cancel. `_listen_context()`
헬퍼로 묶어 전부 붙였다.

**B.** `capture_stream.py` 가 `wake` 에서 보류 맥락을 무조건 지웠다. 그 뒤
웨이크워드로 시작된 발화는 맥락이 없다. Orin 이 `wake` 에도 최신 맥락을 실어 보내고
capture_stream 은 그것으로 **갱신**하게 했다. 그냥 지우지 않기만 하면 낡은 맥락이
남아 위 버그가 되살아난다.

### 그 과정에서 만든 교착을 잡았다

`_listen_context()` 를 `self._lock` 안에 넣었는데, provider 가
`supervisor.snapshot()` → `_machine_lock` 을 잡는다. 그런데 supervisor 는
`_machine_lock` 을 쥔 채 이벤트 구독자(= `LevelAlertCoordinator`)를 호출한다
(`supervisor.py` 4곳). **락 순서 역전이다.**

락 진입 전에 미리 만들어 쓰게 바꿨고, `ast` 로 `with self._lock` 블록 안의 provider
호출을 잡는 테스트를 넣었다. (처음엔 문자열 들여쓰기로 검사했는데 여러 줄 호출의
인자 줄을 문장으로 오인해 오탐이 났다.)

---

## 3. 창이 졸음으로 판정된 이유를 알 수 없었다

`management_window_metric` 이 `drowsy_frames` 개수만 남겨서, 정상 상태로 보이는
운전자가 개입을 받았을 때 원인을 짐작밖에 못 했다.

### 조치

`_immediate_evidence` 를 `_immediate_reasons` 로 쪼개고 `bool()` 로 감쌌다.
**판정 동작은 한 글자도 바뀌지 않는다** — 로깅만 추가하는 변경이고 그 불변을
테스트로 잠갔다.

```json
"drowsy_reasons":      {"nod": 34, "yawning": 3},
"drowsy_sole_reasons": {"nod": 31}
```

`drowsy_sole_reasons` 가 핵심이다. 단독 `nod` 가 대부분이면 대화 중 머리 움직임을
끄덕임으로 오판하고 있다는 확정 증거가 된다.

### 이 로깅이 곧바로 내 가설을 반박했다

556개 창 집계:

| 근거 | 전체 | 단독 |
|---|---|---|
| `eye_closed` | 3,933 | **3,448 (95%)** |
| `nod` | 674 | 189 (5%) |

**눈 감김이 압도적이다.** 내가 추정했던 "대화 중 끄덕임 오판"은 근거가 없었다.
로깅을 먼저 넣은 것이 맞았다 — 안 넣었으면 `nod_active` 를 즉각 근거에서 빼고
실제 끄덕임 졸음 민감도만 잃었을 것이다.

> **참고**: 같은 로그에서 4초 관리 창은 정확히 지켜지고 있었다(모든
> `management_window_evaluated` 가 4.00~4.11초 간격). "연속경고" 체감은 경고 3.3초 +
> 창 4초 = 약 7.5초 주기 때문이고, 창 판정 자체는 규격대로다.

---

## 4. 외부 네트워크 전환 뒤 개입이 느려졌다

### 체감과 실측

EC2 경유로 바꾼 뒤 트리거·개입이 느려진 느낌이 있었다. 개입 파이프라인을 직접 쟀다.

| 개입 | 경로 | 요청 → 소리 |
|---|---|---|
| #1 INITIAL_ALERT | 캐시 WAV → 인형 | **85ms** |
| #2 DIRECT_REMINDER | 서버 생성 | **1,115ms** |
| #3 STRONG_REST | 서버 생성 | **8,274ms** (폴백) |
| #4 REST_STOP | 서버 생성 | **3,597ms** |

#1 은 85ms, #2 는 1,115ms — `docs/27` 기준(경고 1,330ms)보다 오히려 빠르다.
**인형 스피커도, EC2 경유 자체도 병목이 아니다.**

#3 을 뜯으면:

```
+0.212s  llm_result                  <- 문장은 212ms 에 나왔다
+2.465s  reply_start                 <- TTS 시작이 2.25초 뒤
+8.173s  fallback_started            <- 8초 타임아웃, 캐시 WAV 로 대체
+8.274s  pico_playback_started
+10.525s voice_stream_connected      <- 끊겼다 재접속
```

LLM 은 멀쩡한데 응답이 도착을 못 한다.

### 진짜 원인 — 연결 불안정

```
14:47:47  connected
14:50:16  protocol_error         invalid_json
14:51:50  disconnected           server_disconnected_during_utterance
14:52:26  disconnected           <- 36초 뒤
14:53:48  disconnected           utterance_start_not_sent
14:54:12  disconnected           <- 24초 뒤
14:54:34  disconnected           <- 22초 뒤
14:56:45  disconnected
14:57:48  disconnected
14:57:53  connection_failed      EOF occurred in violation of protocol (_ssl.c:2426)

총 연결 11회 / 끊김 8회  ->  15분에 재연결 10회
```

`llm_result → reply_start` 지연: n=36, 중앙값 1,156ms, **최소 12ms**, 최대 2,622ms,
1초 초과 23/36건. 같은 파이프라인에서 12ms 가 나온다는 것은 구조적 한계가 아니라는
뜻이다. 중앙값은 재전송·재연결 대기가 섞인 값이다.

### 망 구간과 서버 구간 분리

서버가 `server_timing`(JSON 문자열)으로 내부 시간을 보고하기 시작해서 분리할 수 있었다.

```json
{"hard_endpoint_to_stt_final":0.8, "hard_endpoint_to_reply":1648.0, "last_pcm_to_reply":2241.2}
```

| 구간 | n | 전체(클라) | 서버 내부 | 차이=망 |
|---|---|---|---|---|
| EC2 08-07 | 37 | 3,037ms | 2,405ms | **567ms** |

직결 시절과 짝지어 비교할 표본은 1건뿐이었다(서버가 최근에야 `server_timing` 을
채우기 시작했다). 그 1건의 망 구간은 355ms 였다.

**즉 EC2 홉이 더하는 것은 200ms 남짓이고, 끊김 한 번이 그보다 10배 비싸다.**

### 핵심 통찰 — `during_utterance` 는 이름이 오해를 부른다

**TCP 는 상대가 죽어도 이쪽에서 쓸 때까지 모른다.**
`server_disconnected_during_utterance` 는 "말하는 중에 끊겼다"가 아니라
**"유휴 중에 이미 죽어 있었고 말할 때 발견했다"** 는 뜻이다. 그래서 처방은
유휴 구간을 메우는 것이다.

### 조치 두 개

**A. 유휴 keepalive — 두 층을 각각 막는다**

```python
# capture_ws.py — 커널 레벨. 경로상 NAT 매핑 유지 + 죽은 연결 조기 감지
SO_KEEPALIVE=1, TCP_KEEPIDLE=20s, TCP_KEEPINTVL=5s, TCP_KEEPCNT=3
```

```python
# voice_stream_client.py — 애플리케이션 레벨. 프록시가 보는 실제 트래픽
유휴 15초마다 WebSocket PING (발화 중에는 보내지 않는다)
```

TCP keepalive 는 커널 트래픽이라 EC2 Apache 가 L7 유휴로 판단하는 것까지는 막지
못한다. WebSocket PING 이 그쪽을 막는다.

플랫폼에 없는 소켓 옵션은 `getattr(socket, name, None)` 로 건너뛴다 — 하드 참조하면
임포트가 깨진다. 송신할 때마다 타이머를 리셋해 불필요한 프레임이 쌓이지 않는다.
`ILONA_VOICE_WS_KEEPALIVE_SEC=0` 으로 끌 수 있다(진단용 되돌림 수단).

**B. 폴백 8초 → 4초**

```bash
export ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC=4
```

정상 응답 실측이 1,115ms 라 4초는 3.5배 여유다. 코드 기본값은 8초로 두고 배포
설정에서만 줄였다 — 다른 환경에서 갑자기 짧아지지 않게.

개입 #3 같은 상황이면 8.27초 → 4.1초로 줄어든다. 그리고 keepalive 가 먹으면 애초에
그 상황 자체가 줄어든다.

### 아직 확인 안 된 것

keepalive 의 실효는 시간이 지나야 나온다. 30분 이상 쓴 뒤 이렇게 판정한다:

```bash
python3 -c "
import json,collections
L='logs/drowsy_phone_test/runs/<run_id>/intervention_events.jsonl'
c=collections.Counter(json.loads(l).get('type','') for l in open(L,errors='replace') if l.strip())
for k in ('voice_stream_connected','voice_stream_disconnected','voice_stream_utterance_transport_failed'):
    print(f'{k}: {c[k]}')
"
```

**이전 기준: 15분에 재연결 10회.** 확연히 줄면 keepalive 가 먹은 것이고, 그대로면
끊는 주체가 유휴 타임아웃이 아니라 다른 것(EC2 프록시 절대 타임아웃, 터널 재시작)
이라 인프라 팀에 넘겨야 한다.

---

## 5. 카메라가 사라졌다 — USB 재열거

폰 USB 테더링을 붙였다 뗀 뒤 감지 루프가 멈췄다.

```
RuntimeError: 카메라 장치 /dev/video0가 없습니다.

전:  /dev/video0, video1   <- Brio 100
후:  /dev/video1, video2   <- 같은 카메라, 번호만 밀림
설정: ILONA_CAMERA_SOURCE=0
```

USB 장치를 착탈하면 `/dev/videoN` 번호가 밀린다. 번호에 의존하면 매번 깨진다.

### 조치 — 시리얼에 묶인 고정 경로

```bash
export ILONA_CAMERA_SOURCE=/dev/v4l/by-id/usb-046d_Brio_100_2515ZBG0WB88-video-index0
```

`by-id` 는 카메라 시리얼에 묶여 있어 USB 를 몇 번 착탈해도, 다른 장치가 먼저 잡혀도
바뀌지 않는다. `index1`(두 번째 노드)은 메타데이터용이고 캡처 능력이 없다 —
`v4l2-ctl` 로 `Video Capture` 유무를 확인해 골랐다.

효과는 곧바로 증명됐다. 다음 재부팅에서 by-id 가 다시 `video0` 을 가리켰는데
**설정을 건드리지 않았고 카메라가 그대로 잡혔다.**

---

## 6. UI 재구성 — 번들을 건드리지 않고

### 요구

```
첫 실행 -> 캘리브레이션 강제 (카메라 풀화면)
  완료  -> "안전운전 부탁해요~~" 페이지
중앙 버튼 -> 라이브 카메라 풀화면
하단 네비 -> 설정만
```

### 왜 dist 를 새로 받지 않았나

- 배포된 dist 에 패치가 **5겹** 쌓여 있다(`ILONA_PATCH_MANIFEST.json`: Orin 어댑터,
  휴게소 문구, 캘리브레이션 동기화, 팝업 수명주기, accepted_level 출처). 새 dist 를
  받으면 전부 날아간다
- 패치 스크립트(`patch_irona_frontend_dist.py`)는 이미 낡았다 — 없어진 번들 이름을
  가리킨다
- 이 장비에 **node/npm 이 없다.** "소스 tarball"(388MB)은 프론트 소스가 아니라
  바탕화면 덤프였다(.lnk, 회의록, 이미지)

그래서 `frontend_pcm/frontend-bridge.js` 를 썼다. Orin 이 `index.html` 에 주입하는
우리 파일이라 **번들은 바이트 단위로 그대로**다.

### 선택자를 번들과 대조해 확정했다

```js
// BottomNav — RouterLink 4개, <nav> 안, 라벨은 영어
{name:"main",to:"/main",label:"Main"} {name:"dashboard",to:"/dashboard",label:"Dashboard"}
{name:"calibration",to:"/calibration",label:"Calibration"} {name:"settings",to:"/settings",label:"Settings"}
```

`RouterLink` 는 `<a href>` 로 렌더되고 `<nav>` 안에 있다 → `a[href="/main"]` +
`closest("nav, ...")` 가 성립한다. 라벨이 영어라 한글 검색으로는 안 걸렸다.

`MainView` 는 "안전운전 부탁해요~~" 를 담고 `/dashboard` 로 push 한다.
`CalibrationView` 는 완료 시 `/main` 으로 push 한다 — **③ 은 이미 구현돼 있었다.**

### 캘리브레이션 가드는 Orin 상태를 근거로 한다

앱은 완료 플래그를 저장하지 않는다(localStorage 사용 0건). 클라이언트에 플래그를
두면 상태가 두 곳에 생겨 어긋난다. 그래서 `/api/orin/status` 의 `pipeline.mode` 를
1초마다 읽는다.

```
waiting -> calibration_pending -> calibration -> stabilizing -> monitoring
```

함정 네 개를 막았다.

1. **`stabilizing` 도 통과로 인정.** 앱은 캘리브레이션이 끝나면 곧바로 `/main` 으로
   push 하는데 그때 Orin 모드는 아직 `stabilizing` 이다. `monitoring` 만 허용하면
   **되돌려버린다**
2. 모드를 못 읽었거나 5초 이상 낡았으면 **아무것도 하지 않는다** — 근거 없이 화면을
   옮기면 사용자가 이유를 알 수 없다
3. 1.5초 안에 재이동 금지 — 앱 자체 라우팅과 싸우지 않게
4. 네트워크가 끊겨도 마지막 모드를 유지 — 비우면 사용자를 캘리브레이션으로 튕겨낸다

`/settings` 는 **일부러 가드에서 뺐다.** 화면이 막혔을 때 빠져나갈 구멍이 하나는
있어야 한다.

이동은 `history.pushState` + `PopStateEvent` 로 한다. Vue Router 4 가 popstate 를
듣기 때문에 번들에서 router 인스턴스를 꺼내오는 것보다 안전하다.

### 풀화면과 그 부작용

카메라를 `fixed inset-0` 으로 띄우고 **안내 패널을 그 위에 겹친다.** 기존 패널은
카메라 뷰포트의 `afterend` 에 삽입되는데, 뷰포트를 fixed 로 만들면 패널이 화면 밖으로
밀린다 — 그래서 패널도 fixed 로 올렸다.

**네비에서 경로를 지우면 카메라 화면에 갇힌다.** 요구에 없었지만 지우는 순간 생기는
문제라 닫기 버튼(×)을 넣었다 → `/main` 으로 돌아간다.

캘리브레이션에는 **일부러 닫기를 넣지 않았다** — 측정을 중간에 벗어나면 처음부터
다시 해야 한다.

풀화면일 때 `focusLiveCameraOnce()` 를 건너뛰게 했다. `fixed` 요소에
`scrollIntoView` 를 계속 호출할 이유가 없다.

### 코드 위치

`frontend_pcm/frontend-bridge.js` 에 추가한 함수. 전부
`refreshFrontendEnhancements()` 틱(MutationObserver + 1초 인터벌)에서 호출된다.

| 함수 | 역할 |
|---|---|
| `refreshPipelineMode()` | `/api/orin/status` 의 `pipeline.mode` 를 1초마다 읽어 캐시 |
| `enforceCalibrationFirst()` | 모드가 미완료면 `/calibration` 으로 이동 (가드) |
| `navigateTo(path)` | `history.pushState` + `PopStateEvent` — Vue Router 가 받는다 |
| `syncFullscreenCamera()` | `/calibration`·`/dashboard` 에서 카메라를 화면 전체로 |
| `ensureCamCloseButton(active)` | 풀화면 탈출 버튼(×). 대시보드에서만 |
| `syncBottomNav()` | `NAV_KEEP` 밖의 네비 링크를 숨긴다 |
| `ensureFlowStyles()` | 위 동작에 필요한 CSS 를 `#ilona-flow-styles` 로 한 번 주입 |

상수 `CALIBRATED_MODES`(통과로 볼 모드), `CALIBRATION_GUARDED_PATHS`(가드 대상
경로), `NAV_KEEP`(남길 네비) 세 개만 고치면 정책이 바뀐다.

브라우저 캐시를 넘기려면 `orin_runtime.py` 의 캐시 버스터를 올려야 한다
(현재 `frontend-bridge.js?v=20260807-ui-flow-v1`). 안 올리면 폰 WebView 가 이전
브리지를 계속 쓴다.

### 구문 검사기를 만들었다

브리지에 구문 오류가 하나 있으면 **파일 전체가 로드되지 않는다.** GPS 전송,
캘리브레이션 동기화, 네이티브 브리지가 같은 파일에 있어서 통째로 죽고, 증상은
"폰에서 아무것도 안 된다"로만 보인다.

이 장비에 node 가 없어서 그동안 눈으로만 봤다. **`gjs`(GNOME JavaScript)가 있는 것을
찾아** 검사기를 만들었다.

```bash
gjs scripts/check_js_syntax.js frontend_pcm/frontend-bridge.js
```

`new Function(src)` 로 파싱만 하고 실행하지 않으므로 브라우저 전역이 없어도 된다.
테스트에도 넣어서 이제 자동으로 걸린다.

---

## 7. 체크포인트 — 되돌릴 수 있게

이 저장소는 **git 저장소가 아니다**(`.git` 없음, 추적 파일 0). 프론트엔드를 건드리기
전에 파일 기반 체크포인트를 만들었다.

```
/home/orin/ilona-checkpoints/<타임스탬프>/
  irona-frontend-dist/     서빙 중인 프론트 전체 (패치 5겹 포함)
  ilona-drowsy/
    frontend_pcm/          브리지
    conversation_ui.html, dashboard/
    scripts/               재시작·인증서 스크립트
    config/orin_mvp.yaml
    certs/                 CA 포함 — 분실하면 폰에 재설치해야 한다
  etc/                     timesyncd, avahi 설정
  runtime_env.txt          실행 중이던 ILONA_* 56개
  restore.sh               한 명령 복원
```

```bash
bash /home/orin/ilona-checkpoints/<타임스탬프>/restore.sh
```

`restore.sh` 는 되돌리기 **전에** 그 시점 상태를 `pre-restore-<타임스탬프>` 로 한 번
더 보관한다. 복원한 것이 틀렸을 때 돌아올 곳이 필요하다.

---

## 8. 이 문서의 변경에 붙은 테스트

| 항목 | 테스트 |
|---|---|
| 중복 답변 | `test_conversation_context_and_delivery.py::LocalPlaybackConfirmsDeliveryTest` |
| 맥락 중립화 | `::DrowsinessContextNeutralityTest` |
| 맥락 누락 경로 | `::EveryListenCarriesContextTest` |
| 락 순서 역전 | `::test_provider_is_never_called_while_holding_the_coordinator_lock` |
| 창 근거 로깅 | `::WindowDrowsyAttributionTest` |
| keepalive | `test_voice_stream_keepalive.py::IdleKeepaliveTest` |
| 폴백 시간 | `::DynamicFallbackTimeoutTest` |
| UI 흐름 | `test_frontend_ui_flow.py` (구문 검사 포함) |

---

## 9. 남은 것

- **keepalive 실효 측정** — 30분 이상 사용 후 재연결 횟수 (4절)
- **폰에서 UI 눈으로 확인** — 선택자는 번들과 대조했으나 렌더 결과는 미확인
- **실제 졸음 트리거로 3차 개입 → 네이버지도** — `rest_stop_guidance_dispatched` 의
  `orin_ws_clients` 로 원인이 갈린다(`docs/29`)
- **서버에 `NORMAL_CONVERSATION` 알리기** — 계약에 없는 세 번째 `event` 값 (2절)
- **`nod_active` 판단 보류** — `drowsy_sole_reasons` 를 더 모은 뒤 결정 (3절)

---

## 10. (2026-08-08 추가) pcm_stream 전환 직후 응답 무음 — pause 가 제 응답을 끊었다

### 증상

서버팀 요청으로 `VOICE_REPLY_AUDIO_MODES=pcm_stream,wav_complete` 적용 후
/conversation 대화: 반응은 빨라졌는데 인형이 무음, UI 는 "서버처리중" 에서 멈춤.

### 실측

```
stream/start POST 4회, stream/chunk 0회, stream/cancel 4회
취소 사유 warning_preempted_voice, received_chunks=0
시작(3185185907372ns) → 취소(3185284509956ns) = 98.6ms
```

### 원인 — pause 컨트롤의 의미 충돌

`_report_pico_playback`(§ 에코 방지, 2026-08-07 추가)이 인형 재생 시작 순간
마이크 pause 를 보낸다. 그런데 capture 의 pause 처리는 경고 선점용으로 설계돼
있어 `cancel_active("warning_preempted_voice", include_committed=True)` 로
**재생 중인 응답까지 취소**한다. 즉 응답 재생 시작 → 에코 방지 pause → 방금
시작한 그 응답이 취소되는 자기 파괴 루프다.

wav_complete 에서 안 터진 이유: 응답 WAV 가 이미 통째로 런타임에 넘어와 있어
capture 쪽 취소가 재생에 닿지 않았다. pcm_stream 은 응답이 아직 capture 를
지나는 중이라 취소가 실제로 끊는다. — **전송 모드를 바꾸자 1년 묵은 의미 충돌이
드러난 것.**

### 조치

pause 컨트롤에 `keep_playback` 플래그를 실어 두 용도를 구분:

- `edge_voice_service.pause_listening(keep_playback=True)` → 컨트롤 파일에 필드 추가
- capture `_consume_authenticated_control` 이 플래그를 읽고, pause 분기가
  `keep_playback` 이면 `cancel_active` 를 건너뜀 (마이크 정지는 동일)
- 런타임 에코 방지 호출만 `keep_playback=True`, **경고 경로(level_alert)는
  기본값 False 유지** — 경고는 계속 진행 중 응답을 선점해야 한다
- 컨트롤 파일 없는 단독 실행은 보수적으로 구 동작(취소)

### 테스트

`tests/test_pause_keep_playback.py` 5건 — pause 분기의 게이트 순서, 플래그
파싱, 단독 실행 폴백, 런타임 호출, 경고 경로 불변. 전체 382개 통과.

---

## 11. (2026-08-09 추가) "서버 처리 중"에서 안 넘어가는 문제 — 원인 3개

증상은 하나인데 원인이 셋이었다. **셋 다 우리 쪽 결함이다.**
서버팀이 같은 시각 502/503 66건 중 55건이 자기들 재시작이라고 회신했지만,
나머지와 이 증상은 무관했다.

### 11-1. 응답 감시 부재 → 화면이 영원히 굳는다

발화가 커밋된 뒤 서버가 아무것도 안 보내면 이벤트가 0건이라 UI 가 멈춘 채
남았다. 엣지 클라이언트에 응답 타임아웃이 **아예 없었다**(서버팀 질의로 확인,
`docs/37` ②).

→ 1단계 감시 12초. 넘기면 `conversation_reply_timeout` 을 알리고 재청취.

### 11-2. `reply_start` 이후가 무방비였다 — 1단계의 구멍

1단계는 `reply_start` 가 오면 감시를 풀었다. 그런데 **실패는 그 뒤에 난다**:
서버가 시작만 알리고 오디오를 못 보낸 채 죽는 경우가 실측됐다(19:51).
감시를 이미 푼 뒤라 화면은 그대로 굳었다.

→ 2단계 감시 18초 (`ILONA_CONVERSATION_AUDIO_TIMEOUT_SEC`). `reply_start` 는
감시를 **푸는 게 아니라 2단계로 넘긴다.** 푸는 것은 `reply_end`,
`voice_pcm_reply_ended`, `turn_skipped`, 생성·발화 취소뿐이다.

### 11-3. 프레임 동기 손상 ← **본체**

`_recv_frame` 이 호출자의 1초 데드라인을 프레임 전체에 썼다. 큰 프레임이
1초를 넘기면 **읽다 만 채로 포기**했고, 남은 바이트가 버퍼에 그대로 있어
다음 호출이 페이로드 중간을 새 헤더로 해석했다. 한 번 어긋나면 영구히 깨진다.

왜 하필 지금 터졌나 — 두 조건이 겹쳤다.

| | 이전 | 지금 |
|---|---|---|
| 경로 | 노트북 직결 LAN 18ms | 폰 테더링 → EC2 → SSH 역터널 |
| 오디오 | 청크 분할 | `total_chunks: 1` 한 덩어리 100~300KB |

한 덩어리가 터널을 넘어오는 데 1초를 넘기니 **응답 오디오 프레임마다** 걸렸다.

**증거**: `close_code=9592`. 이건 `0x25 0x78` = ASCII `"%x"` 로, close 코드가
아니라 **텍스트 페이로드 중간**을 코드로 읽은 것이다. 유효 범위(1000~1015 /
3000~4999) 밖이라는 게 동기 손상의 직접 증거다.

→ 조치 셋:
1. 헤더 2바이트만 호출자 데드라인, 몸통은 `WS_FRAME_TIMEOUT_S=30` 으로 **끝까지**
2. 범위 밖 close 코드는 삼키지 않고 `프레임 동기 깨짐` 예외 → 재연결
3. `voice_stream_closed_by_peer` 로 close 코드·사유를 남긴다 (이전엔 버렸다)

### 11-4. 발화 중 절단 — 송신 타임아웃 누수

별개 결함. `_recv_exact` 가 `self.sock.settimeout(remain)` 으로 수신 데드라인을
걸었는데, 소켓을 송신 스레드와 **공유**하므로 그 값이 곧 `sendall` 의 상한이
됐다(1초 이하). PCM 을 초당 50프레임 밀던 송신이 순간 정체 한 번에 죽었다.

실측 19:57:16 — 발화 1.4초 뒤 `error="The write operation timed out"`,
CLOSE 프레임 없음. 서버는 그때까지 24초간 정상 수신 중이었다(서버팀 확인).
**멀쩡한 세션을 우리가 스스로 버린 것이다.**

→ 소켓 타임아웃을 `WS_SEND_TIMEOUT_S=15` 로 연결 시 한 번 고정. 수신 데드라인은
`select` 로 분리해 소켓을 건드리지 않는다. TLS 는 내부 버퍼를 `select` 가 못
보므로 `pending()` 을 **먼저** 확인한다.

### 11-5. LED 13바이트 변경은 무관하다

같은 날 `PLAY_START` 를 12→13바이트로 늘려서 의심했지만 아니다.

- USB CDC(`AUD0`, 우리 프레이밍)와 WebSocket(RFC 6455)은 **물리적으로 별개**
- `pico_audio.py` 에 WebSocket 참조가 0건
- LED 경로 정상 실증: `PLAY_DONE 82560/82560` — 보낸 바이트 = 받은 바이트
- 1초 데드라인은 LED 작업보다 **먼저** 있던 코드다

### 테스트

`tests/test_conversation_reply_timeout.py` 7건 (2단계 전이·해제·비활성·UI),
`tests/test_ws_send_timeout.py` 7건 (타임아웃 격리·TLS pending 순서·프레임
예산·범위 밖 close 코드). 전체 424개 통과.

### 남은 것

- **5~10턴 연속 검증** — 특히 긴 답변. 표본 1~2턴으로는 판정 못 한다
- 서버팀에 **오디오 청크 분할** 요청 (`pcm_stream` 협상했는데 `total_chunks:1`)
