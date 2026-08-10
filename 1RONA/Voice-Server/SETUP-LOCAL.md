# 로컬(Windows) 환경 재구축 절차 — 2026-08-04 실행 기록

`README.md` STEP 0은 개발 당시 기록이라 "이미 설치돼 있던 것"(ffmpeg, VS Build Tools 등)이
전제로 깔려 있다. 이 문서는 **아무것도 없는 Windows 노트북**에서 처음부터 서버를 띄운
실제 절차이며, 그 과정에서 README에 없던 함정 4개를 발견해 함께 기록한다.

검증 환경: Windows 11, RTX 4070 Laptop (VRAM 8GB), 드라이버 591.44 / CUDA 13.1

> ⚠️ **드라이버 CUDA 13.1인데 torch는 cu124** — 정상이다. CUDA는 하위 호환이라
> cu124 빌드가 13.x 드라이버에서 그대로 동작한다 (`torch.cuda.is_available() == True` 실측).

---

## 0. 시스템 패키지

```powershell
winget install --id Python.Python.3.10 --exact --scope user --silent
winget install --id Gyan.FFmpeg --exact --scope user --silent
```

### ⚠️ 함정 1 — ffmpeg는 PATH에 있어야 하고, 셸을 다시 띄워야 반영된다

`tools/my_utils.py`의 `load_audio()`는 `ffmpeg-python` 패키지만으로 되지 않고
**ffmpeg CLI 바이너리를 subprocess로 호출**한다. winget이 PATH를 수정해도 이미 열려 있는
셸에는 반영되지 않으므로(`Path environment variable modified; restart your shell`),
그 셸에서 화자 등록을 돌리면 자식 프로세스가 ffmpeg를 못 찾는다.

**이 실패는 조용하다.** `tools/slice_audio.py`가 예외를 `try/except`로 잡아 `print`만 하고
**정상 종료 코드(rc=0)를 반환**하기 때문에 `voice_profile.py`의 `_run()`이 실패를 감지하지
못하고, `슬라이싱 결과 조각이 0개입니다`라는 2차 증상으로만 드러난다
(README STEP 4 이슈 2의 "SoVITS가 조용히 저장 실패"와 같은 계열).

셸을 새로 띄우거나, 현재 셸에서 PATH를 갱신할 것:

```powershell
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + `
            [System.Environment]::GetEnvironmentVariable("Path","User")
```

### VS Build Tools (아래 함정 2 때문에 필수)

```powershell
winget install --id Microsoft.VisualStudio.2022.BuildTools --exact --silent `
  --override "--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```

## 1. venv + 패키지

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe" -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install torch==2.6.0+cu124 torchaudio==2.6.0+cu124 `
  --index-url https://download.pytorch.org/whl/cu124
```

`requirements.txt`에서 `torch`/`torchaudio` 두 줄은 제외하고 설치한다 — `+cu124`는 로컬
버전 지시자라 기본 PyPI 인덱스에서 해석되지 않는다 (`requirements-docker.txt` 주석과 같은 이유).

```powershell
# torch/torchaudio 제외한 나머지
Select-String -Path requirements.txt -Pattern "^(torch|torchaudio)==" -NotMatch |
  ForEach-Object { $_.Line } | Set-Content req_rest.txt -Encoding utf8
.venv\Scripts\python.exe -m pip install -r req_rest.txt
```

### ⚠️ 함정 2 — Windows에서 `eunjeon`은 선택이 아니라 필수다

`requirements-docker.txt`는 `python-mecab-ko`를 "로컬에서 설치되지 않았는데 한국어 TTS가
동작했으므로 제외"한다고 적어두었지만, **이 근거는 Windows에 적용되지 않는다.**
`g2pk2/g2pk2.py`의 `get_mecab()`은 OS별로 동작이 다르다:

| OS | mecab 없을 때 |
|---|---|
| Linux | 경고만 출력하고 `self.mecab = None`으로 계속 진행 (조용히 degrade) |
| **Windows** | **예외를 던져 `G2p()` 생성 자체가 실패** |

즉 Docker 이미지가 mecab 없이 동작한 건 "필요 없어서"가 아니라 Linux 분기가 조용히
degrade되기 때문이다. Windows에서는 우회가 불가능하다.

`eunjeon`은 PyPI에 **cp36 휠만** 있어서 Python 3.10에서는 소스 빌드가 필요하다
(→ VS Build Tools 필수). 위에서 Build Tools를 깔았으면 그냥 설치된다:

```powershell
.venv\Scripts\python.exe -m pip install eunjeon==0.4.0
```

### ⚠️ 함정 3 — `setuptools`를 81 이상으로 올리면 `eunjeon`이 깨진다

`eunjeon/__init__.py`가 `import pkg_resources`를 하는데, **setuptools 81+에서
`pkg_resources`가 제거**됐다. `requirements.txt`(pip freeze)에는 setuptools 핀이 없어서
새 환경에서 `pip install --upgrade setuptools`를 하면 이 문제를 반드시 만난다.

```powershell
.venv\Scripts\python.exe -m pip install "setuptools==80.9.0"
```

### 함정 4 — `jieba_fast` shim (README STEP 4 이슈 4와 동일, venv 재생성 시 반복)

`.venv/Lib/site-packages/jieba_fast/__init__.py`:

```python
from jieba import *  # noqa: F401,F403
import jieba as _jieba
Tokenizer = _jieba.Tokenizer
dt = _jieba.dt
```

`.venv/Lib/site-packages/jieba_fast/posseg.py`:

```python
from jieba.posseg import *  # noqa: F401,F403
```

### NLTK 데이터 (README STEP 9 버그 방지)

```powershell
.venv\Scripts\python.exe -c "import nltk; nltk.download('averaged_perceptron_tagger_eng'); nltk.download('cmudict')"
```

## 2. 모델 자산

```powershell
git clone --depth 1 https://github.com/RVC-Boss/GPT-SoVITS.git third_party\GPT-SoVITS
.venv\Scripts\python.exe -c "from faster_whisper.utils import download_model; download_model('large-v3', output_dir='models/faster-whisper-large-v3')"
.venv\Scripts\python.exe scripts\download_kanana.py
```

### 사전학습 가중치는 v2만 받으면 된다 (4.6GB → 1.11GB)

공식 `install.sh`가 받는 `pretrained_models.zip`은 4.6GB에 v1/v3/v4/v2Pro 가중치가 전부
들어 있지만, 이 프로젝트는 `voice_profile.py`에서 `VERSION = "v2"` 고정이고
`TTS.py`의 `init_sv_model()`은 `"Pro" in model_version`일 때만, BigVGAN 보코더는 v3/v4
분기에서만 로드된다. 따라서 아래 9개 파일이면 충분하다
(`https://huggingface.co/lj1995/GPT-SoVITS/resolve/main/<path>`):

```
gsv-v2final-pretrained/s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt   148.1 MB
gsv-v2final-pretrained/s2G2333k.pth                                      101.1 MB
gsv-v2final-pretrained/s2D2333k.pth                                       89.2 MB
chinese-roberta-wwm-ext-large/{config.json,tokenizer.json,pytorch_model.bin}  621.4 MB
chinese-hubert-base/{config.json,preprocessor_config.json,pytorch_model.bin} 180.1 MB
```

전부 `third_party/GPT-SoVITS/GPT_SoVITS/pretrained_models/` 아래 같은 상대 경로로 놓는다.
단일 zip은 커넥션당 대역폭 제한 때문에 느리다 — `curl --parallel --parallel-max 6`으로
개별 파일을 받으면 실측 1.3MB/s → 7.5MB/s로 빨라졌다.

## 3. 화자 프로필 (voice_profiles/는 gitignore라 반드시 재생성)

`voice_profiles/minjae/`의 가중치는 파인튜닝 산출물이라 다운로드가 아니라 **재학습**이다.
원본은 STEP 4에서 쓴 것과 같은 `stt음성파일.wav`(48kHz mono, 57.4초).

```powershell
.venv\Scripts\python.exe scripts\register_voice.py `
  --audio ..\stt음성파일.wav --profile-id minjae --name 강민재
```

## 4. 검증 및 기동

```powershell
.venv\Scripts\python.exe scripts\stack_smoke_check.py --stt-wav <16kHz WAV>
.venv\Scripts\python.exe -m uvicorn server.main:app --host 0.0.0.0 --port 8000 --workers 1
```

> `stack_smoke_check.py`의 `--stt-wav`는 **16kHz WAV여야 한다.** `sf.read()` 결과를
> 리샘플링 없이 넘기므로 48kHz 파일을 주면 STT가 3배 길이로 인식해 VAD가 전부 버리고
> 빈 문자열이 나온다. 프로덕션 경로(`websocket_handler.py`)는
> `resample_audio(audio, sr, VAD_SAMPLE_RATE)`를 타므로 영향 없다.

---

## 실측 결과 (2026-08-04, AC 전원 연결)

### 화자 등록 (총 478초 / README 678초)

| 단계 | 이번 | README STEP 4 |
|---|---|---|
| 슬라이싱 | 3.1s (10조각) | 3.9s (10조각) |
| ASR 라벨링 | 30.2s | 63.5s |
| 1a 텍스트 | 15.1s | 25.5s |
| 1b HuBERT | 40.9s | 23.9s |
| 1c semantic | 11.5s | 19.1s |
| SoVITS 8ep | 235.3s | 375.0s |
| GPT 15ep | 115.3s | 115.9s |
| 검증 합성 | 26.2s | 50.7s |

### VRAM (nvidia-smi 누적)

| 모델 | 누적 | 증가 |
|---|---|---|
| STT | 1.97 GB | +2015 MiB |
| + LLM | 3.33 GB | +1390 MiB |
| + TTS | 4.99 GB | +1709 MiB |

물리 8.00GB 중 4.99GB 사용 (여유 3.00GB). README STEP 8의 5.74GB보다 낮은 것은
LLM이 Qwen2.5-3B에서 Kanana-2-1.3B로 교체된 결과.

### REST `/voice` 왕복 (5.8초 발화 입력)

```
STT  : 날씨가 정말 좋네요. 조금 피곤해 보이는데 괜찮으세요?
LLM  : 지금 많이 피곤할 텐데, 잠시 쉬었다가 가도 괜찮아.
응답 : 32kHz mono 16bit, 4.44초 / 284,204 bytes
총 7.14초  (LLM 첫 토큰 544ms → 첫 문장 3715ms → TTS 첫 청크 1252ms → 합성완료 3402ms)
```

README의 "평균 5~6초대, 2초 목표 미달성"과 같은 수준이며, 병목도 문서와 동일하게
**LLM 첫 문장(3.7초)** 이다.

### ⚠ Windows 전원 계획이 지연을 1.8배 좌우한다 (2026-08-05 실측)

README의 "GPU 전원 상태" 섹션은 **AC 연결 여부**만 측정 규칙으로 정해뒀는데, AC를 연결해도
**전원 계획이 "균형 조정"이면 문서 수치가 재현되지 않는다.** 같은 조건(LoRA bf16 + daughter
페르소나 + child_6849, 3.5초 입력, AC 연결, 워밍업 후, n=8)에서 전원 계획만 바꾼 결과:

| 전원 계획 | mean | p50 | STT final | LLM 첫 문장 |
|---|---:|---:|---:|---:|
| 균형 조정 | 4,919ms | 4,997ms | 791ms | 1,123ms |
| **고성능** | **2,771ms** | **2,672ms** | **516ms** | **633ms** |
| (문서 기록값) | 2,943ms | 2,753ms | 771ms / 530ms | 658ms |

**`enforced.power.limit`는 판단 지표로 쓸 수 없다.** README 측정 규칙 2번은 "80.00W / 80.00W로
같아야 한다"고 하는데, 고성능으로 바꾼 뒤 이 값은 오히려 52.30W → **45.05W로 내려갔는데도
성능은 1.8배 빨라졌다.** 이 값은 순간값이고 배터리 충전 중에는 어댑터 전력을 충전과 나눠 쓰기
때문에 낮게 나온다. 실제로 지연을 결정하는 것은 **전원 계획**이다.

```powershell
powercfg /setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c   # 고성능
powercfg /getactivescheme                                   # 확인
```

⚠ **고성능 계획은 절전 타임아웃이 더 짧다** (AC 10분 / 균형 조정은 30분). 서버를 띄워두는
용도라면 반드시 끌 것 — 절전에 들어가면 GPU 컨텍스트가 날아가고, `/ready`는 플래그만 보므로
`"ready":true` 인데 `"vram_used_gb":0.0` 인 상태를 잡아내지 못한다 (실제로 겪음).

```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change monitor-timeout-ac 0
```

### TTS 첫 청크 — 문서의 "0.6초"는 실측값이 아니다

`bench/FINDINGS.md:43` 의 `TTS 첫 청크 0.6` 은 **2초 목표를 달성하려면 각 단계가 얼마여야
하는지 계산한 예산 배분**이며(어느 LLM을 쓸지 고르는 근거), 측정값이 아니다. 문서의 실측값은:

| 시점 | 실측 |
|---|---|
| STEP 5 (초기, 워밍업 없음) | 4.4~5.2초 |
| STEP 9 (GPU 유휴 · TTS 단독) | 0.5~0.7초 |
| STEP 11 (워밍업 추가 후) | 1,519~1,922ms |
| 2026-07-31 스트리밍 섹션 | 1.6초 |
| **2026-08-05 (3종 동시 로드, 고성능)** | **1,134ms** |

즉 현재 값은 워밍업 후 실측값보다 빠르다. 0.6초와 비교해 "느리다"고 판단하면 안 된다.

### 클론 음성 품질 — 사용자 청취 확인 완료 (2026-08-04)

GPT-SoVITS를 최신 main(`d523079`)으로 새로 클론해 `minjae`를 재학습했으므로 음색이
2026-07-27 등록본과 달라질 여지가 있었으나, 사용자가 아래 3개를 직접 듣고 이상 없음을
확인했다 (README STEP 4의 "음질/유사도 사용자 확인" 항목을 재학습 후 기준으로 갱신).

| 파일 | 성격 |
|---|---|
| 등록 검증 합성 (`voice_profiles/minjae/test_synthesis.wav`) | TTS 단독 — 고정 텍스트 "안녕, 테스트야" |
| 서버 응답 (REST `/voice` 출력) | STT+LLM+TTS 전체 경로 |
| 입력 발화 | 원본 녹음(비교 기준) |

한편 TTS 첫 청크는 **1250~1413ms**로 README STEP 5의 4.4~5.2초보다 크게 짧다. 다만
이번은 1문장/1청크이고 STEP 5는 2문장(`cut5`)이었으므로 조건이 달라 직접 비교는 아니다.
