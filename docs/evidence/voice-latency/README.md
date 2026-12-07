# 음성 응답 지연 기록

## 대화 E2E

사용자의 발화가 끝난 뒤 첫 음성 응답이 재생되기까지의 지연입니다. 계측 필드는 `stages_ms.last_voice_to_phone_play_start_ack`이며, 마지막 유성 프레임과 재생 시작 ACK를 기준으로 합니다.

| 날짜 | 대화 수 | 평균 지연 |
| --- | ---: | ---: |
| 07-29 · baseline | 3 | 10.228초 |
| 07-31 | 144 | 3.431초 |
| 08-03 | 58 | 2.828초 |
| 08-05 | 18 | 2.250초 |

개발 과정에서 대화 E2E 평균은 **10.23초에서 2.25초로 78.0% 감소**했습니다.

## 경로별 지연

| 경로 | 기록 |
| --- | --- |
| 휴대폰 수신 → 재생 시작 | 07-31 평균 389.5ms → 08-03 평균 11.6ms |
| 서버 경고 | 08-05 평균 1.27초 |
| 고정 응답 30쌍 · 마지막 PCM → 첫 WAV | REST 평균 1476.4ms → 스트리밍 평균 1117.5ms |
| 로컬 캐시 첫 경고 | 약 85ms |
| Pico PLAY_START → STARTED ACK | 3.4ms |

## 데이터와 분석

- [metrics.csv](metrics.csv): 244개 음성 계측 기록. E2E·VAD·trim·서버 응답 대기·디코딩·재생 구간.
- [summary.json](summary.json): 집단별 표본 수·평균·중앙값·범위·감소율.
- [provenance.json](provenance.json): 로그 경로와 이벤트 분류 정보.
- [집계 스크립트](../../../tools/summarize_voice_evidence.py): `python tools/summarize_voice_evidence.py`로 집단별 통계 확인.

## 기술 문서

- [초기 E2E·VAD 계측](../../../Edge/drowsy/docs/5_voice_conversation_test_report_20260729.md)
- [고정 응답 스트리밍 A/B](../../../Edge/drowsy/docs/11_fixed_reply_streaming_ab_report_20260730.md)
- [음성 최적화 분석](../../../Edge/drowsy/docs/27_voice_latency_optimization_story_20260806.md)
- [대화 품질·연결 안정화](../../../Edge/drowsy/docs/33_conversation_quality_and_connection_stability_20260807.md)

[음성 파이프라인 최적화 과정](../../VOICE_LATENCY.md)
