# ILONA Orin 음성 대화 구현 및 지연 테스트 보고서

- 작성일: 2026-07-29
- Orin 주소: `70.12.247.84:8000`
- 원격 음성 서버: `70.12.246.24:8000/voice`
- 웹캠/마이크: Logitech Brio 100, USB Audio, 16 kHz mono

## 1. 구현 목적

Jetson Orin에서 웹캠 마이크로 사용자의 발화를 수집하고, 발화 종료를 자동으로
판단하여 원격 STT·LLM·TTS 서버로 전송한 뒤, 완성된 WAV 응답을 같은 네트워크의
휴대폰 또는 노트북 브라우저에서 재생한다.

단발성 Level 1 테스트뿐 아니라 다음 순서가 반복되는 연속 턴 대화 모드를 추가했다.

```text
사용자 발화
→ VAD 발화 종료 감지
→ 원격 /voice 서버 처리
→ 브라우저 WAV 재생
→ 재생 종료 ACK
→ 다음 사용자 발화 자동 대기
```

## 2. 주요 구현 내용

### 2.1 마이크 자동 선택

- 실행할 때마다 현재 PortAudio 입력 장치를 다시 조회한다.
- `Brio 100 → Brio → Webcam → USB Audio → USB → 시스템 기본 → 기타 입력`
  순서로 후보를 선택한다.
- 16 kHz, mono, int16 입력 지원 여부를 검사한 후 사용한다.
- USB 재연결로 장치 인덱스가 바뀌어도 고정 인덱스에 의존하지 않는다.
- `INPUT_DEVICE`가 명시되면 해당 값이 우선한다.

### 2.2 발화 종료와 무음 제거

- `LISTEN_TIMEOUT_MS=6000`은 발화 시작 전 대기 제한이다. 발화 길이 제한이 아니다.
- 발화가 시작된 후에는 음성이 계속되는 동안 녹음을 유지한다.
- 최대 발화 길이는 `MAX_UTTERANCE_MS=60000`, 즉 60초다.
- 마지막 음성 프레임 뒤 `END_SILENCE_MS=450`만큼 무음이면 종료한다.
- 전송 WAV에는 `VAD_TRIM_PADDING_MS=96`만큼의 꼬리 무음만 남긴다.
- 대화 모드에서 6초 동안 말하지 않으면 모드를 종료하지 않고 LISTEN을 다시 시작한다.

### 2.3 지연 측정

측정 기준을 VAD 종료 확정 시점이 아닌 **마지막 음성 프레임**으로 변경했다.

주요 로그 필드:

| 필드 | 의미 |
|---|---|
| `vad_end_confirmation` | 마지막 음성 뒤 VAD가 종료를 확정할 때까지 걸린 시간 |
| `edge_trim_encode` | 무음 제거 및 WAV 생성 |
| `edge_end_to_http_request` | 마지막 음성부터 HTTP 요청 시작 |
| `http_request_to_first_response_byte` | 요청 시작부터 서버 첫 응답 |
| `last_voice_to_first_response` | 마지막 음성부터 서버 첫 응답 |
| `http_response_download` | WAV 응답 다운로드 |
| `edge_response_to_orin_queue` | 음성 프로세스에서 Orin 휴대폰 큐 전달 |
| `phone_decode` | 브라우저 WAV 디코딩 |
| `last_voice_to_phone_play_start_ack` | 마지막 음성부터 브라우저 첫 재생 ACK |

서버가 `Server-Timing` 헤더를 제공하면 원본 값을 로그에 저장하도록 연결했다.
현재 원격 서버는 이 헤더를 제공하지 않아 STT·LLM·TTS 내부 구간은 분리되지 않는다.

### 2.4 연속 대화 모드

- 전용 화면: `http://70.12.247.84:8000/conversation`
- `대화 시작` 버튼에서 브라우저 AudioContext와 첫 LISTEN을 활성화한다.
- 응답 WAV의 실제 재생 종료 ACK 이후 다음 LISTEN을 시작한다.
- 같은 `audio_ended` 이벤트가 중복 수신돼도 event ID 기준으로 한 번만 처리한다.
- 대화 세션 ID와 턴 번호를 latency trace에 기록한다.
- 완료된 턴은 별도 conversation JSONL에 저장한다.

주의: `/test`와 `/conversation`을 동시에 열면 두 오디오 클라이언트가 같은 응답을
받아 중복 재생할 수 있으므로 연속 대화 테스트 중에는 `/conversation`만 연다.

## 3. 테스트 결과

### 3.1 단발성 endpoint 테스트 8회

로그:

```text
logs/voice_latency_endpoint_20260729_165926.jsonl
```

| 구간 | 평균 | 중앙값 | 최소 | 최대 |
|---|---:|---:|---:|---:|
| 발화 종료 감지 | 473 ms | 479 ms | 417 ms | 494 ms |
| 마지막 음성 → HTTP 요청 | 487 ms | 493 ms | 434 ms | 501 ms |
| 마지막 음성 → 서버 첫 응답 | 4.38 s | 3.92 s | 3.45 s | 5.94 s |
| 마지막 음성 → WAV 전체 수신 | 4.41 s | 3.95 s | 3.48 s | 5.97 s |
| 마지막 음성 → 휴대폰 첫 재생 | 4.53 s | 4.07 s | 3.56 s | 6.13 s |

8건 중 6건이 5초 이내에 재생을 시작했다.

### 3.2 연속 대화 테스트 3턴

로그:

```text
logs/voice_latency_conversation_20260729_171431.jsonl
logs/conversation_turns_20260729_171431.jsonl
```

세션:

```text
d598e9727bdd4f6486763afdff052071
```

| 턴 | 요청 → 서버 첫 응답 | 마지막 음성 → 첫 재생 |
|---|---:|---:|
| 1 | 7.65 s | 8.30 s |
| 2 | 10.53 s | 11.17 s |
| 3 | 10.50 s | 11.21 s |
| 평균 | 9.56 s | 10.23 s |

연속 대화 모드 시작 전 발생한 별도 trace도 재생까지 14.71초가 걸렸다. 따라서
연속 대화 제어를 켜기 전부터 원격 서버 응답이 느린 상태였음을 확인했다.

### 3.3 이전 테스트와 연속 대화 비교

| 구간 | 단발성 8회 평균 | 연속 대화 3턴 평균 | 증가 |
|---|---:|---:|---:|
| HTTP 요청 → 서버 첫 응답 | 3.89 s | 9.56 s | +5.67 s |
| 마지막 음성 → 첫 재생 | 4.53 s | 10.23 s | +5.70 s |

연속 대화 3턴의 로컬 구간:

| 구간 | 평균 |
|---|---:|
| 발화 종료 감지 | 456.5 ms |
| 무음 제거 및 WAV 생성 | 0.8 ms |
| 응답 WAV 다운로드 | 40.8 ms |
| 응답 → Orin 큐 | 23.2 ms |
| Orin 큐 → 휴대폰 수신 ACK | 93.7 ms |
| 브라우저 디코딩 | 40.0 ms |
| 브라우저 수신 → 재생 | 41.7 ms |

## 4. 분석 결론

연속 대화의 한 턴에서 사용하는 마이크, VAD, WAV 생성, HTTP `/voice` 요청,
응답 다운로드 및 브라우저 재생 로직은 단발성 테스트와 동일하다.

추가된 로직은 응답 재생이 끝난 뒤 다음 LISTEN을 자동으로 시작하고 세션·턴 정보를
로컬 로그에 기록하는 제어 계층이다. 이 제어는 측정된 서버 처리 구간에 포함되지 않는다.

지연 증가분 약 5.7초는 사실상 전부 다음 구간에서 발생했다.

```text
HTTP 요청 시작 → 70.12.246.24 음성 서버 첫 응답
```

Jetson 전처리, 네트워크 응답 다운로드, Orin 전달, 휴대폰 디코딩은 모두 수십
밀리초 수준으로 정상이다.

현재 가능한 원인:

1. 음성 서버 GPU 작업 대기 또는 동시 요청 경합
2. STT·LLM·TTS 모델의 cold/warm 상태 변화
3. 서버 전역 대화 이력 또는 LLM context 증가
4. 긴 답변 생성에 따른 LLM/TTS 처리량 증가
5. 서버의 요청 직렬 처리

현재 서버는 `Server-Timing`을 반환하지 않으므로 위 원인 중 어느 단계인지
클라이언트 로그만으로 확정할 수 없다.

## 5. 실행 방법

```bash
cd /home/orin/ilona-drowsy

RUN_ID="$(date +%Y%m%d_%H%M%S)"

export ILONA_ORIN_HOST=0.0.0.0
export AUTO_INPUT_DEVICE=1
export ILONA_AUDIO_INPUT_MATCH="Brio 100,Brio,Webcam,USB Audio,USB"

export END_SILENCE_MS=450
export VAD_TRIM_PADDING_MS=96
export MAX_UTTERANCE_MS=60000

export ILONA_VOICE_LATENCY_LOG="/home/orin/ilona-drowsy/logs/voice_latency_conversation_${RUN_ID}.jsonl"
export ILONA_CONVERSATION_LOG="/home/orin/ilona-drowsy/logs/conversation_turns_${RUN_ID}.jsonl"

bash run_rest_latency_test.sh
```

브라우저:

```text
http://70.12.247.84:8000/conversation
```

## 6. 로그 확인

가장 최근 대화 로그:

```bash
cd /home/orin/ilona-drowsy
LATEST_LOG="$(ls -t logs/conversation_turns_*.jsonl | head -1)"
echo "$LATEST_LOG"
.venv/bin/python summarize_voice_latency.py "$LATEST_LOG"
```

원본 확인:

```bash
tail -n 5 "$LATEST_LOG" | python3 -m json.tool
```

## 7. 주요 변경 파일

```text
/home/orin/edge2server/capture.py
/home/orin/ilona-drowsy/orin_runtime.py
/home/orin/ilona-drowsy/run_rest_latency_test.sh
/home/orin/ilona-drowsy/conversation_ui.html
/home/orin/ilona-drowsy/src/orin/conversation.py
/home/orin/ilona-drowsy/src/orin/edge_voice_service.py
/home/orin/ilona-drowsy/src/orin/voice_latency.py
/home/orin/ilona-drowsy/summarize_voice_latency.py
/home/orin/ilona-drowsy/tests/test_conversation.py
/home/orin/ilona-drowsy/tests/test_voice_latency.py
```

검증 결과:

```text
Ran 10 tests
OK
```
