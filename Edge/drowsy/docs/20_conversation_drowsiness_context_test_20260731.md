# Conversation 졸음 컨텍스트 테스트

접속 주소:

```text
http://70.12.247.84:8000/conversation
```

## 사용 방법

1. `음성 모델에 보낼 졸음 정보`에서 실시간 값 또는 테스트 프리셋을 선택한다.
2. `졸음 정보 적용`을 누른다.
3. `대화 시작`을 누르고 발화한다.
4. 답변 재생이 끝난 뒤 다음 턴에도 현재 선택값이 다시 전송된다.

테스트 프리셋은 정상, Level 1, Level 2, Level 3, 경고 후 회복 관찰 상태를
제공한다. `실시간 Orin 감지값`은 매 턴 직전 카메라 모델과 시스템 상태머신의
최신값을 읽는다.

## 전달 경로

```text
conversation UI
→ POST /api/orin/conversation/context
→ Orin authenticated voice control
→ edge2server capture_stream.py
→ utterance_started.drowsiness_context
→ /ws/voice-stream 음성 서버
```

주요 필드는 `model_level`, `accepted_level`, `risk_level`, `drowsy`,
`drowsy_ratio`, `perclos`, `eye_closed_duration_sec`, `yawning`,
`nod_active`, `face_found`, `recovery_state`, `active_action`, `reasons`이다.

Orin 이벤트 로그에는 `conversation_drowsiness_context_configured`,
`conversation_drowsiness_context_sent`, `voice_control_accepted`,
`utterance_started` 이벤트가 남는다.
