"""
[STEP 3 임시 검증 스크립트] STT 서비스(faster-whisper) 동작 확인용.

사용자가 준비한 실제 한국어 발화 wav 파일로 로드~추론까지 걸린 시간과
인식된 텍스트를 콘솔에 출력한다. 원본 파일은 48kHz라 faster-whisper의
decode_audio()로 16kHz mono float32로 변환한 뒤 전달한다
(파이프라인 운영 시에는 VAD가 이미 16kHz로 잘라준 버퍼가 들어오므로
이 변환은 테스트 하네스에서만 필요).

검증 후 삭제 가능한 일회성 스크립트 — 정식 테스트 스위트가 아님.
"""

import subprocess
import sys
import time
from pathlib import Path

import torch
from faster_whisper.audio import decode_audio

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.stt_service import load_model, transcribe  # noqa: E402
from server.config import PROJECT_ROOT  # noqa: E402

TEST_WAV = PROJECT_ROOT.parent / "stt음성파일.wav"


def main() -> None:
    if not TEST_WAV.exists():
        print(f"테스트 wav를 찾을 수 없습니다: {TEST_WAV}")
        return

    print(f"테스트 wav: {TEST_WAV.name}")
    audio = decode_audio(str(TEST_WAV), sampling_rate=16000)
    print(f"디코딩 완료 (16kHz mono, {len(audio) / 16000:.1f}s)")

    load_start = time.perf_counter()
    load_model()
    load_elapsed = time.perf_counter() - load_start
    print(f"모델 로드: {load_elapsed:.2f}s")
    print(f"torch.cuda.memory_allocated(): {torch.cuda.memory_allocated() / 1024**3:.3f}GB")
    print(f"torch.cuda.memory_reserved(): {torch.cuda.memory_reserved() / 1024**3:.3f}GB")
    nvidia_smi = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader"],
        capture_output=True, text=True,
    )
    print(f"nvidia-smi memory.used (실측 대조용): {nvidia_smi.stdout.strip()}")

    infer_start = time.perf_counter()
    text = transcribe(audio)
    infer_elapsed = time.perf_counter() - infer_start

    print(f"\n추론 시간: {infer_elapsed:.2f}s")
    print(f"인식 결과:\n{text}")


if __name__ == "__main__":
    main()
