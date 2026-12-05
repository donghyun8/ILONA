# ILONA TTS 목소리 샘플

프로젝트에서 사용한 캐릭터 TTS의 **기존 렌더링 음원 4개**입니다. 원본 `Edge/drowsy/assets/demo/`의 WAV를 바이트 변경 없이 복사했습니다. 새로 합성하거나 음성을 가공하지 않았습니다.

| 상황 | 듣기·다운로드 | 길이 |
| --- | --- | ---: |
| 인사 | [01-greeting.wav](01-greeting.wav) | 3.14초 |
| 1차 깨우기 | [02-wake-up.wav](02-wake-up.wav) | 2.58초 |
| 대화 유도 | [03-conversation.wav](03-conversation.wav) | 5.64초 |
| 휴식 안내 | [04-rest-stop.wav](04-rest-stop.wav) | 5.20초 |

모두 32kHz·mono·PCM16 WAV입니다. GitHub에서 바로 재생되지 않으면 파일을 내려받아 들을 수 있습니다.

원본 자료는 GPT-SoVITS의 프로젝트 음성 프로필을 사용한 시연 음원으로 설명합니다. [시연 큐 가이드의 음원 도착 기록](../../Edge/drowsy/docs/38_demo_cue_guide_20260809.md)과 [큐 동작 코드](../../Edge/drowsy/src/orin/demo_cues.py)를 함께 남겼습니다. 시연 문구에는 고정 안내가 포함될 수 있습니다.

이 파일은 **미리 생성한 TTS 샘플**입니다. 실시간 대화 생성이나 응답 지연을 측정한 녹음은 아닙니다. 마이크 입력·참조 음성·학습 음원은 이번 샘플에 포함하지 않았습니다.

[파일별 원본 경로·길이·SHA-256](manifest.json) · [음성 E2E 기여와 최적화 과정](../VOICE_LATENCY.md)
