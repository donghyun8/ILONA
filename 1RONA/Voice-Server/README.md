# 일오나 음성 AI 파이프라인

졸음운전 방지 AIoT 프로젝트 '일오나'의 음성 AI 파트 (STT-LLM-TTS 실시간 대화 + 클론 음성 알림).

---

## 🐳 Docker로 실행하기 (GPU 서버, 2026-07-28 추가)

Jetson(엣지) → GPU 서버(Docker) → Jetson 으로 이어지는 통합 구성의 서버 쪽 실행 방법.
프로토콜 상세는 [docs/voice-protocol.md](docs/voice-protocol.md) 참고.

### 사전 요구사항

| 항목 | 확인 명령 | 기대값 |
|---|---|---|
| NVIDIA GPU | `nvidia-smi` | RTX 4070 (VRAM 8GB) 인식 |
| Docker Desktop | `docker info --format '{{.OSType}}'` | `linux` |
| WSL2 | `wsl -l -v` | `docker-desktop  Running  2` |
| GPU 패스스루 | `docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi` | 컨테이너에서 GPU 인식 |

### 모델 자산 준비 (이미지에 포함되지 않음)

모델 가중치는 Git에도 Docker 이미지에도 넣지 않고 **호스트에서 bind mount**한다.
아래 경로가 실제로 존재해야 컨테이너가 기동된다.

```
ilona-voice-ai/
├── models/faster-whisper-large-v3/     # STT
├── models/kanana-2-1.3b-instruct/      # LLM (scripts/download_kanana.py로 다운로드, 2026-07-30~)
├── third_party/GPT-SoVITS/             # TTS 엔진 + pretrained_models/
├── voice_profiles/minjae/              # 화자 가중치 + registry.json
└── cached_alerts/                      # 사전 합성 알림 wav
```

### 실행

```bash
cd ilona-voice-ai
cp .env.example .env          # Windows: copy .env.example .env
docker compose build
docker compose up -d
```

기동 확인 (모델 로드에 60~120초 소요):

```bash
curl http://localhost:8000/health   # 즉시 200 (프로세스 생존만 확인)
curl http://localhost:8000/ready    # 모델 준비 완료 시 200, 아니면 503
curl http://localhost:8000/gpu-test # CUDA 인식 + 실제 텐서 연산 (진단용)
```

로그/종료:

```bash
docker compose logs -f
docker compose down           # GPT-SoVITS 자식 프로세스까지 정리됨
```

### 아키텍처

```
Jetson Orin Nano (엣지)
  │  자체 VAD로 발화 단위 WAV 생성 (16kHz mono PCM16)
  │  WebSocket 바이너리 메시지 1개 = WAV 파일 1개
  ▼
GPU 서버 :8000  (Docker 컨테이너, uvicorn worker 1개)
  ├─ STT  faster-whisper large-v3    (int8_float16)
  ├─ LLM  Kanana-2-1.3B-Instruct     (bitsandbytes 4bit, 2026-07-30~. Qwen2.5-3B에서 교체)
  └─ TTS  GPT-SoVITS api_v2.py       (컨테이너 내부 127.0.0.1:9880, 외부 미공개)
  │
  │  텍스트 JSON 이벤트 + 바이너리 PCM 청크 (32kHz mono s16le)
  ▼
Jetson에서 재생
```

### Jetson 클라이언트

**REST 방식 (기본/권장)** — 요청 1번 → 응답 WAV 1개, 구현이 가장 단순하다.

```bash
curl -X POST http://<서버IP>:8000/voice \
  -F "file=@/home/orin/S2S_setting/captures/utt_20260714_060127_495709.wav" \
  -o result.wav
```
```bash
python3 client/jetson_rest_client.py \
  --server-url http://<서버IP>:8000 \
  --file /home/orin/S2S_setting/captures/utt_20260714_060127_495709.wav \
  --output result.wav --check-ready
```

**WebSocket 방식 (선택)** — 중간 진행 이벤트(STT/LLM 결과 즉시 통보)가 필요할 때.

```bash
python3 client/jetson_voice_client.py \
  --server-url ws://<서버IP>:8000/ws/voice \
  --file /home/orin/S2S_setting/captures/utt_20260714_060127_495709.wav \
  --output result.wav
```

> 서버 IP는 코드에 하드코딩하지 않는다. 실행 시 `--server-url`로 지정한다.
> 서버 PC의 IPv4는 `ipconfig`(Windows)로 확인.
> 전체 API 규격은 [docs/voice-protocol.md](docs/voice-protocol.md) 참고.

### Windows 방화벽 (같은 Wi-Fi 내부 통신용)

Jetson IP에서 들어오는 TCP 8000만 허용하는 것을 권장한다 (관리자 PowerShell):

```powershell
New-NetFirewallRule -DisplayName "ilona-voice-ai 8000 (Jetson)" `
  -Direction Inbound -Protocol TCP -LocalPort 8000 `
  -RemoteAddress <JetsonIP> -Action Allow
```

### 알려진 제한사항

- **화자 등록(`/register-voice`, 파인튜닝)은 컨테이너에서 지원하지 않는다.** 학습/ASR
  라벨링 전용 의존성(funasr, modelscope, gradio 등)을 이미지에서 제외했기 때문이다.
  새 화자 등록은 호스트의 로컬 venv에서 `scripts/register_voice.py`로 수행하고,
  결과물(`voice_profiles/`)을 컨테이너가 마운트해서 쓴다.
- **barge-in은 MVP에서 비활성화**되어 있고, 처리 중 새 발화는 `busy`로 거부된다
  (사유와 복원 방법은 docs/voice-protocol.md 참고).
- 응답 지연은 현재 평균 5~6초대다(2초 목표 미달성). 상세 진단은 아래 "STEP 7 재검증" 참고.

---

## 진행 현황 요약 (2026-07-27 기준 / 2026-08-05 갱신)

> **2026-08-05 최신 상태** — 상세는 맨 아래 두 섹션
> "[로컬 환경 재구축 + 유실 자산 복구 + 배포 설정 정리](#로컬-환경-재구축--유실-자산-복구--배포-설정-정리-2026-08-05)",
> "[trigger 모델 대응 + 개입 문장 템플릿 전환](#trigger-모델-대응--개입-문장-템플릿-전환-2026-08-05)" 참고.
>
> | 항목 | 상태 |
> |---|---|
> | 로컬 환경 재구축 | ✅ 새 노트북에 Python부터 전부. README STEP 0에 없던 함정 4개 문서화 ([SETUP-LOCAL.md](SETUP-LOCAL.md)) |
> | 유실 자산 복구 | ✅ `minjae` 재학습(478초) + LoRA v3·`child_6849`·`.env`는 원본 서버에서 확보 |
> | 배포 설정 | ✅ `.env`가 로컬에서 무효였던 원인 2개 해결 → **기동은 `scripts/start-server.ps1`로** |
> | **2초 목표** | ✅ **달성** — 실제 대화 11턴 mean 1,317ms, 11/11 2초 이내 (전원 계획 = 고성능 필수) |
> | trigger 모델 대응 | ✅ `drowsiness_context` 수용, `intervention_request`(docs/23 P0), `server_timing` |
> | 휴게소 안내 알림 | ✅ `rest_stop_alert` — 앱 푸시 시점, EC2 응답 전문 그대로 수용 |
> | 개입 단계 차등화 | ✅ **템플릿 전환**(2·3·4차 구분) — LLM은 0/18, 템플릿 18/18 |
> | LoRA v4 파인튜닝 | ❌ **기각** — 82.4% → 70.6% 회귀. **v3 유지** |
> | 고정 문장 캐싱 | ✅ 26개/9.3MB — TTS 프로세스 의존·GPU 경합 제거 |
> | 미해결 | 대화 턴 2·3차 구분 약함 / 5차 이후(보호자 연락) 단계 미정의 / 템플릿은 docs/23 스펙 이탈(합의 필요) |

| STEP | 상태 | 한줄 요약 |
|---|---|---|
| 0. 환경 세팅 | ✅ 완료 | Python 3.10 venv, PyTorch cu124, GPT-SoVITS/Whisper 준비 완료 (LLM은 STEP 6에서 3B로 변경) |
| 1. 폴더 구조 | ✅ 완료 | 서버/클라이언트/스크립트 전체 뼈대(함수 시그니처+TODO) 생성 |
| 2. VAD | ✅ 완료 | Silero VAD 상태 머신(IDLE→SPEAKING→SPEECH_ENDED), 실음성 15구간 정확 감지 |
| 3. STT | ✅ 완료 | faster-whisper large-v3, VRAM 1.97GB, 57.4초 오디오 추론 6.66초 |
| 4. 목소리 등록 | ✅ 완료 | 화자 `minjae`(강민재) few-shot 파인튜닝 등록, 사용자 청취 확인 완료 |
| 5. TTS | ✅ 완료 (이슈 있음) | VRAM 1.68GB, **첫 청크 지연 4.4~5.2초(목표 1초 초과, 원인 미상)** |
| 6. LLM | ✅ 완료 (이슈 있음) | Qwen2.5-3B-Instruct(4bit)로 축소, VRAM 1.91GB, 한국어 고정 지시로 언어 혼입 해결. STT+TTS+LLM 합산 5.56GB(예산 8GB 이내). **단, 문장수 규칙 미준수가 실시간성에 영향 줄 수 있음(아래 참고)**. **[2026-07-30] LLM을 Kanana-2-1.3B-Instruct로 교체함 — 상세는 맨 아래 "LLM 모델 교체" 진행 기록 참고** |
| 7. 파이프라인 | ✅ 완료 (재검증 완료, 2초 목표 미달성) | STT→LLM→TTS 오케스트레이션 + 폴백(3종) + barge-in 취소 구현. **2026-07-28 재검증: "GPU 경합" 원인론은 정밀 재측정으로 재현 안 됨(정정) — 실제 원인은 LLM 문장수 초과 + TTS 서브프로세스 cp949 인코딩 크래시였고 둘 다 수정함. 재검증 결과 폴백 7/7→3/7, 문장수 위반 0/7로 개선됐지만 평균 응답시간 5.67초로 2초 목표는 구조적으로 미달성(상세: STEP 7 재검증 섹션)** |
| 8. WebSocket 서버 | ✅ 완료 (STEP 11 이후 입력 방식 변경) | `/ws/voice`, `/register-voice`, `/health` 구현. **엣지 디바이스가 실제로는 연속 스트리밍이 아니라 발화 단위 WAV 파일을 보낸다는 게 확인돼, `/ws/voice`를 "메시지 하나 = 발화 WAV 파일 하나"로 전환(2026-07-28). 기존 연속 스트리밍+서버측 VAD 코드는 주석으로 보존.** STT+LLM+TTS 동시 로드 VRAM **5.74GB**(예산 내) |
| 9. 캐시 알림 | ✅ 완료 | 예시 알림 4개 합성 + manifest.json 기록. **영문 혼입 텍스트("3km")가 TTS 서버를 죽이는 버그 발견/수정** (NLTK 리소스 누락, STEP 7/8의 "Response ended prematurely" 미스터리도 이걸로 해명됨) |
| 10. 클라이언트 | ⚠️ 코드 완료, 실기 테스트에서 문제 발견 | mic/playback client + 재연결 로직 구현, 자동 테스트(재연결, 알림 로컬재생) 통과. **실기 테스트 중 음향 피드백 루프 의심 + 서버 중복 실행 시 TTS 무한 재생 문제 발견 (둘 다 STEP 11로 이관)** |
| 11. 통합 점검 | 🔶 부분 진행 중 | 이어폰 불필요 항목 전부 완료(중복서버 가드, TTS 워밍업, 타임아웃 재조정, register-voice, 알림 지연 측정). **이어폰 필요 항목(대화 왕복시간, barge-in, 에코 루프)은 보류 중** |

**현재 미해결 핵심 이슈 (다음 작업 시 우선 확인)**
- **[사용자 확인 대기] 이어폰 연결 후 재개해야 하는 것 3가지**: ① 음향 피드백 루프가 이어폰으로 우회되는지, ② 실제 대화 왕복시간 반복 측정(목표 2초), ③ barge-in 실기 확인.
- **[2026-07-28 정정] "LLM+TTS 동시 실행 시 GPU 경합" 원인론은 정밀 재측정(단발 호출 기준 유휴 0.72초 vs 동시실행 0.81초, 거의 차이 없음)으로 재현되지 않아 폐기함.** 실제 원인은 (a) LLM이 문장수 규칙을 어겨 TTS 호출이 누적된 것, (b) TTS 서브프로세스의 cp949 콘솔 인코딩 크래시 — 둘 다 수정 완료(STEP 7 재검증 섹션 참고).
- **[일부 해결, 근본 미달성] LLM(3B) 문장수 규칙 위반은 코드 레벨 하드 제약(`MAX_SENTENCES_PER_TURN=1`)으로 완전히 해결함(재검증 7/7 준수).** 다만 이 수정 후에도 정상 응답조차 평균 5.67초로 2초 목표에는 크게 못 미침 — STT+LLM+TTS 각 단계 실측 지연을 더하면 구조적으로 5초 안팎이 나오는 것으로 확인됨. 2초 목표를 달성하려면 더 빠른 LLM(추측 디코딩 등) 또는 문장 단위가 아닌 청크/단어 단위 스트리밍 TTS로의 아키텍처 전환이 필요해 보이며, 이는 버그 수정 범위를 넘는 사용자 판단 필요 사항임.
- [톤 일관성 이슈, 경미] 한 응답 안에서 존댓말/반말이 섞이는 경우 있음 — 실시간성과 무관한 스타일 문제.
- barge-in의 TTS 쪽 취소는 서버(api_v2.py) 연산 즉시 중단까지는 보장 못 함 — 알려진 한계.
- `.venv` 재생성 시 `jieba_fast` shim(venv 로컬, git 미포함)과 **NLTK `averaged_perceptron_tagger_eng` 데이터**(STEP 9, `~/AppData/Roaming/nltk_data`, 마찬가지로 git 미포함) 둘 다 재작성/재다운로드 필요 — STEP 4 이슈 4, STEP 9 참고.
- [경미] `client/`의 `MIC_DEVICE`/`PLAYBACK_DEVICE`가 아직 `None`(시스템 기본 장치) — 실제 Jetson/Pi 배포 전에 하드웨어 인덱스로 교체 필요 (지금 당장 급한 건 아님).
- [운영 팁] 백그라운드 프로세스가 비정상 종료되면 `atexit` 정리가 안 돼 TTS 서브프로세스가 포트 9880을 계속 쥔 채 남을 수 있음 — 서버가 이상하게 안 뜨면 `Get-NetTCPConnection -LocalPort 9880`으로 확인. (STEP 11에서 실제로 겪음, 이제 중복 실행 가드가 명확한 에러라도 띄워줌)
- STT+TTS+LLM 합산 VRAM 5.74GB로 예산 내이며, 타임아웃값은 STEP 11에서 실측 기반으로 재조정 완료(STT 3.0s/LLM 5.0s/TTS 3.0s) — 다만 GPU 경합 이슈가 남아있어 전체 응답 왕복 시간(첫 응답까지 2초 목표)은 여전히 미달일 가능성 높음, 이어폰 확보 후 실측 필요.

각 STEP의 상세 내용(발견한 버그, 결정한 설정값, 실측 수치)은 아래 진행 기록 참고.

## 진행 기록

### STEP 0. 개발 환경 사전 세팅 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `ilona-voice-ai/.venv/` (Python 3.10.11 가상환경)
- `ilona-voice-ai/server/`, `client/`, `scripts/`, `cached_alerts/`, `voice_profiles/raw/`, `logs/` 폴더
- `ilona-voice-ai/third_party/GPT-SoVITS/` (공식 레포 클론 + pretrained_models 가중치)
- `ilona-voice-ai/models/Qwen2.5-7B-Instruct/` (LLM 가중치)
- `server/__init__.py`, `server/utils/__init__.py`, `server/utils/logger.py`
- `requirements.txt`

**이 STEP에서 결정한 값**
| 항목 | 값 | 비고 |
|---|---|---|
| Python | 3.10.11 | winget으로 신규 설치 (기존 3.11/3.14와 별도) |
| PyTorch | 2.6.0+cu124 | GPU: RTX 4070 Laptop, VRAM 7.99GB, CUDA available=True |
| torchaudio | 2.6.0+cu124 | torch와 반드시 버전 짝을 맞춰야 함 (자동 최신설치 시 mismatch로 로드 실패했음) |
| numpy | 1.26.4 | GPT-SoVITS 요구(`<2.0`)에 맞춰 다운그레이드 |
| transformers | 4.50.0 | GPT-SoVITS 요구(`<=4.50`)에 맞춰 다운그레이드. **주의**: Qwen3는 4.51+ 필요해서 못 씀 → Qwen2.5-7B-Instruct로 결정 |
| pydantic | 2.10.6 | GPT-SoVITS 요구(`<=2.10.6`)에 맞춰 다운그레이드 |
| bitsandbytes | 0.50.0 | Windows에서 별도 대안 없이 정상 설치/import됨 |
| LLM 모델 | Qwen/Qwen2.5-7B-Instruct | Qwen3-8B은 transformers 4.51+ 필요해 GPT-SoVITS와 충돌 → 안정성 우선으로 2.5 선택 |
| ffmpeg | 8.1.2 (기존 설치됨) | 별도 설치 불필요 |
| Visual Studio Build Tools | 2022 (C++ 워크로드) | 한국어 g2p(`g2pk2`→`eunjeon`/MeCab-Ko)의 C 확장 컴파일에 필수. 신규 설치 |
| 제외한 언어별 의존성 | `pyopenjtalk`(일본어), `jieba_fast`(중국어) | `GPT_SoVITS/text/cleaner.py`가 `language` 파라미터로 언어별 모듈을 동적 `__import__`하는 구조 확인 → 한국어(`ko`)만 쓰는 우리 파이프라인에서는 로드되지 않아 제외. 향후 다국어 지원 시 재설치 필요 |
| 프로젝트 venv 위치 | `ilona-voice-ai/.venv` | 별도 이름 없이 표준 위치 사용 |

**검증 결과 요약**
- CUDA PyTorch: GPU 인식 성공 (`torch.cuda.is_available() == True`)
- 핵심 라이브러리(faster-whisper, transformers, bitsandbytes 등) 전부 import 성공
- GPT-SoVITS 한국어 텍스트 파이프라인(`text.cleaner.clean_text(..., "ko", ...)`) 정상 동작, 자모 분해 결과 정확 확인
- GPT-SoVITS pretrained_models 4.6GB 정상 추출 (`sv`, `s2Gv3.pth` 등 v2/v3/v4 가중치 포함)
- Qwen2.5-7B-Instruct 15GB 다운로드 완료 (safetensors 4-shard 전부 확인)
- Silero VAD `torch.hub.load` 정상 로드
- 로거(`server/utils/logger.py`): 콘솔 + `logs/app.log`(일반) + `logs/latency.log`(지연시간 전용, 상위 미전파) 분리 기록 확인
- `pip check`: 의존성 충돌 없음 확인
- `requirements.txt`: 213개 패키지 버전 고정 완료

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- 이 프로젝트는 GPT-SoVITS 의존성 제약(`transformers<=4.50`) 때문에 LLM도 그 범위에서 동작하는 모델만 쓸 수 있음. 추후 LLM을 업그레이드하려면 GPT-SoVITS 쪽 transformers 요구사항 재확인 필요.
- 다국어(중국어/일본어) 지원이 필요해지면 `jieba_fast`, `pyopenjtalk` 재설치 필요 (Visual Studio Build Tools는 이미 설치돼 있어 컴파일 자체는 가능).
- STT/LLM/TTS 세 모델을 동시에 GPU에 올렸을 때의 실제 VRAM 합산 사용량은 아직 측정 전 (각 모델을 개별 로드하는 STEP 3/5/6에서 실측 예정). 현재 VRAM 사용량은 0(모델 미로드 상태).
- **Qwen2.5-7B + bitsandbytes 4bit의 실시간 처리량(tok/s, 첫 토큰까지 시간)은 아직 미실측.** bnb-4bit은 메모리 절약이 목적이지 속도 최적화가 아니므로, "발화 종료 후 2초 이내 응답" 목표에 빠듯할 수 있음. STEP 6 진입 전(또는 그 전이라도) 반드시 실측하고, 필요 시 AWQ/GPTQ/exllamav2 같은 더 빠른 양자화 백엔드나 더 작은 모델(Qwen2.5-3B급)로 교체를 검토할 것.

---

### STEP 1. 프로젝트 폴더/파일 구조 생성 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `server/config.py` — 모델 경로, VAD/타임아웃/VRAM 예산 등 전역 설정 상수 (뼈대)
- `server/audio_utils.py` — 리샘플링/포맷 변환/PCM 처리 함수 시그니처 (뼈대)
- `server/vad.py` — `VoiceActivityDetector` 클래스, `VADState` 상태 머신 뼈대
- `server/stt_service.py` — faster-whisper 로드/추론 함수 시그니처 (뼈대)
- `server/llm_service.py` — Qwen 로드/스트리밍 생성 함수 시그니처 (뼈대)
- `server/tts_service.py` — GPT-SoVITS 로드/`synthesize_stream` 함수 시그니처 (뼈대)
- `server/voice_profile.py` — 화자 등록/프로필 조회 함수 시그니처 (뼈대)
- `server/session_manager.py` — 세션/히스토리 관리 함수 시그니처 (뼈대)
- `server/pipeline.py` — STT→LLM→TTS 오케스트레이션, barge-in, 폴백 함수 시그니처 (뼈대)
- `server/websocket_handler.py` — `/ws/voice`, `/register-voice` 라우터 뼈대
- `server/main.py` — FastAPI 앱 진입점, `/health` 엔드포인트 뼈대
- `client/mic_client.py` — 마이크 캡처 + WebSocket 전송, 재연결 백오프 함수 시그니처 (뼈대)
- `client/playback_client.py` — 오디오 수신/지터버퍼/재생, 캐시 알림 재생 함수 시그니처 (뼈대)
- `scripts/register_voice.py` — 화자 등록 CLI 뼈대
- `scripts/generate_cached_alerts.py` — 알림 문구 일괄 합성 스크립트 뼈대 (예시 문구 1개만 포함, 실제 리스트는 추후 제공)
- `scripts/test_pipeline_text.py` — 텍스트 입력 파이프라인 테스트 스크립트 뼈대

**이 STEP에서 결정한 값**
- 이 단계에서는 모든 파일이 함수 시그니처 + TODO 주석만 있는 뼈대이며, 실제 구현은 없음 (호출 시 전부 `NotImplementedError`).
- 각 파일 상단에 어느 STEP에서 실제 구현할지 TODO로 명시해둠.

**검증 결과 요약**
- 가이드에 명시된 폴더/파일 구조와 실제 생성된 구조 일치 확인 (`find` 결과 비교).
- 신규 생성 파일 전체 `py_compile` 문법 검사 통과.
- `server/main.py` 임포트 체인(`server.main` → `websocket_handler` → `fastapi`) 정상 동작 확인 (FastAPI 앱 인스턴스 생성 성공).

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- STEP 0에서 남긴 이슈와 동일: Qwen2.5-7B + bnb-4bit 실시간 처리량 실측이 아직 안 됨. STEP 6(LLM 서비스 구현) 전에 실측 필요.
- 모든 뼈대 함수는 `NotImplementedError`를 raise하므로, STEP 2부터는 각 파일을 순서대로 실제 구현으로 채워야 함.

---

### STEP 2. VAD 모듈 구현 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `server/vad.py` — `VoiceActivityDetector` 클래스 실제 구현 (`VADState` 상태 머신: IDLE → SPEAKING → SPEECH_ENDED)
- `server/config.py` — VAD 관련 상수 보강 (`VAD_SAMPLE_RATE`, `VAD_FRAME_SAMPLES`, `VAD_SPEECH_PROB_THRESHOLD`), `VAD_FRAME_MS`를 30 고정값에서 `VAD_FRAME_SAMPLES/VAD_SAMPLE_RATE` 계산값으로 변경
- `scripts/test_vad_temp.py` — 임시 검증 스크립트 (정식 테스트 스위트 아님, 필요 시 삭제 가능)

**이 STEP에서 결정한 값**
| 항목 | 값 | 비고 |
|---|---|---|
| 프레임 크기 | 512 샘플 / 32ms (16kHz 기준) | 가이드 원안은 30ms였으나, Silero VAD가 16kHz에서 정확히 512샘플(8kHz는 256샘플)만 허용함을 실측으로 확인 (480샘플=30ms 입력 시 `ValueError: Input audio chunk is too short`). 32ms로 확정 |
| 무음 임계 시간 | 600ms (기본값 유지) | `config.VAD_SILENCE_THRESHOLD_MS`, 조정 가능 |
| 발화 확률 임계값 | 0.5 | `config.VAD_SPEECH_PROB_THRESHOLD`, 신규 추가 |
| SPEECH_ENDED 이벤트 방식 | 1회성 반환값 | 종료가 확정된 그 프레임 호출에서만 `VADState.SPEECH_ENDED` 반환, 내부 상태는 즉시 IDLE로 복귀 |

**검증 결과 요약**
- Silero VAD 레포에 번들된 실제 음성 예제(`aepyx.wav`, 16kHz mono, 169.2초, 발화+무음 혼재)로 테스트
- 총 15개 발화 구간을 순서대로, 겹침 없이 정확히 감지 (예: 2.50s~27.71s, 28.26s~34.08s, ... 165.95s~168.77s)
- 발화 시작/종료 이벤트 콜백(`on_speech_start`/`on_speech_end`) 정상 트리거 확인
- 로거(`get_logger`)로 발화 시작(prob 포함)/무음 지속 시간/종료 판정 전부 기록됨 (`print()` 미사용)

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- `VAD_FRAME_MS`는 이제 30이 아니라 32.0(계산값)이므로, 추후 오디오 캡처 쪽(클라이언트 mic_client.py, STEP 10)에서 프레임 단위를 30ms로 가정하지 말고 반드시 `config.VAD_FRAME_SAMPLES`(512) 기준으로 잘라야 함.
- 이번 테스트는 실제 우리 화자 목소리가 아닌 Silero 레포의 예제 wav로 진행함 — STEP 4에서 실제 등록 음성이 준비되면 그 음성으로도 한 번 더 정성적으로 확인할 가치 있음.
- 여전히 STEP 6 진입 전 Qwen2.5-7B + bnb-4bit 실시간 처리량 실측 필요 (STEP 0/1에서 이월된 이슈).

---

### STEP 3. STT 서비스 구현 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `server/stt_service.py` — faster-whisper 싱글턴 로드(`load_model`), `transcribe(audio_buffer)` 실제 구현
- `server/config.py` — `STT_MODEL_LOCAL_DIR` 추가 (symlink 미사용 로컬 모델 경로)
- `scripts/test_stt_temp.py` — 임시 검증 스크립트 (정식 테스트 스위트 아님, 필요 시 삭제 가능)

**이 STEP에서 결정한 값**
| 항목 | 값 | 비고 |
|---|---|---|
| 모델 다운로드 방식 | `output_dir` 지정해 일반 폴더(`models/faster-whisper-large-v3/`)에 실제 파일로 저장, symlink 미사용 | huggingface_hub 기본 캐시(symlink 방식)가 Windows에서 symlink 생성 권한 부족으로 `OSError: WinError 1314` 발생 → 다운로드 완료 직전(~3GB 수신 후)에 캐시가 통째로 롤백되는 문제를 실측으로 확인. `.gitignore`의 `models/`에 이미 포함되어 있어 git에는 안 올라감 |
| VRAM 측정 방법 | `torch.cuda.memory_allocated()` 대신 `nvidia-smi` | faster-whisper(CTranslate2 백엔드)는 PyTorch 캐싱 할당자를 거치지 않고 CUDA 메모리를 직접 점유하므로 `torch.cuda.memory_allocated()`는 **항상 0.000GB**로 나옴(가이드 원안의 측정 방법이 STT에는 안 맞음, 실측 확인). `nvidia-smi` 기준 실제 사용량은 아래 참고 |
| STT_MODEL_SIZE / DEVICE / COMPUTE_TYPE | large-v3 / cuda / int8_float16 | 가이드 원안 그대로 |

**검증 결과 요약**
- 사용자가 제공한 실제 한국어 발화 wav(`stt음성파일.wav`, 48kHz mono, 57.4초)로 테스트 (faster-whisper의 `decode_audio()`로 16kHz 변환 후 전달)
- 모델 로드: 10.57초 (최초 1회 다운로드 제외한 순수 로드 시간)
- **VRAM 실사용량(nvidia-smi): 1.97GB (2015MiB)** — VRAM 예산(STT 2~3GB) 이내
- STT 추론: 6.66초 / 57.4초 오디오 (실시간 대비 약 8.6배 속도), 언어 감지 `ko`(prob 1.00)
- 인식 결과 정확도 양호 (오탈자 거의 없이 자연스러운 한국어 문장 전체 인식됨)

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- STT 관련 VRAM 로깅은 앞으로도 `nvidia-smi`(또는 `pynvml`) 기준으로 봐야 함 — `torch.cuda.memory_allocated()`는 STT 단독으로는 신뢰할 수 없는 지표. STEP 11 통합 VRAM 점검 시 이 점 반영 필요.
- STEP 8(main.py)에서 서버 시작 시 STT 모델을 로드할 때도 이번에 만든 symlink-free 다운로드 로직(`STT_MODEL_LOCAL_DIR`)이 자동으로 재사용됨 — 별도 처리 불필요.
- 이번 테스트는 57.4초짜리 긴 오디오 통버퍼 기준이며, 실제 파이프라인(STEP 7)에서는 VAD가 잘라준 훨씬 짧은 발화 단위가 들어옴 — 짧은 발화에서의 지연시간은 STEP 7/11에서 별도 측정 필요.
- 여전히 STEP 6 진입 전 Qwen2.5-7B + bnb-4bit 실시간 처리량 실측 필요 (이월된 이슈).

---

### STEP 4. 목소리 프로필 등록 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `server/voice_profile.py` — `register_profile()` 실제 구현: 전처리 → 슬라이싱 → ASR 라벨링 → 텍스트/HuBERT/semantic 특징 추출(1a/1b/1c) → SoVITS 파인튜닝 → GPT 파인튜닝 → 가중치/참조오디오 패키징 → registry 기록 → 검증 합성까지 GPT-SoVITS 공식 스크립트를 subprocess로 그대로 호출해 오케스트레이션
- `server/audio_utils.py` — `resample_audio`, `to_mono_16bit_pcm` 실제 구현 (`scipy.signal.resample_poly` 기반)
- `scripts/register_voice.py` — CLI 실구현 (`--audio`, `--profile-id`, `--name`)
- `scripts/_gpt_sovits_synthesize.py` — GPT-SoVITS `TTS_infer_pack`으로 단발성 합성하는 헬퍼 스크립트 (STEP 4-5 검증 및 향후 STEP 5 수동 점검에 재사용)
- `.venv/Lib/site-packages/jieba_fast/` — **venv 로컬 shim** (아래 이슈 참고, git 대상 아님)

**등록한 화자**
- profile_id=`minjae`, speaker_name=`강민재`, 원본 오디오=`stt음성파일.wav`(57.4초, STEP 3에서 쓴 파일과 동일)

**이 STEP에서 결정한 값**
| 항목 | 값 | 비고 |
|---|---|---|
| GPT-SoVITS 버전 | v2 | v3/v4는 vocoder까지 더 무거워 VRAM 8GB 예산에 부담. v2는 STEP 0에서 이미 사전학습 가중치 확보돼 있고 가장 가볍고 안정적 |
| SoVITS epoch / batch | 8 / 4 | webui.py 기본값(minmem 기반 계산) 그대로 사용 |
| GPT epoch / batch | 15 / 4 | webui.py 기본값 그대로 사용 |
| 슬라이싱 파라미터 | threshold=-34, min_length=4000, min_interval=300, hop_size=10, max_sil_kept=500, max=0.9, alpha=0.25 | webui.py 기본값 그대로. 57.4초 원본 → 10개 조각 |
| ASR | faster-whisper large-v3, language=ko, precision=float16 | GPT-SoVITS 내장 ASR 도구, STEP 3에서 받아둔 로컬 모델을 복사해 재사용(재다운로드 회피) |
| 참조(reference) 오디오 선택 | 3~10초 구간 중 6초에 가장 가까운 조각을 ASR 텍스트와 함께 자동 선택 | GPT-SoVITS 공식 권장 레퍼런스 길이(3~10초)에 맞춤 |

**진행 중 발견한 문제 4가지 (전부 수정함)**
1. **1a/1c 산출물 병합 누락**: `all_parts=1`이어도 `1-get-text.py`/`3-get-semantic.py`는 항상 `-{i_part}` 접미사가 붙은 파일로 저장하는데, 학습 스크립트는 접미사 없는 파일명을 기대함. webui.py의 `open1abc`가 내부적으로 병합하는 로직을 우리도 동일하게 구현해야 했음 (처음엔 누락되어 semantic 파일 없음 에러 발생) → `_prepare_dataset()`에 병합 로직 추가.
2. **가중치 저장 디렉토리 미생성**: `SoVITS_weights_v2/`, `GPT_weights_v2/` 폴더가 미리 없으면 학습 마지막에 최종 가중치를 저장하다 `FileNotFoundError` 발생(GPT는 학습 자체가 죽고, SoVITS는 이상하게도 정상 종료 코드를 반환하며 조용히 저장 실패). webui.py는 자체 시작 시 이 폴더들을 미리 만들어두지만 우리는 스크립트만 직접 호출하므로 직접 `mkdir` 필요 → 두 학습 함수 시작 부분에 추가.
3. **이전 체크포인트로 인한 재실행 깨짐**: 실패했던 이전 시도의 체크포인트(`logs/{profile_id}/logs_s1_v2/`, `logs_s2_v2/`)가 남아있으면 학습 스크립트가 자동으로 이어받으려 시도하는데, PyTorch 2.6부터 `torch.load` 기본값이 `weights_only=True`로 바뀌면서 `pathlib.WindowsPath` 등이 포함된 체크포인트를 못 읽어 `UnpicklingError`로 깨짐. 우리 파이프라인은 "항상 처음부터 재학습"을 전제로 하므로 각 학습 함수 시작 시 이전 체크포인트 디렉토리를 지우도록 수정.
4. **`jieba_fast` 컴파일 실패**: STEP 0에서는 "한국어만 쓰니 중국어 의존성(`jieba_fast`)은 동적 임포트라 안 로드된다"고 판단했었는데, 이는 **데이터셋 준비 단계(`text/cleaner.py`)에는 맞지만 실제 TTS 추론 단계(`TTS_infer_pack/TextPreprocessor.py`)는 `text.chinese`를 무조건 즉시 임포트**해서 `jieba_fast`가 반드시 필요함이 드러남. Windows에서 `pip install jieba_fast`는 Visual Studio 빌드 환경을 못 찾아 컴파일 실패(VS Build Tools가 설치돼 있음에도) → API가 동일한 순수 파이썬 `jieba`(이미 설치돼 있었음)로 위임하는 shim 패키지(`jieba_fast/__init__.py`, `jieba_fast/posseg.py`)를 venv site-packages에 직접 작성해 해결. **주의**: 이 shim은 venv 로컬 파일이라 `.gitignore`(`.venv/`)로 제외되어 git에 없음 — venv를 새로 만들 경우 이 STEP의 README를 참고해 동일하게 재작성해야 함.

**검증 결과 요약**
- 등록 전체 파이프라인(슬라이싱 3.9s → ASR 63.5s → 1a 25.5s → 1b 23.9s → 1c 19.1s → SoVITS 학습 375.0s → GPT 학습 115.9s → 검증 합성 50.7s) 끝까지 에러 없이 완주
- 결과물: `voice_profiles/minjae/{gpt_weight.ckpt(148MB), sovits_weight.pth(81MB), ref_audio.wav, ref_text.txt, test_synthesis.wav}`, `voice_profiles/registry.json`에 메타데이터 기록됨
- 검증 문장 "안녕, 테스트야" 합성 결과: 1.58초 wav 정상 생성 (32kHz mono 16bit) — **음질/유사도는 아직 사람이 직접 들어보지 않음, 사용자 확인 필요**

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- `.venv`를 재생성하면 `jieba_fast` shim도 다시 만들어야 함 (위 이슈 4 참고).
- `register_profile()`을 같은 profile_id로 재실행하면 이전 체크포인트를 지우고 항상 처음부터 재학습함 (이슈 3 수정 반영) — 의도적 동작이며 부분 재개(resume) 기능은 없음.
- 여전히 STEP 6 진입 전 Qwen2.5-7B + bnb-4bit 실시간 처리량 실측 필요 (이월된 이슈).
- **클론 음성 품질은 사용자가 직접 청취 확인 완료 (2026-07-27)** — STEP 5로 진행 승인됨.

---

### STEP 5. TTS 서비스 구현 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `server/tts_service.py` — `load_model()`, `synthesize_stream(text, profile_id)` 실제 구현
- `server/config.py` — `TTS_API_HOST/PORT`, `TTS_MEDIA_TYPE`, `TTS_MIN_CHUNK_LENGTH`(16), `TTS_OVERLAP_LENGTH`(2) 확정
- `scripts/test_tts_temp.py` — 임시 검증 스크립트

**설계 결정**
- GPT-SoVITS `api_v2.py`를 서버 프로세스가 관리하는 **상주 백그라운드 프로세스**로 기동하고, 합성 요청마다 HTTP 스트리밍(`GET /tts`, `streaming_mode=true`)으로 오디오 청크를 받아오는 구조로 구현. 같은 프로세스 안에서 `TTS_infer_pack`을 직접 import하는 대신 이 방식을 택한 이유: STEP 4에서 이미 subprocess 방식(별도 프로세스, 별도 cwd/PYTHONPATH)이 검증됐고, GPT-SoVITS 자체 코드가 cwd 상대경로 가정이 많아 우리 FastAPI 서버 프로세스에 직접 얹으면 충돌 위험이 큼.
- 화자 전환은 프로세스 재기동 없이 `/set_gpt_weights`, `/set_sovits_weights`로 가중치만 교체 (1.2~1.4초 소요, 실측).
- `media_type=raw`로 요청해 wav 헤더 없는 순수 int16 PCM 청크로 받음 — 이후 파이프라인(WebSocket 송신 등)에서 바로 사용 가능하도록.

**검증 결과 요약**
- 서버 기동: 18.1s (최초 1회, 이후 재사용)
- VRAM 실사용량: **1.68GB** (`nvidia-smi` 전체 GPU 사용량 기준 — 이 머신은 Windows WDDM 드라이버라 `--query-compute-apps`로 프로세스별 실측이 안 됨을 확인, STT처럼 `torch.cuda.memory_allocated()`도 별도 프로세스라 못 씀) — VRAM 예산(TTS 1.5~2.5GB) 이내
- 화자 가중치 교체: 1.2~1.4s
- **TTS 첫 청크 도착: 4.4~5.2초** (2회 측정) — **목표(1초 이내)를 크게 초과함**. 텍스트 2문장(`cut5`로 분리)에 대해 총 2개 청크, 전체 오디오 4.8초 생성.
- 생성 오디오: `voice_profiles/minjae/tts_stream_test.wav` (4.8초, 32kHz mono 16bit) 정상 재생 가능한 파일로 확인

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- **TTS 첫 청크 지연(4.4~5.2s)이 목표(1s)의 4~5배** — 병목 원인이 명확치 않음(GPT 토큰 생성? SoVITS 보코더? bert/hubert 특징 추출?). STEP 7(파이프라인) 또는 STEP 11에서 단계별 프로파일링으로 원인을 짚어야 함. 현재 `min_chunk_length=16`/`overlap_length=2`는 공식 기본값 그대로라 아직 튜닝 여지가 있음 — `min_chunk_length`를 줄이면 첫 청크는 빨라지되 품질이 떨어질 수 있어 트레이드오프 확인 필요.
- STT(2~3GB 예산 중 1.97GB 실사용) + TTS(1.68GB) 합산 시 약 3.65GB — 아직 LLM(STEP 6) 로드 전이라 최종 VRAM 합산 여유는 LLM 실측 후 재확인 필요.
- 여전히 STEP 6 진입 전 Qwen2.5-7B + bnb-4bit 실시간 처리량 실측 필요 (이월된 이슈).

---

### STEP 6. LLM 서비스 구현 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `server/llm_service.py` — `load_model()`, `generate_stream(session_id, user_text)` 실제 구현, `PERSONA_SYSTEM_PROMPT` 상수
- `server/session_manager.py` — 세션별 히스토리 관리(`create_session`/`get_history`/`append_turn`/`reset_history`) 실제 구현, 최근 8턴 슬라이딩 윈도우
- `scripts/test_llm_temp.py` — 임시 검증 스크립트 (5턴 대화 시뮬레이션 + 처리량/VRAM 실측)

**설계 결정**
- `bitsandbytes` 4bit(nf4, double quant, compute_dtype=float16)로 로드, `device_map="cuda"` — 가이드 원안 그대로.
- 스트리밍은 `TextIteratorStreamer` + 별도 스레드로 `model.generate()` 실행. 문장 분리는 누적 버퍼를 매 토큰마다 `kss.split_sentences()`로 잘라, 마지막(아직 안 끝났을 수 있는) 문장을 제외한 완성 문장들만 즉시 `yield`하는 방식으로 구현 (kss 자체는 스트리밍 API가 없어 버퍼 재분할 방식으로 우회).
- 히스토리는 프로세스 메모리에만 보관(재시작 시 초기화) — 영속화는 범위 밖으로 판단, 필요 시 추후 검토.

**검증 결과 요약 (5턴 대화 시뮬레이션)**
| 항목 | 실측값 | 비고 |
|---|---|---|
| 모델 로드 시간 | 15.1s | 4bit 양자화 로드 포함 |
| **VRAM 실사용량** | **5.21GB** | `torch.cuda.memory_allocated()` — STT/TTS와 달리 LLM은 같은 프로세스에서 PyTorch 텐서로 직접 로드되므로 이 지표가 정확함 |
| 첫 토큰 지연 | 약 1.1~2.6s (턴마다 편차 있음) | |
| 평균 처리량 | **11.8 tok/s** | 5턴 합산 225토큰 / 19.1s |
| 턴당 총 소요 | 1.8~4.7s | 문장 2~3개로 나뉘는 경우가 많아 마지막 문장까지는 더 걸림 |
| 세션 히스토리 | 정상 동작 | 5턴 동안 user+assistant 총 10개 메시지 정확히 누적, 슬라이딩 윈도우(8턴) 아직 미도달 상태라 잘림 없음 |

**🚨 심각한 문제 2가지 — STEP 7로 넘어가지 않고 여기서 멈춤**

1. **VRAM 예산 초과 (하드 스톱, 가이드 규칙 3 해당)**: STT 1.97GB + TTS 1.68GB + LLM 5.21GB = **8.86GB**, 예산(8GB)과 **이 GPU의 실제 물리 VRAM(7.99GB)을 모두 초과**함. STEP 8에서 세 모델을 동시에 상주시키면 CUDA OOM으로 죽을 게 거의 확실함. 참고로 `config.py`에 박아둔 서브 예산(STT 3 + LLM 5 + TTS 2.5 = 10.5GB)이 애초에 총 예산 8GB보다 컸던 것도 이번에 드러남 — STEP 0 설계 단계의 낙관적 추정이 실측과 안 맞았음.
2. **LLM 응답에 중국어가 섞여 나옴**: 5턴 중 2~3턴에서 응답 중간부터 중국어 문장이 섞여 나옴 (예: "졸림이 느껴질 때는 반드시 휴憩一下，让眼睛休息一下。试试停车休息一下..."). Qwen2.5는 다국어 모델이라 별도 언어 고정 지시 없이는 코드스위칭이 발생할 수 있음이 실측으로 확인됨 — 안전 알림을 전달해야 하는 상황에서 사용자가 못 알아들을 수 있어 심각한 품질 문제.

**해결 방향 (사용자 결정, 2026-07-27)**: ① LLM을 Qwen2.5-3B-Instruct로 축소(STT/TTS는 이미 검증 완료라 그대로 유지), ② 시스템 프롬프트에 "반드시 한국어로만 답해, 다른 언어/문자 섞지 마" 명시 지시 추가.

**재검증 결과 (Qwen2.5-3B-Instruct + 한국어 고정 지시, 5턴 재시뮬레이션)**
| 항목 | 7B(이전) | 3B(재검증) | 비고 |
|---|---|---|---|
| 모델 로드 시간 | 15.1s | 8.8s | |
| VRAM 실사용량 | 5.21GB | **1.91GB** | |
| VRAM 합산(STT+TTS+LLM) | 8.86GB (초과) | **5.56GB** (예산 8GB 대비 2.44GB 여유) | ✅ 해결 |
| 평균 처리량 | 11.8 tok/s | 9.0 tok/s | 모델이 작아졌는데도 소폭 하락 — 측정 변동성으로 추정, 심각한 문제 아님 |
| 중국어 혼입 | 5턴 중 2~3턴에서 발생 | **5턴 전부 한국어만 출력** | ✅ 해결 (시스템 프롬프트 지시로 해결) |

**재검증 중 새로 발견한 이슈 2가지 (성격이 달라 구분함)**

1. **[실시간성 이슈 — 경미하지 않음] 문장수 규칙 미준수**: 3B 모델이 "1~2문장으로 답해"라는 규칙을 잘 안 지킴 — 실제로는 턴마다 3~4문장으로 응답 (7B보다 지시 따르기(instruction-following) 능력이 떨어지는 전형적인 트레이드오프로 추정). 이게 단순 품질/스타일 문제가 아닌 이유: **문장 수가 늘어나면 그만큼 TTS가 합성해야 할 텍스트 양과 실제 발화(재생) 시간이 늘어나서, 사용자가 응답을 다 듣기까지의 전체 지연이 커진다.** 실제로 턴당 총 소요 시간이 5~7.4s로 늘어남(7B는 1.8~4.7s) — 여기에 TTS 첫 청크 지연(4~5s)까지 더해지면 "발화 종료 후 2초 이내 응답"이라는 프로젝트 핵심 목표를 구조적으로 못 맞추게 됨. **STEP 7 파이프라인 조립 전에 우선 튜닝 필요** (프롬프트에 few-shot 예시 추가, `max_new_tokens` 축소, 문장수 위반 시 재시도 등).
2. **[톤 일관성 이슈, 경미] 존댓말/반말 혼용**: 한 응답 안에서 존댓말("하셨나요")과 반말("안전이야")이 섞이는 경우 관찰됨. 실시간성과는 무관한 순수 스타일 문제라 STEP 11 전에 여유 있게 검토해도 무방.

---

### STEP 7. 파이프라인 오케스트레이션 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `server/pipeline.py` — `run_pipeline`(오디오 입력, STT부터), `run_text_turn`(텍스트 입력, LLM부터), `handle_barge_in` 실제 구현
- `server/llm_service.py` — `generate_stream`에 `cancel_event` 파라미터 추가, `StoppingCriteria` 기반 즉시 중단 지원 (barge-in용)
- `server/config.py` — `DEFAULT_VOICE_PROFILE_ID`("minjae"), `CACHED_ALERTS_DIR`, `DEFAULT_FALLBACK_ALERT_TEXT`, `DEFAULT_FALLBACK_ALERT_PATH` 추가
- `cached_alerts/default_alert.wav` — 기본 안전 경고음 실제 합성 (정식 문구 목록/manifest.json은 STEP 9에서 별도 작성 예정, 여기서는 폴백 로직 검증용으로 하나만 미리 준비)
- `scripts/test_pipeline_text.py` — 검증 스크립트 (정상 흐름 + 폴백 3종 시나리오)

**설계 결정**
- 첫 응답까지의 시간만 타임아웃을 건다 (`_iter_with_first_item_timeout` 헬퍼: 제너레이터의 첫 아이템만 큐 타임아웃으로 기다리고, 그 이후는 스트림을 그대로 흘려보냄) — 가이드가 요구하는 "단계별 타임아웃"이 스트리밍 지속 속도가 아니라 "첫 응답까지의 시간"이라는 취지에 맞춤.
- barge-in 취소는 세션별 `threading.Event`로 구현. LLM은 `StoppingCriteria`로 다음 디코딩 스텝에서 실제로 생성을 멈추게 했지만(진짜 "즉시" 중단), TTS는 별도 프로세스(api_v2.py)의 HTTP 스트리밍이라 우리 쪽에서 소비를 멈추는 것만 보장되고 서버 쪽 연산 자체가 즉시 멈추는 건 아님 — 알려진 한계로 코드 주석에 남겨둠.
- `run_text_turn`(텍스트 입력)과 `run_pipeline`(오디오 입력, 내부적으로 STT 실행 후 `run_text_turn` 재사용)을 분리해 STT 없이도 LLM→TTS 체인을 독립적으로 테스트할 수 있게 함 (가이드의 `test_pipeline_text.py` 요구사항과 일치).

**검증 결과 요약**
- **[중요] 콜드스타트 함정 발견**: 모델을 미리 로드(워밍업)하지 않고 파이프라인을 바로 호출하면, LLM/TTS 최초 로딩 시간(수 초~수십 초)이 "첫 응답 타임아웃"에 그대로 잡혀 정상 케이스도 전부 폴백으로 빠지는 현상을 실측으로 확인. STEP 8에서 서버 시작 시 반드시 모델을 미리 로드해둬야 함(가이드 원안에도 이미 명시돼 있었음) — 이번에 그 이유를 실측으로 증명한 셈.
- **[중요] LLM+TTS 동시 실행 시 GPU 경합 발견**: "정상 흐름" 테스트(타임아웃을 15초로 넉넉하게 풀고 측정)에서, LLM이 두 번째 문장을 백그라운드 스레드로 계속 생성하는 동안 TTS가 첫 번째 문장을 합성했는데 **TTS 첫 청크가 11.7초**나 걸림 (STEP 5에서 TTS 단독으로 쟀을 때는 4.4~5.2초였음). LLM 디코딩과 TTS 합성이 동시에 GPU를 쓰면 서로 느려진다는 걸 처음으로 실측 확인 — STEP 5에서 원인 미상으로 남겨뒀던 "TTS 첫 청크가 왜 이렇게 느린가"의 유력한 원인 중 하나로 보임. STEP 11에서 정밀 프로파일링 필요.
- 정상 흐름(넉넉한 타임아웃): 전체 23.32초 동안 실제 합성 오디오(9.32초 분량) 정상 생성 확인 — LLM 스트리밍→문장별 TTS 호출→콜백 전달까지 오케스트레이션 배선 자체는 올바르게 동작함.
- 실제 설정값(2초 타임아웃)으로 같은 문장 재현 → 예상대로 타임아웃 발동, 2.01초 만에 폴백 경고음 전달 (안전 측면에서는 오히려 바람직한 동작 — "느리면 반드시 폴백"이 확인됨).
- TTS 강제 예외 주입 → 폴백 정상 작동 (2.02초).
- LLM 강제 지연 주입 → 타임아웃 정상 작동 (2.02초).
- 4가지 시나리오 전부 PASS (`scripts/test_pipeline_text.py` 자체 assert 포함).

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- **LLM 첫 문장 타임아웃(2.0s)이 실측 지연시간(보통 1~4초, 길면 8초대)보다 짧아 실제 상황에서도 자주 폴백이 걸릴 것으로 예상됨.** 가이드에 "STEP 11 측정 후 조정"이라고 명시돼 있어 지금 건드리지 않았지만, STEP 11까지 갈 필요 없이 이미 데이터가 충분히 쌓여있어 STEP 11 초반에 우선적으로 재조정 권장.
- LLM+TTS GPU 경합 문제는 barge-in이 없는 일반 턴에서도 그대로 발생함(LLM이 다음 문장을 생성하는 동안 이전 문장 TTS가 진행되는 구조라 항상 동시 실행됨) — STEP 6에서 지적한 "LLM 문장수 초과" 이슈와 맞물려 지연시간을 더 악화시킴. STEP 11 프로파일링 시 우선순위 높게 다룰 것.
- barge-in의 TTS 쪽 취소는 "서버 프로세스 연산 즉시 중단"까지는 보장 못 함(위 설계 결정 참고) — STEP 10(클라이언트) 실제 테스트에서 체감상 문제가 되면 api_v2.py 쪽 취소 API 추가를 검토.
- `cached_alerts/default_alert.wav`는 STEP 7 검증용으로 하나만 만든 임시 산출물 — STEP 9에서 정식 문구 목록과 함께 재생성/정리 예정.

---

### STEP 7 재검증 (2026-07-28) — 실시간성 목표 0/7건 달성 원인 진단 및 수정

**배경**: `scripts/test_conversation_latency_temp.py`로 실제 발화 7건을 재생했을 때 7건 전부 안전 폴백만 재생되는 문제가 발견됨. "GPU 경합"으로 뭉뚱그리지 않고 숫자로 원인을 확인한 뒤 수정하라는 요청에 따라 아래 순서로 진행.

**1) 진단 (수정 전)** — `scripts/diagnose_latency_temp.py`로 STT/LLM/TTS를 개별·조합 조건으로 반복 측정:

| 조건 | 첫 응답 지연 |
|---|---|
| STT 단독 (1.4~4.2초 발화) | 0.63~0.71초 |
| TTS 단독 (LLM 미로드, 5회) | 평균 0.76초 (0.59~0.95초) — **1회차 "34.3초"는 이전 진단 스크립트의 타이머 버그(모델 로드+워밍업 시간을 첫 호출 시간에 합산)였음. 정정.** |
| TTS + LLM 로드(유휴) | 평균 0.72초 |
| TTS + LLM 실제 생성 중 (단발 호출) | 평균 0.81초 — 유휴 대비 거의 차이 없음 |

**핵심 정정**: 단발성 TTS 호출은 LLM 동시 실행 여부와 무관하게 거의 일정(0.72~0.81초). STEP 7 원안의 "LLM+TTS 동시 실행 시 GPU 경합으로 11.7초"라는 결론은 이번 정밀 재측정으로는 재현되지 않음 — 실제 문제는 GPU 커널 경합이 아니라 **① LLM이 페르소나 규칙(1~2문장)을 어기고 3~4문장을 생성해 TTS 호출이 턴당 여러 번 누적되는 것**, 그리고 **② (재검증 중 새로 발견) TTS 서브프로세스가 Windows 한국어 로캘의 cp949 콘솔 인코딩을 상속받아, GPT-SoVITS 내부의 중국어 디버그 `print()`(`TTS_infer_pack/TTS.py:1092`)가 실행될 때마다 `UnicodeEncodeError`로 스트리밍 응답이 중간에 끊기는 것**(`Response ended prematurely`)이었음 — STEP 9의 NLTK 버그와는 별개의, 이번에 새로 발견한 원인.

**2) 적용한 수정**
1. **LLM 문장수 하드 제약** (`server/llm_service.py`): 프롬프트 지시만으로는 3B 모델이 규칙을 계속 어겨서, `max_new_tokens`를 200→80으로 낮추고, `MAX_SENTENCES_PER_TURN=1`을 코드 레벨에서 강제. barge-in용 `cancel_event`와 문장수-제한용 내부 이벤트(`sentence_limit_event`)를 분리해, 문장수 제한으로 생성을 멈춰도 `pipeline.py`가 이를 barge-in으로 오인해 TTS를 건너뛰지 않도록 함.
2. **TTS 호출 횟수 최소화**: 1번의 자연스러운 결과로 턴당 TTS 호출이 항상 1회로 줄어듦 (검증 결과 문장수 1개 준수 7/7).
3. **타임아웃 유지**: `TIMEOUT_STT_SEC=3.0` / `TIMEOUT_LLM_FIRST_SENTENCE_SEC=5.0` / `TIMEOUT_TTS_FIRST_CHUNK_SEC=3.0` 그대로 유지 (변경 없음).
4. **한국어 후처리** (`server/text_postprocess.py`, 신규): TTS 입력 직전에 (a) 한글/숫자/기본 문장부호 외 문자(중국어·영어 글리치) 제거, (b) `km/kg/%` 등 숫자+단위 축약형을 한글 표기로 정규화, (c) 문장부호 주변 띄어쓰기 최소 보정을 적용. **`pykospacing` 같은 딥러닝 기반 띄어쓰기 교정기는 tensorflow 의존성 추가 위험이 커서 채택하지 않고 규칙 기반으로 대체함** — 필요시 향후 검토 대상으로 남김. GPT-SoVITS 자체는 한국어(`text_lang=ko`) 경로를 쓰고 있어 교체는 검토하지 않았음.
5. **(신규 발견 버그 수정)** `server/voice_profile.py`의 `_pythonpath_env()`에 `PYTHONIOENCODING=utf-8`을 추가해 TTS 서브프로세스가 cp949로 죽는 문제를 해결.

**3) 재검증 결과** — 동일한 7개 발화 구간으로 재측정 (`scripts/test_conversation_latency_temp.py`, VAD 추출 로직은 `_VoiceSession`이 STEP 지침에 따라 주석 처리된 뒤라 스크립트에 인라인으로 이식):

| 트라이얼 | 발화 길이 | STT | LLM 첫 문장 | TTS 첫 청크 | 첫 응답까지 | 결과 | 문장수 |
|---|---|---|---|---|---|---|---|
| 1 | 1.44s | 1.46s | 2.15s | 1.64s | 5.33s | 정상 | 1 |
| 2 | 2.53s | 0.95s | (5.0s 타임아웃) | - | 5.97s | **폴백** (LLM 첫 문장 타임아웃) | 0 |
| 3 | 2.14s | 1.17s | 2.52s | 2.56s | 6.29s | 정상 | 1 |
| 4 | 2.24s | 0.91s | 1.86s | 2.31s | 5.10s | 정상 | 1 |
| 5 | 2.75s | 1.28s | 4.65s | (3.0s 타임아웃, 실제 4.26s) | 8.96s | **폴백** (TTS 첫 청크 타임아웃) | 1 |
| 6 | 2.53s | 1.27s | 4.21s | (3.0s 타임아웃, 실제 4.15s) | 8.54s | **폴백** (TTS 첫 청크 타임아웃) | 1 |
| 7 | 3.52s | 1.51s | 2.20s | 2.20s | 5.95s | 정상 | 1 |

**요약**: 평균(폴백 제외) **5.67초**, 최대 6.29초, 최소 5.10초 / **목표(2초 이내) 달성 0/7** / **폴백 발생 3/7** (이전 7/7에서 개선) / **문장수 1개 준수 7/7**(이전 위반 다수 → 완전 해결) / 7건 전부 한국어, 눈에 띄는 다국어 혼입 없음(후처리로 제거 확인 — 트라이얼 3에서 LLM 원문에 중국어 글리치 "遥遥"가 섞여 나왔으나 TTS 입력 단계에서 정상 제거되고 응답 자체는 성공함).

**목표 미달성에 대한 솔직한 평가**: 문장수 제약(①)과 인코딩 버그(②) 수정으로 폴백은 크게 줄고(7/7→3/7) 문장수 위반은 완전히 사라졌지만, **"정상 응답"으로 분류된 트라이얼조차 전부 5~6초대**로 2초 목표에 크게 못 미침. 단계별 실측(STT 0.9~1.5s + LLM 첫문장 1.9~2.5s + TTS 첫청크 1.6~2.6s)을 더해보면 정상 케이스에서도 구조적으로 5초 안팎이 나오는 게 정상 — 즉 이번에 요청받은 두 가지 버그(다문장 누적, 인코딩 크래시)를 고쳐도 **2초 목표는 애초에 이 LLM(3B)+TTS(GPT-SoVITS) 조합 + 이 GPU에서는 달성 불가능한 구조적 한계**로 보임. 남은 폴백 3건 중 2건(트라이얼 5, 6)은 LLM 첫 문장이 4.2~4.6초로 느렸던 턴에서 TTS도 같이 느려진(4.15~4.26초) 상관관계가 관찰되나, 표본이 2건뿐이라 재현성 있는 인과관계로 단정하지 않음 — 추가 표본이 필요.

**다음 단계 제안 (사용자 확인 필요)**: 2초 목표를 유지하려면 ⓐ 더 작거나 양자화 폭이 큰 LLM/추측 디코딩으로 첫 토큰 지연 자체를 줄이거나, ⓑ 문장 전체가 아니라 단어/청크 단위로 TTS를 먼저 트리거하는 스트리밍 아키텍처 전환이 필요해 보임(현재는 "문장 하나 완성 → TTS 시작" 구조라 문장 생성 시간이 그대로 응답 지연에 더해짐). 이는 이번 요청 범위(버그 수정)를 넘어서는 아키텍처 변경이라 진행 여부는 사용자 판단이 필요함.

---

### STEP 8. WebSocket 서버 및 REST 엔드포인트 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `server/main.py` — FastAPI 앱, `startup` 이벤트에서 STT→LLM→TTS 순서로 모델 로드, `/health` 실제 구현
- `server/websocket_handler.py` — `/ws/voice`(연결당 세션+VAD 상태 관리, 오디오 프레임 버퍼링, 파이프라인 실행, 응답 송신), `/register-voice`(업로드 크기 제한 + 백그라운드 스레드로 화자 등록 트리거) 실제 구현
- `server/audio_utils.py` — `bytes_to_ndarray`, `ndarray_to_bytes`, `int16_to_float32` 실제 구현
- `server/config.py` — `WS_HOST/PORT`, `MAX_UPLOAD_SIZE_BYTES` 추가
- `server/pipeline.py` — **버그 수정**: 타임아웃/예외로 폴백을 탈 때도 `cancel_event`를 세팅하도록 변경 (아래 발견한 문제 참고)
- `scripts/test_websocket_temp.py` — 검증 스크립트 (서버 기동 → WebSocket 연결 → 오디오 스트리밍 → 응답 수신)

**설계 결정**
- WebSocket 연결 하나당 `_VoiceSession` 인스턴스(VAD 상태 + 발화 구간 버퍼)를 두고, 수신 바이트를 512샘플(VAD 프레임 크기) 단위로 잘라 처리 — 임의 크기로 오는 WS 메시지와 VAD의 고정 프레임 크기 요구사항 사이를 버퍼링으로 이어줌.
- `pipeline.run_pipeline`(동기 함수, 내부적으로 스레드 이용)을 이벤트 루프에서 직접 호출하면 다른 연결을 블로킹하므로 `starlette.concurrency.run_in_threadpool`로 스레드풀에 위임. 합성 오디오를 클라이언트로 보내는 콜백은 워커 스레드에서 실행되므로 `asyncio.run_coroutine_threadsafe`로 이벤트 루프에 다시 넘겨 `websocket.send_bytes`를 호출.
- `/register-voice`는 화자 등록이 수 분~십수 분 걸릴 수 있어(STEP 4 실측) 동기로 기다리지 않고 백그라운드 스레드로 트리거 후 즉시 202류 응답 반환.

**검증 중 발견한 문제 2가지**

1. **[테스트 스크립트 버그] 더미 오디오 준비 실수**: 처음에 `stt음성파일.wav`의 앞 3.5초를 "발화 구간"으로 가정하고 잘라 보냈는데, 실제로는 이 구간이 거의 무음(최대 진폭 0.04)이라 VAD가 발화 시작을 전혀 감지하지 못해 파이프라인이 한 번도 안 돎(응답 0개, 에러도 없음 — 조용히 아무 일도 안 일어남). 진폭을 프레임 단위로 스캔해서 실제 발화가 3.5초 지점부터 시작함을 확인하고 구간을 3.3~7.5초로 수정해 해결. (VAD/파이프라인 자체는 정상이었고, 순전히 테스트 스크립트가 잘못된 구간을 잘랐던 것.)
2. **[실제 코드 버그, 수정함] 폴백 시 LLM 생성 스레드가 취소 안 됨**: `handle_barge_in()`이 호출될 때만 `cancel_event`를 세팅하고 있었는데, **타임아웃/예외로 자체적으로 폴백을 탈 때는 이 이벤트를 세팅하지 않아서**, 이미 시작된 `model.generate()` 백그라운드 스레드가 계속 돌아감. 실측 로그에서 한 발화의 파이프라인이 실패해 폴백을 재생한 뒤에도, 그 발화의 LLM 문장 완성 로그가 다음 발화 처리와 뒤섞여 계속 찍히는 걸 확인함 — GPU를 불필요하게 계속 점유하고, 다음 턴의 LLM 호출과 리소스를 다투게 됨. `run_text_turn`의 예외 처리 블록에서 `cancel_event.set()`을 호출하도록 수정. 수정 후 재검증 시 `"barge-in으로 LLM 생성 중단됨"` 로그가 실제로 찍히는 걸 확인함(고아 스레드가 다음 스텝에서 정상적으로 멈춤).

**검증 결과 요약**
- `/health`: 모델 로드 상태(`stt`/`llm`/`tts` 전부 `true`)와 VRAM을 정상 반환.
- **STT+LLM+TTS를 `main.py`로 처음 동시에 실제 기동 — VRAM 5.74GB** (예산 8GB 이내, STEP 6에서 개별 합산 계산했던 5.56GB와 거의 일치해 신뢰도 높음).
- WebSocket 엔드투엔드: 실제 발화(약 4.2초, 자연스러운 pause로 2개 발화 구간으로 나뉨) 전송 → VAD가 2번 SPEECH_ENDED 감지 → 파이프라인이 순차로 2번 실행 → 오디오 청크 2개 정상 수신 → `logs/ws_test_response.wav`로 저장 확인 (둘 다 실제 대화 latency가 타임아웃을 초과해 폴백이 재생됨 — 이미 알려진 이슈이며 왕복 배선 자체는 정상 동작).
- `/register-voice`는 업로드 크기 제한과 백그라운드 트리거 로직만 구현하고, 실제 업로드 테스트는 아직 안 함 (STEP 10 클라이언트 연동 시점에 같이 검증 예정).

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- 위에서 고친 cancel_event 버그는 barge-in뿐 아니라 "고아 백그라운드 스레드가 남는 모든 경우"에 대한 근본 대책이 아니라 LLM 쪽에만 적용됨 — TTS 쪽(별도 프로세스)은 여전히 서버 연산 즉시 중단을 보장 못 하는 한계가 있음(STEP 7과 동일).
- `/register-voice`는 미검증 상태 — STEP 10에서 실제 파일 업로드로 확인 필요.
- ~~GPU가 계속 바쁠 때 TTS HTTP 스트림이 "Response ended prematurely"로 중간에 끊기는 사례를 관찰함~~ → **[STEP 9에서 정정]** GPU 경합이 아니라 NLTK 영어 태거 데이터 누락이 원인이었음. 상세는 STEP 9 참고.

---

### STEP 9. 알림용 캐시 오디오 생성 (완료: 2026-07-27)

**새로 생성/수정한 파일**
- `scripts/generate_cached_alerts.py` — `ALERT_PHRASES`(예시 4개) 정의, `generate_all(profile_id)` 실제 구현: 문구 일괄 합성 → `cached_alerts/{alert_id}.wav` 저장 → `manifest.json` 기록
- `cached_alerts/{default_alert,mild_warning,rest_area_suggestion,urgent_warning}.wav`, `cached_alerts/manifest.json` — 실제 산출물

**문구 목록**: 아직 정식 리스트가 없어(2026-07-27 기준) 가이드 원안대로 예시 4개로 진행. 실제 문구가 정해지면 `ALERT_PHRASES`만 교체하고 재실행하면 됨.
| alert_id | 문구 |
|---|---|
| default_alert | 졸음이 감지됐어요, 안전한 곳에 정차하세요 |
| mild_warning | 졸음이 좀 느껴지는 것 같아, 창문 열고 환기 한번 해볼까? |
| rest_area_suggestion | 졸음 감지됐어, 3km 앞 휴게소로 안내할게 |
| urgent_warning | 많이 졸려 보여, 지금 바로 안전한 곳에 정차해서 좀 쉬어야 해 |

**🔍 중요한 버그 발견 및 수정: 영문 혼입 텍스트가 TTS 서버를 죽임**

`rest_area_suggestion`("3km 앞 휴게소") 합성이 매번 정확히 같은 지점에서 `Response ended prematurely`(`ChunkedEncodingError`)로 실패했다. 처음엔 STEP 7/8에서 관찰했던 "GPU 경합" 탓으로 추정했지만(LLM 없이 TTS만 연속 호출하는 이 스크립트에서도 재현되는 걸 보고 그 가설이 틀렸다는 걸 알아챔), `requests`에 `Connection: close`를 걸어봐도 동일하게 실패해 연결 재사용 문제도 아니었다. **api_v2.py 서버 로그(`logs/gpt_sovits_api.log`)를 직접 열어보고서야 진짜 원인을 확인**:

- "3km"의 "km" 때문에 GPT-SoVITS 텍스트 클리너가 이 구간을 영어로 판단 → 영어 g2p(`text/english.py`)가 NLTK `pos_tag`를 호출 → `averaged_perceptron_tagger_eng` 리소스가 이 환경에 없어서 `LookupError` 발생 → 서버가 그 요청 처리 중 예외로 스트림을 끊음 → 클라이언트 쪽엔 그냥 "응답이 중간에 끊겼다"로만 보임(원인 정보가 전혀 전달 안 됨).
- **이걸로 STEP 7(정상 흐름 테스트의 3번째 문장 "차를 멈추고 좀 자otta요!" 실패)과 STEP 8에서 겪었던 "Response ended prematurely" 사례도 재해석 가능** — 둘 다 텍스트에 영문/깨진 문자가 섞여 있었음(LLM이 가끔 산출하는 오탈자성 영문 조각). GPU 경합 때문이 아니라 이 NLTK 버그 때문이었을 가능성이 높음. (GPU 경합으로 인한 "느려짐" 자체는 STEP 7에서 별도로 실측된 값이라 그 발견은 여전히 유효 — 다만 "완전히 끊기는" 실패는 이 버그가 주원인으로 보임.)
- **해결**: `nltk.download('averaged_perceptron_tagger_eng')` 실행 (venv 로컬 `~/AppData/Roaming/nltk_data`에 저장됨 — `.venv` 밖이라 git과 무관하지만, 새 환경에서는 재실행 필요). STEP 4의 `jieba_fast`와 같은 성격의 문제: 다국어 지원용 코드 경로가 한국어 전용 파이프라인에서도 의도치 않게 트리거될 수 있다는 걸 다시 한번 확인.

**검증 결과 요약**
- NLTK 리소스 설치 후 4개 알림 전부 정상 합성 (3.0~5.5초 분량, 첫 청크 0.5~0.7초로 STEP 5/7에서 봤던 것보다 훨씬 빠름 — GPU에 다른 프로세스가 없을 때는 원래 이 정도 속도가 나온다는 뜻이기도 함, GPU 경합 이슈와 대조됨).
- `manifest.json`에 문구/파일명/길이/화자/생성시각 정상 기록.

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- **향후 알림 문구에 영어 단위·숫자 조합(km, %, GPS 등)이나 LLM이 생성하는 텍스트가 들어갈 가능성이 있다면, NLTK 리소스가 없는 새 환경에서 또 같은 버그가 날 수 있음** — README/requirements에 `nltk.download('averaged_perceptron_tagger_eng')`를 환경 셋업 필수 단계로 추가하는 걸 고려 (지금은 STEP 0 문서에는 없음, 사후 발견).
- 실제 알림 문구 목록이 정해지면 `ALERT_PHRASES` 교체 후 재실행 필요.
- GPU 경합으로 인한 TTS 지연(STEP 7) 자체는 이번 발견과 별개로 여전히 미해결 — STEP 11에서 프로파일링 예정.

---

### STEP 10. 클라이언트 스크립트 (코드 구현 완료: 2026-07-27, ⚠️ 실기 테스트에서 미해결 이슈 2건 발견 → STEP 11로 이관)

**새로 생성/수정한 파일**
- `client/mic_client.py` — `capture_and_send(websocket)`(연결 하나에 캡처 오디오 전송), `reconnect_with_backoff(server_url)`(지수 백오프 재연결), `start_capture_and_stream(server_url)`(독립 실행 진입점) 실제 구현
- `client/playback_client.py` — `receive_and_play(websocket)`(지터 버퍼+재생), `reconnect_with_backoff`, `start_playback`, `play_cached_alert(alert_id)`(서버 연결과 완전히 무관하게 로컬 재생) 실제 구현
- `scripts/run_voice_chat_temp.py` — **실기 테스트용** 통합 실행 스크립트 (아래 설계 결정 참고)
- `scripts/test_client_reconnect_temp.py` — 재연결 로직 자동 검증 스크립트

**설계 결정 (가이드 원안과 다르게 간 부분)**
- **문제 발견**: 가이드는 `mic_client.py`/`playback_client.py`를 따로 실행해서 확인하라고 되어 있는데, STEP 8의 `/ws/voice`는 **연결 하나당 세션 하나**를 만드는 구조라, 두 스크립트를 독립적으로 실행하면 서로 다른 세션이 되어 마이크로 보낸 음성이 재생 클라이언트로 절대 전달되지 않음 (서버 코드를 바꾸지 않는 한).
- **해결**: 각 파일은 여전히 `start_capture_and_stream`/`start_playback`로 독립 실행 가능하게 유지하면서(디버깅/단위 확인용), 내부 로직은 `capture_and_send(ws)`/`receive_and_play(ws)`처럼 **이미 연결된 websocket 객체를 받는 형태**로 분리해뒀다. 그리고 실제 "말하면 들리는지" 통합 테스트용으로 `scripts/run_voice_chat_temp.py`를 새로 만들어, 연결 하나를 공유하며 캡처(송신)와 재생(수신)을 `asyncio.gather`로 동시에 돌리게 했다. 이게 실제 사용 시나리오와 일치하는 유일한 실행 방법.
- 지터 버퍼는 첫 `JITTER_BUFFER_MS`(150ms)만큼 모일 때까지 재생을 미루고, 그 이후로는 도착하는 대로 순서대로 재생하는 단순한 방식으로 구현.

**자동으로 검증한 것 (제가 직접 확인함)**
- **재연결 로직**: 더미 WebSocket 서버로 연결→강제 종료→0.5s/1s 지수 백오프 재시도→서버 재시작 후 자동 재연결까지 전 과정을 자동 테스트로 확인. 로그 상 정확히 0.5s, 1.0s 간격으로 재시도하는 것도 확인됨.
- **`play_cached_alert`가 서버 연결과 완전히 무관하게 동작**: WebSocket을 전혀 열지 않고 `default_alert`를 직접 재생 → 3.8초 알림이 예상대로 재생됨(코드 상으로도 이 함수는 `websockets`를 import조차 안 함 — 구조적으로 서버 의존성이 없음을 보장).
- 마이크 입력 장치 인식: 이 개발 노트북에 실제 입력/출력 오디오 장치가 있음을 `sounddevice.query_devices()`로 확인 (배열 마이크, 스피커 등 다수 인식됨).

**⚠️ 제가 직접 검증할 수 없는 것 (사용자 확인 필요)**
- 가이드의 핵심 검증 방법인 **"마이크에 말하면 클론 목소리로 응답이 들리는지"**는 실제 사람이 말하고 들어야 하는 테스트라 제가 대신할 수 없음.
- 실행 방법: ① 서버 기동 `python -m uvicorn server.main:app` (프로젝트 루트에서, 모델 로딩에 30~45초 소요), ② 다른 터미널에서 `python scripts/run_voice_chat_temp.py` 실행, ③ 마이크에 말하고 클론 음성으로 응답이 들리는지 확인. Ctrl+C로 종료.
- 서버를 실행 중에 강제로 껐다 켜면서, 클라이언트가 자동 재연결하는지(로그에 찍힘)와 그 와중에 `play_cached_alert`(또는 실제 알림 트리거)가 영향 없이 동작하는지도 함께 확인 권장.
- **현재 알려진 지연시간 이슈(STEP 6~9)를 감안하면 응답이 상당히 느리게(수 초~십수 초) 들릴 수 있음** — 이건 버그가 아니라 이미 기록된 미해결 이슈들(LLM 문장수/GPU 경합/타임아웃 설정) 때문이니 참고.

**🧑‍💻 사용자 실기 테스트 결과 (2026-07-27)**

실제로 서버(`main.py`) + `scripts/run_voice_chat_temp.py`를 띄워서 마이크/스피커로 테스트해봄. 두 가지 문제가 발견되어 아직 정상적인 대화 확인은 못함:

1. **음향 피드백(에코) 루프 의심**: 노트북 마이크가 자기 스피커에서 나오는 TTS 응답을 다시 주워듣고, VAD가 이를 새 발화로 인식해 STT→LLM→TTS를 다시 트리거 → 그 응답을 또 마이크가 줍는 식으로 반복될 수 있음. barge-in 지원을 위해 서버가 재생 중에도 항상 마이크를 듣도록 설계돼 있는데, 마이크+스피커가 한 기기에 붙어있는 로컬 테스트 환경에서는 이 구조가 그대로 자기 피드백에 빠질 수 있음. 실제 로그에서 사용자가 말을 안 걸었는데도 파이프라인이 연달아 재트리거되는 정황 확인됨(폴백 재생 직후 바로 다음 파이프라인이 이미 진행 중). **이어폰/헤드폰으로 우회 가능한지는 아직 검증 전** — 확정 원인은 아님, STEP 11 검증 항목으로 남김.
2. **[신규, 미해결] 서버를 두 개(중복) 띄운 상태에서 TTS 음성이 사용자 발화 없이 바로 재생되고 무한 루프로 계속 나옴** — 정확한 재현 조건과 원인 파악 안 됨(포트 충돌로 두 번째 uvicorn/GPT-SoVITS api_v2.py 프로세스가 이상 동작했을 가능성 등 추정 단계). 실기 테스트 시 서버 프로세스가 정확히 하나만 떠 있는지 확인 필요.

**다음 STEP 진행 전 주의사항 / 미해결 이슈**
- 위 실기 테스트가 확인되기 전까지는 STEP 10을 완전히 "끝났다"고 보기 어려움 — 사용자 확인 후 결과를 이 섹션에 추가 기록할 것.
- **[STEP 11 검증 항목으로 이관] 음향 피드백 루프 의심 건**: 이어폰 사용 시 해결되는지, 또는 서버/클라이언트 쪽에 별도 방지 로직(예: TTS 재생 중 일정 시간 동안 VAD 무시, 에코 캔슬레이션 등)이 필요한지 STEP 11에서 검증.
- **[STEP 11 검증 항목으로 이관] 서버 중복 실행 시 TTS 무한 루프 건**: 서버 인스턴스가 2개 이상 떠 있을 때(포트 충돌 포함) 어떤 동작이 일어나는지 재현·원인 분석 필요. 정상 운영 시에는 서버가 항상 하나만 떠야 하므로 심각도는 낮을 수 있으나, 재현 시 무한 루프로 계속 소리가 나는 건 사용자 경험상 문제이니 최소한 "중복 실행 시 명확히 에러를 내고 죽는" 정도의 방어는 검토.
- **[STEP 8에서 이월, 여전히 미완료] `/register-voice`는 이번 STEP에서도 검증 못함** — mic/playback 실기 테스트에 밀려서 실제 파일 업로드 테스트를 못 했음. STEP 11 전에 별도로 확인 필요.
- `client/`의 `MIC_DEVICE`/`PLAYBACK_DEVICE`는 아직 `None`(시스템 기본 장치) — 실제 Jetson/Pi 배포 시 `sd.query_devices()`로 확인한 인덱스로 교체 필요.
- barge-in(AI 응답 중 새로 말했을 때 끊기)은 서버 쪽(STEP 7)엔 구현돼 있지만, 클라이언트가 "응답 재생 중에도 계속 마이크를 듣고 있다가 새 발화를 감지하면 서버에 알리는" 로직은 지금 구조상 이미 되어 있음(마이크는 항상 캡처하고 서버로 계속 보내므로, 서버 쪽 VAD가 재생 중에도 새 SPEECH_ENDED를 감지하면 자연스럽게 barge-in이 트리거됨) — 다만 이 흐름 자체도 아직 실기로는 확인 안 됨(위 피드백 루프 이슈와 뒤엉켜 있을 가능성).

---

## STEP 11 진행 전 체크리스트 (STEP 1~10에서 쌓인 재검증/미해결 항목 총정리)

STEP 11("통합 점검 및 지연시간 리포트")을 시작하기 전에, 지금까지 각 STEP에 흩어져 있던 이슈들을 한곳에 모았다. STEP 11은 이 항목들을 하나씩 확인/해결하면서 진행한다.

### A. 가이드 원문이 STEP 11에 요구하는 것 (그대로 옮김)
1. ✅ 서버 기동 → `/health`로 VRAM/모델 상태 확인 — 완료, 아래 진행 기록 참고.
2. ✅ **알림 케이스**: "트리거→첫 소리"를 별도로 재측정 완료(268~460ms, 1초 이내). 아래 진행 기록 참고.
3. ⏳ **대화 케이스**: 마이크 발화 종료 → 클론 음성 응답까지 2초 이내, 반복 측정 — **이어폰 필요, 보류 중**.
4. ⏳ **barge-in 케이스**: 실기 확인 — **이어폰 필요, 보류 중**.
5. ⏳ 최종 표/병목 보고 — 위 3, 4가 끝나야 완성 가능.

### B. 실기 테스트를 막고 있는 것
1. ✅ **서버 중복 실행 시 TTS 무한 루프** — 원인 확인 및 수정 완료. 아래 진행 기록 참고.
2. ⏳ **음향 피드백(에코) 루프 의심** — **이어폰 필요, 보류 중**.

### C. 타임아웃/지연시간 재조정
1. ✅ `TIMEOUT_STT_SEC` 2.0s → **3.0s**로 조정.
2. ✅ `TIMEOUT_LLM_FIRST_SENTENCE_SEC` 2.0s → **5.0s**로 조정.
3. ✅ `TIMEOUT_TTS_FIRST_CHUNK_SEC` 1.0s → **3.0s**로 조정.
4. ✅ **TTS baseline 지연시간 재확인** — 원인 규명(부분적으로): "워밍업 전 첫 호출"이 유독 느림을 확인, `_warm_up()` 추가로 대응. 아래 진행 기록 참고.
5. ⏳ **LLM+TTS 동시 실행 시 GPU 경합** 정밀 프로파일링 — 워밍업으로 "첫 호출 지연"은 흡수했지만, 동시 실행 경합 자체는 여전히 미해결 (근본 해결은 아키텍처 변경급이라 이번 STEP 11 범위를 넘어감, 지속 이슈로 유지).

### D. 아직 검증 안 된 기능
1. ✅ **`/register-voice` REST 엔드포인트** — 업로드 트리거까지 확인 완료. 아래 진행 기록 참고.
2. ⏳ **barge-in 실기 확인** — **이어폰 필요, 보류 중**.

### E. 품질 튜닝 (실시간성엔 영향 있지만 버그는 아님)
1. LLM(3B) 문장수 규칙("1~2문장") 미준수 — 프롬프트에 few-shot 예시 추가, `max_new_tokens` 축소 등 검토 (STEP 6).
2. [경미] 존댓말/반말 톤 일관성 — 여유 있을 때 검토.

### F. 새 환경(venv 재생성 등) 셋업 시 놓치기 쉬운 것
1. `jieba_fast` shim 재작성 (`.venv/Lib/site-packages/jieba_fast/`, STEP 4).
2. `nltk.download('averaged_perceptron_tagger_eng')` 재실행 (STEP 9).
3. `client/`의 `MIC_DEVICE`/`PLAYBACK_DEVICE` — 실제 Jetson/Pi 배포 시 하드웨어 인덱스로 교체 (지금 당장은 아님).

---

## STEP 11 진행 기록 (이어폰 불필요 항목, 2026-07-27)

이어폰이 있어야 하는 항목(B2, A3, A4, D2)을 빼고 나머지를 전부 진행했다.

**새로 생성/수정한 파일**
- `server/tts_service.py` — 서버 중복 실행 가드(`_is_port_in_use`) 추가, TTS 첫 호출 워밍업(`_warm_up()`) 추가
- `server/config.py` — `TIMEOUT_STT_SEC`(2.0→3.0), `TIMEOUT_LLM_FIRST_SENTENCE_SEC`(2.0→5.0), `TIMEOUT_TTS_FIRST_CHUNK_SEC`(1.0→3.0) 조정
- `scripts/test_duplicate_server_guard_temp.py` — 중복 실행 가드 검증 스크립트
- `scripts/test_step11_checks_temp.py` — health/register-voice/알림 지연/TTS baseline 통합 검증 스크립트

### 1. 서버 중복 실행 시 TTS 무한 루프 — 원인 규명 및 수정 완료

**원인**: `tts_service._wait_until_ready()`가 "TTS_API_PORT(9880)에 뭔가 응답하는지"만 확인하고 그게 **자기가 띄운 프로세스인지는 확인하지 않았음**. 서버 인스턴스를 두 개 띄우면, 두 번째 인스턴스가 띄운 api_v2.py는 포트 충돌로 바인딩에 실패해 죽는데, 이 체크는 **첫 번째 인스턴스가 이미 응답하고 있어서 그냥 성공**해버림 → 두 번째 인스턴스는 "내가 TTS를 띄웠다"고 착각하고 실제로는 첫 번째 인스턴스의 TTS 프로세스를 공유. 여기에 STT+LLM까지 인스턴스별로 각각 로드되면 VRAM이 배로 필요해져(5.7GB × 2 = 11.4GB > 물리 VRAM 8GB) 전체적으로 동작이 불안정해짐 — 사용자가 겪은 "TTS가 사용자 발화 없이 무한 재생"은 이 불안정 상태의 한 증상으로 추정됨(정확한 재현은 못 했지만 메커니즘은 명확히 확인됨).

**수정**: `load_model()` 시작 시 포트가 이미 쓰이고 있으면 명확한 `RuntimeError`로 즉시 중단하도록 가드 추가.

**검증**: 1번 프로세스로 TTS 서버를 띄운 채, 완전히 별도의 2번 프로세스에서 `load_model()`을 호출 → 예상대로 `RuntimeError`(9880번 포트 사용 중) 발생 확인. 자동 테스트 PASS.

**부수 발견**: 이 테스트를 준비하다가 이전 세션에서 남은 **고아 api_v2.py 프로세스**가 포트 9880을 계속 쥐고 있는 걸 발견함(정상 종료가 아니라 백그라운드 태스크가 강제 종료된 경우 `atexit` 정리 훅이 안 불릴 수 있음). 개발 중 서버가 이상하게 기동 안 되면 `Get-NetTCPConnection -LocalPort 9880`으로 확인 후 정리할 것.

### 2. TTS baseline 지연시간 불일치 — 원인 규명(부분) 및 완화

STEP 5(4.4~5.2s)와 STEP 9(0.5~0.7s)의 불일치를 재확인하려고 TTS만 단독으로 여러 번 연속 합성해봤더니: **첫 호출이 10197ms, 이후 호출들은 1172~2369ms**로 뚜렷하게 갈렸다. 즉 "워밍 안 된 상태의 첫 합성 호출"이 이후 호출보다 훨씬 느릴 수 있다는 것 — CUDA 커널 워밍업/최초 메모리 할당 등이 원인으로 추정된다. STEP 9는 우연히 이 첫 호출부터도 빨랐고(운이 좋았거나, 그 시점 GPU 상태가 유리했을 수 있음), STEP 5는 첫 호출이 유독 느렸던 케이스로 보인다 — **다만 이 변동성 자체가 근본적으로 안정적이지 않다는 뜻이라, 완전히 결정론적인 설명은 아직 아님**.

**대응**: `tts_service.load_model()` 마지막에 소모성 합성 1회(`_warm_up()`)를 추가해, "워밍 안 된 첫 호출"의 비용을 서버 기동 시점으로 옮겨서 실제 사용자 요청은 이 비용을 안 물게 함.

**검증**: 워밍업 추가 후 `test_pipeline_text.py`의 "정상 흐름" 테스트에서 TTS 첫 청크가 1519~1922ms로 훨씬 일관되게 나옴(이전엔 같은 테스트에서 2484~11734ms로 들쭉날쭉했음).

### 3. 나머지 자동 검증 결과

| 항목 | 결과 |
|---|---|
| `/health` | `{"models_loaded": {"stt": true, "llm": true, "tts": true}, "vram_used_gb": 5.74}` — 정상, VRAM 예산 내 |
| `/register-voice` | 1초 무음 더미 wav 업로드 → `200 OK`, `profile_id` 발급, 백그라운드 등록 트리거 확인(끝까지 기다리지는 않음) |
| 캐시 알림 트리거→첫 소리 | 268~460ms (3회 측정) — **목표(1초 이내) 달성**. 기존에 잰 "재생 전체 길이"(4.62초)와는 다른 지표임을 재확인 |
| 파이프라인 통합 재검증 | 새 타임아웃(STT 3s/LLM 5s/TTS 3s) 적용 후 `test_pipeline_text.py` 4개 시나리오 전부 PASS. barge-in 취소(`cancel_event`)도 정상 재확인(타임아웃된 턴의 LLM 스레드가 다음 턴 시작 전에 정리됨) |

### 다음 (이어폰 있어야 진행 가능)
- 대화 케이스 반복 측정, barge-in 실기 확인, 음향 피드백 루프 우회 확인 — 이어폰 연결되면 이어서 진행.
- LLM+TTS GPU 경합으로 인한 지연 자체는 이번에 해결 못함 — 근본 해결(예: 순차 실행 강제, 별도 GPU 분리 등)은 이번 STEP 11 범위를 넘어서는 아키텍처 변경이 필요해 별도 이슈로 유지.

---

## STEP 11 이후 변경: `/ws/voice` 입력 방식을 "연속 스트리밍"에서 "발화 단위 WAV 파일"로 전환 (2026-07-28)

**계기**: 엣지 디바이스(Jetson)가 실제로 보내는 파일을 확인해보니 `utt_20260714_060127_495709.wav` 같은 이름으로, **엣지 쪽에서 이미 자체 VAD로 발화 단위를 잘라 완성된 WAV 파일(RIFF 헤더 포함, 16kHz mono 16bit)로 저장**하고 있었다. 지금까지 만든 `/ws/voice`는 "헤더 없는 연속 raw PCM을 계속 흘려보내면 서버가 VAD로 발화 경계를 판단"하는 방식이라 이 실제 사용 패턴과 맞지 않았음 — 오디오 포맷(16kHz/mono/16bit) 자체는 우리 쪽 요구사항과 정확히 일치해서 리샘플링은 필요 없었지만, WAV 헤더가 섞여 들어오면 프레임 경계가 깨지는 문제가 있었음.

**변경 내용** (`server/websocket_handler.py`):
- `/ws/voice`가 이제 **WebSocket 메시지 하나 = 완성된 발화 WAV 파일 하나**로 취급함. `soundfile`로 실제 WAV 헤더를 정상 파싱해서(고정 44바이트로 가정하지 않고) 16kHz mono float32로 변환(`_decode_utterance_wav()`) 후 바로 파이프라인 실행.
- 엣지가 이미 발화를 잘라 보내므로 **서버 쪽 VAD는 이 경로에서 더 이상 안 씀**.
- **barge-in은 유지**: 이전 발화 처리가 끝나기 전에 새 발화 WAV가 도착하면 `pipeline.handle_barge_in()`을 호출해 진행 중이던 처리를 취소하고 새 발화를 우선 처리하도록 `asyncio.Task` 교체 방식으로 구현.
- **기존 연속 스트리밍 + 서버측 VAD 코드(`_VoiceSession` 클래스, 이전 `voice_websocket` 로직)는 삭제하지 않고 전부 주석으로 보존** — 엣지가 나중에 다시 연속 스트리밍 방식으로 바뀌면 주석만 풀면 복원 가능.

**검증**: 실제 발화(4.20초)를 헤더 포함된 완전한 WAV 파일로 만들어 WebSocket 메시지 하나로 통째로 전송 → 서버가 정확히 4.20초로 인식(헤더가 안 섞였다는 뜻) → STT→LLM→TTS 정상 실행, 첫 응답 청크 4.91초 만에 수신. **PASS**.

**부수 발견 (반복 관찰, 아직 근본 해결 안 함)**: 이번에도 3문장 중 뒤쪽 문장에서 TTS가 3초 타임아웃에 걸려 폴백이 섞임(2번 문항의 "GPU 경합 누적" 패턴과 동일) — 이미 알려진 이슈. 또한 테스트 스크립트가 서버 프로세스를 `terminate()`(Windows에서는 강제 종료라 `atexit` 핸들러가 못 돎)로 죽일 때마다 TTS 서브프로세스가 고아로 남는 걸 이번에도 확인함 — **실제 운영에서 Ctrl+C(정상 종료 신호)로 끄면 이 문제가 없을 가능성이 높지만**, 강제 종료 경로에 대한 근본적인 방어(예: 부모 프로세스 생존 감시)는 아직 없음. 다음에 시간 될 때 검토.

---

## LLM 모델 교체: Qwen2.5-3B-Instruct → Kanana-2-1.3B-Instruct (2026-07-30)

**계기**: Qwen2.5-3B가 응답에 존댓말/반말을 불규칙하게 섞고, 드물게 중국어 글리치를 냈다(48턴 실측 중 1턴, 2.1%. `text_postprocess.py`가 필터링해 실제로 들리지는 않았지만 필터 통과 후 문장이 부자연스러워짐). 한국어 중심으로 학습된 카카오 Kanana 모델로 교체하면 지시 이행/톤 일관성이 개선될 것으로 판단해 진행.

**작업 브랜치**: `llm-kanana-migration` (커밋 `55f836a`~). 롤백용 venv 백업: `C:\Users\SSAFY\ilona-venv-qwen-backup`(6.43GB, `.gitignore`로 제외되는 `jieba_fast` shim 포함). Qwen 가중치(`models/Qwen2.5-3B-Instruct/`)는 삭제하지 않고 보관 중 — 필요시 `config.py`의 `LLM_MODEL_PATH`만 되돌리면 즉시 복원 가능.

### 새로 생성/수정한 파일
- `server/config.py` — `LLM_MODEL_PATH`를 `models/kanana-2-1.3b-instruct`로 변경. `LLM_TRUST_REMOTE_CODE`, `LLM_THINKING_MODE`, `LLM_DO_SAMPLE`, `LLM_TEMPERATURE`, `LLM_TOP_P`, `LLM_MAX_NEW_TOKENS`, `LLM_MAX_SENTENCES_PER_TURN` 신규 추가(전부 환경변수로 덮어쓰기 가능)
- `server/llm_service.py` — `trust_remote_code=True` 로드, `thinking_mode="no_think"` chat template 적용 + 출력단 `<think>` 블록 제거 이중 방어, 페르소나 프롬프트 규칙 강화(반말 종결어미 명시), `FEW_SHOT_EXAMPLES`(반말 스타일 시연용, 세션 히스토리에는 미저장) 추가
- `requirements.txt`, `requirements-docker.txt` — `transformers` 4.50.0 → **4.57.1**, `tokenizers` 0.21.4 → 0.22.2 (Kanana의 커스텀 아키텍처가 요구)
- `compose.yaml`, `.env`, `.env.example` — `ILONA_LLM_MODEL_DIR`을 Kanana 경로로 변경 (**주의**: `compose.yaml`의 `environment:` 블록이 `.env`보다 우선순위가 높아 셋 다 맞춰야 함 — 하나라도 빠뜨리면 컨테이너가 조용히 Qwen을 계속 로드함)
- `scripts/download_kanana.py` — Kanana 가중치 다운로드 스크립트 (symlink 회피, 샤드/index.json 제외하고 단일 `model.safetensors`만 받아 로드 경로를 결정적으로 만듦)
- `scripts/_phase1_tts_compat_inner.py`, `scripts/stack_smoke_check.py` — transformers 버전 호환성 검증, STT/LLM/TTS 스택 스모크 체크 + VRAM 실측 도구
- `scripts/ab_extract_utterances.py`, `scripts/ab_measure_rest.py` — 모델 교체 전/후 비교용 A/B 측정 하네스 (고정 입력 발화 16개 추출 + REST `/voice` 반복 측정 + 지연/혼입/톤/다양성 지표 수집)

### 이 작업에서 결정한 값
| 항목 | 값 | 비고 |
|---|---|---|
| LLM 모델 | `kakaocorp/kanana-2-1.3b-instruct` | Kakao Open License. **온디바이스 제품에 "제3자에게 판매/제공"할 경우**에만 별도 라이선스 필요(라이선스 원문 4.1(iii)절) — 팀 프로젝트 발표 용도로는 해당 없음으로 판단 |
| transformers | 4.57.1 (`>=4.57`로 열면 5.x로 해석되므로 정확히 고정) | GPT-SoVITS의 `<=4.50` 핀은 실측 결과 "보수적으로 박아둔 값"이었음이 확인됨(실제 사용 API 5개 모두 4.50~4.57 사이 무변경) — 별도 venv/프로세스 분리 불필요 |
| 양자화 | bitsandbytes 4bit nf4 (Qwen과 동일 방식) | 커스텀 아키텍처(`kanana2_tiny`)에서도 정상 동작 실측 확인 |
| thinking_mode | `"no_think"` | Kanana-2는 추론(thinking) 모델이라 `auto` 모드에서 `<think>` 블록이 문장 분리를 거쳐 그대로 TTS로 넘어갈 위험이 있음(실측: `auto`에서 `</think>`를 안 닫고 생성이 끝나는 사례도 확인) |
| 생성 파라미터 | `do_sample=True, temperature=0.4, top_p=0.9` (최초엔 greedy로 시작했다가 재조정) | 모델카드는 greedy 기준이지만, greedy로 48턴 측정 시 응답이 정형 문구로 반복 수렴(고유 응답 44%)하는 문제가 확인돼 약한 샘플링으로 전환 |
| `MAX_NEW_TOKENS` / `MAX_SENTENCES_PER_TURN` | 80 / 1 (Qwen과 동일값 유지) | Kanana도 few-shot 없이는 3~4문장을 내는 것을 확인해 동일하게 하드 제약 필요 |
| few-shot 예시 | 반말 대화 3턴, 코드에 상수로 고정 | 페르소나 규칙 텍스트("반말로 말해")만으로는 48/48턴 전부 존댓말이 나와 효과 없음을 실측 확인 |

### 검증 결과 요약 (A/B 측정, 동일 입력 발화 16개 x 3회 = 48턴, `scripts/ab_measure_rest.py`)

| 지표 | Qwen2.5-3B | Kanana(greedy, 1차) | **Kanana(튜닝, 최종)** |
|---|---|---|---|
| 지연 평균 | 4.75s | 3.38s | **3.87s** (Qwen 대비 -18%) |
| 지연 표준편차 | 1.11s | 0.83s | **0.70s** (가장 안정적) |
| 2초 이내 달성 | 0/48 | 0/48 | 0/48 (기존과 동일하게 구조적 미달성, STEP 7 재검증 결론과 일치) |
| 외국어 혼입 | 1/48 (2.1%) | 0/48 | **0/48** |
| 고유 응답 비율(다양성) | 44/48 (92%) | 21/48 (44%, greedy 부작용) | **39/48 (81%)** |
| VRAM(LLM만, nvidia-smi) | 2.08GB | 1.36GB | 1.36GB (파라미터 변경은 VRAM에 영향 없음) |
| 전체 스택 VRAM | 5.73GB | 4.98GB | 4.98GB (여유 3.02GB, 예산 내) |

응답 품질도 개선됨 — 예: 동일 입력("졸리면 절대 무리하지 마세요.")에 Qwen은 `"그래도 도와드릴게요, 안전을 위해."`(문맥 다소 어색), Kanana는 초기 문장 `"알겠어, 잠깐 쉬자."` 처럼 더 자연스럽고 안전 유도가 명확함.

### 🚨 미해결 이슈: 톤 드리프트 (다음 작업 시 최우선 확인)

**증상**: few-shot으로 반말 유도는 성공했지만(재측정 초반 16턴 중 14턴=88% 반말 달성), **세션 히스토리가 16턴(`LLM_HISTORY_MAX_TURNS=8`턴 슬라이딩 윈도우가 가득 차는 지점)을 넘어가면 급격히 존댓말로 전환되어 그 이후 계속 고착**됨. 48턴 전체로 보면 존댓말 33/48(69%)로 사실상 Qwen과 동률(33/48)까지 후퇴.

**원인 (턴별 시퀀스로 실측 확인, 우연 아님)**:
```
1~16턴:  0001001000000000   (0=반말, 1=존댓말) → 14/16 반말
17턴~:   11101111111111111  → 급전환 후 계속 존댓말 고착
```
few-shot 예시는 프롬프트 앞쪽 고정 위치에 있는데, 대화가 쌓일수록 **모델이 과거에 낸 응답(세션 히스토리)이 few-shot보다 생성 시점에 더 가까워 영향력이 커짐** — pass1 초반 우연히 나온 존댓말 응답 1~2개가 히스토리에 기록되고, 이후 턴에서 그 패턴이 자기 강화되며 눈덩이처럼 불어남. Qwen은 애초에 매 턴 존댓말/반말이 불규칙했던 반면(눈덩이 패턴 없음), Kanana는 "짧게 잘 되다가 한번에 무너지는" 다른 성격의 문제.

**이 이슈가 존재하는 구조적 배경**: `server/websocket_handler.py`의 REST `/voice`가 요청마다 새 세션을 쓰던 것을 세션 하나로 고정해 대화 기억을 유지하도록 바꾼 결정(이 브랜치의 첫 커밋, `55f836a`) 때문에 존재한다 — 세션을 매번 초기화했다면 드리프트할 만큼 히스토리가 쌓이지 않는다. 즉 "대화 기억 유지"와 "톤 안정성"이 트레이드오프 관계에 있다.

**다음에 시도해볼 것 (우선순위 순, 착수 전 사용자 확인 필요)**:
1. `config.LLM_HISTORY_MAX_TURNS`(현재 8턴)를 낮춰서 히스토리 누적 자체를 줄이기 — 가장 간단하지만 대화 기억 범위가 좁아지는 트레이드오프 있음
2. 매 요청 프롬프트 구성 시 few-shot을 히스토리보다 **생성 시점에 더 가깝게**(예: 시스템 프롬프트 대신 마지막 user 메시지 직전에 짧은 톤 리마인더 삽입) 재배치
3. 생성된 문장이 존댓말 종결(`요/니다/까요` 등, `scripts/ab_measure_rest.py`의 `POLITE_RE`와 동일 패턴)로 끝나면 같은 요청을 1회 재샘플링하는 출력단 가드 추가
4. (더 무거운 대안) 세션 히스토리에 반말 시연 턴을 주기적으로 다시 주입해 드리프트를 리셋

**검증에 쓴 재현 절차**: `python -m uvicorn server.main:app --host 127.0.0.1 --port 8000` 기동 후 `python scripts/ab_extract_utterances.py`(최초 1회, 이미 생성됨: `C:\Users\SSAFY\ilona-baseline-qwen\utterances\`) → `python scripts/ab_measure_rest.py --label <이름> --passes 3`. 리포트는 `C:\Users\SSAFY\ilona-baseline-qwen\<label>_<타임스탬프>\report.json`에 턴별 원본 텍스트까지 전부 남아있어, 위 수정을 시도한 뒤 같은 방법으로 즉시 재검증 가능.

### 라이선스 고지
Kanana Open License 요구사항에 따라 발표 자료/README에 "Powered by Kanana" 표기 필요. (본 프로젝트는 비상업적 팀 프로젝트로, 온디바이스 제품을 제3자에게 판매/서비스 제공하지 않으므로 별도 상업 라이선스 계약 대상 아님으로 판단 — 단, 이는 라이선스 원문 4.1절 문구에 근거한 팀 자체 판단이며 법률 자문을 대체하지 않음.)

### Docker 재빌드/재검증 (완료: 2026-07-30)

`requirements-docker.txt` 반영 후 `docker compose build && docker compose up -d`로 재검증:
- 빌드: `transformers-4.57.1`, `tokenizers-0.22.2` 정상 설치, torch CUDA 빌드(2.6.0+cu124) 검증 통과
- 컨테이너 로그: `LLM 로드 완료: kanana-2-1.3b-instruct (4bit nf4, 12.2s), torch VRAM=0.86GB, thinking_mode=no_think, do_sample=True, max_new_tokens=80, max_sentences=1` — 로컬에서 튜닝한 설정이 컨테이너에도 그대로 반영됨을 확인
- `/ready`: `{"models_loaded":{"stt":true,"llm":true,"tts":true}, "vram_used_gb":4.8, "ready":true}` — 로컬 실측(4.98GB)과 일치, 예산(8GB) 내

### 다음 STEP 진행 전 주의사항 / 미해결 이슈
- 위 "톤 드리프트" 섹션 참고 — 다음 작업 시 최우선.
- 로컬 venv는 `transformers==4.57.1`로 이미 갱신 완료. `.venv.backup`이 아닌 `C:\Users\SSAFY\ilona-venv-qwen-backup`이 정확한 롤백 지점.
- Qwen 가중치(`models/Qwen2.5-3B-Instruct/`, `models/Qwen2.5-7B-Instruct/`)는 디스크 정리 대상이지만, 톤 드리프트 이슈가 완전히 해소되기 전까지는 롤백 가능성을 남겨두기 위해 보관 권장.

---

## 실시간 PCM 스트리밍 + STT 선행 처리 경로 추가 (2026-07-31)

업무 전달 문서 `서버 실시간 PCM·STT 연동`을 반영. **이 문서 범위만** 구현했고,
`TTS 응답 엔드투엔드 스트리밍` 문서는 이번 작업에 포함하지 않았다.

### 무엇이 달라졌나

```text
기존   발화 종료 → WAV 생성·전송 → 서버 수신 → STT 시작
추가   발화 감지 → 말하는 동안 20ms PCM 전송·STT 선행 처리
       → 100ms soft endpoint → 추가 500ms 재발화 확인
       → 600ms hard endpoint에서 STT final → LLM → TTS
```

기존 REST `/voice`와 완성 WAV `/ws/voice`는 **그대로 유지**되며 폴백 경로로 계속 동작한다.
프로토콜 상세: [docs/voice-stream-protocol.md](docs/voice-stream-protocol.md)

### 변경 파일

| 파일 | 내용 |
|---|---|
| `server/voice_stream_handler.py` | **신규.** `/ws/voice-stream` 전체 |
| `server/driving_context.py` | **신규.** 공통 운전 상태 맥락 → 자연어 LLM 프롬프트 변환 |
| `server/config.py` | protocol version, 20ms frame, partial 주기, STT VAD 필터, 어조 매핑 훅 |
| `server/stt_service.py` | 추론 lock, warm-up, partial/final 구분, VAD 필터 |
| `server/pipeline.py` | `run_text_turn(context=, on_llm_first_token=, on_tts_request=)` |
| `server/llm_service.py` | `generate_stream(context=, on_first_token=)` — context는 현재 턴에만 주입 |
| `server/tts_service.py` | `resolve_tone()`, `synthesize_stream(speed_factor=)`, 합성 완료 로그 |
| `server/main.py` | `voice_stream_router` 등록, STT warm-up 호출 |
| `docs/voice-stream-protocol.md` | **신규.** 프로토콜 명세 |
| `scripts/test_voice_stream_contract_temp.py` | **신규.** 완료 기준 항목별 계약 테스트 |

기존 함수 시그니처는 전부 기본값을 가진 선택 인자만 추가해서, 기존 호출자
(`scripts/*.py`, REST/WS 폴백 경로)는 수정 없이 그대로 동작한다.

### 설계 판단이 필요했던 지점

**1. 바이너리 프레임에 sequence를 어떻게 실을 것인가**
WebSocket 바이너리 메시지에는 JSON 메타데이터를 못 싣는데 문서는 프레임별 `sequence`와
캡처 시각을 요구한다. 20ms마다 JSON을 하나 더 보내면 초당 50개가 추가되므로,
16바이트 고정 헤더(`<4sIQ`: magic `ILPC` + sequence uint32 + capture_ts_us uint64)를
PCM 앞에 붙이는 방식으로 정했다. 헤더 없이 보내도 받아주되(서버 카운터로 대체) 연결당
한 번 경고를 남긴다 — 이 경우 누락·중복·역순 검증이 불가능하다.

> 엣지의 `voice_stream_protocol.py`를 받지 못해 서버가 계약을 먼저 정의했다.
> 엣지 쪽 규격이 이미 다르게 정해져 있으면 `_FRAME_HEADER` 한 줄만 맞추면 된다.

**2. hard endpoint 처리를 수신 루프에서 await하지 않는다**
STT final + LLM + TTS는 4~5초가 걸린다. 수신 루프에서 그대로 await하면 그동안 소켓을
읽지 못해 새 발화나 연결 종료를 감지할 수 없고, "취소된 generation_id/audio_version의
결과는 전송하지 않는다" 요건도 지킬 수 없다. 별도 태스크로 돌리고 모든 송신 지점에서
`is_live()`로 최신 발화인지 확인한다.

**3. soft endpoint에서 STT를 직접 await하지 않는다**
partial 1회가 ~0.6초인데 재발화 창은 500ms다. soft endpoint 핸들러가 STT를 직접
기다리면 그 안에 오는 `soft_endpoint_cancelled`를 제때 못 받는다. `asyncio.Event`로
partial 태스크에 "한 번 더 돌려 안정화하라" 신호만 주고 즉시 반환한다.

**4. partial은 항상 한 번에 하나만**
태스크 하나가 순차로 도는 구조라, 인식이 주기(400ms)보다 오래 걸려도 큐가 쌓이지 않고
"끝나면 다음"으로 밀린다. faster-whisper는 모델 단위 스레드 안전성을 보장하지 않아
`stt_service`에 전역 추론 lock도 함께 걸었다 (REST 폴백과 겹칠 수 있음).

### 실측 중 발견해서 고친 것: 무음 hallucination

**증상**: 1초짜리 완전 무음(전부 0인 PCM)을 넣었더니 faster-whisper가
`"한글자막 by 한효정"`을 반환하고, 그 텍스트로 LLM·TTS가 그대로 실행됐다.
Whisper 계열의 널리 알려진 hallucination이다.

**영향**: 완료 기준 "유효 발화가 없는 경우 STT·LLM·TTS가 실행되지 않는다"가 깨진다.
실사용에서는 **사용자가 말하지도 않은 내용에 AI가 대답하는** 사고가 된다.

**조치**: `model.transcribe(vad_filter=True)`로 비음성 구간을 인식 전에 잘라내고,
`no_speech_prob >= 0.8`인 segment를 결과에서 제외했다(`ILONA_STT_VAD_FILTER`,
`ILONA_STT_NO_SPEECH_THRESHOLD`로 조정 가능). 수정 후 무음 입력은 빈 문자열 →
`turn_skipped`로 끝나고 LLM·TTS가 실행되지 않는 것을 확인했다.

엣지도 유효 음성이 없으면 발화 자체를 안 보내지만, 서버에서 한 겹 더 막는 게 맞다고 판단.

### 위 수정이 만든 2차 문제: STT 워밍업이 껍데기가 됨

`vad_filter=True`를 넣은 직후 기동 로그에서 **STT 워밍업이 1.53초 → 0.06초**로 떨어진 걸
발견했다. 원인: 워밍업이 무음 1초를 넣는데, VAD가 그 전 구간을 잘라내서 **Whisper 디코더가
아예 실행되지 않았다.** 로그에는 "워밍업 완료"로 찍히면서 정작 커널은 안 데워지고, 그
비용을 첫 실제 사용자 요청이 대신 무는 상태였다.

`_transcribe(vad_filter=...)` 오버라이드를 추가해 `warm_up()`에서만 VAD를 끄도록 수정.
수정 후 0.94초로 복귀(= 디코더가 실제로 도는 시간).

### 측정 방법 수정: REST/Streaming을 번갈아 재야 한다

처음엔 REST 30회 → Streaming 30회 **순차**로 쟀는데, 결과가 이상했다.
Streaming이 1~14회는 3.3~4.6초, 15~30회는 2.1~2.9초로 중간에 뚝 떨어졌다.

응답 오디오 길이가 달라진 게 아닌지 확인했더니 아니었다 — `#1`(206,124 bytes, 4,135ms)과
`#14`(206,124 bytes, 2,512ms)는 **바이트 수가 완전히 같은데 턴 시간만 1.6배** 차이났다.
단계별로 쪼개보니 모든 단계가 함께 빨라졌다:

| 단계 | bench-1 (느린 구간) | bench-15 (빠른 구간) |
|---|---:|---:|
| STT partial (3.0s snapshot) | 631ms | 383ms |
| STT final (3.5s, beam=5) | 935ms | 512ms |
| lm_started → lm_first_token | 157ms | 82ms |
| tts_started → tts_first_pcm | 1,777ms | 809ms |
| 턴 전체 | 4,135ms | 2,512ms |

STT·LLM·TTS가 전부 같은 비율로 빨라졌으므로 코드 경로 차이가 아니라 **머신 전체 처리량
드리프트**다. 순차로 재면 먼저 잰 REST가 느린 구간을 통째로 뒤집어쓰므로 비교 자체가
성립하지 않는다.

> **[2026-07-31 추가] 이 드리프트의 정체를 특정했다 — 노트북 전원 상태다.**
> 아래 "GPU 전원 상태" 섹션 참고. 배터리 구동 시 GPU 전력 한도가 80W→35W로 잠기고
> SM 클럭이 2,340MHz→330MHz로 떨어진다. 이 문서의 **배터리 구동 중 측정된 지연 수치는
> 전부 신뢰할 수 없다.**

→ `bench_interleaved()`로 **REST 1회 / Streaming 1회를 번갈아** 30쌍 측정하도록 바꿨다.
드리프트가 양쪽에 고르게 섞이고, 쌍별 차이(REST − Streaming)를 함께 리포트한다.

> 업무 전달 문서도 "세션 히스토리 조건이 달라 개선 수치로 사용하지 않는다"고 같은 계열의
> 주의를 줬는데, 실제로는 히스토리보다 이 드리프트가 훨씬 컸다. 세션 ID는 두 경로가
> `single-user`로 공유하도록 이미 맞춰뒀다.

### 측정 결과 (30쌍 번갈아, 동일 세션·동일 입력 오디오 3.5s)

```text
REST     : n=30/30  mean=2943ms  p50=2753ms  p95=4003ms
Streaming: n=30/30  mean=2922ms  p50=2771ms  p95=3816ms
쌍별 차이 (REST - Streaming): mean=+21ms  p50=+20ms
```

**현재 구현으로는 발화 종료 후 지연이 줄지 않는다 (차이 +21ms = 노이즈).**

원인은 명확하다. 같은 로그에서:

```text
hard_endpoint → stt_final   mean 751ms   p50 572ms
그중 STT final 디코드 자체   mean 608ms   p50 580ms
```

hard endpoint 이후 시간의 **거의 전부가 final 디코드**다. 그리고 그 final은 3.5초 전체를
beam=5로 **처음부터 다시** 인식한다. 발화 중에 돌린 partial 4~5회는 결과를 확정에 전혀
재사용하지 않으므로, 지연을 줄이는 게 아니라 GPU 작업만 추가로 쓰고 버려진다.

즉 문서가 적어둔 한계("진짜 incremental decoding이 아니다")가 지연 수치에 그대로 드러난
것이고, 문서에 적힌 `hard endpoint부터 stt_final까지 126.0ms`는 이 환경에서 재현되지 않는다
(3.5초 오디오 기준 final 디코드만 580ms).

**목적을 달성하려면 추가 결정이 필요하다.** 가장 직접적인 방법은
`hard_endpoint 시점에 마지막 partial이 이미 버퍼 전체를 커버했다면 그 결과를 final로
승격하고 재디코드를 생략`하는 것이다. soft(100ms) 이후 hard(600ms)까지 500ms 창이 있어
그 사이에 전체 구간 partial이 완료될 수 있으므로, 이 경우 `hard → final`이 사실상 0ms가 된다.

다만 이건 **품질/지연 맞바꾸기**다 — 승격되는 텍스트는 beam=1로 디코드한 결과이고
final은 beam=5다. 어느 쪽을 택할지는 규격 결정 사항이라 이번 작업에서는 구현하지 않고,
문서에 적힌 동작(hard endpoint에서 final 재디코드)을 그대로 유지했다.
바꾸기로 하면 `voice_stream_handler.finish_turn()`의 `transcribe_final` 호출 앞에
"마지막 partial의 커버 길이 == 현재 버퍼 길이" 분기만 넣으면 된다.

### 반영하지 못한 것: 단계별 TTS 어조

문서의 "TTS는 동일한 `drowsiness_level`로 어조를 선택한다" 중 **배선만** 완성했다.
`context`는 `pipeline.run_text_turn()` → `tts_service.resolve_tone()`까지 실제로 도달하고
로그에도 남지만, 매핑이 비어 있어 결과적으로 기본 프로필·speed 1.0으로 동작한다.

이유: 매핑 규격이 담긴 `TTS_단계별_어조_캐시_구현_전달사항_20260731.md`를 아직 받지
못했다. 임의로 값을 정하면 규격이 왔을 때 조용히 어긋나므로 의도적으로 no-op으로 뒀다.
규격이 오면 아래 두 환경변수만 채우면 코드 수정 없이 반영된다.

```bash
ILONA_TTS_TONE_PROFILE_MAP='{"3": "minjae_urgent"}'   # 레벨 → 화자 프로필 ID
ILONA_TTS_TONE_SPEED_MAP='{"0": 1.0, "3": 1.1}'       # 레벨 → speed_factor
```

`speed_factor`는 GPT-SoVITS api_v2가 이미 지원하는 파라미터라 별도 화자 등록 없이
어조를 바꿀 수 있는 가장 싼 수단이다. 반면 프로필 교체는 가중치 로드 시간이 그대로
첫 청크 지연에 더해지므로, 레벨마다 프로필을 바꾸는 매핑은 지연 측정과 함께 결정할 것.

### 계약 테스트

```bash
python scripts/test_voice_stream_contract_temp.py \
  --wav "../stt음성파일.wav" --offset 3.0 --seconds 3.5
```

`--offset`은 앞부분 무음을 건너뛰기 위한 것(`stt음성파일.wav`는 3초까지 무음).

### 알려진 제약

1. **진짜 incremental decoding이 아니다.** 누적 snapshot 재인식이라 발화가 길어질수록
   partial 1회 비용이 선형으로 늘어난다. 발표·문서에는 `실시간 PCM 전송 및 STT 선행 처리`로
   표현할 것.
2. **final이 직전 partial의 lock을 기다릴 수 있다.** partial 태스크를 취소해도 이미
   threadpool로 넘어간 추론은 멈출 수 없다. 최악의 경우 ~0.6초 밀린다.
   `latency.log`의 `STT final ... lock_wait=`로 확인.
3. **TTS 연산 취소는 여전히 best-effort.** 취소된 발화의 결과를 **전송하지 않는 것**은
   보장되지만, GPT-SoVITS가 별도 프로세스 HTTP 스트리밍이라 서버 쪽 합성 연산 자체는
   잠시 더 돌 수 있다(기존 `/ws/voice` barge-in 제약과 동일).
4. **엣지 측 반영 필요.** `capture_stream.py` / `voice_stream_client.py`가
   `utterance_started`에 `context`를 실어 보내도록 수정해야 완료 기준
   "context가 LLM 답변과 TTS 어조까지 전달"이 실사용에서 성립한다.
   프레임 헤더 규격도 함께 맞출 것.
5. **TTS 워밍업이 30초 read timeout에 아슬아슬하게 걸린다** (기존부터 있던 값,
   이번 작업과 무관). 재빌드 후 두 번 기동해서 관찰한 결과:
   - 1차 기동: 첫 청크까지 30초를 넘겨 `synthesize_stream`의 `timeout=30`에 걸림
     → `TTS 워밍업 실패(치명적이지 않음)`
   - 2차 기동: 첫 청크 25.4초 / 워밍업 전체 31.9초로 통과. 이후 실제 요청의
     첫 청크는 1.6초로 떨어짐 — 워밍업이 제 역할을 하고 있음

   즉 워밍업 성공/실패가 30초 경계에서 갈린다. 실패하면 첫 실제 사용자 요청이 그
   비용을 대신 문다. `ILONA_TTS_*` 계열에 타임아웃 설정을 빼서 60초 정도로 올리는
   것을 별도로 검토할 것.

---

## GPU 전원 상태 — 모든 지연 측정의 전제 (2026-07-31)

**증상**: LoRA 병합본(bf16) 탑재 후 STT final이 느려짐 (0.5s → 2.4s). "bf16 때문에 VRAM이
빡빡해져서"로 의심했으나 **틀렸다.**

**진단**: `scripts/diagnose_stt_slowdown_temp.py`로 STT 추론 구간의 GPU 상태를 0.12초 간격
샘플링해 원인을 특정했다.

| | 배터리 구동 | **AC 연결** |
|---|---:|---:|
| 적용 전력 한도 (`enforced.power.limit`) | **35.0W** | **80.0W** |
| 부하 중 SM 클럭 (평균 / 최대) | 248 / **330MHz** | 1,956 / **2,340MHz** |
| 부하 중 소비 전력 (평균 / 최대) | 12.6 / 15.6W | 26.8 / 42.5W |
| 온도 (최대) | 52°C | 57°C |
| **STT final** (3.5s 오디오, beam=5, n=8) | mean **1,172ms** p50 1,088 | mean **771ms** p50 752 |

부하 중 클럭이 **최대치의 8%**(330 / 3,105MHz)까지 떨어진다. 온도 52°C에 전력도 35W 한도 중
15.6W만 쓰므로 발열·전력 한도에 걸린 게 아니라, **배터리 구동 시 GPU가 저전력 P-state에서
올라오지 않는 것**이다.

**배제한 원인** (전부 실측으로 기각):

| 의심 | 근거 |
|---|---|
| bf16 VRAM 압박 | 6.6GB / 8.2GB, 여유 1.5GB |
| STT 추론 lock 경합 | `lock_wait = 0ms` 전 구간 |
| 발열 스로틀링 | 52°C, `sw_thermal_slowdown = Not Active` |
| 전력 한도 도달 | 35W 한도에 15.6W만 사용 |
| LoRA / bf16 자체 | 느려진 건 LLM이 아니라 **STT(faster-whisper)** — 둘과 무관 |

**부수 효과**: 위 "측정 방법 수정" 섹션의 정체불명 드리프트(같은 크기 응답이 4,135ms↔2,512ms로
갈리고 STT·LLM·TTS가 함께 배로 빨라지던 현상)도 이걸로 설명된다. 코드 문제가 아니었다.

### 측정 규칙 (앞으로 반드시 지킬 것)

1. **지연 측정은 AC 연결 상태에서만 한다.** 배터리 구동 수치는 기록에 남기지 않는다.
2. 측정 시작 전 확인:
   ```bash
   nvidia-smi --query-gpu=enforced.power.limit,power.max_limit --format=csv
   # 두 값이 같아야 한다 (80.00 W / 80.00 W). 35W면 배터리 구동이다.
   ```
3. 발표용 최종 수치는 **AC 연결 + 워밍업 완료 후** 재측정한다.
4. 이 문서에 이미 적힌 지연 수치 중 전원 상태를 명시하지 않은 것은 신뢰하지 말 것.

### AC 연결 후 재검증 결과

전원을 연결하고 같은 테스트를 다시 돌렸다 — 배터리 구동 때 실패했던 항목이 통과한다.

```text
soft 취소 0회: hard→stt_final  530ms   hard→첫 WAV 1,962ms   partial 5회
soft 취소 5회: hard→stt_final  773ms   hard→첫 WAV 2,283ms   partial 4회
차이: +243ms
```

배터리 구동 시 2,866ms로 임계(2초)를 넘겼던 5회 취소 케이스가 **773ms**로 들어온다.
speculative STT 폐기 구조 자체는 정상이었고, 느렸던 건 GPU 클럭 문제였다.

---

## 로컬 환경 재구축 + 유실 자산 복구 + 배포 설정 정리 (2026-08-05)

**배경**: 새 Windows 노트북(RTX 4070 Laptop)에 **아무것도 없는 상태**에서 서버를 다시
띄웠다. Python조차 설치돼 있지 않았고, `.gitignore` 대상인 `models/`·`third_party/`·
`voice_profiles/`·`.env`가 전부 비어 있어 **가중치와 운영 설정이 통째로 유실된 상태**였다.
절차 전문은 [SETUP-LOCAL.md](SETUP-LOCAL.md), Orin 연동은 [ORIN-연동가이드.md](ORIN-연동가이드.md).

### 이 STEP에서 결정한 값

| 항목 | 값 | 비고 |
|---|---|---|
| Python | 3.10.11 | STEP 0 검증값과 동일 (winget 신규 설치) |
| torch / torchaudio | 2.6.0+cu124 | 드라이버 CUDA 13.1에서 정상 (`cuda_available=True`) |
| 패키지 | 216개, `pip check` 클린 | `requirements.txt`에서 torch 2줄 제외 후 설치 |
| **setuptools** | **80.9.0 (핀 필요)** | 81+에서 `pkg_resources` 제거 → `eunjeon` import 실패 |
| eunjeon | 0.4.0 (cp310 소스 빌드) | cp36 휠만 있어 VS Build Tools 필수 |
| VS Build Tools | 2022 17.14 / MSVC 14.44 | `eunjeon` 컴파일용 |
| ffmpeg | 8.1.2 | STEP 0과 동일 |
| GPT-SoVITS | 최신 main `d523079`, **v2 가중치만** | 4.6GB → **1.11GB** |
| 기동 방식 | `scripts/start-server.ps1` | `.env` 주입 + ffmpeg PATH 갱신 |

### README STEP 0에 없던 함정 4개 (새 환경에서 반드시 걸린다)

1. **ffmpeg는 PATH에 있어야 하고, 셸을 다시 띄워야 반영된다.** `tools/my_utils.py`의
   `load_audio()`가 `ffmpeg-python`이 아니라 **ffmpeg CLI 바이너리**를 subprocess로
   호출한다. winget이 PATH를 고쳐도 이미 열린 셸에는 반영되지 않는다.
   **이 실패는 조용하다** — `tools/slice_audio.py`가 예외를 `try/except`로 잡고
   `print`만 한 뒤 **정상 종료 코드(rc=0)를 반환**해서, `슬라이싱 결과 조각이 0개입니다`
   라는 2차 증상으로만 드러난다(STEP 4 이슈 2와 같은 계열). 실제로 여기서 한 번 실패했다.

2. **Windows에서 `eunjeon`은 선택이 아니라 필수다.** `requirements-docker.txt`는
   "python-mecab-ko 없이도 한국어 TTS가 동작했으므로 제외"라고 적어뒀는데 **그 근거는
   Windows에 적용되지 않는다.** `g2pk2.get_mecab()`이 OS별로 다르다 —
   Linux는 경고만 찍고 `mecab=None`으로 조용히 degrade하지만 **Windows는 예외를 던져
   `G2p()` 생성 자체가 실패**한다. Docker가 mecab 없이 동작한 건 "필요 없어서"가 아니다.

3. **`setuptools<81`.** `eunjeon/__init__.py`가 `import pkg_resources`를 하는데
   setuptools 81+에서 제거됐다. `requirements.txt`(pip freeze)에 setuptools 핀이 없어
   새 환경에서 `pip install --upgrade setuptools`를 하면 반드시 만난다.

4. **사전학습 가중치는 v2만 받으면 된다.** 공식 `install.sh`의 `pretrained_models.zip`은
   4.6GB에 v1/v3/v4/v2Pro가 전부 들어 있지만, `voice_profile.py`가 `VERSION="v2"` 고정이고
   `TTS.py`의 `init_sv_model()`은 `"Pro" in model_version`일 때만, BigVGAN은 v3/v4
   분기에서만 로드된다. 필요한 9개 파일만 받으면 **1.11GB**다. 단일 zip은 커넥션당
   대역폭 제한이 걸려 느리다 — `curl --parallel --parallel-max 6`으로 개별 파일을 받으면
   실측 **1.3MB/s → 7.5MB/s**.

### 화자 프로필 재등록 (`minjae`, 총 478초)

`voice_profiles/`가 gitignore라 파인튜닝 산출물이 없었다. 다운로드가 아니라 **재학습**이
필요하고, STEP 4에서 쓴 원본 `stt음성파일.wav`(48kHz mono, 57.4초)가 남아 있어 같은
파일로 재현했다.

| 단계 | 이번 | STEP 4 기록 |
|---|---:|---:|
| 슬라이싱 | 3.1s (10조각) | 3.9s (10조각) |
| ASR 라벨링 | 30.2s | 63.5s |
| 1a 텍스트 | 15.1s | 25.5s |
| 1b HuBERT | 40.9s | 23.9s |
| 1c semantic | 11.5s | 19.1s |
| SoVITS 8ep | 235.3s | 375.0s |
| GPT 15ep | 115.3s | 115.9s |
| 검증 합성 | 26.2s | 50.7s |

산출물이 STEP 4와 일치한다: `gpt_weight.ckpt` 148.1MB, `sovits_weight.pth` 81.1MB,
`test_synthesis.wav` 1.5초/32kHz mono 16bit. 이슈 1(1a/1c 병합 누락)·이슈 2(가중치
디렉터리 미생성)는 재발하지 않았다.

### 유실 자산 복구 — 원본 서버에서 받아온 것

`minjae`는 재학습으로 복구했지만 아래는 재생성이 불가능해 원본 서버에서 받았다.

| 자산 | 크기 | 비고 |
|---|---|---|
| `models/kanana-lora-v3-merged` | 2.42GB | 해시 비교로 베이스와 다른 병합본 확인 |
| `voice_profiles/child_6849` | 0.23GB | **아이 목소리** — 페르소나가 "딸"이라 이게 운영 화자 |
| `voice_profiles/raw/child_6849.wav` | 2.8MB | AIHub 아동화자 원본 — 있으므로 재학습 가능 |
| `.env` | 3.2KB | 운영 설정 |
| `cached_alerts/*.wav` 4개 | — | `manifest.json`엔 있는데 파일이 없었다 |

**⚠ 운영 화자는 `child_6849`다.** `config.py` 기본값이 `minjae`(개발자 본인 목소리)이고
운영은 `.env`로 덮어쓰는 구조인데, `.env`와 `voice_profiles/`가 둘 다 gitignore라
**새 환경에서는 아이 목소리가 복원되지 않는다.** 처음에 이걸 몰라 minjae로 띄웠다.

F0(기본주파수)로 화자를 객관적으로 검증했다 — 서버 출력 **384Hz**,
`child_6849` 참조 411Hz, level 경고음 407Hz vs `minjae` **99Hz**. 4배 차이로 아동역 확인.

### 배포 설정 — `.env`가 로컬에서 동작하지 않는 두 가지 이유

받은 `.env`를 그대로 두면 **아무 효력이 없다.** 원인이 두 개다.

1. **`config.py`는 `os.getenv`만 쓰고 dotenv를 로드하지 않는다.** `.env`는 Docker
   compose의 `env_file`에서만 자동 적용된다. 로컬에서 `uvicorn`을 직접 띄우면 `.env`가
   무시되고 **기본값(베이스 4bit / `default.txt` / `minjae`)으로 뜬다.**
2. **경로가 Docker 컨테이너 기준(`/app/...`)이다.** Windows에서
   `Path("/app/models/x").is_absolute()`가 False라 `_env_path`가 PROJECT_ROOT와 결합해
   **`C:\app\models\x`로 오해석**한다.

→ `scripts/start-server.ps1`을 만들어 `.env`를 환경변수로 주입하고 ffmpeg PATH도 갱신한다.
**로컬 기동은 반드시 이 스크립트로 한다.** `.env`는 경로를 PROJECT_ROOT 상대경로로 변환한
로컬용을 따로 만들었다.

또한 `registry.json`의 절대경로가 원본 서버 위치(`C:\Users\SSAFY\Desktop\S15P11A403\...`)라
`source_audio` 경고가 매 요청 찍혔다 — `_relocate_profile_paths()`가 가중치·참조오디오는
재해석하지만 `raw/` 아래 파일은 탐색 범위 밖이다. 경로 10개를 로컬 기준으로 정리했다.

### 검증 결과 요약

**VRAM** (nvidia-smi 누적, LoRA 4bit 기준)

| 모델 | 누적 | 증가 |
|---|---|---|
| STT | 1.97GB | +2015 MiB (STEP 3 기록 1.97GB와 일치) |
| + LLM | 3.33GB | +1390 MiB |
| + TTS | 4.99GB | +1709 MiB |

LoRA를 bf16(권장값)으로 올리면 LLM이 0.86GB → **2.41GB**가 되어 총 **6.07~6.25GB**다.
물리 8GB 중 여유 1.8GB. 12회 연속 요청에서 6,426~6,430 MiB로 **완전히 평평** — 누수 없다.

**응답 지연** — 초기 15.5초에서 2.77초로 떨어뜨린 과정

| 조건 | REST `/voice` mean |
|---|---:|
| 베이스 4bit + `default.txt` (잘못 띄운 상태) | 15,500ms (답변 54자) |
| LoRA v3 bf16 + `daughter.txt` (전원: 균형 조정) | 4,919ms |
| **+ 전원 계획 고성능** | **2,771ms** (p50 2,672ms) |
| (원본 서버 문서 기록) | mean 2,943ms / p50 2,753ms |

**즉 초기 15.5초는 서버 성능 문제가 아니라 내가 LoRA를 배포하지 않고 베이스 4bit +
`default.txt`로 띄운 설정 문제였다.** 답변 길이가 지연을 지배하는데
(`bench/FINDINGS.md`: 상관 r=0.87~0.96, 고정비 268ms + 18.6ms/글자) `default.txt`는
평균 18.4자, 딸 페르소나는 10.4자다.

**한국어 g2p** — `clean_text(..., "ko", "v2")`로 `3km` → `삼케이엠` 정상 처리
(STEP 9의 NLTK 리소스 누락 버그 미발생).

### 다음 작업 전 주의사항

- **로컬 기동은 `scripts/start-server.ps1`로 한다.** `uvicorn` 직접 실행은 `.env`가 무시된다.
- **지연 측정 전 전원 계획이 "고성능"인지 확인한다.** AC 연결만으로는 부족하다
  (상세는 "GPU 전원 상태" 섹션 + 아래 2026-08-05 trigger 모델 섹션 ⑤).
- **새 환경 구축 시 위 함정 4개**를 먼저 확인한다 — 전부 조용히 실패한다.
- 이 프로젝트는 그동안 **git으로 추적되지 않았다.** 2026-08-05에 초기화했고
  baseline 커밋은 "이 작업이 이미 적용된 상태"다. 그 이전 원본 코드는 버전 관리에 없다.

## trigger 모델 대응 + 개입 문장 템플릿 전환 (2026-08-05)

Orin이 8/4자로 **레벨 기반 위험도 판정을 버리고 trigger + 개입횟수 escalation 모델**로
바뀐 것에 대응한 작업. 요구 스펙은 `docs/23_server_handoff_dynamic_intervention_20260804.md`,
불일치 실측은 `24_server_handoff_trigger_model_gap_20260805.md`(Orin 측 전달).

### 새로 생성/수정한 파일

- `server/audio_cache.py` — 고정 문장 사전 합성 캐시 조회 (신규)
- `scripts/generate_intervention_cache.py` — 캐시 생성 (신규)
- `scripts/smoke_test_server_intervention_contract.py` — docs/23 완료검증 1~5,8 (신규)
- `scripts/smoke_test_rest_stop_alert.py` — 휴게소 안내 알림 검증 (신규)
- `scripts/start-server.ps1` — 로컬 기동 (`.env` 주입 + ffmpeg PATH 갱신) (신규)
- `bench/make_v4_data.py`, `bench/eval_v4.py` — v4 데이터 생성·홀드아웃 자동 채점 (신규)
- `server/voice_stream_handler.py` — `intervention_request` / `rest_stop_alert` 처리,
  `drowsiness_context` 별칭, `server_timing`, `session_ready` capability 플래그
- `server/pipeline.py` — `run_intervention_turn`, `run_tts_only_turn`, 출력 규칙 검증
- `server/context_render.py` — 템플릿 풀, 쉼터 안내 조립, 렌더 단순화
- `server/driving_context.py` — trigger 모델 신 필드 15개 수용, 레거시 레벨 필드 무시
- `SETUP-LOCAL.md`, `ORIN-연동가이드.md`, `HANDOFF24-CHANGES.md` (신규 문서)

### 이 작업에서 결정한 값

| 항목 | 값 | 근거 |
|---|---|---|
| 개입 문장 생성 | **템플릿** (`ILONA_INTERVENTION_TEXT_MODE=template`) | LLM 0/18 vs 템플릿 18/18 (아래) |
| LoRA | **v3 유지** (`kanana-lora-v3-merged`) | v4 파인튜닝이 회귀 (아래) |
| 프롬프트 행동지침 | **전부 제거** | 세 형태 모두 모델이 발화로 복사 (아래) |
| 고정 문장 캐싱 | 26개 / 9.3MB (`cached_alerts/interventions/`) | TTS 의존·GPU 경합 제거 |
| 캐시 키 | 최종 문장 전체의 sha1 | 동적 문장이 자동으로 미적중 → 특수 분기 불필요 |
| Windows 전원 계획 | **고성능** | 균형 조정에서 지연 1.8배 (아래) |

### 검증 결과 요약

**① LoRA v4 파인튜닝 — 기각**

홀드아웃 17항목 × 3회 = 51 생성, 규칙 기반 채점(`bench/eval_v4.py`).
학습 데이터 150턴(v3 102 + v4 48), r=16, 3 epoch, loss 2.455 → 1.553.

| 판정축 | v3 (before) | v4 (after) | v3+액션서술 |
|---|---|---|---|
| `iv_direct` (DIRECT_REMINDER 자세 교정) | 0/6 | 0/6 | 0/6 |
| `iv_hold` | 2/3 | 2/3 | 2/3 |
| `iv_reply` | 7/9 | **2/9** | 8/9 |
| `iv_rest` | 6/6 | 6/6 | 6/6 |
| `iv_stop` | 6/6 | 5/6 | 6/6 |
| `no_overwarn_trigger` | 21/21 | 21/21 | 21/21 |
| **합계** | **42/51 (82.4%)** | **36/51 (70.6%)** | **43/51 (84.3%)** |

기각 사유: v4가 **11.8p 회귀**했다. `iv_reply`가 78%→22%로 무너진 것이 대부분이다.
원인은 (a) DIRECT 예제 6개로 v3의 `maintain` 43개(휴식 권고)를 이기라고 한 데이터
불균형, (b) in-session 정답에서 휴게소명을 빼면서 문장이 짧고 모호해진 것.
v3+액션서술의 84.3%도 82.4% 대비 **51개 중 1개 차이로 노이즈**이며 유의미하지 않다.
결론: **기존 v3 유지.** v4 산출물(`models/lora-v4-trigger/`, `models/kanana-lora-v4-merged/`)은
배포하지 않고 보관만 한다. v3 병합본 해시는 학습 전후 무변경 확인.

**② `iv_direct` 0% — 모델 용량 문제로 확정**

세 조건(v3 / v4 / 액션 사실 서술 렌더) 모두 0/6, **합계 18회 생성 0성공.**
결정적 증거: 프롬프트에 "지금 필요한 건 자세를 바로잡고 전방을 보는 것이다"를 명시해도
`"자세 바꾸고, 손도 잡고, 지금 바로 멈춰야 해."` 가 나온다 — 프롬프트를 읽고도
"졸음 → 쉬어라" 사전확률을 억제하지 못한다. 정보 부족이 아니다.

**③ 프롬프트 행동지침은 형태를 바꿔도 복사된다**

| 넣은 형태 | 나온 발화 |
|---|---|
| 명령형 `"자세를 바로잡도록 분명하게 말해"` | `"아빠가 괜찮다는 말은 무시해, …"` |
| 어조 `"차분하지만 단호한 어조가 맞는 상황이다"` | `"차분하게 쉬자고 말하는 게 맞아."` (6회 중 5회) |
| 행동 `"지금 필요한 건 자세를 바로잡고 …"` | `"자세 바꾸고, 손도 잡고, 지금 바로 멈춰야 해."` |

어조 줄 제거 후 `no_overwarn_trigger` 19/21 → **21/21**, `iv_rest` 5/6 → **6/6**.
현재 렌더는 심각도 서술만 남기고, 무엇을 할지는 페르소나(`daughter.txt` 규칙 5)에 맡긴다.

**④ 개입 문장 템플릿 — 단계 차등화 18/18**

한 세션에서 1차 → 8차 연속 개입 실측:

| 회차 | `required_action` | 출력 | 첫 청크 |
|---|---|---|---|
| 1차 | `INITIAL_ALERT` | 거부 (Orin 로컬 `level1.wav`) | — |
| 2차 | `DIRECT_REMINDER` | "방금 또 졸았어, 고개 들고 앞에 집중해." | 1,218ms |
| 3차 | `STRONG_REST_RECOMMENDATION` | "이제 그냥 못 가, 안전한 곳에 세우고 눈 좀 붙여." | 1,141ms |
| 4~8차 | `REST_STOP_GUIDANCE` | 5회 전부 다른 문장 + "죽암휴게소까지 7분이야." | 688ms |

LLM 모드(1,500~2,250ms) 대비 첫 청크 40% 단축. 직전과 동일 문장 0회
(docs/23 "최근 AI 발화와 같은 표현을 반복하지 않는다" 충족).

**⑤ Windows 전원 계획이 지연을 1.8배 좌우한다**

README "GPU 전원 상태" 섹션은 AC 연결만 규칙으로 정했는데, **AC를 연결해도 전원 계획이
"균형 조정"이면 문서 수치가 재현되지 않는다.** 같은 조건에서 계획만 바꾼 결과:

| 전원 계획 | REST `/voice` mean | STT final | LLM 첫 문장 |
|---|---:|---:|---:|
| 균형 조정 | 4,919ms | 791ms | 1,123ms |
| **고성능** | **2,771ms** | **516ms** | **633ms** |

`enforced.power.limit`는 판단 지표로 쓸 수 없다 — 고성능 전환 후 오히려 52.3W → 45.05W로
내려갔는데 성능은 1.8배 빨라졌다(배터리 충전 중에는 어댑터 전력을 나눠 쓴다).
⚠ 고성능 계획은 절전 타임아웃이 더 짧다(AC 10분) — 서버 용도면 반드시 끌 것.
절전에 들어가면 GPU 컨텍스트가 날아가고 `/ready`는 `"ready":true` 인데
`"vram_used_gb":0.0` 인 상태를 잡아내지 못한다(실제로 겪음).

**⑥ 실제 대화 11턴 — 2초 목표 달성**

`/ws/voice-stream`, 말 끝(hard_endpoint) → 첫 소리(reply_start):
mean 1,317ms / p50 1,254ms / min 612ms / max 1,975ms, **11/11 전부 2초 이내.**
언어 혼입 0건, 다문장 위반 0건.

### 다음 작업 전 주의사항 / 미해결 이슈

- **대화 턴의 2차/3차 구분이 약하다.** 4차는 확실히 단호해지지만 2차에서 "쉬자"가 나온다.
  행동지침을 넣으면 해결되는 대신 지침 복사가 생겨, 지금은 복사를 막는 쪽을 택했다.
  개입 문장은 템플릿이 담당하므로 안전 경로 자체는 보장된다.
- **`intervention_count >= 4`는 Orin이 상한을 둬 전부 `REST_STOP_GUIDANCE`다.** 서버가
  낼 수 있는 최고 강도가 쉼터 안내이고 그 위가 없다. 요구사항 `DMS_011`(보호자 연락)이
  다음 단계인데 docs/23에 없다 — `required_action`에 한 단계가 추가되면 템플릿 풀에
  항목 하나로 대응 가능하다. **Orin 담당 확인 필요.**
- **템플릿 전환은 docs/23 스펙 이탈이다.** 문서는 LLM 생성을 명시한다. Orin 입장에서는
  WS 계약·오디오가 동일해 코드 수정이 없지만 팀 합의가 필요하다. 근거는 위 0/18 vs 18/18.
- **문구 풀을 고치면 캐시를 재생성해야 한다.** 키가 최종 문장이라 안 하면 미적중이 되어
  TTS로 떨어진다(옛 오디오가 나가지는 않는다).
- **`utterance_cancelled`로 개입을 취소하는 경로는 미검증이다.** 일반 발화와 같은
  `cancel_utterance`/`is_live` 경로를 타므로 동작할 것으로 보이나 직접 재현하지 않았다.
- **스크립트가 `.env`를 읽지 않는 함정.** `config.py`는 `os.getenv`만 쓴다.
  `generate_intervention_cache.py`를 그냥 돌렸다가 캐시가 config 기본값 화자(minjae,
  성인 남성)로 합성됐다 — 아이 목소리로 재생성했고 스크립트에 `.env` 로더를 넣었다.
  **다른 스크립트도 같은 함정이 있다.**
- LoRA v4 재시도 시: DIRECT 예제를 6 → 25개 이상으로 늘려 `maintain` 43개와 균형을
  맞추고, in-session 정답에서 안전 행동을 빼지 말 것.
