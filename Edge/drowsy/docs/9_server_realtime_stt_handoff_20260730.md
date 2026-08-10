# 음성 서버 실시간 PCM → Streaming STT 연동 요청서

> 구현 상태(2026-07-30): 서버 경로
> `ws://70.12.246.33:8000/ws/voice-stream`이 반영됐고, Orin 계약 테스트,
> 실제 1회 스모크, REST/Streaming 각 30회 A/B를 완료했다. 현재 실제 실행
> 프로필은 `test`, REST 폴백은 `test-rest`다. 결과와 해석은
> `docs/10_realtime_stt_orin_integration_report_20260730.md`를 참조한다.

## 1. 요청 목적

Orin은 마이크 입력을 `16 kHz / mono / signed 16-bit little-endian PCM`으로
20ms마다 WebSocket에 전송한다.

서버는 발화가 끝난 뒤 WAV 전체를 조립해 STT를 시작하지 말고, PCM frame을
받는 즉시 같은 STT 세션에 계속 입력해야 한다.

```text
현재 호환 게이트웨이
사용자 발화 완료
→ 100ms soft endpoint
→ WAV snapshot 생성
→ 기존 POST /voice
→ STT → LM → TTS

요청하는 서버 구조
첫 음성 frame 수신
→ streaming STT session 생성
→ 20ms PCM을 수신 즉시 STT에 feed
→ partial text를 계속 갱신
→ 100ms soft endpoint에서 speculative 작업 판단
→ 600ms hard endpoint에서 STT final 및 턴 확정
```

핵심은 100ms 시점에 처음 STT를 시작하는 것이 아니라, 사용자가 말하는 동안
STT 처리를 겹쳐 수행하는 것이다.

## 2. 현재 Orin 송신 규격

### WebSocket

```text
ws://<SERVER>:8000/ws/voice-stream
```

### 세션 시작

연결 직후 다음 JSON을 전송한다.

```json
{
  "type": "session_start",
  "protocol_version": 1,
  "session_id": "32자리 UUID hex",
  "sample_rate": 16000,
  "channels": 1,
  "sample_format": "s16le",
  "frame_ms": 20,
  "timestamp": 0.0
}
```

서버 응답:

```json
{
  "type": "session_ready",
  "session_id": "동일한 session_id",
  "sample_rate": 16000,
  "frame_ms": 20
}
```

### 발화 시작

```json
{
  "type": "utterance_started",
  "session_id": "...",
  "utterance_id": "...",
  "generation_id": 1,
  "audio_version": 0
}
```

이 이벤트를 받으면 서버는 해당 `utterance_id`의 streaming STT recognizer를
생성한다. 이후 binary PCM frame은 도착 즉시 recognizer에 입력한다.

### Binary PCM frame

각 WebSocket binary message는 60-byte header와 20ms PCM으로 구성된다.

```text
network byte order(big-endian) header: !4s16s16sIIQQ

4 bytes   magic = "ILV1"
16 bytes  session UUID
16 bytes  utterance UUID
4 bytes   generation_id
4 bytes   audio_version
8 bytes   sequence
8 bytes   captured_monotonic_ns
640 bytes PCM: 320 samples × 2 bytes, s16le
```

`sequence`는 발화별로 0부터 증가한다. 서버는 누락·중복·역순 frame을 검사하고
누락이 있으면 `audio_integrity` 오류를 기록해야 한다.

## 3. Endpoint 의미

### Soft endpoint: 100ms

```json
{
  "type": "soft_endpoint",
  "session_id": "...",
  "utterance_id": "...",
  "generation_id": 1,
  "audio_version": 0,
  "commit_sequence": 100,
  "actual_silence_ms": 100
}
```

soft endpoint는 발화 종료가 아니다.

- STT recognizer를 종료하거나 초기화하지 않는다.
- PCM buffer를 버리지 않는다.
- partial transcript의 안정도를 확인할 수 있다.
- 취소 가능한 speculative LM 작업을 시작할 수 있다.
- 사용자 응답 음성을 이 시점에 재생하면 안 된다.

현재처럼 취소할 수 없는 전체 `/voice` 요청을 soft endpoint마다 호출하면
문장 중 100~600ms 쉼마다 폐기될 GPU 작업이 생성된다. 서버가 직렬 처리하거나
GPU 경합이 있으면 오히려 최종 응답이 수초 이상 느려질 수 있다.

따라서 soft endpoint에서는 다음 중 하나만 사용한다.

1. 이미 진행 중인 streaming STT partial 결과 활용
2. 실제 취소가 가능한 LM speculative job
3. 저비용 endpoint classifier

신규 서버 계약에 맞춰 Orin은 마지막 발화 이후의 endpoint 판정용 무음을
로컬에 보류하며 서버로 전송하지 않는다. 따라서 `commit_sequence`는 soft와
hard 모두 마지막으로 실제 전송한 PCM frame의 sequence와 같다.

### 600ms 이전 발화 재개

Orin은 20ms frame 3개, 즉 60ms의 연속 음성을 확인한 뒤 다음 이벤트를 보낸다.

```json
{
  "type": "soft_endpoint_cancelled",
  "session_id": "...",
  "utterance_id": "기존과 동일",
  "generation_id": 2,
  "audio_version": 1,
  "cancelled_generation_id": 1,
  "cancelled_audio_version": 0,
  "reason": "speech_resumed"
}
```

- 같은 `utterance_id`와 같은 STT 세션을 계속 사용한다.
- speculative LM/TTS 작업만 취소한다.
- 실제 작업 취소가 불가능하면 결과를 절대 재생하지 않고 폐기한다.
- 이후 응답에는 최신 `generation_id`와 `audio_version`만 사용한다.

### Hard endpoint: 총 600ms

```json
{
  "type": "hard_endpoint",
  "session_id": "...",
  "utterance_id": "...",
  "generation_id": 2,
  "audio_version": 1,
  "commit_sequence": 150,
  "actual_silence_ms": 600
}
```

hard endpoint에서만 다음 처리를 확정한다.

1. `commit_sequence`까지의 PCM 수신 여부 확인
2. streaming STT flush/finalize
3. final transcript 확정
4. 최신 generation인지 확인
5. LM 요청 확정
6. TTS 생성 및 응답

## 4. 서버 상태 구조

서버는 최소한 다음 키로 작업을 격리해야 한다.

```text
session_id
└── utterance_id
    ├── generation_id
    ├── audio_version
    ├── last_sequence
    ├── streaming_stt_session
    ├── partial_transcript
    ├── speculative_lm_task
    └── committed
```

클라이언트 연결이 끊기면 해당 연결의 미완료 STT·LM·TTS 작업을 취소하고,
이전 연결에서 받은 PCM을 새 연결에 재사용하지 않는다.

## 5. 서버 → Orin 이벤트

권장 이벤트:

```json
{
  "type": "stt_partial",
  "session_id": "...",
  "utterance_id": "...",
  "generation_id": 1,
  "audio_version": 0,
  "text": "지금 조금",
  "is_stable": false,
  "processed_sequence": 80
}
```

```json
{
  "type": "stt_final",
  "session_id": "...",
  "utterance_id": "...",
  "generation_id": 2,
  "audio_version": 1,
  "text": "지금 조금 졸린 것 같아"
}
```

현재 Orin은 호환성을 위해 다음 응답도 처리한다.

```text
reply_start JSON
→ binary WAV bytes
→ reply_end JSON
```

1차 서버 변경에서는 입력 STT만 streaming으로 바꾸고 최종 응답은 기존 WAV
방식을 유지해도 된다. TTS 첫 PCM을 즉시 재생하려면 2차로 Orin·휴대폰도
chunk playback을 지원하도록 함께 변경해야 한다.

## 6. 필수 로그

모든 시간은 epoch와 monotonic을 함께 남기는 것을 권장한다.

```text
ws_connected
first_pcm_received
first_pcm_fed_to_stt
stt_partial_first
soft_endpoint_received
speculative_lm_started
speculative_lm_cancelled
hard_endpoint_received
stt_final
lm_started
lm_first_token
lm_finished
tts_started
tts_first_pcm
reply_first_byte_sent
reply_finished
```

각 이벤트에는 다음 값을 포함한다.

```text
session_id
utterance_id
generation_id
audio_version
sequence 또는 processed_sequence
```

서버의 `Server-Timing` 또는 동일한 JSON timing 정보가 있어야 Orin 처리,
네트워크, STT, LM, TTS 중 병목을 분리할 수 있다.

## 7. 기대 효과와 한계

기존 Orin 실측:

```text
발화 종료 감지 평균               473ms
단발 서버 요청→첫 응답 평균       3.89s
단발 마지막 음성→휴대폰 재생      4.53s
연속 대화 마지막 음성→재생       10.23s
```

현재 호환 게이트웨이처럼 100ms에서 완성 WAV 요청을 시작하는 것만으로는
약 0.35~0.4초 감소가 예상된다.

서버가 PCM 수신 즉시 streaming STT를 실행하면 STT 연산을 사용자의 발화 시간과
겹칠 수 있다. 예를 들어 사용자가 2~4초 말하는 동안 해당 구간의 STT 처리를
미리 진행할 수 있다. 다만 실제 감소량은 STT가 전체 서버 처리에서 차지하는
시간을 서버 로그로 측정하기 전에는 확정할 수 없다.

서버 처리 3.9~9.6초의 대부분이 LM/TTS라면 입력 streaming만으로는 큰 폭의
개선이 어렵고, LM 첫 토큰 및 TTS 첫 PCM streaming도 추가해야 한다.

## 8. 서버 합격 테스트

1. 20ms PCM 500개를 보냈을 때 sequence 누락 없이 STT에 feed되는지
2. 100ms 무음 후 300ms 안에 발화가 재개됐을 때 같은 utterance로 이어지는지
3. 취소된 generation의 LM/TTS 결과가 Orin에 전달되지 않는지
4. 600ms hard endpoint 전에는 최종 응답이 재생되지 않는지
5. 연결 중단 후 이전 PCM이나 응답이 재연결 세션에 재생되지 않는지
6. 문장 중 soft endpoint가 여러 번 발생해도 GPU 작업이 누적되지 않는지
7. `PCM 수신 → STT feed` p95가 50ms 이하인지
8. 기존 `/voice` 대비 `마지막 음성 → stt_final` 및
   `마지막 음성 → 첫 재생`이 실제로 감소하는지

테스트는 동일한 WAV 재생 입력을 사용해 REST `/voice`와 streaming 경로를
각각 최소 30회 실행하고 mean, p50, p95, 최대값으로 비교한다.

## 9. 반영된 신규 서버와 실행 프로필

신규 서버에는 실시간 Streaming과 완성 WAV REST 폴백이 모두 반영됐다.

```text
Streaming:    ws://70.12.246.33:8000/ws/voice-stream
Orin profile: test

REST fallback: http://70.12.246.33:8000/voice
Orin profile:  test-rest
```

실행:

```bash
cd /home/orin/ilona-drowsy
./stop_drowsy_phone_test.sh
./start_drowsy_phone_test.sh test --non-interactive
```

REST 폴백은 다음 주소다.

```text
http://70.12.246.33:8000/voice
```

`test-rest`를 선택하면 Orin은 `capture.py`를 사용하고 600ms로 설정된 hard
endpoint(32ms VAD frame 기준 실제 약 608ms) 이후 WAV 전체를 한 번에
POST한다.

`test`는 `capture_stream.py`를 사용한다. `session_ready`를 받기 전에는 발화를
보내지 않으며, sequence 누락이 생긴 발화와 연결이 끊긴 session 데이터는
재사용하지 않는다.

관련 구현:

```text
/home/orin/edge2server/voice_stream_protocol.py
/home/orin/edge2server/voice_stream_client.py
/home/orin/edge2server/capture_stream.py
/home/orin/ilona-drowsy/voice_stream_gateway.py
```

마지막 파일은 기존 `.24` 서버용 호환 게이트웨이다. 신규 `.33` 서버의
Streaming 경로에는 필요하지 않다.
