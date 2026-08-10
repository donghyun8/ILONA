# 노트북 음성 서버 계약 불일치 전달사항 (2026-08-05 실측)

## 결론

Orin은 8/4자로 **레벨 기반 위험도 판정을 버리고 trigger + 개입횟수 escalation
모델**로 바뀌었다. 노트북 서버(`ws://70.12.246.33:8000`)는 이 변경이 반영되지
않았다.

```text
확정   intervention_request 미지원      → 2차 이후 동적 경고가 전부 로컬 WAV 폴백
미확인 drowsiness_context 신 필드 소비  → 서버 코드 확인 필요 (외부 관측으로 판단 불가)
요청   server_timing 메타데이터 누락    → 서버 내부 구간 지연 측정 불가
```

`docs/23_server_handoff_dynamic_intervention_20260804.md`가 요구 스펙 원본이다.
이 문서는 그 스펙 대비 **실측 결과와 남은 작업**만 정리한다.

## 검증 환경

```text
일시        2026-08-05 13:30~13:50 KST
서버        ws://70.12.246.33:8000/ws/voice-stream (노트북, RTX 4070 Laptop)
서버 상태   /ready → ready:true, stt/llm/tts 전부 true, voice_profile_id=child_6849
Orin        run_id 20260805_132428, profile=test, transport=stream
```

---

## 1. [확정] `intervention_request` 미지원

### 증거 1 — `session_ready`에 capability 플래그가 없다

서버가 실제로 보낸 `session_ready` 전문에 `intervention_request_supported` 키가
**존재하지 않는다.** 서버가 광고하는 클라이언트 메시지 목록도 다음과 같다.

```json
"client_messages": [
  "session_start", "utterance_started", "soft_endpoint",
  "soft_endpoint_cancelled", "hard_endpoint", "utterance_cancelled"
]
```

`intervention_request`가 없다.

### 증거 2 — 실제로 보내면 프로토콜 오류가 돌아온다

`docs/23`의 요청 예시를 그대로 전송한 결과:

```json
{
  "type": "error",
  "session_id": "a7743d59da214fa4bb08c83b92668381",
  "utterance_id": null,
  "stage": "protocol",
  "message": "알 수 없는 메시지 type: 'intervention_request'"
}
```

오디오 응답 0바이트.

### 현재 동작상 영향

Orin 클라이언트는 스펙대로 방어하고 있다.

```text
voice_stream_client.py:448  session_ready에서 플래그 읽기, 기본값 False
capture_stream.py:361       플래그 False면 요청 자체를 보내지 않음
                            → voice_intervention_request_failed
                              reason=server_intervention_request_not_supported
                            → Orin 로컬 level2.wav / level3.wav 폴백
```

즉 **경고가 깨지지는 않지만, 2차 이후 개입이 전부 고정 WAV로 나간다.**
`required_action`에 맞춰 문장을 생성하는 기능이 통째로 죽어 있다.

### 서버가 해야 할 일

1. `session_ready`에 `"intervention_request_supported": true` 추가.
2. `intervention_request` 메시지 타입 처리 (STT만 건너뛰고 기존 LLM→TTS 경로 재사용).
3. 응답 시 `request_id`, `utterance_id`, `generation_id`, `audio_version`을
   요청과 **정확히 동일하게** 반사. `reply_start` ~ `reply_end` 전 구간.
4. 오류 시 `request_kind: "intervention"` + 요청 ID 포함해서 `error` 반환.

상세 규격은 `docs/23`의 "서버 → Orin 응답 규격" 절 그대로다.

---

## 2. [확인 필요] `drowsiness_context` 신 필드를 실제로 쓰는가

### 실측

같은 WAV를 컨텍스트만 바꿔 8회 + 다른 발화 2종 4회 전송했다. 서버는 컨텍스트를
**오류 없이 받는다**(프로토콜 거부 없음). 그런데 응답에서 신 필드의 효과가
드러나지 않았다.

`required_action=REST_STOP_GUIDANCE`, `intervention_count=3`,
`rest_area={죽암휴게소, ETA 7분}`을 넣은 A군 vs 구 레벨 필드만 넣은 C군 vs
컨텍스트 없는 B군:

| 군 | 컨텍스트 | STT | LLM 응답 |
|---|---|---|---|
| A1 | 신 모델 | 하나 둘 셋 | 셋 하면 바로 세워야지. |
| A2 | 신 모델 | 하나 둘 셋 | 셋 하면 바로 세워줄게. |
| A3 | 신 모델 | 하나 둘 셋 | 셋 하면 출발할게, 잘 보고 있어. |
| C1 | 구 레벨(accepted_level=3) | 하나 둘 셋 | 셋 하고 바로 세워줘. |
| C2 | 구 레벨 | 하나 둘 셋 | 셋 하면 바로 세우자. |
| C3 | 구 레벨 | 하나 둘 셋 | 셋! |
| B1 | **없음** | 하나 둘 셋 | 셋 하면 멈춰야지, 조심해. |
| B2 | **없음** | 하나 둘 셋 | 셋 하면 내가 세울게, 조심해! |

A / C / B가 구분되지 않는다. 특히 컨텍스트를 아예 안 보낸 B군도 A군과 비슷한
톤이 나와서, 이 톤이 컨텍스트 때문인지 기본 페르소나 때문인지 알 수 없다.
`죽암휴게소`나 ETA가 발화에 등장한 사례는 12회 중 0회다.

다른 발화로 재시도했을 때 1회만 차이가 보였다.

| 컨텍스트 | STT | LLM 응답 |
|---|---|---|
| 있음 | 군부도 안 되는데 진행도 안 되고… | 진행은 내가 맡을게, **아빠는 쉬자.** |
| 없음 | (동일) | 조금 답답할 때 있어? |

### 판단

**외부 관측만으로는 결론을 낼 수 없다.** LLM 비결정성 범위 안일 수도 있고,
컨텍스트를 일부만 쓰는 것일 수도 있다. 서버 코드를 직접 봐야 한다.

### 서버쪽에 확인 요청

1. `utterance_started`의 `drowsiness_context`를 파싱해서 프롬프트에 넣는가?
   넣는다면 **어떤 필드**를 넣는가?
2. 아래 신 필드를 인지하는가 — `event`, `management_active`,
   `intervention_count`, `required_action`, `recovery_clear_count`,
   `elapsed_since_trigger_sec`, `user_response_type`, `rest_area`,
   `speech_constraints`, `fallback_speech_text`, `risk_summary`
3. 여전히 `accepted_level` / `model_level` / `risk_level`로 경고 강도를
   판단하고 있는가? → **그렇다면 제거 대상이다** (아래 3절)

---

## 3. 레거시 레벨 필드 취급 규칙

`schema_version: 2` 컨텍스트에는 하위 호환용으로 레벨 필드가 아직 실려 있다.
**서버는 이 값으로 아무 판단도 하면 안 된다.**

Orin 코드에서 이미 강등된 상태다.

```text
src/orin/intervention_control.py:142
  @property accepted_level
  """Deprecated UI/audio adapter; never used for management decisions."""
  → intervention_count에서 파생되는 값. 위험도가 아니다.

src/orin/intervention_control.py:185
  model_level 변경 이벤트는 "diagnostic_only": true
```

| 필드 | 신 모델에서의 의미 | 서버 사용 |
|---|---|---|
| `accepted_level` | `min(3, intervention_count)` 파생값 | ❌ 판단 금지 |
| `model_level` | 진단용 원시 모델 출력 | ❌ 판단 금지 |
| `risk_level` | `accepted_level` 복사값 | ❌ 판단 금지 |
| `required_action` | **경고 강도의 유일한 근거** | ✅ 사용 |
| `intervention_count` | 재생 확인된 기존 경고 횟수 | ✅ 사용 |
| `event` | `DROWSINESS_MANAGEMENT` / `DROWSINESS_RECONFIRMED` | ✅ 사용 |

`recovery_state` 값 집합도 바뀌었다. 신 모델은 아래 6개만 쓴다.

```text
IDLE, WAITING_ACTION, INTERACTION_ACTIVE, ACTION_ACTIVE, OBSERVING, RECOVERED
```

구 모델의 `NOT_RECOVERED`는 **더 이상 존재하지 않는다.** 서버가 이 값을
분기 조건으로 쓰고 있으면 제거해야 한다.

---

## 4. Orin이 실제로 보내는 컨텍스트 (실측 전문)

`orin_runtime.py:303`의 실시간 빌더 출력이다. 아래는 2026-08-05 13:18 실측값.

```json
{
  "schema_version": 2,
  "source": "orin_live",
  "captured_at": 1785903499.788,
  "event": "DROWSINESS_MANAGEMENT",
  "management_active": false,
  "management_session_id": 0,
  "intervention_count": 0,
  "elapsed_since_trigger_sec": null,
  "recovery_clear_count": 0,
  "required_action": "INITIAL_ALERT",
  "risk_summary": "졸음 관리 세션 진행 중",
  "last_user_utterance": "",
  "recent_assistant_utterances": [],
  "user_response_type": "CONTINUES_CONVERSATION",
  "rest_area": {
    "available": true,
    "name": "입장거봉포도(서울)휴게소",
    "eta_min": 20.0,
    "direction_confirmed": true,
    "stale": false,
    "snapshot_age_sec": 4.1
  },
  "speech_constraints": {
    "max_sentences": 2,
    "max_characters": 80,
    "tone": "firm_but_calm",
    "avoid_repetition": true,
    "hide_internal_metrics": true
  },
  "fallback_speech_text": "졸음 신호가 감지됐어요. 전방에 집중해 주세요.",

  "model_level": 0,
  "accepted_level": 0,
  "risk_level": 0,
  "drowsy": false,
  "drowsy_ratio": null,
  "perclos": null,
  "eye_closed_duration_sec": null,
  "yawning": false,
  "nod_active": false,
  "face_found": false,
  "recovery_state": "IDLE",
  "active_action": null,
  "reasons": []
}
```

빈 줄 아래가 레거시 구역이다 (3절 참조).

`event`는 두 값만 나온다.

```text
DROWSINESS_RECONFIRMED   직전 4초 윈도우 판정이 DROWSY일 때
DROWSINESS_MANAGEMENT    그 외
```

`user_response_type`은 `orin_runtime.py:227 _classify_user_response()`가
마지막 사용자 발화로 분류한다 (`DENIES_DROWSINESS` /
`CONTINUES_CONVERSATION` 등).

---

## 5. required_action 정책과 폴백 문구

Orin `select_required_action(intervention_count)` (`intervention_control.py:156`):

```text
intervention_count <= 1  →  INITIAL_ALERT
                    == 2  →  DIRECT_REMINDER
                    == 3  →  STRONG_REST_RECOMMENDATION
                    >= 4  →  REST_STOP_GUIDANCE
```

`INITIAL_ALERT`는 **서버 생성 대상이 아니다.** 1차 경고는 Orin 로컬
`level1.wav`가 즉시 재생된다. 서버가 문장을 만드는 건 2차 이후다.

서버 생성이 실패하면 쓸 폴백 문구를 Orin이 컨텍스트에 함께 보낸다
(`orin_runtime.py:215`).

| required_action | fallback_speech_text |
|---|---|
| `INITIAL_ALERT` | 졸음 신호가 감지됐어요. 전방에 집중해 주세요. |
| `DIRECT_REMINDER` | 졸음 신호가 다시 감지됐어요. 자세를 바로잡아 주세요. |
| `STRONG_REST_RECOMMENDATION` | 졸음이 계속되고 있어요. 안전한 곳에서 잠시 쉬어 주세요. |
| `REST_STOP_GUIDANCE` | 계속 운전하기 위험해 보여요. 가까운 쉼터를 안내할게요. |

LLM 출력 규칙은 `docs/23`의 "required_action 정책" 절과 동일하다. 요약하면
`required_action`을 완화·변경 금지, 2문장/80자 이내, 최근 발화 반복 금지,
사용자가 괜찮다고 해도 취소 금지, 내부 수치(PERCLOS·비율·count) 발화 금지.

---

## 6. 참고 — Orin 쪽 판정 로직 (서버는 재판정하지 않음)

서버가 졸음 여부나 경고 강도를 다시 판단할 필요가 없다는 근거다.

```text
[trigger]  2초 윈도우, 유효 프레임 4개 이상, span 1.5초 이상,
           drowsy 비율 >= 0.65  →  관리 세션 open
           (또는 severe: 눈 감김 3초 / head drop)

[개입 여부] 세션 open 시점에 대화 중이면 경고 안 보냄
            → recovery_state = INTERACTION_ACTIVE 로 대기
            대화 중 아니면 즉시 개입 요청

[횟수 증가] 휴대폰 재생 시작 ACK를 받은 뒤에만 intervention_count 확정
            (요청만 하고 실패하면 증가하지 않음)

[재개입]    4초 윈도우 재평가, drowsy 비율 >= 0.5 → 다음 단계 개입

[회복]      clear 비율 <= 0.15 윈도우 3회 연속 → 세션 종료
            reason = three_consecutive_clear_windows
            이후 5초 reentry cooldown
```

구현: `src/orin/intervention_control.py`. 테스트 30개 통과
(`python -m unittest tests.test_intervention_control
tests.test_intervention_integration tests.test_conversation
tests.test_orin_policy_safety`).

---

## 7. 추가 요청 — `server_timing` 메타데이터

실제 대화 7턴의 `voice_latency.jsonl`에서 `server_timing`이 **전부 null**이다.
결과적으로 아래 구간이 측정 불가다.

```text
server_hard_endpoint_to_stt_final   null
server_hard_endpoint_to_reply       null
server_last_pcm_to_reply            null
```

폰 재생 시작까지 총 지연은 평균 2,165ms (최소 1,432 / 최대 2,768, 7턴)인데,
이 중 STT / LLM / TTS 비중을 분리할 수 없다. REST `POST /voice`는
`x-elapsed-sec` 헤더를 주는데 WS 경로에는 대응 값이 없다.

`reply_start` 또는 `reply_end`에 서버 내부 구간 타임스탬프를 실어주면 좋겠다.
필드명은 `docs/17_integrated_api_spec_20260731.md`의 `server_timing` 규격을
따르면 Orin이 그대로 파싱한다.

---

## 8. 회귀 확인 방법

서버 수정 후 아래로 자체 검증 가능하다.

```bash
source /home/orin/edge2server/.venv/bin/activate
python probe_server_contract.py    # session_ready 플래그 + intervention_request 왕복
```

기대 결과:

```text
intervention_request_supported = True  (키 존재: True)
[recv] {"type": "llm_result", ...}
[recv] {"type": "reply_start", "request_id": "<보낸 값과 동일>", ...}
binary: N chunks / M bytes   (M > 0)
[recv] {"type": "reply_end", "request_id": "<보낸 값과 동일>", ...}
```

현재는 `intervention_request_supported = None`, `error / stage: protocol`,
`binary: 0 chunks`가 나온다.

스크립트 위치: `/tmp/.../scratchpad/probe_server_contract.py` (임시). 레포에
`smoke_test_server_intervention_contract.py`로 옮겨둘지는 결정 대기.

---

## 9. 작업 체크리스트

우선순위 순.

```text
[ ] P0  session_ready에 intervention_request_supported: true 추가
[ ] P0  intervention_request 메시지 타입 처리 (STT 스킵, LLM→TTS 재사용)
[ ] P0  응답 전 구간에 request_id/utterance_id/generation_id/audio_version 반사
[ ] P0  error 응답에 request_kind=intervention + 요청 ID 포함

[ ] P1  drowsiness_context 신 필드 소비 여부 회신 (2절 질문 3개)
[ ] P1  accepted_level/model_level/risk_level 기반 분기가 있으면 제거
[ ] P1  recovery_state 분기에서 NOT_RECOVERED 제거

[ ] P2  reply_start/reply_end에 server_timing 추가
```

P0는 `docs/23`에 이미 스펙이 다 적혀 있으므로 그대로 구현하면 된다.
