"""
[STEP 5 임시 검증 스크립트] tts_service.synthesize_stream 동작 확인용.

STEP 4에서 등록한 minjae 프로필로 임의의 문장을 합성하고,
첫 오디오 청크가 나오기까지 걸린 시간과 전체 청크 수/길이를 확인한다.

검증 후 삭제 가능한 일회성 스크립트 — 정식 테스트 스위트가 아님.
"""

import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.tts_service import synthesize_stream  # noqa: E402

PROFILE_ID = "minjae"
TEXT = "졸음이 감지됐어요. 안전한 곳에 잠깐 정차하는 게 어떨까요?"
SAMPLE_RATE = 32000


def main() -> None:
    print(f"합성 요청: '{TEXT}' (profile={PROFILE_ID})")
    start = time.perf_counter()
    chunks = []
    for i, chunk in enumerate(synthesize_stream(TEXT, PROFILE_ID)):
        chunks.append(chunk)
        print(f"  청크 {i}: {len(chunk)} bytes (t={time.perf_counter() - start:.2f}s)")
    total_elapsed = time.perf_counter() - start

    audio_bytes = b"".join(chunks)
    audio = np.frombuffer(audio_bytes, dtype=np.int16)
    out_path = Path(__file__).resolve().parent.parent / "voice_profiles" / PROFILE_ID / "tts_stream_test.wav"
    sf.write(str(out_path), audio, SAMPLE_RATE)

    print(f"\n총 {len(chunks)}개 청크, 전체 {total_elapsed:.2f}s")
    print(f"합성 오디오 길이: {len(audio) / SAMPLE_RATE:.2f}s")
    print(f"저장 경로: {out_path}")


if __name__ == "__main__":
    main()
