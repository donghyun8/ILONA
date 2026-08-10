# TTS 엔드투엔드 PCM 스트리밍 — Orin 구현 기록

## 결론

동적 LLM 답변에 한해 서버의 첫 PCM을 Edge, Orin, 휴대폰까지 완성 WAV로
재조립하지 않고 전달할 수 있는 경로를 추가했다.

서버 구현 완료를 확인한 2026-07-31부터 표준 실행 스크립트는 PCM capability를
기본 광고한다. 서버가 선택하지 않으면 기존 WAV로 자동 폴백한다.

- 기본 광고: `pcm_stream,wav_complete`
- 고정 Level 경고: 기존 Orin 로컬 WAV 및 `/ws/audio`
- 동적 답변 PCM: 기능 플래그와 서버 협상이 모두 성립할 때만 사용
- 서버가 구형이거나 선택 값을 보내지 않으면 자동으로 `wav_complete`

## 활성화

표준 실행:

```bash
cd /home/orin/ilona-drowsy
./start_drowsy_phone_test.sh existing
```

명시적으로 WAV만 사용할 때:

```bash
ILONA_PCM_REPLY_ENABLED=0 ./start_drowsy_phone_test.sh existing
```

현재 서버 협상 실측:

```text
selected_reply_audio_mode=pcm_stream
content_type=audio/pcm
sample_rate=32000
channels=1
sample_format=s16le
```

GPT-SoVITS의 `streaming_mode=true`는 한 문장 응답에서 실질적으로 한 청크만
반환할 수 있다. 실제 다중 PCM 청크와 약 0.9초 수준의 첫 재생 지연 단축은 서버
환경의 `ILONA_TTS_STREAMING_MODE=3`에서 확인됐다. mode 3은 음질 저하 가능성이
있으므로 PCM 전송 경로 활성화와 음질 정책 결정을 분리한다.

## 구현 흐름

```text
음성 서버 /ws/voice-stream
  reply_start(audio/pcm)
  binary PCM 반복
  reply_end
        ↓
edge2server VoiceStreamClient
  session_start.reply_audio_modes로 capability 광고
  선택 모드가 pcm_stream일 때 WAV 누적 없이 chunk callback
        ↓
capture_stream PcmReplyForwarder
  bounded queue로 서버 수신 스레드와 로컬 전달 분리
        ↓
Orin /api/orin/edge-voice/stream/{start,chunk,end,cancel}
  stream/utterance/generation/version/sequence/total 검증
        ↓
Orin /ws/audio-stream
  JSON start → IPC1+sequence+raw PCM binary → JSON end
        ↓
휴대폰 AudioWorklet
  150ms 초기 버퍼 → 생성 중 재생 → underrun/종료 ACK
```

모바일 브라우저가 IP 기반 HTTP에서 `AudioWorklet`을 허용하지 않는 경우에는
동일 bootstrap이 `buffered_pcm_fallback`으로 전환한다. 이 모드는 PCM 청크를
`reply_end`까지 모은 뒤 일반 `AudioBufferSourceNode`로 재생하므로 출력
스트리밍 지연 이점은 없지만, 정상 WAV를 받고도 휴대폰에서 무음이 되는 현상을
막는다. `/conversation`의 `휴대폰 재생` 항목에서 현재 모드를 확인할 수 있다.
HTTPS 또는 AudioWorklet 지원 환경에서는 기존 `worklet_stream`을 유지한다.

## 무결성 및 선점

- 서버 응답의 `generation_id/audio_version`이 Edge 최신값과 다르면 첫 청크
  전달 전에 폐기한다.
- Orin은 `sequence=0`부터 연속 증가하지 않으면 해당 스트림을 취소한다.
- `reply_end.total_bytes/total_chunks`와 실제 수신값이 다르면 종료 처리하지 않는다.
- 새 동적 응답은 이전 동적 응답을 취소한다.
- 상위 경고 요청, 새 주행 세션, 런타임 종료는 활성 PCM 버퍼를 취소한다.
- 휴대폰 WebSocket 전송 큐와 Edge 로컬 전달 큐는 bounded queue다.
- 고정 경고는 PCM 경로로 보내지 않으므로 네트워크 단절 시에도 기존대로
  로컬 WAV 경고가 유지된다.

## 주요 로그

- `voice_pcm_reply_started`
- `voice_stream_first_binary`
- `orin_first_pcm_chunk_received`
- `phone_first_pcm_received`
- `phone_pcm_buffer_ready`
- `phone_pcm_play_started`
- `phone_pcm_buffer_underrun`
- `voice_pcm_reply_ended`
- `phone_pcm_play_ended`
- `voice_pcm_forward_queue_overflow`
- `phone_pcm_send_queue_overflow`

## 프론트 dist 재배포 시

현재 Vue 원본 소스가 Orin에 없어 독립 모듈로 연결했다. 두 모듈의 원본은
교체 가능한 dist 밖의 `/home/orin/ilona-drowsy/frontend_pcm`에 둔다.

Orin 런타임은 `index.html`에 PCM bootstrap 태그가 없으면 응답 시 자동으로
주입한다. 따라서 새 dist로 전체 교체해도 별도 복사나 minified bundle 수정
없이 `/ws/audio-stream` 연결이 유지된다.

프론트 원본 저장소가 확보되면 `frontend_pcm`의 두 파일을 Vue public 자산과
앱 초기화 코드로 옮길 수 있지만, 현재 구조도 배포 교체에 안전하다.

## 변경 파일

```text
/home/orin/edge2server/voice_stream_client.py
/home/orin/edge2server/capture_stream.py
/home/orin/edge2server/capture.py
/home/orin/ilona-drowsy/src/orin/phone_pcm.py
/home/orin/ilona-drowsy/orin_runtime.py
/home/orin/ilona-drowsy/src/orin/edge_voice_service.py
/home/orin/ilona-drowsy/start_drowsy_phone_test.sh
/home/orin/ilona-drowsy/frontend_pcm/pcm-stream-bootstrap.js
/home/orin/ilona-drowsy/frontend_pcm/pcm-player-worklet.js
/home/orin/irona-frontend-dist/index.html
```

## 현재 검증 범위

- Python 문법 및 shell 문법 검사
- PCM 허브 sequence, total, 선점 계약 테스트
- 서버 선택값이 없는 경우 완성 WAV 폴백 테스트
- PCM 선택 시 청크별 callback 및 비누적 테스트

서버 프로토콜과 Orin capability 협상은 검증됐다. 남은 검증은 휴대폰 페이지
새로고침 후 `/ws/audio-stream` 연결, 실제 발화에서 청크 수·초기 버퍼·재생
시작·underrun을 측정하는 것이다.
