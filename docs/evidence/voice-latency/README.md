# 음성 지연 기록과 재집계 근거

개발 당시 원본 로그에서 타이밍·분류에 필요한 필드만 추출했습니다. 발화 텍스트, 마이크 녹음, 위치·주소·접속 정보는 이 내보내기에 포함하지 않았습니다.

## 지표와 결과

주 지표는 `stages_ms.last_voice_to_phone_play_start_ack`, 즉 **마지막 유성 프레임 → 첫 재생 시작 ACK**입니다. 발화 종료 추정과 소프트웨어 ACK를 사용하는 클라이언트 계측입니다.

| 분류 | n | 평균(ms) |
| --- | ---: | ---: |
| baseline_conversation | 3 | 10228.099 |
| conversation_20260731 | 144 | 3430.841 |
| conversation_20260803 | 58 | 2828.446 |
| conversation_20260805 | 18 | 2249.940 |
| server_warning_20260805 | 14 | 1270.527 |
| baseline_other_record | 7 | 6666.372 |

Baseline 대비 마지막 대화 집단의 평균 감소율은 **78.002%**입니다. 날짜별 운영 표본의 비교이며, 발화·응답 길이·실행 조건을 고정한 A/B가 아닙니다. 표본 수가 작은 초기 3턴도 그대로 표시했습니다. 다른 7개 기록은 초기 보고서가 지정한 baseline 세션 밖의 기록으로, 제외해 숨기지 않고 별도 집단으로 보존했습니다.

휴대폰 수신부터 재생까지의 구간은 07-31 평균 **389.506ms(n=144)**, 08-03 **11.600ms(n=58)**입니다. 전체 E2E와는 다른 하위 구간입니다.

## 파일

- [metrics.csv](metrics.csv): **244행**. 초기 파일 10개 기록과 후속 28개 파일의 234개 기록입니다.
- [summary.json](summary.json): 표본 수, 평균·중앙값·범위 및 감소율입니다.
- [provenance.json](provenance.json): 원본 Drive ID·파일 해시·추출 경로와 이벤트 분류 근거입니다.
- [재집계 스크립트](../../../tools/summarize_voice_evidence.py): Python 표준 라이브러리만 사용합니다.

저장소 루트에서 `python tools/summarize_voice_evidence.py`를 실행하면 CSV의 집단별 수치와 저장된 summary의 일치를 확인합니다. 이 스크립트는 실험을 재실행하거나 원본 개인정보를 다운로드하지 않습니다.

## 원본과 분류

초기 원본은 [Orin 인수인계 ZIP](https://drive.google.com/file/d/1BEvtDJcGkKDF5tm1dEAY0wJv-6nY-f1s/view)의 `evidence/logs/voice_latency_conversation_20260729_171431.jsonl`입니다. ZIP SHA-256은 `d05a9e01ecdb99a92fa0b3ecfc63049640714c420991f01f3db273efacbd25b1`입니다. 당시 [초기 보고서](../../../Edge/drowsy/docs/5_voice_conversation_test_report_20260729.md)의 연속 대화 3턴과 일치하는 세션을 baseline으로 선택했습니다.

후속 원본은 [Edge runs 폴더](https://drive.google.com/drive/folders/18C94XK4dXqmLd-wvLhfyqlS2N4sPFFu_)의 `voice_latency.jsonl` 28개입니다. 08-05 기록 중 명시적 대화 12건 외에는 `phone_event_id == event_id`로 개입 이벤트를 대조했습니다. `voice_turn` 6건은 대화에, `intervention` 8건과 `rest_stop_alert` 6건은 서버 경고에 분류했습니다. 세션 필드의 유무만으로 경고를 추정하지 않았습니다.

대조한 이벤트 파일 한 곳에 미완성 마지막 줄이 있어 그 줄은 건너뛰었습니다. 분류에 필요한 20개 이벤트는 모두 완전한 기록에서 확인했습니다. 이벤트 파일 해시와 분류별 ID는 provenance에 남겼습니다.

CSV 열은 날짜·run·원본 행 번호·이벤트 ID·분류·요청 종류와 E2E/VAD/trim/서버 응답 대기/디코딩/재생 구간으로 제한했습니다. 비어 있는 구간 값은 0으로 대체하지 않았습니다.

## 별도 실험과 구분

[고정 응답 30쌍 A/B](../../../Edge/drowsy/docs/11_fixed_reply_streaming_ab_report_20260730.md)의 평균 `1476.4 → 1117.5ms`는 **마지막 PCM → 첫 WAV** 지표입니다. 당시 보고서의 통제 실험 결과이며 위 244행에 포함하지 않았습니다. 이번에 해당 A/B 원시 로그를 복원하거나 실험을 다시 실행하지 않았습니다.

서버팀 구두 공유로만 남은 모델 후보 5.2초는 검증된 날짜별 그래프에 포함하지 않았습니다. 로컬 캐시 경고 약 85ms, Pico ACK 3.4ms도 일반 대화 E2E와 구분합니다.

[전체 기여 설명과 병목 분석](../../VOICE_LATENCY.md)
