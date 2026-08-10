# 일오나 음성 AI GPU 서버 (STT + LLM + TTS)
#
# 베이스 이미지 선정 근거 (컨테이너에서 실측 확인, 2026-07-28):
#   pytorch/pytorch:2.6.0-cuda12.4-cudnn9-runtime
#     - python 3.11.11
#     - torch 2.6.0+cu124   <- 로컬에서 검증된 버전과 정확히 일치
#     - torchaudio 2.6.0+cu124 <- 이미 포함되어 있어 따로 설치할 필요 없음
#     - 컨테이너 내 torch.cuda.is_available() == True (RTX 4070 인식 확인)
#   따라서 requirements-docker.txt에서는 torch/torchaudio를 절대 설치하지 않는다
#   (재설치 시 CUDA 빌드가 CPU 빌드로 덮어써질 위험이 있음).
#
# 모델 가중치는 이미지에 절대 포함하지 않는다. models/, third_party/GPT-SoVITS/,
# voice_profiles/, cached_alerts/, logs/ 는 전부 호스트에서 bind mount로 연결한다
# (compose.yaml 참고).
FROM pytorch/pytorch:2.6.0-cuda12.4-cudnn9-runtime

# 시스템 패키지 선정 근거:
#   ffmpeg, libsndfile1 : soundfile/librosa/av 오디오 디코딩
#   libgomp1            : ctranslate2(faster-whisper) OpenMP 런타임
#   build-essential     : 일부 패키지의 소스 빌드(휠이 없는 경우) 대비
#   curl                : compose healthcheck에서 /ready 확인
#   libgl1, libglib2.0-0: librosa/opencv 계열 간접 의존
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libsndfile1 \
        libgomp1 \
        build-essential \
        curl \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 베이스 이미지의 python은 conda 환경(/opt/conda)이라 PEP 668 제약이 없다.
# 그래서 별도 venv 없이 그대로 설치한다 (torch가 이미 이 환경에 있으므로
# --system-site-packages venv 같은 우회가 필요 없음).
COPY requirements-docker.txt .
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements-docker.txt

# torch/torchaudio가 CUDA 빌드 그대로인지 설치 후 검증한다.
# (의존성 해석 과정에서 CPU 빌드로 교체됐다면 여기서 빌드가 실패해야 한다.)
RUN python -c "\
import torch, torchaudio; \
assert torch.__version__.startswith('2.6.0'), f'torch가 교체됨: {torch.__version__}'; \
assert '+cu' in torch.__version__, f'CUDA 빌드가 아님: {torch.__version__}'; \
print('OK torch', torch.__version__, '| torchaudio', torchaudio.__version__)"

# jieba_fast 호환 shim:
# GPT-SoVITS가 jieba_fast를 import하는데 이건 C 확장이라 빌드 부담이 크다.
# 로컬 검증 환경에서도 빌드에 실패해 "순수 jieba로 대체하는 shim"을 쓴 상태로
# 한국어 TTS가 정상 동작함을 확인했다(jieba_fast의 이점은 중국어 처리 속도라
# 한국어 전용 파이프라인과 무관). 같은 shim을 여기서도 만들어 준다.
RUN SITE=$(python -c "import site; print(site.getsitepackages()[0])") \
    && mkdir -p "$SITE/jieba_fast" \
    && printf '%s\n' \
        '# 호환용 shim: jieba_fast(C 확장) 대신 API가 동일한 순수 jieba로 대체한다.' \
        '# 한국어 전용 파이프라인이라 중국어 처리 성능 차이는 무관하다.' \
        'from jieba import *  # noqa: F401,F403' \
        'import jieba as _jieba' \
        'Tokenizer = _jieba.Tokenizer' \
        'dt = _jieba.dt' \
        > "$SITE/jieba_fast/__init__.py" \
    && printf '%s\n' 'from jieba.posseg import *  # noqa: F401,F403' \
        > "$SITE/jieba_fast/posseg.py" \
    && python -c "import jieba_fast, jieba_fast.posseg; print('jieba_fast shim OK')"

# NLTK 영어 태거 데이터: GPT-SoVITS 텍스트 클리너가 영문/숫자 단위(km 등)를 만나면
# 영어 g2p 경로를 타면서 pos_tag를 호출하는데, 이 데이터가 없으면 LookupError로
# TTS 스트림이 중간에 끊긴다 (STEP 9에서 실측 확인된 버그).
# 컨테이너 어느 사용자로 실행되든 찾을 수 있도록 공용 경로에 받는다.
ENV NLTK_DATA=/usr/local/share/nltk_data
RUN python -c "import nltk; nltk.download('averaged_perceptron_tagger_eng', download_dir='/usr/local/share/nltk_data'); nltk.download('cmudict', download_dir='/usr/local/share/nltk_data')"

# 애플리케이션 코드만 복사 (대용량 자산은 .dockerignore로 제외 + 런타임 마운트)
COPY server ./server
COPY client ./client
COPY scripts ./scripts

# GPT-SoVITS 내부 코드가 CJK 문자를 stdout에 출력할 때 인코딩 오류로 죽지 않도록
# (Windows cp949에서 실측된 문제와 동일한 계열의 방어)
ENV PYTHONIOENCODING=utf-8 \
    PYTHONUNBUFFERED=1 \
    ILONA_WS_HOST=0.0.0.0 \
    ILONA_WS_PORT=8000

EXPOSE 8000

# GPT-SoVITS 내부 포트(9880)는 EXPOSE하지 않는다 — 컨테이너 내부 전용.

# worker는 반드시 1개 (모델을 프로세스마다 중복 로드하면 8GB VRAM을 초과함)
CMD ["uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
