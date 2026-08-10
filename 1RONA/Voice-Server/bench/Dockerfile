# LLM 교체 비교 벤치 전용 이미지 (STT/TTS 없음 — LLM 입출력만 잰다)
#
# 서버 이미지와 같은 베이스를 쓰되 transformers 만 최신으로 올린다:
#   - kanana-2 계열(Qwen3 아키텍처 / 커스텀 Kanana2Tiny)은 transformers>=4.57 요구
#   - 서버 본체는 GPT-SoVITS 가 transformers<=4.50 을 요구해 4.50.0 에 고정돼 있다
#     -> 이 이미지는 벤치 전용이라 그 제약과 무관. 이기는 모델을 서버에 넣을 때는
#        TTS 서브프로세스 venv 분리(transformers 이원화)가 별도로 필요하다.
FROM pytorch/pytorch:2.6.0-cuda12.4-cudnn9-runtime

RUN pip install --no-cache-dir \
        "transformers>=4.57,<5" \
        "accelerate>=1.2" \
        "bitsandbytes>=0.50" \
        "kss==6.0.6" \
        pecab \
        sentencepiece \
        protobuf

# 저장소 루트를 /app 에 마운트해서 쓴다:
#   docker run --rm --gpus all -v <ilona-voice-ai 절대경로>:/app llm-bench \
#     python bench/bench_llm.py --model-dir models/<모델폴더>
WORKDIR /app
ENV PYTHONPATH=/app \
    PYTHONIOENCODING=utf-8

CMD ["python", "bench/bench_llm.py", "--help"]
