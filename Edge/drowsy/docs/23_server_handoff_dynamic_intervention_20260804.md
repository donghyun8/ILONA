# 동적 졸음 개입 음성 서버 연동 전달사항

## 결론

Orin의 음성 정책이 다음과 같이 변경됐다.

```text
첫 번째 개입
→ Orin 로컬 level1.wav 즉시 재생

두 번째 이후 개입
→ /ws/voice-stream에 intervention_request 전송
→ 서버 LLM이 required_action에 맞는 경고 문장 생성
→ TTS PCM/WAV 응답을 휴대폰에서 재생

서버 미지원·오류·재생 시작 타임아웃
→ Orin 로컬 level2.wav 또는 level3.wav 폴백
```

서버는 졸음 여부나 경고 강도를 다시 판단하지 않는다. Orin이 확정한
`required_action`을 바꾸지 않고 짧고 자연스러운 문장으로 표현한다.

## 서버 수정 범위

기존 `/ws/voice-stream`에 `intervention_request` 제어 메시지 하나를 추가한다.
PCM 입력, VAD, STT, 일반 대화 요청, 모델·프롬프트·음성 프로필은 변경하지
않는다. 이 요청은 마이크 음성이 없는 선제 경고이므로 STT만 건너뛰고 기존
LLM 텍스트 턴과 TTS 응답 경로를 재사용한다.

## capability 협상

구현된 서버는 `session_ready`에 반드시 다음 값을 포함한다.

```json
{
  "type": "session_ready",
  "session_id": "...",
  "intervention_request_supported": true
}
```

이 값이 없거나 `false`이면 Orin은 요청을 보내지 않고 즉시 로컬 WAV로
폴백한다. 서버와 Orin을 따로 배포해도 기존 경고는 깨지지 않는다.

## Orin → 서버 요청

```json
{
  "type": "intervention_request",
  "protocol_version": 1,
  "session_id": "voice websocket session UUID",
  "request_id": "d92cc2d9e4324ae99b80a7f1096b8b42",
  "utterance_id": "d92cc2d9e4324ae99b80a7f1096b8b42",
  "generation_id": 7,
  "audio_version": 0,
  "required_action": "DIRECT_REMINDER",
  "speech_constraints": {
    "max_sentences": 2,
    "max_characters": 80,
    "tone": "firm_but_calm",
    "avoid_repetition": true,
    "hide_internal_metrics": true
  },
  "drowsiness_context": {
    "schema_version": 2,
    "request_kind": "intervention",
    "request_id": "d92cc2d9e4324ae99b80a7f1096b8b42",
    "event": "DROWSINESS_RECONFIRMED",
    "management_active": true,
    "management_session_id": 12,
    "action_generation_id": 7,
    "intervention_count": 1,
    "intervention_index": 2,
    "pending_intervention_count_after_delivery": 2,
    "required_action": "DIRECT_REMINDER",
    "risk_summary": "경고 이후 졸음 징후가 다시 확인됨",
    "elapsed_since_trigger_sec": 18.4,
    "recovery_clear_count": 0,
    "last_user_utterance": "나 안 졸려",
    "recent_assistant_utterances": [
      "졸음 신호가 감지됐어요. 전방에 집중해 주세요."
    ],
    "user_response_type": "DENIES_DROWSINESS",
    "rest_area": {
      "available": true,
      "name": "죽암휴게소",
      "eta_min": 7
    },
    "fallback_speech_text": "졸음 신호가 다시 감지됐어요. 자세를 바로잡아 주세요."
  }
}
```

### count 필드 의미

```text
intervention_count
→ 휴대폰에서 실제 재생 시작이 확인된 기존 경고 횟수

intervention_index
→ 이번 서버 응답이 실제 재생되면 확정될 경고 순번

pending_intervention_count_after_delivery
→ 이번 재생 성공 후 intervention_count 값
```

요청만 받고 실패한 경우 `intervention_count`는 증가하지 않는다.

## required_action 정책

```text
DIRECT_REMINDER
→ 경고 후에도 졸음 징후가 다시 확인됐음을 직접 알림

STRONG_REST_RECOMMENDATION
→ 안전한 장소에서 쉬도록 명확하게 권고

REST_STOP_GUIDANCE
→ 계속 운전이 위험함을 알리고 가까운 쉼터 안내를 제안
```

`INITIAL_ALERT`는 동적 생성 대상이 아니다. 최초 경고는 Orin 로컬
`level1.wav`를 사용한다.

LLM 출력 규칙:

- `required_action`을 변경하거나 완화하지 않는다.
- 최대 2문장, 최대 80자 이내로 생성한다.
- 최근 AI 발화와 같은 표현을 그대로 반복하지 않는다.
- 사용자가 괜찮다고 말해도 재확인된 졸음 경고를 취소하지 않는다.
- 사용자를 비난하거나 장난스럽게 말하지 않는다.
- 내부 count, 비율, PERCLOS 같은 수치를 발화하지 않는다.
- `STRONG_REST_RECOMMENDATION` 이상은 안전한 장소에서 쉬라는 의미를 포함한다.
- `REST_STOP_GUIDANCE`는 가까운 쉼터 안내 제안을 포함한다.

빈 출력, JSON 파싱 실패, 제한 초과 또는 안전 행동 누락이면 서버가
`fallback_speech_text`를 TTS에 넣어도 된다. TTS까지 실패하면 오류를 보내
Orin이 로컬 WAV 폴백을 실행하게 한다.

## 서버 응답 규격

STT 입력이 없으므로 `stt_partial`, `stt_final`은 보내지 않는다. 필요하면
진단용 `llm_result`를 보낸 뒤 기존 오디오 응답 규격을 사용한다.

```text
llm_result
reply_start
binary PCM 반복 또는 완성 WAV 1회
reply_end
```

`reply_start`부터 `reply_end`까지 아래 값은 요청과 정확히 같아야 한다.

```text
request_id
utterance_id
generation_id
audio_version
```

권장 `reply_start`:

```json
{
  "type": "reply_start",
  "request_id": "d92cc2d9e4324ae99b80a7f1096b8b42",
  "utterance_id": "d92cc2d9e4324ae99b80a7f1096b8b42",
  "generation_id": 7,
  "audio_version": 0,
  "content_type": "audio/pcm",
  "sample_rate": 32000,
  "channels": 1,
  "sample_format": "s16le",
  "llm_text": "졸음 신호가 다시 확인됐어요. 자세를 바로잡고 전방에 집중해 주세요."
}
```

세션에서 `pcm_stream`이 선택됐으면 raw PCM 청크를, `wav_complete`가 선택됐으면
기존 RIFF WAV를 반환한다. Orin은 두 모드를 모두 처리한다.

## 오류 및 취소

오류 예시:

```json
{
  "type": "error",
  "code": "pipeline_failed",
  "stage": "llm_or_tts",
  "request_kind": "intervention",
  "request_id": "d92cc2d9e4324ae99b80a7f1096b8b42",
  "utterance_id": "d92cc2d9e4324ae99b80a7f1096b8b42",
  "generation_id": 7,
  "audio_version": 0,
  "message": "..."
}
```

오류에도 `request_kind=intervention`과 요청 ID를 포함한다. Orin은 즉시 해당
단계 로컬 WAV로 폴백한다.

Orin이 `utterance_cancelled`를 보내면 진행 중인 LLM/TTS 결과와 남은 PCM을
폐기한다. 취소된 요청의 늦은 `reply_start`나 PCM은 보내지 않는다.

## 완료 검증

1. `session_ready.intervention_request_supported=true` 확인
2. 최초 개입은 서버 요청 없이 `level1.wav` 재생 확인
3. 2회차에 `intervention_request(DIRECT_REMINDER)` 수신 확인
4. STT 없이 LLM→TTS가 실행되는지 확인
5. 응답 ID 네 개가 요청과 일치하는지 확인
6. 휴대폰 재생 시작 ACK 후에만 Orin `intervention_count`가 1→2가 되는지 확인
7. 서버 오류 시 `level2.wav`가 재생되는지 확인
8. 3·4회차에서 강한 휴식 권고와 쉼터 제안이 생성되는지 확인
9. 동적 경고 종료 후 Orin의 6초 발화 대기가 열리는지 확인

## Orin 로그

정상:

```text
dynamic_intervention_requested
voice_intervention_request_sent
llm_result
voice_pcm_reply_started 또는 voice_server_response_received
dynamic_intervention_playback_confirmed
intervention_delivered
warning_playback_finished
level_followup_listen_started
```

폴백:

```text
voice_remote_turn_failed 또는 dynamic_playback_start_timeout
dynamic_intervention_fallback_started
level1_warning_queued (level=2 또는 3)
```
