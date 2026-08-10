# Orin 음성 스트리밍·VAD 실행 가이드

## 1. 현재 선택 가능한 음성 경로

| 프로필 | 전송 | 주소 | 용도 |
|---|---|---|---|
| `test` | 실시간 20ms PCM WebSocket | `ws://70.12.246.33:8000/ws/voice-stream` | 신규 서버, 권장 |
| `test-rest` | 완성 WAV REST | `http://70.12.246.33:8000/voice` | 신규 서버 폴백·A/B 기준 |
| `existing` | 실시간 20ms PCM WebSocket | `ws://70.12.246.24:8000/ws/voice-stream` | 기존 게이트웨이 호환 |
| `custom` | WebSocket 또는 REST | 직접 입력 | 주소 변경 시 |
| `off` | 끔 | - | 졸음 모델만 확인 |

`test`는 서버가 PCM을 받는 즉시 STT에 넣는 신규 경로다. 별도의 노트북
게이트웨이는 필요 없다. `existing`만 예전 `/voice` 서버를 감싸는 게이트웨이
호환 경로다.

## 2. 100ms/600ms 발화 종료 로직

```text
마이크 16kHz/mono/PCM16LE
→ 20ms마다 640-byte PCM 전송
→ 마지막 발화 뒤 100ms 무음: soft_endpoint
→ 서버 partial/speculative 처리, 재생 금지
→ 추가 500ms 동안 재발화 감시
→ 총 600ms 무음: hard_endpoint
→ stt_final → LM → 완성 WAV 반환 → 휴대폰 재생
```

`test` 프로필에서는 endpoint 판정용 무음을 서버 PCM에 보내지 않는다.
따라서 soft와 hard의 `commit_sequence`는 항상 마지막으로 실제 전송된 PCM
frame의 sequence와 같다.

100~600ms 사이에 음성이 20ms frame 3개, 즉 60ms 연속으로 다시 감지되면:

```text
soft_endpoint_cancelled
→ 같은 utterance_id 유지
→ generation_id/audio_version 증가
→ sequence는 끊지 않고 계속 증가
→ 보류했던 짧은 공백과 재개 음성을 새 generation으로 전송
```

100ms soft는 문장을 자르는 지점이 아니다. hard 전 재발화는 같은 발화로
이어지므로 단어 사이 공백 때문에 앞부분이 유실되지 않는다.

`LISTEN_TIMEOUT_MS=6000`은 발화 길이가 아니라 경고 후 첫 음성이 전혀 없을 때의
대기 한도다. 일단 발화가 시작되면 최대 15초까지 받고, 종료는 100/600ms
규칙으로 판단한다.

## 3. 서버 시작과 휴대폰 테스트

Orin에서 신규 실시간 서버를 선택해 실행한다.

```bash
cd /home/orin/ilona-drowsy
./stop_drowsy_phone_test.sh
./start_drowsy_phone_test.sh test --non-interactive
```

인자 없이 실행하면 다음 메뉴가 나온다.

```text
1) 기존 스트리밍  ws://70.12.246.24:8000/ws/voice-stream
2) 신규 Streaming ws://70.12.246.33:8000/ws/voice-stream
3) 신규 REST 폴백 http://70.12.246.33:8000/voice
4) 직접 입력
5) 음성 끄기
```

다른 경로 예:

```bash
# 신규 서버 REST 폴백
./start_drowsy_phone_test.sh test-rest

# 기존 .24 게이트웨이
./start_drowsy_phone_test.sh existing

# 직접 지정한 WebSocket
./start_drowsy_phone_test.sh custom \
  --voice-transport stream \
  --voice-url ws://192.168.0.10:8000/ws/voice-stream

# 직접 지정한 REST
./start_drowsy_phone_test.sh custom \
  --voice-transport rest \
  --voice-url http://192.168.0.10:8000/voice
```

휴대폰은 Orin과 같은 네트워크에서 다음 주소를 연다.

```text
http://70.12.247.84:8000/
```

브라우저 캐시가 의심되면 사이트 데이터와 캐시를 지우고 다시 연다.

## 4. 캘리브레이션과 경고 시작 조건

앱에서 시작한 뒤 순서는 다음과 같다.

1. 정면 응시 유효 시간 5초
2. 고개를 둥글게 회전하는 유효 시간 5초
3. 정면 복귀 및 안정화 2초

얼굴이 없거나 화면 중심을 벗어나면 타이머가 진행되지 않는다. 회전 폭이
`yaw 20도`, `pitch 15도`에 못 미치면 회전 단계를 다시 수행한다.
캘리브레이션 완료 전에는 졸음 level을 시스템 경고로 수락하지 않는다.

## 5. 연결 상태 확인

```bash
curl -s http://127.0.0.1:8000/api/orin/status | python3 -m json.tool
```

`test` 프로필의 정상 기준:

```text
wake_voice.profile=test
wake_voice.running=true
wake_voice.ready=true
wake_voice.transport=websocket_stream
wake_voice.server_connected=true
wake_voice.server_url=ws://70.12.246.33:8000/ws/voice-stream
wake_voice.commit_sequence_mode=last_frame
```

단순 TCP 연결만으로 `server_connected=true`가 되지 않는다. 서버가 정확히 같은
`session_id`의 `session_ready`를 보낸 뒤에만 준비 완료가 된다. 연결이 끊기면
이전 session의 PCM과 응답은 큐에서 폐기하며 새 연결에 재사용하지 않는다.

실행 선택값은 각 실행 폴더의 `voice_server_selection.txt`에 남는다.

## 6. 로그와 추적 항목

```bash
RUN_DIR="$(cat /home/orin/ilona-drowsy/logs/drowsy_phone_test/current_run.txt)"
tail -f "$RUN_DIR/intervention_events.jsonl"
tail -f "$RUN_DIR/voice_latency.jsonl"
tail -f "$RUN_DIR/conversation_turns.jsonl"
```

주요 이벤트:

```text
voice_stream_connected
session_ready
voice_recording_started
voice_soft_endpoint
stt_partial
voice_soft_endpoint_cancelled
voice_hard_endpoint
stt_final
reply_start
voice_stream_first_binary
reply_end
voice_server_response_received
voice_reply_phone_queued
phone_audio_started
phone_audio_ended
```

## 대화 응답 휴대폰 큐 정책

대화 응답 `voice_audio` 메타데이터는 다음 정책을 사용한다.

```json
{
  "kind": "voice_reply",
  "interrupt": true,
  "queue_policy": "replace_same_kind",
  "supersedes_reply_id": 41,
  "conversation_session_id": "session-id",
  "conversation_turn_index": 3
}
```

- 새로운 `voice_reply`는 아직 재생되지 않은 이전 `voice_reply`를 폐기한다.
- 이전 대화 응답이 재생 중이면 새 응답이 이를 중단하고 즉시 선점한다.
- `level1_warning` 등 경고음은 다른 `kind`이므로 대화 응답의 교체 대상이 아니다.
- Orin의 `/ws/audio` 대기열도 같은 `kind`의 미전송 응답을 최신 한 건으로
  합친다.
- 적용 여부는 `voice_reply_phone_queued.phone_interrupt=true`,
  `phone_queue_policy=replace_same_kind`와
  `phone_audio_pending_replaced` 이벤트로 확인한다.

현재 배포 프론트 식별자는
`20260731-audio-latest-wins-v1`이다. 휴대폰에서 이전 탭을 계속 열어둔
상태라면 탭을 완전히 닫고 다시 접속해야 새 번들이 적용된다.

### 빈 STT 및 휴대폰 ACK 복구

- 서버가 `turn_skipped(reason=empty_transcript)`를 반환하면 대화 턴을
  증가시키지 않고 150ms 후 같은 턴에서 LISTEN을 다시 시작한다.
- 응답 WAV 발행 후 1초 안에 휴대폰 `audio_ack`가 없으면 같은
  `event_id`의 최신 응답을 한 번 재전송한다.
- 재전송 후에도 1초 안에 ACK가 없으면 응답 대기를 해제하고 LISTEN으로
  복구한다.
- 다음 이벤트로 복구 여부를 확인한다.

```text
conversation_empty_transcript
conversation_listen_started source=empty_transcript_retry
phone_audio_delivery_retried
phone_audio_delivery_failed
conversation_listen_started source=audio_delivery_failed_retry
```

서버가 제공한 다음 값도 `voice_latency.jsonl`에 전달된다.

```text
server_hard_endpoint_to_stt_final
server_hard_endpoint_to_reply
server_last_pcm_to_reply
```

오류 의미:

```text
audio_integrity  frame 누락·중복·역순, 해당 발화 폐기
empty_transcript STT 결과 없음, 재생하지 않음
pipeline_failed  서버 파이프라인 실패, 연결 상태에 따라 재연결
```

각 이벤트에는 가능한 범위에서 `session_id`, `utterance_id`,
`generation_id`, `audio_version`, sequence, epoch/monotonic timestamp가
들어간다.

## 7. 자동화 테스트

로컬 상태 머신·프로토콜·클라이언트 회귀 테스트:

```bash
cd /home/orin/ilona-drowsy
./run_intervention_voice_replay.sh
```

신규 실제 서버 1회 스모크:

```bash
cd /home/orin/ilona-drowsy
/home/orin/edge2server/.venv/bin/python \
  smoke_test_remote_voice_stream.py \
  --url ws://70.12.246.33:8000/ws/voice-stream
```

동일 WAV를 REST와 Streaming 각각 30회 측정:

```bash
cd /home/orin/ilona-drowsy
/home/orin/edge2server/.venv/bin/python \
  benchmark_voice_server_ab.py \
  --count 30 \
  --output-dir logs/voice_ab_$(date +%Y%m%d_%H%M%S)
```

기본 실행은 `comparison-validity=uncontrolled`로 기록되며 성능 주장에 사용할
수 없다는 경고를 낸다. 서버에서 히스토리와 LLM 조건을 실제로 통제한 뒤에만
각각 `--comparison-validity transport-controlled` 또는
`full-pipeline-controlled`를 명시한다.

저장 결과:

```text
summary.json          전체 mean/p50/p95/max
turns.jsonl           60개 요청 원본 기록
paired_analysis.json  같은 회차 REST-Streaming 쌍별 비교
```

## 8-A. 고정응답 통제 재측정 결과

서버 A/B 모드에서 REST와 Streaming 모두 LLM을 생략하고 같은
`"안전운전해."` WAV를 반환하도록 통제한 뒤 각각 30회 재측정했다.

```text
문구·113,612 bytes·WAV SHA-256 일치     30/30
Streaming 우세                           30/30
마지막 PCM→첫 WAV 평균 단축              358.9ms
평균 단축률                               24.3%
p95 단축                                 445.3ms
```

이 결과는 `transport-controlled`이며 입력 Streaming 성능 근거로 사용할 수
있다. 상세 조건·순서 영향·한계:

```text
docs/11_fixed_reply_streaming_ab_report_20260730.md
logs/voice_ab_fixed_20260730_173611/
```

동적 LLM 전체 파이프라인 성능을 의미하지는 않는다. 서버가 현재 A/B 모드라면
실사용 복귀 전에 `ILONA_AB_FIXED_REPLY_ENABLED=false`로 바꾸고 재기동한다.

## 8-B. 이전 측정 결과: 성능 A/B로 사용 금지

입력 WAV는 모든 요청에서 동일한 1.8초 음성 `"하나 둘 셋"`을 사용했다.
REST와 Streaming을 번갈아 먼저 실행해 순서 편향을 줄였다.

그러나 서버 확인 결과 세션 히스토리 조건이 달랐다.

```text
REST       30회 모두 single-user 세션 히스토리에 누적
Streaming 매 요청 새 UUID session
LLM        양쪽 모두 실제 Kanana inference 수행
sampling   do_sample=true, temperature=0.4
```

따라서 아래 수치는 입력 Streaming 성능 수치가 아니라 **세션 히스토리 조건
차이가 포함된 진단 결과**로만 보존한다.

| 마지막 PCM → 첫 WAV | REST | Streaming | 통제되지 않은 관측 차이 |
|---|---:|---:|---:|
| mean | 1877.3ms | 1765.6ms | -111.7ms |
| p50 | 1911.9ms | 1706.8ms | -205.1ms |
| p95 | 1979.7ms | 2026.5ms | +46.8ms |
| max | 2002.4ms | 2279.5ms | +277.1ms |

추가 결과:

```text
Streaming 마지막 PCM → stt_final
mean 816.9ms / p50 831.8ms / p95 902.2ms / max 911.5ms

쌍별 승패
Streaming 빠름 22회 / 느림 8회

STT
30/30 정확히 일치
```

관측값의 평균 차이는 `5.95%`였지만 이를 Streaming 절감률로 해석하면 안 된다.
서버 담당자의 기존 로컬 3회 635ms 결과도 같은 통제 조건을 확인하기 전까지
잠정 결과로 취급한다.

REST도 매 요청 `model.generate()`를 실행했으며 고정 응답이나 캐시 경로가
아니다. REST 누적 히스토리가 `"안전운전해."`를 반복 생성하도록 자기강화했고,
Streaming은 매번 새 세션이어서 12종의 문장을 생성했다. 같은 문장은 SAPI가
같은 WAV를 만들기 때문에 REST WAV 크기도 같았다.

Streaming 응답은 30/30 모두 한 문장이어서 서버의 “한 문장 답변” 제한은
적용된 것으로 보인다. 다만 한 문장 안에서도 길이와 내용은 고정되지 않았다.
느린 8건은 빠른 22건보다 STT final은 평균 11ms만 늦었지만, LLM 문장은
평균 11.9자에서 20.8자로 길었고 hard→reply는 약 365ms 더 걸렸다.

현재 결과로 주장할 수 있는 것은 연동 안정성뿐이다.

```text
실시간 PCM 프로토콜 연동 성공
REST 30/30, Streaming 30/30 요청 성공
동일 입력 STT 정확도 30/30 유지
Streaming 지연 개선량은 아직 미확정
```

공정한 재측정은 두 실험으로 분리한다.

1. 입력 Streaming 효과: 양쪽 STT 뒤 LM을 생략하고 동일 고정 문장을 TTS에 전달
2. 전체 파이프라인: 매 회 양쪽 히스토리 초기화, `do_sample=false`로 동일 LLM 수행

REST에도 STT-final timestamp를 노출하면 STT 구간을 직접 비교할 수 있다.

## 9. 남은 최적화

현재 서버는 최종 TTS를 한 개의 완성 WAV로 반환한다. 그래서 Orin은 WAV를 전부
받은 뒤 휴대폰 재생을 시작한다. 다음 단계는 서버가 TTS 첫 PCM부터 chunk로
보내고 휴대폰이 chunk playback을 지원하도록 바꾸는 것이다.

권장 우선순위:

1. 서버에 고정 문장 시험 모드와 매-turn 히스토리 reset 방식 추가
2. 위 두 통제 실험을 각각 REST/Streaming 30회 재측정
3. `lm_end`, `tts_start`, `tts_end` 로그 추가
4. REST에도 `last PCM → stt_final` 측정값 추가
5. TTS PCM chunk 스트리밍과 휴대폰 선재생
6. 실제 휴대폰 마이크·스피커로 10회 이상 end-to-end 측정

상세 구현 보고서는 `docs/10_realtime_stt_orin_integration_report_20260730.md`,
원래 서버 요청 규격은 `docs/9_server_realtime_stt_handoff_20260730.md`에 있다.

## 10. 기존 .24 게이트웨이가 필요한 경우

`existing` 프로필만 다음 호환 패키지를 사용한다.

```text
/home/orin/ilona-drowsy/laptop_voice_stream_gateway_20260730.zip
```

신규 `.33` 서버의 `test`/`test-rest` 프로필에는 설치하거나 실행할 필요가 없다.
