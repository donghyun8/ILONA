"""
[STEP 2 임시 검증 스크립트] VoiceActivityDetector 상태 머신 동작 확인용.

발화+무음이 섞인 wav 파일을 512샘플(32ms) 프레임 단위로 잘라 넣으면서
발화 시작/종료 이벤트가 콘솔에 올바르게 찍히는지 확인한다.
아직 우리 프로젝트 자체 녹음 파일이 없어(STEP 4에서 등록 예정),
Silero VAD 레포에 예제로 포함된 wav(torch hub 캐시 경로)를 임시로 사용한다.

검증 후 삭제 가능한 일회성 스크립트 — 정식 테스트 스위트가 아님.
"""

import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.vad import VoiceActivityDetector, VADState  # noqa: E402
from server.config import VAD_FRAME_SAMPLES  # noqa: E402

# Silero VAD 레포에 번들된 예제 wav (16kHz mono, 발화+무음 섞여 있음)
EXAMPLE_WAV = (
    Path.home()
    / ".cache"
    / "torch"
    / "hub"
    / "snakers4_silero-vad_master"
    / "examples"
    / "c++"
    / "aepyx.wav"
)


def main() -> None:
    if not EXAMPLE_WAV.exists():
        print(f"예제 wav를 찾을 수 없습니다: {EXAMPLE_WAV}")
        print("torch.hub.load('snakers4/silero-vad', ...)를 먼저 한 번 실행해 캐시를 받아주세요.")
        return

    audio, sr = sf.read(EXAMPLE_WAV, dtype="float32")
    print(f"테스트 wav 로드: {EXAMPLE_WAV.name} (sr={sr}, 길이={len(audio) / sr:.1f}s)")

    segments = []
    speech_start_sample = None

    def on_start():
        nonlocal speech_start_sample
        speech_start_sample = frame_idx * VAD_FRAME_SAMPLES

    def on_end():
        pass  # 세그먼트 기록은 아래 메인 루프에서 반환값(SPEECH_ENDED) 기준으로 처리

    vad = VoiceActivityDetector(sample_rate=sr, on_speech_start=on_start, on_speech_end=on_end)

    num_frames = len(audio) // VAD_FRAME_SAMPLES
    for frame_idx in range(num_frames):
        start = frame_idx * VAD_FRAME_SAMPLES
        frame = audio[start : start + VAD_FRAME_SAMPLES]
        state = vad.process_frame(frame)

        if state == VADState.SPEECH_ENDED:
            end_sample = (frame_idx + 1) * VAD_FRAME_SAMPLES
            start_sec = speech_start_sample / sr
            end_sec = end_sample / sr
            segments.append((start_sec, end_sec))
            print(f"  발화 구간: {start_sec:.2f}s ~ {end_sec:.2f}s ({end_sec - start_sec:.2f}s)")

    print(f"\n총 {len(segments)}개 발화 구간 감지됨.")


if __name__ == "__main__":
    main()
