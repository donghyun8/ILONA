# 실시간 PCM 스트리밍 프로토콜 (`/ws/voice-stream`)

버전: 1 (2026-07-31)
대상: Jetson Orin Nano(엣지) ↔ GPU 서버(Docker)

기존 [voice-protocol.md](./voice-protocol.md)의 REST `/voice`와 완성 WAV `/ws/voice`는
**그대로 유지**되며 장애 시 폴백 경로로 쓴다. 이 문서는 새로 추가된 세 번째 경로만 다룬다.

## 무엇이 달라지나

```text
기존   발화 종료 → WAV 생성·전송 → 서버 수신 → STT 시작
변경   발화 감지 → 말하는 동안 20ms PCM 전송·STT 선행 처리
       → 100ms soft endpoint
       → 추가 500ms 재발화 확인
       → 600ms hard endpoint에서 STT final → LLM → TTS
```

목적은 STT 연산을 사용자의 발화 시간과 겹쳐서, 발화가 끝난 뒤의 대기 시간을 줄이는 것이다.

> **선행 partial STT의 실제 구현 방식**
> 서버는 누적된 PCM snapshot을 일정 간격(기본 400ms)으로 **다시 인식**한다.
> faster-whisper recognizer에 20ms frame을 상태적으로 계속 feed하는 진짜 incremental
> decoding이 아니다 — CTranslate2 백엔드가 그런 API를 제공하지 않는다.
> 발표·문서에는 `실시간 PCM 전송 및 STT 선행 처리`로 표현한다.

## 엔드포인트

```text
ws://<서버IP>:8000/ws/voice-stream
```

## 메시지 순서

```text
클라이언트                              서버
  session_start            ─────▶
                           ◀─────  session_ready
  utterance_started        ─────▶
                           ◀─────  utterance_accepted
  <binary PCM frame> ×N    ─────▶
                           ◀─────  stt_partial  (여러 번)
  soft_endpoint            ─────▶
                           ◀─────  soft_endpoint_ack
  (재발화 시)
  soft_endpoint_cancelled  ─────▶
                           ◀─────  soft_endpoint_cancelled_ack
  <binary PCM frame> ×N    ─────▶
  hard_endpoint            ─────▶
                           ◀─────  stt_final
                           ◀─────  llm_result  (문장마다)
                           ◀─────  reply_start
                           ◀─────  <binary WAV>
                           ◀─────  reply_end
```

`soft_endpoint`는 **발화 종료가 아니다.** 서버는 STT를 종료하지 않고 partial 결과만
안정화해둔다. 확정은 오직 `hard_endpoint`에서만 일어난다.

## 클라이언트 → 서버

### `session_start`

```json
{"type": "session_start", "session_id": "orin-01"}
```

`session_id`는 선택이다. 주면 그 ID의 대화 히스토리를 이어서 쓰고(재연결 시 유지),
안 주면 서버가 UUID를 발급한다.

### `utterance_started`

```json
{
  "type": "utterance_started",
  "utterance_id": "utt_20260731_101530_123456",
  "generation_id": 1,
  "audio_version": 0,
  "context": {
    "schema_version": 1,
    "drowsiness_level": 2,
    "previous_drowsiness_level": 1,
    "warning_count_in_episode": 2,
    "conversation_mode": "drowsiness_followup",
    "response_goal": "recommend_rest"
  }
}
```

| 필드 | 필수 | 설명 |
|---|---|---|
| `utterance_id` | ✅ | 발화 식별자. soft/hard endpoint 동안 동일하게 유지 |
| `generation_id` | | 취소 판별용. 없으면 0 |
| `audio_version` | | 취소 판별용. 없으면 0 |
| `context` | | 공통 운전 상태 맥락. 없어도 동작한다 |

`context`는 서버가 발화 상태에 보관했다가 `pipeline.run_text_turn()`까지 전달한다.
LLM에는 자연어 운전 상태 프롬프트로 변환해 **현재 턴에만** 주입하고(대화 히스토리에
저장하지 않는다), TTS는 같은 `drowsiness_level`로 어조를 고른다.

**context 처리 규칙 — 엣지가 뭘 보내든 턴을 죽이지 않는다.**
- `schema_version`이 서버 기대값과 달라도 경고만 남기고 아는 필드만 쓴다
- 모르는 `conversation_mode` / `response_goal` 값은 원문 그대로 프롬프트에 넣는다
- 타입이 안 맞는 필드만 개별적으로 버린다

> 단계별 TTS 어조 매핑은 아직 규격 문서(`TTS_단계별_어조_캐시_구현_전달사항`)를 받지
> 못해 **기본값(기본 프로필, speed 1.0)으로 동작**한다. 배선은 완성돼 있어
> `ILONA_TTS_TONE_PROFILE_MAP` / `ILONA_TTS_TONE_SPEED_MAP` 환경변수만 채우면
> 코드 수정 없이 반영된다. `server/config.py`의 해당 주석 참고.

### 바이너리 PCM 프레임

**오디오 규격**

| 항목 | 값 |
|---|---|
| 샘플레이트 | 16,000 Hz |
| 채널 | mono |
| 샘플 자료형 | signed int16 little-endian |
| 프레임 길이 | 20ms = 320 샘플 = 640 바이트 |

**프레임 레이아웃 — ILV1 (정식 규격)**

network byte order(big-endian), `struct` 포맷 `!4s16s16sIIQQ`, **헤더 60바이트**.

| 오프셋 | 크기 | 필드 | 타입 |
|---:|---:|---|---|
| 0 | 4 | `magic` | `b"ILV1"` |
| 4 | 16 | `session_id` | UUID raw bytes |
| 20 | 16 | `utterance_id` | UUID raw bytes |
| 36 | 4 | `generation_id` | uint32 |
| 40 | 4 | `audio_version` | uint32 |
| 44 | 8 | `sequence` | uint64 |
| 52 | 8 | `captured_monotonic_ns` | uint64 (엣지 monotonic clock, epoch 아님) |
| 60 | 640 | `payload` | int16 PCM × 320 |

헤더 60바이트 + 페이로드 640바이트 = **총 700바이트**.

```python
import struct, time, uuid

ILV1 = struct.Struct("!4s16s16sIIQQ")

def make_frame(session_id: uuid.UUID, utterance_id: uuid.UUID,
               generation_id: int, audio_version: int,
               sequence: int, pcm_bytes: bytes) -> bytes:
    return ILV1.pack(
        b"ILV1", session_id.bytes, utterance_id.bytes,
        generation_id, audio_version, sequence, time.monotonic_ns(),
    ) + pcm_bytes
```

WebSocket 바이너리 메시지에는 JSON 메타데이터를 실을 수 없는데, 업무 전달 문서는
프레임별 `sequence`와 캡처 시각으로 누락·중복·역순을 검증하라고 요구한다. 20ms마다
JSON 메시지를 하나 더 보내는 건(초당 50개 추가) 낭비라 고정 길이 헤더를 붙인다.

헤더의 `session_id`/`utterance_id`/`generation_id`/`audio_version`은 **진단·로그용**이다.
서버는 이 값으로 프레임을 거부하지 않는다 — 발화 식별은 JSON `utterance_started`가 담당한다.

**`sequence`는 발화마다 0부터 시작해도 되고, 세션 내내 이어서 증가시켜도 된다.**
서버가 발화의 **첫 프레임 sequence를 기준점으로 잡기** 때문에 둘 다 정상 동작한다.
`soft_endpoint_cancelled`로 발화가 이어지는 경우에는 리셋하지 말고 계속 증가시킬 것
(같은 발화이므로).

**프레임 레이아웃 — ILPC (구버전, 하위 호환용)**

little-endian `<4sIQ`, 헤더 16바이트: `magic b"ILPC"` + `sequence uint32` +
`capture_ts_us uint64`(epoch microseconds). 엣지 규격을 받기 전에 서버가 임시로 정의한
형식이며, 새 클라이언트는 ILV1을 쓸 것. 서버는 계속 받아준다.

**헤더 없이 보내도 받아준다.** 매직이 없으면 서버가 내부 카운터로 sequence를 대체하고
연결당 한 번 경고를 남긴다. 이 경우 누락·중복·역순 검증이 불가능하다.

세 형식은 매직으로 자동 판별되며, 서버가 실제로 어떤 형식으로 읽었는지는
`stt_final.frame_format`과 서버 로그에서 확인할 수 있다.

**서버 검증**

| 상황 | 서버 동작 |
|---|---|
| `sequence == expected` | 정상 |
| `sequence > expected` | 누락으로 기록. 무음으로 채우지 않고 그대로 이어붙임 |
| `sequence < expected` | 중복/역순으로 기록하고 **그 프레임을 버림** |
| 홀수 바이트 페이로드 | `error`/`protocol` (int16 정렬 위반) |
| 빈 페이로드 | `error`/`protocol` |
| 발화 누적 > 120초 | `error`/`protocol` (엣지가 hard_endpoint를 안 보낸 경우 방어) |

프레임 크기를 640바이트로 엄격히 강제하려면 `ILONA_VOICE_STREAM_STRICT_FRAME_SIZE=true`.
기본은 완화(짝수 바이트면 통과) — 여러 프레임을 묶어 보내거나 마지막 프레임이 짧게
잘리는 경우가 실제로 흔하기 때문이다.

### `soft_endpoint` / `soft_endpoint_cancelled` / `hard_endpoint`

```json
{"type": "soft_endpoint",           "utterance_id": "...", "commit_sequence": 149}
{"type": "soft_endpoint_cancelled", "utterance_id": "..."}
{"type": "hard_endpoint",           "utterance_id": "...", "commit_sequence": 149}
```

**`generation_id` / `audio_version` (선택, 최신값 우선)** — 이 세 이벤트에 실어 보내면
서버가 **받는 즉시** 발화 상태를 그 값으로 갱신하고, 이후 나가는 모든 이벤트
(`soft_endpoint_ack`, `soft_endpoint_cancelled_ack`, `stt_partial`, `stt_final`,
`llm_result`, `reply_start`, `reply_end`)에 최신 값이 실린다.

엣지는 soft endpoint를 취소하고 재발화할 때마다 이 값을 올린다. 서버가
`utterance_started` 시점 값을 계속 들고 있으면 최종 응답에 옛 값이 실려 나가서
엣지가 정상 WAV를 stale reply로 버린다 (실측 사고: 엣지 `generation=6/version=4`,
서버 응답 `generation=2/version=0` → `voice_stream_stale_reply_discarded`).

**`commit_sequence` (선택)** — "이 sequence까지가 이번 발화"라는 표시. 서버는 그
프레임까지만 인식하고 뒤쪽은 버린다. `soft_endpoint_cancelled`가 오면 초기화되고,
다음 soft/hard endpoint가 다시 알려줘야 한다.

- 엣지가 **뒤쪽 무음을 잘라낸(trimmed) 값**을 보내는 것이 정상 동작이다.
  commit 이후에 버퍼가 남아 있다는 이유로 오류를 내지 않는다.
- 아직 도착하지 않은 sequence를 커밋해도 오류가 아니다 — 받은 만큼만 쓴다.
- 생략하면 받은 PCM 전체를 쓴다.
- `hard_endpoint` 이후에 도착한 PCM 프레임은 조용히 버린다(오류 아님).

실제로 몇 초를 인식했는지는 `stt_final`의 `audio_sec`(인식 대상)와
`received_audio_sec`(수신 전체)로 확인할 수 있다.

- `soft_endpoint` — 100ms 무음. STT는 계속 살아 있고, 서버는 partial을 한 번 더 돌려
  결과를 안정화한 뒤 새 주기 partial을 멈춘다. **확정하지 않는다.**
- `soft_endpoint_cancelled` — 재발화. 같은 `utterance_id`로 이어지며, soft 시점의
  speculative partial 결과는 폐기되고 주기 partial이 재개된다.
- `hard_endpoint` — 총 600ms 무음. 여기서만 STT final → LLM → TTS가 실행된다.
  **final은 최우선 처리된다** — 진행 중이던 speculative partial은 전부 포기되고,
  아직 GPU에 들어가지 않은 작업은 추론을 시작하지도 않는다.

### `utterance_cancelled`

```json
{"type": "utterance_cancelled", "utterance_id": "...",
 "generation_id": 4, "audio_version": 2, "reason": "higher_priority_alert"}
```

대화 종료나 상위 경고 선점으로 엣지가 발화를 버릴 때 보낸다. **정상 메시지이며
protocol error가 아니다.** 서버는 대기 중인 partial과 진행 중인 턴을 폐기하고
`utterance_cancelled_ack`(`was_active`, `reason` 포함)로 답한다. 이후 그 발화의
`stt_final` / `llm_result` / `reply_*` / 바이너리 WAV는 전송되지 않는다.
취소된 발화로 뒤늦게 도착하는 PCM도 조용히 버린다.

### speculative STT 취소 보장

`soft_endpoint_cancelled`, `utterance_cancelled`, `hard_endpoint`가 오면 그 시점의
speculative partial STT는 즉시 무효가 된다. 서버는 **끝날 때까지 기다리지 않는다.**

- 아직 GPU 추론에 들어가지 않은 작업 → 추론을 **시작하지 않고** 즉시 빠진다
  (추론 lock을 잡기 전과 잡은 직후 두 번 유효성을 확인)
- 이미 추론 중인 작업 → 멈출 수 없으므로 그대로 끝내되 **결과는 폐기**하고
  후속 LLM·TTS를 실행하지 않으며 WebSocket으로도 보내지 않는다
- 같은 발화에서 speculative STT는 **최대 1개만 in-flight** (누적되지 않음)

이 보장이 없으면 취소된 작업들이 순서대로 GPU를 점유해 hard endpoint의 final이 그
뒤에 줄을 선다. 실측으로 확인된 증상: soft 취소가 반복된 발화에서
`hard endpoint → stt_final`이 **18.39초**까지 늘어났다. 수정 후 같은 조건에서
0.82초이며, final의 `lock_wait`는 이미 돌고 있던 추론 1건분(약 0.3초)뿐이다.

## 서버 → 클라이언트

### `session_ready`

```json
{
  "type": "session_ready",
  "session_id": "orin-01",
  "protocol_version": 1,
  "sample_rate": 16000, "channels": 1, "sample_format": "s16le",
  "frame_ms": 20, "frame_samples": 320, "frame_bytes": 640,
  "frame_formats": [
    {"magic": "ILV1", "layout": "!4s16s16sIIQQ", "size": 60,
     "byte_order": "big-endian (network)", "preferred": true,
     "fields": ["magic", "session_id_uuid_16b", "utterance_id_uuid_16b",
                "generation_id_uint32", "audio_version_uint32",
                "sequence_uint64", "captured_monotonic_ns_uint64"]},
    {"magic": "ILPC", "layout": "<4sIQ", "size": 16,
     "byte_order": "little-endian", "deprecated": true,
     "fields": ["magic", "sequence_uint32_le", "capture_ts_us_uint64_le"]}
  ],
  "frame_header_optional": true,
  "commit_sequence_supported": true,
  "partial_stt": {
    "enabled": true, "interval_ms": 400, "min_audio_ms": 400,
    "mode": "accumulated_snapshot_rescore"
  },
  "reply": {
    "content_type": "audio/wav", "sample_rate": 32000,
    "channels": 1, "sample_format": "s16le"
  }
}
```

클라이언트는 이 값으로 자기 설정을 검증하면 된다 (하드코딩하지 말 것).

### 나머지 이벤트

모든 이벤트는 `session_id`, `utterance_id`, `generation_id`, `audio_version`을 포함한다.

| type | 내용 |
|---|---|
| `utterance_accepted` | `context_accepted`: context를 실제로 해석했는지 |
| `stt_partial` | `text`, `index`(몇 번째 partial), `audio_sec`, `reason`(`interval`/`soft_endpoint`) |
| `soft_endpoint_ack` | `partial_text`: soft 시점의 partial 결과 |
| `soft_endpoint_cancelled_ack` | `discarded_partial_text`: 폐기한 speculative 결과 |
| `stt_final` | `text`, `audio_sec`(인식 대상), `received_audio_sec`(수신 전체), `frames`, `commit_sequence`, `frame_format`, `partial_count` |
| `llm_result` | `text` (문장 단위, 현재 설정은 턴당 1문장) |
| `reply_start` | `content_type`, `sample_rate`, `channels`, `sample_format`, `total_bytes` |
| *(바이너리)* | 완성된 WAV 파일 1개 (32kHz mono 16bit) |
| `reply_end` | `total_bytes`, `llm_text` |
| `turn_skipped` | `reason`: `empty_transcript` / `no_audio_generated` |
| `error` | `stage`: `protocol`/`stt`/`llm`/`tts`/`internal`, `message` |

**입력 16kHz, 출력 32kHz로 샘플레이트가 다르다.** 재생 시 `reply_start`가 알려준 값을 쓸 것.

> 응답 오디오가 완성 WAV 1개인 것은 이 문서 기준이다. 첫 PCM부터 흘려보내는 엔드투엔드
> 출력 스트리밍은 별도 업무 전달 문서(`TTS_응답_엔드투엔드_스트리밍`)의 범위이며,
> 그때 `reply_start` → raw PCM chunk 반복 → `reply_end`로 바뀐다.

### 오류·취소 정책

- 규격 위반(`error`/`protocol`)이 나도 **연결은 끊지 않는다.** 같은 연결에서 계속 보낼 수 있다.
- 유효 발화가 없으면(`stt_final.text`가 빈 문자열) **LLM·TTS를 실행하지 않고** `turn_skipped`를 보낸다.
- 처리 중인 발화가 있는데 새 `utterance_started`가 오면 **이전 발화를 취소**한다.
  취소된 `generation_id`/`audio_version`의 `stt_partial`·`stt_final`·`llm_result`·
  `reply_*`는 전송되지 않는다(서버 로그에 "취소된 발화의 결과 폐기"로 남는다).

## 서버 로그

`logs/latency.log`에 아래 이벤트가 `key=value` 형태로 기록된다.
모든 줄에 `session_id`, `utterance_id`, `generation_id`, `audio_version`, `sequence`가 붙는다.

```text
first_pcm_received      첫 PCM 프레임 수신
stt_partial_first       첫 partial 결과 (from_first_pcm_ms 포함)
soft_endpoint_received  soft endpoint 수신
hard_endpoint_received  hard endpoint 수신 (frames, gap_frames, duplicate_frames 포함)
stt_final               final 확정 (from_hard_endpoint_ms, from_last_pcm_ms, partial_count 포함)
lm_started              LLM 생성 시작
lm_first_token          LLM 첫 토큰
tts_started             TTS 합성 요청
tts_first_pcm           TTS 첫 오디오 청크
reply_first_byte_sent   응답 첫 바이트 송신
reply_finished          응답 완료 (turn_ms 포함)
```

STT 인식 자체는 `STT partial` / `STT final`로 별도 기록되며 `lock_wait`(추론 lock
대기 시간), `audio`(snapshot 길이), `beam`(beam size)을 함께 남긴다.

## 설정

| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_VOICE_STREAM_PROTOCOL_VERSION` | `1` | `session_ready`가 알려주는 버전 |
| `ILONA_VOICE_STREAM_FRAME_MS` | `20` | 프레임 길이 |
| `ILONA_VOICE_STREAM_STRICT_FRAME_SIZE` | `false` | 프레임 크기 엄격 검증 |
| `ILONA_VOICE_STREAM_MAX_UTTERANCE_MS` | `120000` | 발화 상한 |
| `ILONA_STT_PARTIAL_ENABLED` | `true` | 선행 partial STT 사용 |
| `ILONA_STT_PARTIAL_INTERVAL_MS` | `400` | partial 재인식 주기 |
| `ILONA_STT_PARTIAL_MIN_AUDIO_MS` | `400` | 이 길이 미만이면 partial 생략 |
| `ILONA_STT_PARTIAL_BEAM_SIZE` | `1` | partial은 속도 우선(greedy) |
| `ILONA_STT_FINAL_BEAM_SIZE` | `5` | final은 품질 우선(beam search) |
| `ILONA_STT_WARMUP_ENABLED` | `true` | 기동 시 STT 헛돌리기 |
| `ILONA_DRIVING_CONTEXT_ENABLED` | `true` | context 수신 사용 |
| `ILONA_DRIVING_CONTEXT_SCHEMA_VERSION` | `1` | 기대 스키마 버전 |
| `ILONA_TTS_TONE_PROFILE_MAP` | `{}` | 졸음 단계 → 화자 프로필 ID |
| `ILONA_TTS_TONE_SPEED_MAP` | `{}` | 졸음 단계 → `speed_factor` |

`partial_interval`은 실측 기반 조정 대상이다. faster-whisper large-v3의 RTF는 약 0.12라
3초 snapshot 재인식이 ~0.4초 걸린다. 주기를 이보다 짧게 잡으면 추론 lock에서 계속
밀리기만 하므로, `latency.log`의 `lock_wait`를 보고 조정할 것.

## 알려진 제약

1. **진짜 incremental decoding이 아니다.** 누적 snapshot 재인식이라 발화가 길어질수록
   partial 1회 비용이 선형으로 늘어난다.
2. **hard endpoint에서 직전 partial의 lock을 기다릴 수 있다.** partial 태스크를
   취소해도 이미 threadpool로 넘어간 추론은 멈출 수 없다. 최악의 경우 partial 1회분
   (~0.4초)만큼 final이 밀린다. `latency.log`의 `STT final ... lock_wait=`로 확인 가능.
3. **TTS 연산 취소는 best-effort다.** 취소된 발화의 결과를 **전송하지 않는 것**은
   확실히 보장되지만, GPT-SoVITS가 별도 프로세스의 HTTP 스트리밍이라 서버 쪽 합성
   연산 자체는 잠시 더 돌 수 있다 (기존 `/ws/voice`의 barge-in 제약과 동일).
4. **단계별 TTS 어조 매핑이 비어 있다.** 규격 문서 수신 후 환경변수로 채워야 한다.
