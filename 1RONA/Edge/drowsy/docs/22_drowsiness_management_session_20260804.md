# 졸음 관리 세션 전환 및 음성 서버 계약 (2026-08-04)

> 음성 출력 정책: 최초 개입은 로컬 `level1.wav`, 두 번째 이후는 서버
> `intervention_request` 기반 동적 LLM/TTS이며 실패 시 로컬 `level2/3.wav`로
> 폴백한다. 상세 서버 계약은
> `23_server_handoff_dynamic_intervention_20260804.md`를 따른다.

## 반영 범위

Orin의 졸음 대응 의사결정을 Level 기반에서 관리 세션 기반으로 교체했다.
`risk_streak`나 대화 중 `pending_risk_count`는 없다. 최신 독립 4초 N-of-M
구간만 현재 졸음 여부를 결정하고, 실제 휴대폰 경고 재생 횟수가 안내 정책을
결정한다.

운영 임계값은 `config/orin_mvp.yaml`의 `intervention_control`에서 관리한다.

```yaml
management_window_sec: 4.0
management_min_valid_ratio: 0.70
management_min_valid_samples: 8
management_drowsy_ratio: 0.50
management_clear_ratio: 0.15
recovery_required_clear_windows: 3
```

프레임 전체 수에는 얼굴 미검출·metric 무효 프레임도 포함하고, 졸음 비율은
유효 프레임만 분모로 쓴다. 따라서 미검출이 많으면 UNKNOWN이며 졸음 경고나
회복 어느 쪽으로도 오판하지 않는다.

## 실제 재생 기준

`warning_playback_started`는 역사적인 이벤트명으로, 현재 의미는 Orin이 완성
WAV를 휴대폰 웹소켓 큐에 등록했다는 뜻이다. 여기서는 횟수를 올리지 않는다.
휴대폰이 `audio_ack`를 보내 실제 재생 시작이 확인되면
`intervention_delivered`를 남기고 `intervention_count`를 확정한다.

재생 종료 시각부터 정확히 새로운 4초 관찰을 시작한다. 사용자 발화 또는 AI
TTS가 시작되면 기존 관찰 프레임을 폐기하고, 마지막 음성이 끝난 시각부터 다시
4초를 센다.

## 음성 서버로 전송되는 schema v2

경고 뒤 자동 LISTEN 및 `/conversation`의 일반 대화가 시작될 때 Orin은 기존
voice control command의 `drowsiness_context`에 아래 정보를 넣는다.

```json
{
  "schema_version": 2,
  "event": "DROWSINESS_RECONFIRMED",
  "management_active": true,
  "management_session_id": 12,
  "intervention_count": 3,
  "recovery_clear_count": 0,
  "elapsed_since_trigger_sec": 38.2,
  "required_action": "STRONG_REST_RECOMMENDATION",
  "risk_summary": "경고 이후 졸음 징후가 다시 확인됨",
  "last_user_utterance": "나 괜찮다니까",
  "recent_assistant_utterances": ["..."],
  "user_response_type": "DENIES_DROWSINESS",
  "rest_area": {"available": true, "name": "...", "eta_min": 7},
  "speech_constraints": {
    "max_sentences": 2,
    "max_characters": 80,
    "tone": "firm_but_calm",
    "avoid_repetition": true,
    "hide_internal_metrics": true
  },
  "fallback_speech_text": "졸음이 계속되고 있어요. 안전한 곳에서 잠시 쉬어 주세요."
}
```

`accepted_level`, `risk_level`, 내부 metric도 기존 서버 호환과 진단을 위해
당분간 함께 보내지만 서버 발화에 직접 쓰면 안 된다. `required_action`은 Orin이
결정하며 서버 LLM이 변경해서는 안 된다.

## 서버 담당 변경 범위

현재 Orin은 schema v2를 전송하고 안전한 캐시 경고 WAV를 직접 재생한다. 음성
서버가 자연어 경고 문장 생성까지 담당하려면 서버에서 다음만 추가하면 된다.

1. `drowsiness_context.schema_version=2`와 위 필드를 prompt builder가 읽는다.
2. `required_action`은 변경하지 않고 최대 2문장·80자로 표현한다.
3. 최근 AI 문장 반복, 비난·조롱, 내부 count/비율 발화를 금지한다.
4. `STRONG_REST_RECOMMENDATION` 이상은 안전한 장소에서 휴식을 포함한다.
5. `REST_STOP_GUIDANCE`는 가까운 쉼터 안내 제안을 포함한다.
6. 가능하면 `{"speech_text":"..."}` JSON을 생성하고, 파싱·검증 실패나 timeout은
   요청의 `fallback_speech_text`를 즉시 사용한다.
7. `management_session_id`와 기존 utterance generation/version을 응답에 유지해
   이전 세션 결과를 폐기할 수 있게 한다.

모델·STT·TTS·VAD·PCM 스트리밍 프로토콜은 이 변경의 대상이 아니다.

## 자동화 테스트 기준

`tests/test_intervention_control.py`, `tests/test_intervention_integration.py`,
`tests/test_orin_policy_safety.py`가 다음을 재현한다.

- 최초 trigger는 요청만 만들고 실제 ACK 전 count가 0인지
- ACK 후 count가 정확히 한 번 증가하는지
- DROWSY/CLEAR/UNCERTAIN/UNKNOWN 회색 구간과 유효 프레임 비율
- 세 CLEAR 후 종료
- 대화 중 count·회복 억제 및 종료 후 새 구간
- 심한 이벤트의 즉시 경고
- 이전 management session/generation의 늦은 응답 폐기

전체 회귀는 다음으로 실행한다.

```bash
cd /home/orin/ilona-drowsy
python3 -m unittest discover -s tests
```
