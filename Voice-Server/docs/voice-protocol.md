# 음성 API 프로토콜 명세

버전: 1.1 (2026-07-28)
대상: Jetson Orin Nano(엣지) ↔ GPU 서버(Docker)

> **2026-07-31 추가** — 발화 중 20ms PCM을 계속 보내고 서버가 STT를 선행 처리하는
> 세 번째 경로 `/ws/voice-stream`이 생겼다. 상세는
> [voice-stream-protocol.md](./voice-stream-protocol.md) 참고.
> 아래 두 경로(REST `/voice`, 완성 WAV `/ws/voice`)는 **그대로 유지**되며
> 장애 시 폴백 경로로 계속 쓴다.

## 두 가지 방식 중 선택

| | **REST (`POST /voice`)** ← 권장/기본 | WebSocket (`/ws/voice`) |
|---|---|---|
| 흐름 | 요청 1번 → 응답 1번 | 연결 유지, 이벤트 스트리밍 |
| 응답 | **완성된 WAV 파일** (헤더 포함) | JSON 이벤트 + raw PCM 청크 |
| 중간 결과 | 헤더로 최종 STT/LLM 텍스트만 | STT/LLM 결과가 나오는 즉시 통보 |
| 클라이언트 구현 | `requests.post` 한 줄 수준 | 이벤트 루프 + 프레임 처리 필요 |
| 참조 구현 | `client/jetson_rest_client.py` | `client/jetson_voice_client.py` |

두 방식 모두 **같은 STT→LLM→TTS 파이프라인**을 사용하며 결과 음성은 동일하다.
Jetson 쪽 구현 단순함을 우선해 **REST를 기본 경로로 사용**한다.

---

# 1. REST API (기본 경로)

## 요청

```
POST http://<서버IP>:8000/voice
Content-Type: multipart/form-data
필드명: file
```

업로드할 파일은 **완성된 발화 WAV** (Jetson이 자체 VAD로 잘라 저장한 파일 그대로):

| 항목 | 값 |
|---|---|
| 컨테이너 | RIFF WAV (헤더 포함) |
| 코덱 | Microsoft PCM |
| 샘플 자료형 | signed 16-bit |
| 채널 | mono |
| 샘플레이트 | 16,000 Hz |
| 최대 크기 | 10MB (`ILONA_MAX_UTTERANCE_BYTES`) |

## 응답 (성공, HTTP 200)

**본문 = 완성된 WAV 파일 바이너리** (`Content-Type: audio/wav`).
그대로 파일로 저장하면 바로 재생 가능하다 — 샘플레이트를 따로 알 필요가 없다.

| 항목 | 값 |
|---|---|
| 포맷 | RIFF WAV, PCM 16bit |
| 채널 | mono |
| 샘플레이트 | 32,000 Hz |

응답 헤더:

| 헤더 | 내용 |
|---|---|
| `X-Request-Id` | 요청 추적용 UUID (서버 로그와 대조 가능) |
| `X-STT-Text` | 인식된 사용자 발화 (percent-encoded) |
| `X-LLM-Text` | AI가 생성한 답변 (percent-encoded) |
| `X-Elapsed-Sec` | 서버 처리 시간(초) |

> 한국어는 HTTP 헤더에 그대로 넣을 수 없어 **percent-encoding**되어 있다.
> 클라이언트에서 `urllib.parse.unquote()`로 복원한다.

## 응답 (실패)

실패 시 본문은 JSON이다.

| HTTP | `error` | 의미 |
|---|---|---|
| 400 | `invalid_audio` | 빈 파일 / 크기 초과 / RIFF-WAVE 아님 / 디코딩 실패 |
| 422 | `no_audio_generated` | 음성 인식 결과가 비어 응답을 만들지 못함(무음 등). `stt_text` 포함 |
| 429 | `busy` | 다른 요청 처리 중 (서버 전역 동시 추론 1건 제한) |
| 500 | `pipeline_failed` | `stage`가 `stt`/`llm`/`tts` 중 어디서 실패했는지 알려줌 |

```jsonc
{"error":"pipeline_failed","stage":"tts","message":"...","request_id":"..."}
```

## 사용 예

**curl**
```bash
curl -X POST http://<서버IP>:8000/voice \
  -F "file=@/home/orin/S2S_setting/captures/utt_20260714_060127_495709.wav" \
  -D headers.txt -o result.wav
grep -i "^X-" headers.txt      # STT/LLM 텍스트 확인 (percent-encoded)
aplay result.wav
```

**Python (Jetson에 이식할 핵심 코드는 사실상 이게 전부)**
```python
import requests
from urllib.parse import unquote

with open("utt_....wav", "rb") as f:
    resp = requests.post("http://<서버IP>:8000/voice",
                         files={"file": f}, timeout=180)

if resp.status_code == 200:
    open("result.wav", "wb").write(resp.content)      # 응답 음성
    print("STT:", unquote(resp.headers["X-STT-Text"]))
    print("LLM:", unquote(resp.headers["X-LLM-Text"]))
else:
    print("실패:", resp.json())
```

**참조 클라이언트**
```bash
python3 client/jetson_rest_client.py \
  --server-url http://<서버IP>:8000 \
  --file /home/orin/S2S_setting/captures/utt_*.wav \
  --output result.wav --check-ready
```

## 동시 요청

서버 전역으로 **동시 추론 1건**만 허용한다 (STT+LLM+TTS가 8GB VRAM을 거의 다 쓰기 때문).
처리 중 다른 요청이 오면 **HTTP 429**로 즉시 거부되고, 진행 중이던 요청은 그대로 완료된다.
Jetson은 429를 받으면 잠시 후 재시도하면 된다.

---

# 2. WebSocket API (선택)

## 개요

하나의 WebSocket 연결에서 **발화 전송과 결과 수신이 모두** 이루어진다.
클라이언트는 완성된 발화 WAV 파일을 바이너리로 보내고, 서버는 진행 상황을
**텍스트 JSON 이벤트**로, 합성 음성을 **바이너리 프레임**으로 돌려준다.

> ⚠️ 송신 클라이언트와 수신 클라이언트를 **별도 연결로 분리하면 안 된다.**
> 서버는 연결 1개당 세션 1개를 만들고 응답을 **보낸 그 연결로만** 돌려주므로,
> 연결을 나누면 응답을 영원히 받지 못한다. 반드시 같은 연결에서 송수신할 것.

```
엔드포인트: ws://<서버IP>:8000/ws/voice
```

## 입력 (클라이언트 → 서버)

**바이너리 메시지 1개 = 완성된 발화 WAV 파일 1개**

| 항목 | 값 |
|---|---|
| 컨테이너 | RIFF WAV |
| 코덱 | Microsoft PCM |
| 샘플 자료형 | signed PCM 16-bit |
| 채널 | mono |
| 샘플 레이트 | 16,000 Hz |

Jetson에서 확인된 실제 형식과 동일:
```
RIFF (little-endian) data, WAVE audio, Microsoft PCM, 16 bit, mono 16000 Hz
```

**서버 측 검증** (MIME 타입 문자열은 신뢰하지 않고 실제 바이트를 파싱):
- 빈 파일(0 bytes) → `error`/`protocol`
- `ILONA_MAX_UTTERANCE_BYTES`(기본 10MB) 초과 → `error`/`protocol`
- RIFF/WAVE 헤더가 아님(예: raw PCM 스트림) → `error`/`protocol`
- 디코딩 실패 / 샘플 0개 → `error`/`protocol`

샘플 레이트가 16kHz가 아니거나 스테레오여도 서버가 mono 16kHz로 변환한다.
다만 **엣지에서 이미 16kHz mono로 보내는 것이 권장**(불필요한 변환 비용 제거).

텍스트 메시지는 현재 사용하지 않는다(보내면 `error`/`protocol`, 연결은 유지).

## 출력 (서버 → 클라이언트)

### 이벤트 순서 (정상 흐름)

```
{"type":"accepted",   "request_id":"...", "bytes":134444, "duration_sec":4.2}
{"type":"stt_result", "request_id":"...", "text":"안녕하세요. 오늘도 안전하게 운전해요."}
{"type":"llm_result", "request_id":"...", "text":"네, 그럴게요!"}
{"type":"tts_start",  "request_id":"...", "sample_rate":32000, "channels":1, "sample_format":"s16le"}
<바이너리 PCM 청크>            ← 여러 개, 순차 전송
<바이너리 PCM 청크>
{"type":"tts_end",    "request_id":"...", "total_bytes":101120}
```

- `llm_result`는 문장 단위로 **여러 번** 올 수 있다(현재 설정은 턴당 1문장).
- 바이너리 청크는 `tts_start`와 `tts_end` **사이에만** 온다.
- `tts_end.total_bytes` = 그 요청에서 보낸 바이너리 총 바이트 수(검증용).

### 오디오 포맷 (tts_start가 알려주는 값)

| 항목 | 값 |
|---|---|
| 인코딩 | raw PCM (헤더 없음) |
| 샘플 자료형 | signed int16 little-endian (`s16le`) |
| 채널 | mono (1) |
| 샘플 레이트 | 32,000 Hz |

> 입력(16kHz)과 출력(32kHz) 샘플 레이트가 **다르다.** 재생 시 반드시
> `tts_start`가 알려준 값을 사용할 것.

### 오류 이벤트

```
{"type":"error", "request_id":"...", "stage":"protocol|stt|llm|tts|internal", "message":"..."}
```

| stage | 의미 |
|---|---|
| `protocol` | 입력 형식/크기 문제. 클라이언트가 보낸 데이터가 잘못됨 |
| `stt` | 음성 인식 실패 |
| `llm` | 응답 생성 실패 |
| `tts` | 음성 합성 실패 |
| `internal` | 그 외 서버 내부 오류 |

**오류가 나도 서버는 연결을 끊지 않는다.** 클라이언트는 같은 연결에서 다음 발화를
계속 보낼 수 있다. 연결이 실제로 끊기는 경우는 네트워크 단절이나 서버 종료 등
치명적 상황뿐이며, 이때는 클라이언트가 지수 백오프로 재연결한다.

### busy 이벤트 (동시 요청 제한)

```
{"type":"busy", "request_id":"...", "message":"이전 발화를 아직 처리 중입니다..."}
```

**MVP 정책: 한 연결에서 동시에 처리하는 요청은 1건.** 처리 중에 새 발화가 도착하면
그 요청은 `busy`로 거부되고 **진행 중이던 요청은 그대로 계속된다.**

> **barge-in(진행 중 응답을 끊고 새 발화를 우선 처리)은 MVP에서 비활성화했다.**
> 이유: TTS가 별도 프로세스(GPT-SoVITS api_v2.py)의 HTTP 스트리밍이라 취소 완료
> 시점을 보장할 수 없어, `tts_start`/`tts_end` 이벤트 순서가 섞일 위험이 있다.
> 취소 완료 확인을 구현한 뒤 되살릴 예정이며, 관련 코드는
> `server/websocket_handler.py`에 주석으로 보존되어 있다.

## 프레임 순서 보장

서버는 모든 송신(텍스트 이벤트 + 바이너리 청크)을 하나의 `asyncio.Lock`으로
직렬화한다. 파이프라인은 워커 스레드에서 돌지만 모든 전송은 이벤트 루프로
넘겨져 순서대로 나가므로, 위에 적힌 이벤트 순서가 깨지지 않는다.

## 클라이언트 구현 예시

`client/jetson_voice_client.py` 참고. 최소 동작:

```bash
python client/jetson_voice_client.py \
  --server-url ws://<서버IP>:8000/ws/voice \
  --file /home/orin/S2S_setting/captures/utt_20260714_060127_495709.wav \
  --output result.wav
```

## 상태 확인 REST API

| 엔드포인트 | 용도 |
|---|---|
| `GET /health` | 프로세스 생존 확인만. 즉시 200 (모델 로딩 중에도 200) |
| `GET /ready` | 세 모델 로드 + GPU + TTS 프로세스 + 프로필 파일까지 확인. 준비 안 되면 **503** |
| `GET /gpu-test` | 진단용. CUDA 인식 + 실제 텐서 연산 (`ILONA_ENABLE_GPU_TEST_API=false`로 비활성화 가능) |

Jetson은 접속 전에 `/ready`가 200인지 확인하는 것을 권장한다
(모델 로드에 60~120초가 걸리므로 그 전에는 503).
