# 음성 응답을 기다리는 10.23초를 줄인 과정

**초기 연속 대화 10.23초 → 최종 대화 기록 2.25초, 평균 지연 78.0% 감소.**

졸음 운전자에게 말을 건 뒤 응답이 늦으면 대화를 이어 가기 어렵습니다. 처음에는 마이크부터 STT·LLM·TTS, 스피커까지 연결하는 E2E 통합에 집중했습니다. 실제 연속 대화를 붙여 보니 기능은 동작했지만 응답을 기다리는 시간이 길었습니다. 이후에는 발화 종료 판정부터 첫 음성이 나오는 순간까지 경로를 나누어 계측하고, 입력·추론·전송·재생이 겹쳐 진행되도록 바꿨습니다.

## 내 주요 기여

음성 E2E 통합과 지연 계측을 중심으로 STT·LLM·TTS 연동 개선에 참여했습니다. Edge의 VAD·PCM 전송·응답 수신·재생 경로를 다루고, 서버 담당자와 스트리밍 규약·취소 처리·비교 실험 조건을 조율했습니다. 아래 결과는 이 통합 작업과 팀의 서버 개선이 함께 반영된 기록입니다.

- **측정 기준 정리:** 마지막 유성 프레임부터 첫 재생 시작 ACK까지 추적하고, VAD 대기·서버 응답·수신·디코딩·재생 구간을 분리했습니다.
- **발화 종료와 STT 입력 개선:** 짧은 침묵을 턴 종료로 오인하지 않으면서, 사용자가 말하는 동안 PCM을 보내 STT 작업을 겹치도록 연동했습니다.
- **LLM·TTS 응답 연동:** 응답 이력과 문장 길이가 비교를 왜곡하는 문제를 찾아 통제 실험을 구성하고, 취소된 응답이 뒤늦게 재생되지 않도록 세대 식별자를 적용하는 계약을 정리했습니다.
- **출력 스트리밍과 실제 재생 확인:** 완성 WAV 대기 대신 PCM을 전달하고, HTTPS·AudioWorklet과 Pico 출력까지 이어지는 재생 지연을 점검했습니다.
- **상황별 응답 경로 분리:** 정형 경고는 템플릿·캐시를 사용하고, 자유 대화는 생성 경로로 유지했습니다. 연결 유지·복구와 장치 ACK 문제도 함께 다뤘습니다.

## 음성 응답 지연

사용자의 발화가 끝난 뒤 첫 음성 응답이 재생되기까지의 지연을 측정했습니다. 마지막 유성 프레임과 재생 시작 ACK를 기준으로 VAD·서버 응답·디코딩·재생 구간을 추적했습니다.

![대화 E2E와 휴대폰 재생 지연 개선](media/voice-latency.svg)

| 날짜 | 대화 표본 수 | 평균 E2E | 당시 주요 작업 |
| --- | ---: | ---: | --- |
| 07-29 | 3 | 10.228초 | REST 기반 E2E 통합 baseline, 구간 계측 |
| 07-31 | 144 | 3.431초 | 입력 STT와 출력 TTS 스트리밍 연동 |
| 08-03 | 58 | 2.828초 | HTTPS·AudioWorklet 재생 경로 확인 |
| 08-05 | 18 | 2.250초 | 대화·경고 분리와 캐시 경로를 포함한 후속 운영 기록 |

[구간별 계측 데이터](evidence/voice-latency/README.md)

## 1. 기능 통합 이후, 기다리는 구간부터 분해

초기 경로는 `발화 완료 → VAD 종료 → REST 요청 → STT → LLM → TTS → 완성 WAV → 휴대폰 재생`이었습니다. 연속 대화 baseline은 **8.302 / 11.174 / 11.208초**, 평균 **10.228초**였습니다.

당시 계측에서 VAD 종료 대기는 약 456.5ms, HTTP 요청부터 서버 첫 응답까지는 약 9.56초였습니다. VAD만 조정해서 전체 문제가 해결될 상황은 아니었습니다. 먼저 발화 종료 이후의 대기를 빠짐없이 포함하도록 기준을 정리하고, 서버와 재생 양쪽의 병목을 분리했습니다.

초기에는 `END_SILENCE_MS=450`, trim padding 96ms를 사용하고, 발화 전 대기와 최대 발화 길이를 별도로 관리했습니다.

근거: [초기 E2E·VAD 계측 보고서](../Edge/drowsy/docs/5_voice_conversation_test_report_20260729.md), [계측 코드](../Edge/drowsy/src/orin/voice_latency.py)

## 2. VAD를 줄이는 동시에, 말하는 동안 STT를 진행

입력을 **16kHz·mono·PCM16, 20ms 프레임**으로 전송하도록 연동했습니다. 잠깐 멈출 때마다 완성 WAV를 POST하는 구조라면, STT를 겹쳐 실행하는 이점을 얻기 어렵고 취소되지 않는 요청이 GPU에 쌓일 수 있었습니다.

이를 위해 종료 판정을 두 단계로 나눴습니다.

- **100ms soft endpoint:** 잠정적인 처리 시작·취소 판단에 사용합니다.
- **600ms hard endpoint:** 발화 종료와 턴을 최종 확정합니다.
- 음성이 3프레임, 약 60ms 이어지면 잠정 처리를 취소하되 STT 세션과 PCM 누적은 유지합니다. `generation_id`·`audio_version`으로 이전 응답을 구분해 취소된 음성이 재생되지 않도록 합니다.

100ms는 전체 발화 종료를 확정하는 값이 아닙니다. 빠른 반응과 문장 중간 멈춤의 안정성을 함께 다루기 위한 구조입니다.

근거: [실시간 STT 연동 계약](../Edge/drowsy/docs/9_server_realtime_stt_handoff_20260730.md), [통합 결과](../Edge/drowsy/docs/10_realtime_stt_orin_integration_report_20260730.md), [PCM 입력 코드](../Edge/edge2server/capture_stream.py)

## 3. LLM 대화 이력·응답 길이를 통제한 A/B

첫 비교에는 REST 쪽 대화 이력 누적과 스트리밍 쪽 신규 세션 생성이 섞여 있었습니다. 응답 길이까지 달라지면 전송 방식의 차이를 설명할 수 없습니다. 서버 담당자와 고정 응답 실험을 구성해 **STT 결과·응답 문구·WAV 바이트와 SHA가 같은 30쌍**을 비교했습니다.

| 마지막 PCM → 첫 WAV | REST | 스트리밍 |
| --- | ---: | ---: |
| 평균 | 1476.4ms | 1117.5ms |
| p95 | 1672.3ms | 1227.0ms |

평균 **358.9ms, 24.3% 감소**, 30쌍 모두 스트리밍이 빨랐습니다. 서버 구간 차이 361.4ms와도 가까워 STT를 발화 중에 겹쳐 처리하는 효과를 뒷받침했습니다. 이 지표는 앞의 전체 E2E와 측정 시작·종료가 다릅니다.

근거: [고정 응답 A/B 원본 보고서](../Edge/drowsy/docs/11_fixed_reply_streaming_ab_report_20260730.md)

## 4. TTS도 완성 WAV를 기다리지 않고 재생으로 연결

입력만 스트리밍으로 바꾸고 TTS WAV 전체를 기다리면 출력 대기는 남습니다. 서버의 GPT-SoVITS 콜백을 `reply_start → binary PCM → reply_end`로 연결하고, Edge가 PCM을 즉시 전달하는 경로를 맞췄습니다. 휴대폰은 AudioWorklet의 초기 버퍼를 확보한 뒤 뒤따르는 음성과 함께 재생합니다.

여기서 HTTP의 비보안 컨텍스트 때문에 AudioWorklet이 동작하지 않고 `buffered_pcm_fallback`으로 내려가는 문제를 확인했습니다. 겉으로 스트리밍처럼 보여도 `reply_end`를 기다린 뒤 재생하면 이점이 사라집니다. TLS 프록시로 HTTPS 환경을 구성하고 실제 재생 모드를 확인했습니다.

이 과정에서 **휴대폰 수신 → 재생 시작** 구간의 평균 지연은 07-31 **389.5ms**에서 08-03 **11.6ms**로 줄었습니다.

근거: [PCM 출력 구현](../Edge/drowsy/docs/13_tts_e2e_pcm_streaming_orin_implementation_20260731.md), [서버 연동 계약](../Edge/drowsy/docs/14_server_handoff_tts_pcm_streaming_20260731.md), [HTTPS·PWA 점검](../Edge/drowsy/docs/21_https_pwa_phone_guide_20260803.md), [TLS 프록시](../Edge/drowsy/scripts/https_tls_proxy.py), [재생 프런트엔드](../Edge/drowsy/frontend_pcm/)

## 5. 경고와 자유 대화는 응답 경로를 구분

정해진 경고 문구는 템플릿과 캐시를 활용하고, 사용자의 발화에 답하는 자유 대화는 STT·LLM·TTS 생성 경로를 유지했습니다. 08-05 기준 **자유 대화는 평균 2.25초, 서버 경고는 평균 1.27초**였습니다.

첫 경고 `INITIAL_ALERT`는 서버 추론을 기다리지 않고 로컬 캐시를 사용하며, 약 **85ms**의 응답 지연이 기록되었습니다.

자유 대화에서는 서버의 TTS 첫 바이트 생성에 약 **950~1084ms**가 소요되어 주요 병목으로 남았습니다.

근거: [동적 개입·캐시 연동](../Edge/drowsy/docs/23_server_handoff_dynamic_intervention_20260804.md), [최적화 분석](../Edge/drowsy/docs/27_voice_latency_optimization_story_20260806.md), [대화 품질·연결 안정화](../Edge/drowsy/docs/33_conversation_quality_and_connection_stability_20260807.md)

## 6. 인형 스피커까지 옮기며 ACK·연결 문제 점검

출력을 휴대폰에서 `Orin → Pico → I2S 스피커`로 옮길 때는 추론 속도와 별개인 장치 문제가 있었습니다. 예를 들어 8바이트 ACK를 `serial.read(64)`로 읽으면서 약 1초 timeout을 기다리던 문제를 추적했습니다. 오디오 길이 잘림, 청크·정지·리샘플링과 제어 바이트 충돌도 점검했습니다.

Pico의 `PLAY_START → STARTED ACK` 구간은 **3.4ms**였습니다. 음원을 전송하는 동안 재생을 시작하도록 구성하고, 서버 연결 유지와 재연결 경로도 함께 보강했습니다.

근거: [Pico 오디오 이전·문제 분석](../Edge/drowsy/docs/28_pico_doll_speaker_audio_migration_20260806.md), [Pico 오디오 코드](../Edge/drowsy/src/orin/pico_audio.py), [연결 안정화](../Edge/drowsy/docs/33_conversation_quality_and_connection_stability_20260807.md)
