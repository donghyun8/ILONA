# 휴게소 안내 연동, severe 비활성화, 재생 ACK 라우팅 수정 (2026-08-05)

> 3차 개입이 휴게소를 이름으로 안내하고 휴대폰 앱에 지도 인텐트 신호를 보낸다.
> severe 즉시 경고는 끄고 모든 경고를 4초 윈도우 경로로 통일했다. 서버 계약은
> `23_server_handoff_dynamic_intervention_20260804.md`, 서버 미구현 항목은
> `24_server_handoff_trigger_model_gap_20260805.md`를 따른다.

## 반영 범위

세 가지를 넣었고 하나는 껐다.

```text
1. rest_stop_alert   3차 개입에서 휴게소 이름·ETA를 담은 문장을 서버가 생성
2. rest_stop_guidance_started  휴대폰 앱의 푸시알림 + 네이버지도 인텐트 신호
3. kind 라우팅 수정  rest_stop_alert 응답이 대화 턴으로 오분류되던 버그
4. severe_enabled: false  즉시 경고 경로를 끔 (되돌리기 쉬움)
```

## 1. 휴게소 안내 트리거 — 3차 개입

`intervention_control.rest_stop_guidance_index`(기본 3)번째 개입의 **경고가
휴대폰에서 재생 시작된 뒤** 이벤트를 발행한다. 요청 시점이 아니라 재생 확인
후이므로, 경고 전달이 실패해서 `intervention_count`가 오르지 않으면 지도도
뜨지 않는다.

`/ws/orin`으로 나가는 이벤트:

```json
{
  "type": "rest_stop_guidance_started",
  "guidance_id": "guidance-12-3",
  "management_session_id": 12,
  "intervention_index": 3,
  "required_action": "STRONG_REST_RECOMMENDATION",
  "navigation": {
    "allowed": true,
    "name": "망향(부산)휴게소",
    "latitude": 36.854892,
    "longitude": 127.181208,
    "eta_min": 11.0
  },
  "rest_area": {
    "available": true,
    "name": "망향(부산)휴게소",
    "eta_min": 11.0,
    "distance_m": 7289.0,
    "latitude": 36.854892,
    "longitude": 127.181208,
    "direction_band": "FORWARD",
    "direction_confirmed": true,
    "stale": false
  }
}
```

앱은 `navigation`만 읽는다. `rest_area`는 진단·로그용이다.

`guidance_id`는 `guidance-{세션}-{순번}` 결정론적 값이다. WS 재연결로 이벤트를
다시 받아도 같은 ID이므로 앱이 이 값으로 중복 실행을 막는다.

관리 세션당 **1회만** 발행한다(`_rest_stop_guidance_session` 가드). 4차·5차
개입에서는 다시 나오지 않고, 회복으로 세션이 닫힌 뒤 새로 열리면 다시 1회
발행된다.

### 안전 판정은 Orin이 하고 좌표를 주지 않는다

`ADR-021 §3-4`: 추천 API가 방향을 적용하지 않은 결과는 휴게소가 **운전자 뒤에
있을 수 있다**. 음성으로 잘못 말하는 것보다 지도를 잘못 띄우는 것이 위험하다.

앱에 검사를 요구하는 대신 이벤트에 `navigation` 블록을 실어 판정 결과를 넘긴다.

```json
"navigation": { "allowed": true, "name": "기흥복합휴게소",
                "latitude": 37.235102, "longitude": 127.105204, "eta_min": 14.0 }
```
```json
"navigation": { "allowed": false, "blocked_reason": "direction_not_confirmed" }
```

차단 상태에서는 `name`·`latitude`·`longitude` **필드가 존재하지 않는다.** 앱이
`allowed`를 확인하지 않아도 잘못된 목적지로 안내할 수단 자체가 없다. 차단 사유는
`unavailable` / `direction_not_confirmed` / `stale_recommendation` /
`name_missing` / `coordinates_missing` / `rest_area_missing` 6종이다.

판정 기준은 `src/orin/rest_area.py` 한 곳이고 **음성 경로와 내비 경로가 같은
함수를 쓴다.** 두 경로가 갈라지면 그것이 다음 버그이므로
`test_speech_and_navigation_share_one_verdict`로 잠갔다. 네트워크 호출 없이 이미
받아둔 추천값으로 계산하므로 지연에 영향이 없다.

`rest_area`는 진단·로그용으로 그대로 남긴다.

### 앱 실행 결과 ACK

내비가 실제로 떴는지 확인할 경로가 없었다. `/ws/orin` 수신부에
`rest_stop_guidance_ack`를 추가했다.

```text
launched: true  → rest_stop_guidance_launched
launched: false → rest_stop_guidance_launch_failed  (reason 포함)
```

앱이 보내는 `reason`은 `success` / `permission_denied` / `app_not_found`이며
Orin은 문자열을 그대로 기록한다. 상세 계약은
`26_app_handoff_rest_stop_navigation_20260805.md`.

## 2. rest_stop_alert 전송

3차 개입은 `intervention_request` 대신 `rest_stop_alert`를 보낸다.

**치환이지 추가가 아니다.** 3차는 이미 `intervention_request`를 보내고 있었고
(`level_alert.py` `intervention_index >= 2`), 여기에 `rest_stop_alert`를 더하면
같은 경고 슬롯에서 TTS 요청이 두 개 나가 음성이 겹치고 서버가 한쪽을 busy로
거부한다. `required_action`은 여전히 `STRONG_REST_RECOMMENDATION`으로 보내며
4단계 사다리(`select_required_action`)는 바뀌지 않았다.

나가는 메시지:

```json
{
  "type": "rest_stop_alert",
  "protocol_version": 1,
  "session_id": "<ws 세션>",
  "request_kind": "rest_stop_alert",
  "request_id": "...", "utterance_id": "<request_id와 동일>",
  "generation_id": 11, "audio_version": 0,
  "required_action": "STRONG_REST_RECOMMENDATION",
  "speech_constraints": { "max_sentences": 2, "max_characters": 80, "...": "..." },

  "rank": 1, "name": "망향(부산)휴게소", "category": "REST_AREA",
  "etaMinutes": 11.0, "etaSeconds": 635.0, "directionBand": "FORWARD",
  "latitude": 36.854892, "longitude": 127.181208,
  "distanceMeters": 7289.0, "roadDistanceMeters": 7289.0,

  "place": { "EC2 원본 레코드 전체": "..." },
  "rest_area": { "available": true, "name": "...", "eta_min": 11.0 },
  "drowsiness_context": { "schema v2 전체": "..." }
}
```

서버가 최상위·`rest_area`·`place` 어디서든 읽는다고 했으므로 세 군데 모두
넣는다. 최상위 전개는 프로토콜 키(`type`, `request_id` 등)와 충돌하지 않는
키만 넣는다.

### 폴백 조건

`_rest_area_usable()`(→ `rest_area.py`의 `rest_area_speakable()`)이 통과해야
`rest_stop_alert`를 쓴다.

```text
available == True  and  stale == False  and  name 있음
```

내비 판정과 같은 함수다. 음성은 좌표가 필요 없으므로 `coordinates_missing`일
때만 두 판정이 갈린다 — 이름은 말하고 지도는 띄우지 않는다.

하나라도 어긋나면 기존 `intervention_request`(일반
`STRONG_REST_RECOMMENDATION` 문구)로 되돌아간다. `session_ready`에
`rest_stop_alert_supported`가 없거나 false인 서버에서도 마찬가지다.

### 제어 플레인은 건드리지 않았다

새 제어 액션을 추가하면 SIGUSR1 + 토큰 인증 파일 검증까지 손봐야 한다. 기존
`intervention` 액션을 그대로 쓰고 컨텍스트의 `request_kind`로만 갈래를 정한다.

## 3. kind 라우팅 버그 수정

`orin_runtime.py`에 `request_kind == "intervention"` 하드코딩이 두 곳
있었다(PCM 스트리밍 경로, 완성 WAV 경로). 이 값이 휴대폰으로 보내는 `kind`를
정한다.

```python
"kind": "intervention_dynamic" if dynamic_intervention else "voice_reply"
```

`rest_stop_alert`는 문자열이 달라 `voice_reply`(일반 대화 응답)로 태깅됐고,
그 결과 `dynamic_playback_started()`가 호출되지 않아 폴백 타이머가 취소되지
않았다. 8초 뒤 `dynamic_playback_start_timeout`이 터져 **이미 재생 중인 서버
문장 위에 `level3.wav`를 덧씌웠다.**

의도를 이름에 담은 상수로 묶었다.

```python
# 선제 경고 응답은 어느 계약으로 생성됐든 개입 재생으로 라우팅돼야 한다.
# 전달 ACK가 로컬 WAV 폴백 타이머를 취소하기 때문이다.
_DYNAMIC_REQUEST_KINDS = frozenset({"intervention", "rest_stop_alert"})

dynamic_intervention = request_kind in _DYNAMIC_REQUEST_KINDS
```

`tests/test_dynamic_reply_routing.py`가 이 회귀를 잠근다 — 소스에
`request_kind == "intervention"`이 없고 공유 상수 사용이 정확히 2곳이어야
한다.

## 4. severe 비활성화

`config/orin_mvp.yaml`:

```yaml
severe_enabled: false
severe_eye_closed_sec: 3.0
severe_head_drop_enabled: true
severe_alarm_cooldown_sec: 4.0
```

### 왜 껐나

severe가 하던 일이 여섯 가지였다.

```text
① 디바운스를 건너뛰고 세션 즉시 개시   (_initial_trigger_reason)
② 대화 중이어도 경고를 끼어넣음        (_handle_severe_event에 대화 검사 없음)
③ 경고음을 level3으로 고정             (audio_level = 3 if severe)
④ 회복 카운트 리셋
⑤ LLM 추론을 건너뛰고 로컬 WAV 사용    (level_alert: and not severe)
⑥ 4초 쿨다운으로 연속 발동 제한
```

문제는 ⑤였다. 눈 3초 감김은 실사용에서 드물지 않아 `severe_drowsiness_detected`
가 한 런에 61건 찍혔고, 2·3차 경고가 전부 로컬 WAV로 나가 **같은 `level3.wav`
("아빠 눈떠 눈떠")가 4초마다 반복**됐다. 운전자가 무시하게 되는 패턴이다.

### 설정값을 키워서 끄면 안 된다

`severe_eye_closed_sec`는 졸음 점수 정규화에도 쓰인다.

```python
# _frame_drowsy()
score = 0.30 * min(eye_duration / self.severe_eye_closed_sec, 1.0) + ...
```

999로 키우면 눈 감김 항이 사실상 0이 되어 **trigger 민감도가 망가진다.** 그래서
전용 스위치 `severe_enabled`를 넣고 `_severe()` 첫 줄에서 차단했다. 점수 계산은
그대로다(`test_disabling_severe_keeps_the_drowsy_score_unchanged`).

기본값은 `True`이므로 설정에서 한 줄 지우면 원복된다.

## 실측 검증 (run_id 20260805_170922)

severe를 끄고 라우팅을 고친 뒤의 런이다. **폴백 0건, 개입 4차까지 전부 서버
추론.**

| 시각 | 차수 | 계약 | 발화 |
|---|---|---|---|
| 17:10:30 | 1차 `INITIAL_ALERT` | 로컬 | `level1.wav` |
| 17:10:42 | 2차 `DIRECT_REMINDER` | `intervention` | 또 신호 왔어, 허리 펴고 앞만 봐. |
| 17:10:53 | 3차 `STRONG_REST_RECOMMENDATION` | **`rest_stop_alert`** | 16분만 가면 기흥복합휴게소 나와, 들렀다 가자. |
| 17:11:27 | 4차 `REST_STOP_GUIDANCE` | `intervention` | 이대론 안 되겠어, 세우고 쉬자. 기흥복합휴게소까지 12분이야. |

```text
dynamic_intervention_playback_confirmed : 3건 (2·3·4차 전부)
dynamic_intervention_fallback_started   : 0건
severe_drowsiness_detected              : 0건
rest_stop_guidance_started              : 1건 (guidance-1-3)
```

### 지연 — 개입과 사용자 응답을 섞어 평균 내면 안 된다

서버는 **개입 문장을 템플릿 캐시로 응답하고, 사용자 발화에만 실제 추론**을
돌린다. 두 경로의 비용 구조가 달라서 합산 평균은 의미가 없다.

오늘 런 전체(`20260805_16*`~`17*`)를 종류별로 분리한 결과:

| 구간 | 개입 (템플릿 캐시, n=13) | 사용자 응답 (실제 추론, n=6) |
|---|---|---|
| 문장 생성 / LLM | **110.6ms** (워밍 1건 제외 시 21.4ms) | **650.1ms** |
| TTS 첫 바이트 | **1,083.7ms** | **950.3ms** |
| 전송·버퍼 | 208.0ms | 186.7ms |
| **총 지연** | **1,330.4ms** | **1,812.9ms** |

개입 문장 생성이 9~53ms다 — 템플릿 캐시가 실제로 동작한다는 증거다. 차이
483ms는 추론 비용(650ms)에서 캐시 조회(21ms)와 TTS 차이(133ms)를 상계한 값과
맞아떨어진다.

**병목은 LLM이 아니라 TTS다.** 개입에서는 총 지연의 81%, 사용자 응답에서도
52%를 TTS 첫 바이트가 차지한다. 개입은 문장이 20ms에 준비되는데 소리가 나기까지
1.08초를 기다리므로 **템플릿 캐싱의 이득이 TTS에서 거의 상쇄된다.**

단 13건 중 1건은 `TTS 첫 바이트 63.8ms`, 총 `137.6ms`였다("아빠 눈 또 풀렸어,
자세 바로잡아."). 같은 파이프라인에서 137ms가 나온 사례가 있으므로 구조적
한계가 아니라 **TTS 오디오 캐시 적중 여부**의 문제로 보인다. 고정 문구
(`fallback_speech_text` 4종)와 휴게소 정보가 없는 `DIRECT_REMINDER` 계열은
PCM까지 미리 합성해둘 수 있다.

폴백 타임아웃 8초(`ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC`) 대비 여유는 6초
이상이다.

`server_timing`은 전부 `null` — TTS 1초 안에서 큐 대기 / 실제 합성 / 첫 청크
전송이 어떻게 나뉘는지 알 수 없다. 최적화 대상이 TTS로 좁혀졌으므로 `24` 7절의
우선순위를 P2에서 올려야 한다.

## 알려진 미해결 사항

### 재생 중 발화가 통째로 버려진다

`capture_stream.py`가 `hard_endpoint`가 나가는 순간, 즉 **응답이 오기도 전에**
LISTEN을 떠난다.

```python
if any(event["type"] == "hard_endpoint" for event in events):
    enter_wake("대기 중 — 시동어를 말하세요.")
```

응답 재생 중에 한 말은 VAD에 도달하지 못한다. 재생이 끝나야
`voice_forced_listen`으로 다시 열린다. 턴 경계를 알려주는 신호가 없어서
사용자가 재생 중에 말하기 시작하면 씹힌다.

발화 종료 효과음을 구현했으나 **보류 상태로 껐다** —
`frontend_pcm/pcm-stream-bootstrap.js`의 `LISTEN_CUE.enabled`를 `true`로
바꾸면 켜진다. C6→G6 상승 스위프 110ms, 게인 0.06. 휴대폰
`AudioContext`에서 직접 합성하므로 오디오 큐 ACK 왕복(200~320ms)이 붙지
않는다. 중단된 재생(`stopActive`)에는 울리지 않는다. 1차 `level1.wav`는 다른
소켓(`/ws/audio`)이라 효과음 범위 밖이다.

### LISTEN 6초 타임아웃 이후 발화는 보호되지 않는다

`conversation_active`는 `voice_recording_started`로만 켜진다. 이 이벤트는
마이크가 LISTEN 상태일 때만 나온다. `LISTEN_TIMEOUT_MS=6000`을 넘겨 WAKE로
돌아가면 **Orin은 사용자가 말하는 중임을 알 수 없고**, 4초 윈도우가 계속 돌아
경고가 발화 위로 나갈 수 있다.

한 번 발화가 감지되면 그 구간은 보호된다 — `_can_collect_window()`가
`not conversation_active`를 요구하고 `user_speech_started`가
`_clear_observation()`으로 타이머를 지운다.

검토했던 대안: `LISTEN_TIMEOUT_MS` 연장(6초 → 10초), WAKE 상태에서도 VAD
수준으로 발화 여부만 보고, `voice_listen_probe`의 `rms`로 경고 한 창 유예.

### 얼굴 검출 불안정으로 판정이 튄다

`valid_ratio`가 0.48~0.82로 요동쳐 `UNKNOWN` 윈도우가 많다. 한 런에서
`management_window_evaluated` 113건 중 CLEAR 인정은 2건뿐이었고 **회복 종료
(`drowsiness_management_finished`)를 아직 한 번도 관측하지 못했다.**
`ILONA_FACE_DETECTION_CONFIDENCE=0.25`가 낮은 것도 원인 후보다.

### barge-in 없음

재생 중 사용자가 말해도 재생이 멈추지 않는다. `phone_pcm.cancel()` 호출처는
경고 선점·세션 변경·종료·무결성 오류뿐이고 `voice_recording_started` 경로가
없다.

## 변경 파일

| 파일 | 내용 |
|---|---|
| `src/orin/rest_area.py` | **신규** — 안내 가능 여부 단일 판정, `navigation_payload()` |
| `src/orin/intervention_control.py` | `rest_stop_guidance_index`, `_rest_stop_guidance_event()`, `severe_enabled`, `rest_area_provider`, `navigation` 블록 상단 승격 |
| `src/orin/supervisor.py` | `rest_area_provider`를 `InterventionControl`로 전달(생성 2곳) |
| `src/orin/level_alert.py` | `_rest_area_usable()`(→ `rest_area.py` 위임), `rest_stop_alert_index`, `prefer_rest_stop_alert`, 실패 폴백에 `rest_stop_alert` 포함 |
| `src/orin/edge_voice_service.py` | `request_intervention(request_kind=...)` |
| `orin_runtime.py` | `_DYNAMIC_REQUEST_KINDS`, `_rest_area_snapshot()`, 컨텍스트에 `rest_place`, `navigation` 조립, `rest_stop_guidance_ack` 수신, 캐시 버스터 |
| `config/orin_mvp.yaml` | `severe_enabled: false` |
| `edge2server/voice_stream_client.py` | `rest_stop_alert_supported` 파싱·노출 |
| `edge2server/capture_stream.py` | `request_kind`로 메시지 타입·capability 분기, EC2 필드 3중 적재 |
| `frontend_pcm/pcm-stream-bootstrap.js` | `LISTEN_CUE`(비활성), `playListenCue()` |
| `conversation_ui.html` | 캐시 버스터 |

## 테스트

`python -m unittest discover -s tests -p "test_*.py"` → **165개 통과**
(pytest는 venv에 없다). `edge2server/test_voice_stream_contract` 9개도 통과.

추가한 테스트:

```text
test_intervention_control.py
  test_rest_stop_guidance_fires_on_third_intervention
  test_rest_stop_guidance_fires_once_per_session
  test_rest_area_provider_failure_does_not_block_warning
  test_severe_disabled_never_takes_the_immediate_path
  test_disabling_severe_keeps_the_drowsy_score_unchanged
  test_severe_disabled_still_escalates_through_windows

test_level_alert.py
  test_third_intervention_sends_rest_stop_alert
  test_unavailable_rest_area_falls_back_to_intervention
  test_stale_rest_area_falls_back_to_intervention

test_rest_area_navigation.py (신규)
  test_vouched_rest_area_is_navigable
  test_direction_not_confirmed_carries_no_coordinates
  test_stale_recommendation_is_blocked
  test_unavailable_keeps_a_name_but_is_still_blocked
  test_missing_coordinates_block_navigation_but_allow_speech
  test_blank_name_is_blocked
  test_none_rest_area_is_blocked
  test_speech_and_navigation_share_one_verdict

test_intervention_control.py (navigation)
  test_guidance_lifts_navigation_block_to_the_top_level
  test_guidance_without_navigation_block_defaults_to_blocked

test_dynamic_reply_routing.py (신규)
  test_dynamic_kinds_cover_both_warning_contracts
  test_conversation_turns_are_not_treated_as_warnings
  test_routing_uses_the_shared_set_not_a_single_kind
  test_fallback_text_exists_for_every_escalation_action
```

`test_frontend_runtime_patch.py`의 캐시 버스터 검증은 버전 리터럴 하드코딩에서
불변식 검증으로 바꿨다 — `orin_runtime.py`가 주입하는 버전이 1개이고
`conversation_ui.html`이 참조하는 버전과 같아야 한다.

## 결정 대기 중

```text
[ ] conversation_ui.html의 Level 1~3 프리셋을 required_action 기반으로 교체
    (백엔드 /api/orin/conversation/context는 이미 신 모델 값만 검증한다)
[ ] probe_server_contract.py를 smoke_test_server_intervention_contract.py로 레포 이동
[ ] LISTEN_CUE.enabled 활성화 여부
[ ] LISTEN_TIMEOUT_MS 6초 → 10초
[ ] 1차 level1.wav(/ws/audio 경로)에도 효과음 훅 추가
[ ] 휴대폰 WS 이벤트에 엔드포인트 구분 표시 (현재 소켓 2개가 합산돼 오독을 부른다)
[ ] rest_stop_guidance_started에 대한 앱 ACK 수신 경로
```
