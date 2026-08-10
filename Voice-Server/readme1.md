# readme1 — 음성 3인 통합 테스트용 간이 가이드 (2026-07-28)

> 이 문서는 기존 `README.md`(STEP 0~11 개발 기록)와는 별도로, **음성 파트 3인(담당: Jetson / GPU 서버 / STT+LLM+TTS)이 처음으로 실제 연동 테스트를 해보기 위한 목적**으로 작성했다. 고도화·경량화·2초 응답 목표 같은 최적화는 이번 통합 테스트 이후로 미루고, 지금은 **"엣지에서 말하면 내가 정해둔 목소리로 대답한다"는 흐름 하나만 확실히 동작시키는 것**이 목표다.

## 역할 분담 (화이트보드 기준)

```
Jetson (edge)  --- HTTP(음성 input) --->  GPU Server
Jetson (edge)  <---   FastAPI 응답   ---  GPU Server (STT+LLM+TTS)
```

- **Jetson 담당**: 졸음감지 카메라 + 마이크로 발화를 잡아 서버로 전송
- **GPU 서버 담당**: 서버 인프라/네트워킹
- **나(이 폴더)**: STT + LLM + TTS 로직

**한 가지 확인 필요**: 이 폴더는 지금 `/ws/voice`를 **WebSocket**으로 구현해뒀고(메시지 하나 = 완성된 발화 WAV 파일 하나), 화이트보드엔 "HTTP"라고 적혀 있다. WebSocket 연결도 시작은 HTTP 업그레이드 요청이라 넓게 보면 같은 계열이긴 한데, 만약 팀에서 **진짜 순수 REST(POST 요청 하나 → 응답 하나)**를 원한다면 엔드포인트를 새로 만들어야 한다. 일단은 기존 WebSocket 방식(아래 참고)으로 두고, 필요하면 알려달라.

## 지금 상태: 무엇을 뺐고, 무엇을 신경 안 쓰기로 했나

**뺀 것 (주석 처리, 삭제 아님 — 나중에 복원 가능)**
- `server/pipeline.py`: STT/LLM/TTS 단계별 **타임아웃**과 **안전 폴백**(실패 시 `cached_alerts/default_alert.wav` 재생) 로직을 통째로 주석 처리했다. 지금은 각 단계가 얼마나 걸리든 그냥 끝까지 기다렸다가 결과를 그대로 돌려준다. 실패하면 조용히 로그만 남기고 아무 소리도 안 낸다(폴백 없음).
- `scripts/test_pipeline_text.py`: 폴백 검증용 테스트 3개를 주석 처리, 정상 흐름 테스트 1개만 남김.
- 복원하려면 `server/pipeline.py`와 `server/config.py`의 "2026-07-28(2차) 변경" 주석 블록을 찾아서 되돌리면 된다.

**신경 안 쓰기로 한 것 (이번 통합 테스트 범위 밖)**
- 응답 속도 2초 목표 — 지금 실측으로는 정상 응답도 5~6초대다(자세한 진단은 `README.md`의 "STEP 7 재검증" 참고). 이번 테스트에서는 느려도 괜찮으니 **응답이 오는지 자체**만 확인한다.
- LLM이 가끔 섞는 중국어/영어 글리치 — `server/text_postprocess.py`에서 걸러내긴 하지만, 완벽하지 않아도 지금 단계에서는 무시한다.

**안 건드린 것**
- barge-in(말하는 도중 새 발화가 오면 이전 응답 취소)은 그대로 살아있다. "부가기능"으로 명시된 건 안전 폴백뿐이라 남겨뒀다.
- LLM 1문장 제한(`MAX_SENTENCES_PER_TURN=1`), 화자 프로필(`minjae`) 등 나머지는 그대로.

## 지금 구조 — "엣지에서 말하면 내가 정해둔 목소리로 대답한다"

```
Jetson: 발화 감지/segmentation (자체 VAD) → WAV 파일 하나로 완성
   │  WebSocket 메시지 1개 = WAV 파일 1개 (헤더 포함, PCM 16bit)
   ▼
GPU 서버 (ws://<host>:8000/ws/voice)
   │
   ├─ STT (faster-whisper large-v3) → 텍스트
   ├─ LLM (Kanana-2-1.3B-Instruct 4bit, 2026-07-30~ / 이전 Qwen2.5-3B-Instruct) → 답변 생성(1문장)
   ├─ TTS (GPT-SoVITS, minjae 화자 프로필) → 오디오 스트리밍
   ▼
WebSocket으로 오디오 청크를 그대로 Jetson에 반환
```

핵심 코드 경로: [server/websocket_handler.py](server/websocket_handler.py)의 `voice_websocket()` → [server/pipeline.py](server/pipeline.py)의 `run_pipeline()` → `run_text_turn()`.

## 실행 방법

```bash
# 프로젝트 루트(ilona-voice-ai)에서
python -m uvicorn server.main:app --host 0.0.0.0 --port 8000
```

- 기동에 STT+LLM+TTS 로드로 60~90초 정도 걸린다. `GET /health`로 `{"models_loaded": {"stt": true, "llm": true, "tts": true}}` 확인 후 연동 시작할 것.
- Jetson 쪽에서 보낼 것: `ws://<이 서버 IP>:8000/ws/voice`에 연결 후, **발화 하나가 끝날 때마다 완성된 WAV 파일(16kHz 또는 임의 샘플레이트 mono PCM, 헤더 포함) 바이트를 통째로 한 번의 WebSocket 메시지로 전송**. (실제 Jetson 파일명 패턴 확인됨: `utt_YYYYMMDD_HHMMSS_ffffff.wav`, RIFF/WAVE/PCM 16bit mono 16000Hz)
- 서버 응답: 오디오 청크(raw int16 PCM, 32kHz mono, 헤더 없음)가 여러 번에 걸쳐 WebSocket으로 옴. 이어붙이면 하나의 응답 오디오.

**로컬(마이크 없이) 동작 확인 방법**: `scripts/test_utterance_wav_temp.py` 참고 — 실제 발화 WAV 파일 하나를 서버에 보내고 응답을 받아 저장하는 검증 스크립트. `python scripts/test_pipeline_text.py`는 STT 없이 텍스트만 넣어서 LLM→TTS만 확인하는 더 가벼운 스모크 테스트.

## ⚠️ 로컬 마이크로 테스트하려면 (`client/mic_client.py`) — 지금은 안 됨

`client/mic_client.py`는 옛날 방식(연속 raw PCM 스트리밍, 헤더 없음)으로 계속 전송하는데, 서버는 이제 "발화 단위 WAV 파일 하나"만 받는다. 실측 확인 결과 `mic_client.py`로 보내면 서버가 매 프레임을 `Format not recognised` 에러로 조용히 버리고 응답이 전혀 안 온다. **Jetson이 이미 발화 단위로 WAV를 만들어 보내주는 구조라 실제 연동 자체엔 문제 없지만, 이 노트북에서 내 마이크로 직접 확인하고 싶으면 `mic_client.py`를 발화 단위로 잘라 보내도록 먼저 고쳐야 한다.** (필요하면 요청해달라 — 별도로 고쳐줄 수 있음.)

## 화자 프로필

`config.DEFAULT_VOICE_PROFILE_ID = "minjae"` 로 고정. `voice_profiles/minjae/`에 등록된 화자 가중치/참조 오디오 사용. 다른 목소리로 바꾸려면 `voice_profile.register_profile()`로 새 프로필을 등록하고 `config.py`의 기본값을 바꾸면 된다.

## 되돌리기 (안전 폴백/타임아웃 복원)

`server/pipeline.py` 상단의 `# --- 2026-07-28(2차) 변경 ---` 주석 블록 안에 `_iter_with_first_item_timeout`, `_play_fallback` 원본 코드가 그대로 남아있다. 복원 시:
1. 주석 해제
2. `run_text_turn`/`run_pipeline`에서 각 스트림을 직접 순회하던 부분을 다시 `_iter_with_first_item_timeout(...)`로 감싸고, `except` 블록에서 `_play_fallback(...)` 호출 추가
3. `scripts/test_pipeline_text.py`의 주석 처리된 폴백 테스트 3개도 같이 복원
