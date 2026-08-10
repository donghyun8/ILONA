# S2S 엣지 캡처용 이미지 (시동어 + VAD + 서버 전송)
#
# 핵심: 젯슨에서 STT/GPU를 쓰지 않으므로 CUDA 없는 표준 python 베이스를 쓴다.
#  -> JetPack(L4T) 버전에 묶이지 않고, 이미지가 가볍고, 버전 충돌이 없다.
#  -> 젯슨은 arm64라서, python:3.11-slim 의 arm64 변형이 자동으로 받아진다.
FROM python:3.11-slim-bookworm

# 오디오 런타임 라이브러리 (PortAudio + ALSA)
#  - libportaudio2 : sounddevice가 사용
#  - libasound2    : ALSA 런타임
#  - alsa-utils    : arecord/aplay 등 디버깅 도구 (마이크 확인용)
RUN apt-get update && apt-get install -y --no-install-recommends \
        libportaudio2 \
        libasound2 \
        alsa-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# openWakeWord 모델(특징 추출 + 사전학습 시동어)을 빌드 시 미리 받아둔다.
# -> 첫 실행 때 네트워크 없이 바로 동작.
RUN python -c "import openwakeword; openwakeword.utils.download_models()"

COPY capture.py .

# silero-VAD 모델을 빌드 시 준비(번들 재사용 or 다운로드) -> 첫 실행 시 네트워크 불필요
RUN python -c "import capture; print('silero:', capture.find_silero_onnx())"

# 현재 파이프라인: 시동어(openWakeWord) + silero-VAD.
CMD ["python", "capture.py"]
