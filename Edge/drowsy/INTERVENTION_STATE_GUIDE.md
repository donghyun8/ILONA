# Orin 졸음 관리 세션 가이드

## 현재 구조

졸음 대응의 내부 의사결정에서 `Level 1/2/3`과 `risk_streak`는 사용하지
않는다. 최초 2초 M-of-N trigger가 관리 세션을 열고, 이후에는 다음 세 값이
상태의 기준이다.

- `management_active`: 졸음 관리 세션 진행 여부
- `intervention_count`: 휴대폰이 실제 재생 시작을 확인한 경고 횟수
- `recovery_clear_count`: 연속 CLEAR 4초 구간 수

`control.accepted_level`, `pending_level`, `risk_level`은 기존 화면과 세 종류의
캐시 WAV를 위한 호환 출력이다. 값은 `intervention_count`를 1~3으로 투영한
것이며 상태 전이나 졸음 판정에 다시 입력되지 않는다.

## 기본 판정

1. 평상시 최근 2초 유효 표본의 65% 이상이 졸음이면 관리 세션을 시작한다.
2. 첫 경고를 휴대폰 큐로 보내고, 휴대폰 `audio_ack`가 와야
   `intervention_count=1`로 확정한다.
3. 휴대폰 경고 재생 종료 또는 대화의 마지막 사용자/AI 음성 종료 후 새로운
   4초 프레임만 수집한다.
4. 유효 프레임 비율 70% 미만 또는 유효 프레임 8개 미만이면 UNKNOWN이다.
5. 유효 프레임 중 졸음 50% 이상은 DROWSY, 15% 이하는 CLEAR, 사이는
   UNCERTAIN이다.
6. DROWSY면 다음 경고를 요청하고, CLEAR 세 구간 연속이면 약 12초의 회복으로
   보고 관리 세션을 종료한다. UNKNOWN/UNCERTAIN은 경고하지 않고 CLEAR
   연속 횟수만 초기화한다.

대화 또는 AI 답변 재생 중에는 비전 추론만 계속한다. 관찰 구간·회복·경고
횟수는 누적하지 않고, 마지막 상호작용 종료 뒤 새 4초 구간으로 다시 판정한다.
단, 3초 이상 연속 눈 감김이나 신뢰 가능한 급격한 고개 떨굼은 별도 즉시 경고
경로를 사용한다.

## 개입 정책

| 이번 개입 순번 | required_action | 정상 출력 | 서버 실패 폴백 |
|---:|---|---|---|
| 1 | `INITIAL_ALERT` | 로컬 `level1.wav` | 동일 |
| 2 | `DIRECT_REMINDER` | 서버 LLM/TTS | `level2.wav` |
| 3 | `STRONG_REST_RECOMMENDATION` | 서버 LLM/TTS | `level3.wav` |
| 4 이상 | `REST_STOP_GUIDANCE` | 서버 LLM/TTS | `level3.wav` |

서버 동적 경고는 `intervention_request`로 요청한다. 서버가 capability를
광고하지 않거나 오류가 발생하거나 8초 안에 휴대폰 재생 시작이 확인되지 않으면
해당 캐시 WAV로 자동 전환한다. `intervention_count`는 요청 시점이 아니라 서버
음성 또는 폴백 WAV가 휴대폰에서 실제 재생되기 시작한 시점에만 증가한다.

서로 다른 개입 요청은 같은 WAV를 쓰더라도 고유 `generation_id`를 가지므로
기존 15초 오디오 중복 방지 cooldown에 막히지 않는다. 같은 generation의
중복 요청만 무시된다.

## 상호작용 경계 이벤트

- 사용자 시작/종료: `voice_recording_started`, `voice_utterance_captured`
- 동적 AI 답변 시작/종료: `phone_pcm_play_started/ended` 또는
  `phone_audio_started/ended(kind=voice_reply)`
- 경고 큐 등록: `warning_playback_started`(호환 이름이며 실제 재생 ACK 아님)
- 실제 경고 시작: `phone_audio_started(kind=levelN_warning)` 뒤
  `intervention_delivered`
- 동적 경고 시작: `phone_*_play_started(kind=intervention_dynamic)` 뒤
  `dynamic_intervention_playback_confirmed`, `intervention_delivered`
- 경고 종료: `warning_playback_finished`

이전 관리 세션이나 generation의 늦은 시작 이벤트는 상태와 ID 검증에서
폐기된다. 재생 ACK 없이 경고 종료만 들어오면 `intervention_count`를 올리지
않고 `intervention_delivery_unconfirmed`를 기록한 뒤 새 관찰로 복구한다.

## 확인

```bash
curl -sk https://127.0.0.1:8443/api/orin/status | python3 -m json.tool
tail -f "$(cat logs/drowsy_phone_test/current_run.txt)/intervention_events.jsonl"
python3 -m unittest discover -s tests
```

주요 로그는 `drowsiness_management_started`,
`management_intervention_requested`, `intervention_delivery_queued`,
`intervention_delivered`, `management_observation_started`,
`management_window_evaluated`, `recovery_clear_window_counted`,
`drowsiness_management_finished`, `severe_drowsiness_detected`이다.

상세 설계와 음성 서버 계약은
[`docs/22_drowsiness_management_session_20260804.md`](docs/22_drowsiness_management_session_20260804.md)를
참고한다. 서버의 `intervention_request` 구현 규격은
[`docs/23_server_handoff_dynamic_intervention_20260804.md`](docs/23_server_handoff_dynamic_intervention_20260804.md)에 있다.
