# 핸드오프 24번 대응 — 변경 내역 및 되돌리기

대상 문서: `24_server_handoff_trigger_model_gap_20260805.md` (Orin → 서버)
작업 2026-08-05. 커밋 `9d2385a` 이후.

> ⚠ **이 프로젝트는 이 작업 전까지 git으로 추적되지 않았다.** 그래서 baseline 커밋은
> "변경이 이미 적용된 상태"다. 아래 표가 유일한 되돌리기 근거이며, 이후 변경은
> `git diff` / `git revert` 로 복구 가능하다.

## 요약

| 문서 항목 | 상태 |
|---|---|
| P0 `intervention_request_supported` 플래그 | ❌ 미적용 (의도적 — 아래 참조) |
| P0 `intervention_request` 메시지 처리 | ❌ 미적용 (`docs/23` 없음) |
| P0 요청 ID 반사 | ❌ 미적용 (위와 동일) |
| P1 `drowsiness_context` 소비 | ✅ 적용 |
| P1 레거시 레벨 필드 판단 제거 | ✅ 확인 — 원래부터 사용 안 함 |
| P1 `NOT_RECOVERED` 분기 제거 | ✅ 확인 — 원래부터 없음 |
| P2 `server_timing` | ✅ 적용 |

## 적용한 변경 (파일별)

### 1. `server/voice_stream_handler.py`

| 위치 | 변경 | 되돌리려면 |
|---|---|---|
| `handle_utterance_started` | `msg.get("drowsiness_context")` 를 먼저 보고, 없으면 `msg.get("context")` | `driving_context.normalize(msg.get("context"))` 한 줄로 환원 |
| STT final 직전 | `times: dict = {}` 를 LLM·TTS 블록보다 **앞으로 이동**, `times["stt_final"]` 기록 추가 | `times` 초기화를 `streaming = ...` 아래로 되돌리고 `times["stt_final"]` 줄 삭제 |
| 모듈 함수 | `_build_server_timing()` 신규 추가 | 함수 삭제 |
| `reply_end` (pcm_stream 분기) | `"server_timing": _build_server_timing(...)` 키 추가 | 키 삭제 |
| `reply_end` (wav_complete 분기) | `reply_start_at` 지역변수 + `"server_timing"` 키 추가 | 둘 다 삭제 |

### 2. `server/driving_context.py`

trigger 모델 필드 수용 로직 추가. 되돌리려면 `_NEW_*` / `_LEGACY_IGNORED` / `_META_FIELDS`
상수와 그것을 쓰는 for 루프 5개, `known` 집합 계산을 삭제하고 `unknown` 계산을
`set(canonical) - set(result) - {"schema_version"}` 로 환원한다.

수용 필드: `event`, `management_active`, `management_session_id`, `intervention_count`,
`elapsed_since_trigger_sec`, `recovery_clear_count`, `required_action`, `risk_summary`,
`last_user_utterance`, `recent_assistant_utterances`, `user_response_type`, `rest_area`,
`speech_constraints`, `fallback_speech_text`, `recovery_state`

**판단 금지 필드(문서 3절)는 명시적으로 버린다** — `model_level`, `accepted_level`,
`risk_level`, `drowsy`, `drowsy_ratio`, `perclos`, `eye_closed_duration_sec`, `yawning`,
`nod_active`, `face_found`, `active_action`, `reasons`.

### 3. `server/context_render.py`

`_render_trigger_model()` 신규 + `render_context()` 말미 분기 추가.
되돌리려면 `_ACTION_KO`/`_TONE_KO`/`_RESPONSE_KO`/`_render_trigger_model` 삭제 후
`return line` 로 환원.

**설계 규칙 3가지** (되돌릴 때 함께 사라지는 보호 장치다):

1. **`required_action` 이 `INITIAL_ALERT` 이거나 없으면 아무것도 렌더하지 않는다.**
   1차 경고는 Orin 로컬 `level1.wav` 담당이라 서버 생성 대상이 아니다(문서 5절).
   이 게이트가 없으면 평상시 잡담 턴에도 "쉼터로 가자" 류 지시가 붙어 모든 응답이
   경고 톤이 된다 — 실측으로 확인했다.
2. **레거시 라인은 문자열을 건드리지 않는다.** LoRA 학습 조건이기 때문이다.
   신 모델 정보는 `[개입 지시]` 라는 **별도 줄**로 덧붙인다.
3. **내부 수치는 프롬프트에 넣지 않는다** — `intervention_count`,
   `recovery_clear_count`, `elapsed_since_trigger_sec` 는 값을 받되 렌더하지 않는다.
   모델이 숫자를 읊는 상태 누출이 실측됐고(`bench/FINDINGS.md` §4-⑤), Orin도
   `speech_constraints.hide_internal_metrics` 로 같은 것을 요구한다.
   휴게소 이름·ETA는 사용자에게 전달할 정보라 예외다(방향 미확인·stale이면 제외).

### 4. `server/llm_service.py`

`build_messages()` 가 `render_context()` 결과가 빈 문자열이면 프롬프트에 붙이지 않는다.
되돌리려면 `user_content = f"{render_context(context)}\n{user_text}"` 로 환원.

### 5. `server/config.py`

`DRIVING_CONTEXT_SCHEMA_VERSION` 기본값 `1` → `2`.
되돌리려면 `1` 로. (Orin이 `schema_version: 2` 를 보내므로 1이면 매 발화마다 경고가 찍힌다.)

## P0를 적용하지 않은 이유

1. **`docs/23_server_handoff_dynamic_intervention_20260804.md` 가 전달되지 않았다.**
   24번 문서가 "P0는 docs/23에 스펙이 다 적혀 있으므로 그대로 구현하면 된다"고 하는데
   그 문서가 없다. `intervention_request` 의 필드 구성, 응답 규격, error 형식을
   추측해서 구현하면 계약이 어긋나 다시 작업해야 한다.

2. **`intervention_request_supported: true` 만 먼저 켜는 것은 오히려 후퇴다.**
   지금 Orin은 플래그가 없으면 요청을 보내지 않고 로컬 WAV로 정상 폴백한다
   (문서 1절). 처리 로직 없이 플래그만 켜면 Orin이 요청을 보내고 서버는
   `stage: protocol` 오류를 반환해 **오디오 0바이트**가 된다. 구현과 동시에 켜야 한다.

**필요한 것**: `docs/23` 과 `docs/17_integrated_api_spec_20260731.md` 전달.

## 검증 결과 (2026-08-05, `ws://127.0.0.1:8000/ws/voice-stream`)

같은 발화에 컨텍스트만 바꿔 4케이스:

| 케이스 | `context_accepted` | LLM 응답 |
|---|---|---|
| `drowsiness_context` + `REST_STOP_GUIDANCE` | true | **죽암휴게소는 7분 거리니까 거기서 쉬자고 할게.** |
| 구 필드명 `context` (하위호환) | true | 아빠, 죽암휴게소 7분 거리야. |
| 평상시 `INITIAL_ALERT` | true | 안녕! |
| 컨텍스트 없음 | false | 잘 지내? |

- **휴게소 이름·ETA가 발화에 등장한다.** 문서 2절 실측에서는 12회 중 0회였다.
- **평상시 턴은 컨텍스트 없음과 동일하게 동작한다** — 개입 지시가 새지 않는다.
- `server_timing` 4케이스 모두 채워짐:
  `{hard_endpoint_to_stt_final, hard_endpoint_to_reply, last_pcm_to_reply}`

⚠ `server_timing` 키 이름은 `docs/17` 로 확인이 필요하다. 24번 문서 7절이 나열한
Orin 측 컬럼명에서 `server_` 접두사를 뗀 형태로 채웠다. 어긋나도 Orin은 지금처럼
null을 보므로 회귀는 아니다.

## LoRA 재검증이 필요한 지점

`[개입 지시]` 줄이 생기면서 **프롬프트가 LoRA 학습 시점과 달라졌다.** 레거시
`[운전 상태]` 줄은 문자열을 유지했지만 줄이 하나 늘어나는 것 자체가 조건 변화다.
개입 턴(2차 이후)에서만 발생하고 평상시 턴은 학습 조건 그대로이므로 영향 범위는
제한적이지만, `bench/prompts_lora_holdout.jsonl` 로 홀드아웃 재평가가 필요하다.
