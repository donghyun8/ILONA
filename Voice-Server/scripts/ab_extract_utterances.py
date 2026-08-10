"""
LLM 이관(Qwen -> Kanana) A/B 비교용 고정 입력 발화 WAV 생성 스크립트.

교체 전/후를 공정하게 비교하려면 **완전히 동일한 입력 오디오**를 써야 한다.
매번 VAD로 즉석 추출하면 추출 경계가 미세하게 달라질 수 있어, 여기서 한 번만
추출해 WAV 파일로 고정해두고 이후 측정은 항상 그 파일들을 재사용한다.

출력 포맷은 docs/voice-protocol.md가 규정한 엣지(Jetson) 전송 포맷과 동일하게 맞춘다:
  RIFF WAV / Microsoft PCM / signed 16-bit / mono / 16,000 Hz

사용:
  .venv\\Scripts\\python.exe scripts/ab_extract_utterances.py
  .venv\\Scripts\\python.exe scripts/ab_extract_utterances.py --out-dir D:/somewhere --max-seconds 60
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.audio_utils import int16_to_float32, resample_audio  # noqa: E402
from server.config import PROJECT_ROOT, VAD_FRAME_SAMPLES, VAD_SAMPLE_RATE  # noqa: E402
from server.vad import VADState, VoiceActivityDetector  # noqa: E402

# 기본 원본: STEP 3/4/7에서 계속 쓰인 실제 한국어 발화 녹음(57.4초).
# README의 STEP 7 재검증 수치(평균 5.67초 등)와 같은 소스를 쓰므로 연속성이 유지된다.
DEFAULT_SOURCE = PROJECT_ROOT.parent / "stt음성파일.wav"
# 측정 산출물은 소스 코드가 아니므로 리포지토리 밖에 둔다 (git 오염 방지).
DEFAULT_OUT_DIR = Path.home() / "ilona-baseline-qwen" / "utterances"

MIN_UTTERANCE_SEC = 0.8  # 너무 짧은 조각은 STT가 의미 있는 텍스트를 못 만들어 제외


def extract(source: Path, max_seconds: float) -> list:
    """원본 녹음에서 Silero VAD로 자연스러운 발화 구간들을 잘라낸다.

    서버의 프로덕션 경로는 엣지가 이미 발화 단위로 잘라 보내는 방식이라 서버측 VAD를
    쓰지 않는다(websocket_handler.py의 _VoiceSession은 주석 처리됨). 여기서 VAD를 쓰는
    것은 순수하게 "테스트 입력 데이터를 만들기 위한 용도"이며 서버 동작과는 무관하다.
    Silero VAD는 CPU에서 동작하므로 GPU VRAM을 점유하지 않는다."""
    audio, sr = sf.read(str(source), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    audio_16k = resample_audio(audio, sr, VAD_SAMPLE_RATE)
    if max_seconds > 0:
        audio_16k = audio_16k[: int(max_seconds * VAD_SAMPLE_RATE)]
    pcm16 = (np.clip(audio_16k, -1.0, 1.0) * 32767.0).astype(np.int16)

    vad = VoiceActivityDetector()
    speaking = False
    speech_frames: list = []
    utterances: list = []

    n_frames = len(pcm16) // VAD_FRAME_SAMPLES
    for i in range(n_frames):
        frame_int16 = pcm16[i * VAD_FRAME_SAMPLES : (i + 1) * VAD_FRAME_SAMPLES]
        state = vad.process_frame(int16_to_float32(frame_int16))

        if state == VADState.SPEAKING and not speaking:
            speaking = True
            speech_frames = []
        if speaking:
            speech_frames.append(frame_int16)

        if state == VADState.SPEECH_ENDED:
            speaking = False
            if speech_frames:
                utt = np.concatenate(speech_frames)
                if len(utt) / VAD_SAMPLE_RATE >= MIN_UTTERANCE_SEC:
                    utterances.append(utt)
            speech_frames = []

    return utterances


def main() -> None:
    parser = argparse.ArgumentParser(description="A/B 비교용 고정 입력 발화 WAV 생성")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE, help="원본 녹음 WAV 경로")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="발화 WAV 저장 폴더")
    parser.add_argument(
        "--max-seconds", type=float, default=0,
        help="원본에서 사용할 최대 길이(초). 0이면 전체 사용",
    )
    args = parser.parse_args()

    if not args.source.exists():
        raise SystemExit(f"원본 파일이 없습니다: {args.source}")

    print(f"원본: {args.source}")
    utterances = extract(args.source, args.max_seconds)
    if not utterances:
        raise SystemExit("발화 구간을 하나도 추출하지 못했습니다. 원본/VAD 설정을 확인하세요.")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    # 이전 실행 결과가 섞이면 A/B 입력 집합이 달라지므로 기존 파일을 먼저 정리한다.
    for stale in sorted(args.out_dir.glob("utt_*.wav")):
        stale.unlink()

    print(f"\n발화 {len(utterances)}개 추출 -> {args.out_dir}")
    total_sec = 0.0
    for idx, utt in enumerate(utterances, start=1):
        duration = len(utt) / VAD_SAMPLE_RATE
        total_sec += duration
        out_path = args.out_dir / f"utt_{idx:02d}.wav"
        # 엣지 전송 포맷과 동일하게 16kHz mono PCM_16으로 저장
        sf.write(str(out_path), utt, VAD_SAMPLE_RATE, subtype="PCM_16")
        print(f"  {out_path.name}  {duration:5.2f}s  {out_path.stat().st_size:>7,d} bytes")

    print(f"\n합계 {len(utterances)}개 / {total_sec:.2f}초")
    print("이 파일들을 교체 전/후 측정에 그대로 재사용해야 비교가 공정하다.")


if __name__ == "__main__":
    main()
