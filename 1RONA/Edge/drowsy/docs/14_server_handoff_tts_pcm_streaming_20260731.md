# 서버 전달용 — `/ws/voice-stream` TTS PCM 출력 스트리밍

아래 내용을 서버 담당자에게 그대로 전달한다.

---

Orin의 Edge·휴대폰 PCM 스트리밍 수신 경로가 준비됐습니다. 서버는
`voice_stream_handler.py`의 **응답 송신부와 capability 협상만** 수정해 주세요.
입력 PCM, VAD, STT, LLM, 프롬프트, GPT-SoVITS 프로필은 변경하지 마세요.

## 1. 하위 호환 capability 협상

Orin의 `session_start`에 다음 값이 추가됩니다.

```json
{
  "type": "session_start",
  "reply_audio_modes": ["pcm_stream", "wav_complete"]
}
```

서버는 지원 가능한 첫 교집합 하나를 선택하여 `session_ready`에 반드시
반환해 주세요.

```json
{
  "type": "session_ready",
  "selected_reply_audio_mode": "pcm_stream"
}
```

규칙:

- 클라이언트가 `reply_audio_modes`를 보내지 않으면 `wav_complete`
- 서버 PCM 기능 플래그가 꺼져 있으면 `wav_complete`
- `pcm_stream`은 클라이언트가 광고했고 서버 플래그도 켜졌을 때만 선택
- 선택값을 보낸 뒤 한 세션 안에서 모드를 바꾸지 않음
- 기존 완성 RIFF WAV 응답은 그대로 유지

## 2. `pcm_stream` 선택 시 서버 응답

```json
{
  "type": "reply_start",
  "session_id": "...",
  "utterance_id": "...",
  "generation_id": 6,
  "audio_version": 4,
  "content_type": "audio/pcm",
  "sample_rate": 32000,
  "channels": 1,
  "sample_format": "s16le"
}
```

이후 GPT-SoVITS `on_audio_chunk()`에서 받은 raw signed PCM16LE를
WebSocket binary 메시지로 즉시 반복 전송합니다. WAV 헤더를 붙이거나
전체 청크를 합치지 마세요.

합성이 끝나면:

```json
{
  "type": "reply_end",
  "session_id": "...",
  "utterance_id": "...",
  "generation_id": 6,
  "audio_version": 4,
  "total_bytes": 123456,
  "total_chunks": 12,
  "timing_ms": {
    "tts_start_to_first_pcm": 1600.0,
    "tts_first_pcm_to_end": 330.0,
    "hard_endpoint_to_reply_start": 3000.0
  }
}
```

`total_bytes`는 binary payload 합계이며 `total_chunks`는 WebSocket binary
메시지 개수입니다.

## 3. 송신 구조

현재 구조가 아래와 같다면 제거해 주세요.

```python
chunks = []
on_audio_chunk = chunks.append
wav_bytes = pcm_chunks_to_wav(chunks)
await websocket.send_bytes(wav_bytes)
```

TTS producer가 WebSocket I/O에 막히지 않게 **응답당 bounded asyncio
queue + 단일 sender task**로 구성해 주세요.

```text
TTS producer thread
  → thread-safe enqueue(raw PCM)
  → bounded queue
  → WebSocket sender task
  → send_bytes(chunk)
```

- producer thread에서 `await websocket.send_bytes()` 직접 호출 금지
- queue 무제한 적재 금지
- queue full이면 해당 턴을 취소하고 `pipeline_failed` 전송
- binary 순서는 GPT-SoVITS callback 순서와 동일해야 함
- `reply_start` 송신 완료 후 첫 binary 송신
- 마지막 binary 송신 완료 후 `reply_end` 송신

## 4. generation/version과 취소

기존에 요청한 최신 generation/version 규칙을 PCM 청크에도 그대로
적용해 주세요.

- `soft_endpoint_cancelled`의 최신 `generation_id/audio_version` 사용
- `reply_start`부터 `reply_end`까지 동일한 최신 값
- 취소된 generation의 TTS 청크는 송신하지 않음
- `utterance_cancelled` 또는 상위 요청 취소 시 sender queue를 즉시 비움
- 이미 생성 중인 TTS를 멈출 수 없으면 결과만 폐기
- 취소 후 이전 청크가 WebSocket에 추가로 송신되지 않게 sender가 매 청크
  직전 최신 generation/version을 검사

## 5. 변경하지 않을 범위

- ILV1/ILPC 입력 프레임 파싱
- `commit_sequence`
- soft 100ms / hard 600ms 처리
- speculative STT coalescing 및 hard endpoint 우선 처리
- Faster-Whisper, Kanana, GPT-SoVITS 모델과 설정
- 프롬프트, 한 문장 제한, 화자 프로필
- STT/LLM 응답 생성 로직
- 기존 `wav_complete` 응답

## 6. 필수 로그

같은 trace/session/utterance/generation/version으로 기록해 주세요.

```text
reply_audio_mode_selected
tts_request_started
tts_first_pcm_generated
reply_start_sent
reply_first_chunk_sent
reply_chunk_sent(sequence, bytes, queue_depth)
tts_finished
reply_end_sent(total_chunks, total_bytes)
reply_stream_cancelled(reason)
reply_stream_queue_overflow
```

핵심 시간:

- LLM 첫 문장 → TTS 요청
- TTS 요청 → 첫 PCM 생성
- 첫 PCM 생성 → `reply_start` 송신
- 첫 PCM 생성 → 첫 binary 송신
- 첫 binary → 마지막 binary

## 7. 서버 완료 조건

1. `wav_complete` 클라이언트 회귀 테스트 통과
2. PCM 광고가 없는 클라이언트에는 기존 완성 WAV 반환
3. PCM 모드에서 전체 TTS 완료 전에 첫 binary 수신
4. PCM binary 합계와 `reply_end.total_bytes` 일치
5. chunk 순서·누락 없음
6. 최신 generation/version이 모든 응답 이벤트에 일치
7. 취소 직후 이전 generation 청크가 더 이상 송신되지 않음
8. queue full 및 연결 종료 시 task/메모리 누수 없음

서버 반영 후 아래 두 정보만 회신해 주세요.

```text
1. 배포된 서버의 session_ready 실제 JSON
2. 한 턴의 reply_start → 첫 binary → reply_end 로그
```

서버 확인 뒤 Orin에서 `ILONA_PCM_REPLY_ENABLED=1`로 켜고 휴대폰 실측을
진행하겠습니다. 서버가 먼저 배포돼도 capability 협상 때문에 기존 Orin
클라이언트는 완성 WAV를 계속 사용해야 합니다.

---
