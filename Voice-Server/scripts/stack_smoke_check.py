"""
STT + LLM + TTS 3종 스택 스모크 체크 + VRAM 실측 리포트.

용도
  1) transformers 버전 업그레이드 같은 환경 변경 후, 세 모델이 실제 운영 설정
     (cuda + fp16)에서 여전히 로드/추론되는지 빠르게 확인
  2) 모델 교체(Qwen -> Kanana) 전후의 VRAM 실측치를 같은 방법으로 비교

서버(main.py)를 띄우지 않고 각 서비스 모듈을 직접 호출하므로, 포트 충돌이나
uvicorn 기동 시간 없이 순수하게 "모델이 되는가"만 본다. 로드 순서는 main.py의
_load_all_models()와 동일하게 STT -> LLM -> TTS로 맞춘다.

VRAM 측정 방법이 모델마다 다른 이유 (README STEP 3/5에 실측 기록됨):
  - STT(faster-whisper)는 CTranslate2 백엔드라 PyTorch 캐싱 할당자를 안 거쳐서
    torch.cuda.memory_allocated()에 안 잡힌다 -> nvidia-smi로 봐야 한다
  - TTS(GPT-SoVITS api_v2.py)는 별도 프로세스라 역시 우리 프로세스에서 안 보인다
  - LLM은 같은 프로세스의 PyTorch 텐서라 memory_allocated()가 정확하다
따라서 nvidia-smi(전체 GPU 사용량)를 주 지표로 쓰고, LLM만 추가로 torch 값을 병기한다.

사용:
  .venv\\Scripts\\python.exe scripts/stack_smoke_check.py
  .venv\\Scripts\\python.exe scripts/stack_smoke_check.py --skip-tts
"""

import argparse
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402

TEST_TEXT = "졸음이 오면 잠깐 쉬어가자."
TEST_USER_UTTERANCE = "조금 졸린 것 같아."
# Phase 0에서 만든 고정 입력 발화(A/B 비교와 같은 소스)를 STT 검증에 재사용한다.
DEFAULT_STT_WAV = Path.home() / "ilona-baseline-qwen" / "utterances" / "utt_02.wav"


def gpu_used_mib() -> float:
    """nvidia-smi 기준 GPU 전체 VRAM 사용량(MiB). 다른 프로세스가 GPU를 쓰고 있으면
    그만큼 포함되므로, 이 스크립트는 GPU가 유휴인 상태에서 돌려야 정확하다."""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        return float(r.stdout.strip().splitlines()[0])
    except Exception:
        return float("nan")


def main() -> None:
    parser = argparse.ArgumentParser(description="STT/LLM/TTS 스택 스모크 체크")
    parser.add_argument("--stt-wav", type=Path, default=DEFAULT_STT_WAV, help="STT 검증용 발화 WAV")
    parser.add_argument("--skip-stt", action="store_true")
    parser.add_argument("--skip-llm", action="store_true")
    parser.add_argument("--skip-tts", action="store_true")
    parser.add_argument("--out", type=Path, default=None, help="TTS 결과 WAV 저장 경로")
    args = parser.parse_args()

    import torch
    import transformers

    print("=" * 72)
    print("STT + LLM + TTS 스택 스모크 체크")
    print("=" * 72)
    print(f"transformers={transformers.__version__}  torch={torch.__version__}")
    print(f"GPU={torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'N/A'}")

    baseline = gpu_used_mib()
    print(f"시작 시점 GPU 사용량: {baseline:.0f} MiB")
    if baseline > 500:
        print("  [경고] GPU가 이미 사용 중입니다 (컨테이너/다른 프로세스?). VRAM 수치가 부정확해집니다.")

    vram: dict = {}
    failures: list = []

    # --- 1. STT ---
    if not args.skip_stt:
        print("\n[1/3] STT (faster-whisper)")
        try:
            from server import stt_service

            t0 = time.perf_counter()
            stt_service.load_model()
            load_sec = time.perf_counter() - t0
            vram["stt"] = gpu_used_mib()
            print(f"      로드 {load_sec:.1f}s, GPU 누적 {vram['stt']:.0f} MiB (+{vram['stt'] - baseline:.0f})")

            if not args.stt_wav.exists():
                print(f"      [건너뜀] 검증 WAV 없음: {args.stt_wav}")
            else:
                audio, sr = sf.read(str(args.stt_wav), dtype="float32")
                t0 = time.perf_counter()
                text = stt_service.transcribe(audio)
                print(f"      추론 {time.perf_counter() - t0:.2f}s -> '{text}'")
                if not text.strip():
                    raise RuntimeError("STT 결과가 비어 있습니다.")
        except Exception:
            failures.append("STT")
            traceback.print_exc()

    # --- 2. LLM ---
    if not args.skip_llm:
        print("\n[2/3] LLM")
        try:
            from server import llm_service, session_manager
            from server.config import LLM_MODEL_PATH

            print(f"      모델 경로: {LLM_MODEL_PATH}")
            t0 = time.perf_counter()
            llm_service.load_model()
            load_sec = time.perf_counter() - t0
            vram["llm"] = gpu_used_mib()
            torch_gb = torch.cuda.memory_allocated() / 1024**3
            print(f"      로드 {load_sec:.1f}s, GPU 누적 {vram['llm']:.0f} MiB "
                  f"(+{vram['llm'] - vram.get('stt', baseline):.0f}), torch_allocated={torch_gb:.2f}GB")

            session_manager.create_session("smoke")
            t0 = time.perf_counter()
            sentences = list(llm_service.generate_stream("smoke", TEST_USER_UTTERANCE))
            print(f"      생성 {time.perf_counter() - t0:.2f}s, 문장 {len(sentences)}개")
            for s in sentences:
                print(f"        -> {s}")
            if not sentences:
                raise RuntimeError("LLM이 문장을 하나도 생성하지 못했습니다.")
        except Exception:
            failures.append("LLM")
            traceback.print_exc()

    # --- 3. TTS ---
    if not args.skip_tts:
        print("\n[3/3] TTS (GPT-SoVITS api_v2.py)")
        try:
            from server import tts_service
            from server.config import DEFAULT_VOICE_PROFILE_ID, TTS_DEVICE, TTS_IS_HALF

            print(f"      설정: device={TTS_DEVICE}, is_half={TTS_IS_HALF}, profile={DEFAULT_VOICE_PROFILE_ID}")
            t0 = time.perf_counter()
            tts_service.load_model()  # 워밍업 합성 1회 포함
            load_sec = time.perf_counter() - t0
            vram["tts"] = gpu_used_mib()
            print(f"      기동+워밍업 {load_sec:.1f}s, GPU 누적 {vram['tts']:.0f} MiB "
                  f"(+{vram['tts'] - vram.get('llm', vram.get('stt', baseline)):.0f})")

            t0 = time.perf_counter()
            chunks = []
            first_ms = None
            for chunk in tts_service.synthesize_stream(TEST_TEXT, DEFAULT_VOICE_PROFILE_ID):
                if first_ms is None:
                    first_ms = (time.perf_counter() - t0) * 1000
                chunks.append(chunk)
            total = sum(len(c) for c in chunks)
            audio_sec = total / 2 / 32000
            print(f"      스트리밍 청크 {len(chunks)}개, {total:,d} bytes, 오디오 {audio_sec:.2f}s")
            print(f"      첫 청크 {first_ms:.0f}ms, 전체 {time.perf_counter() - t0:.2f}s")
            if audio_sec < 0.5:
                raise RuntimeError(f"합성 오디오가 비정상적으로 짧습니다: {audio_sec:.2f}s")

            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                sf.write(str(args.out), np.frombuffer(b"".join(chunks), dtype=np.int16), 32000, subtype="PCM_16")
                print(f"      결과 WAV -> {args.out}")
        except Exception:
            failures.append("TTS")
            traceback.print_exc()
        finally:
            try:
                tts_service.shutdown()
                print(f"      shutdown 완료, 프로세스 생존={tts_service.is_process_alive()}")
            except Exception as e:
                print(f"      [경고] TTS 정리 실패: {e}")

    # --- VRAM 요약 ---
    print("\n" + "=" * 72)
    print("VRAM 누적 (nvidia-smi, MiB / GB)")
    prev = baseline
    for name in ("stt", "llm", "tts"):
        if name in vram:
            print(f"  {name.upper():4s} 로드 후: {vram[name]:>6.0f} MiB = {vram[name] / 1024:.2f} GB  (증가 +{vram[name] - prev:.0f})")
            prev = vram[name]
    if vram:
        peak = max(vram.values())
        print(f"  최대 동시 사용량: {peak / 1024:.2f} GB / 물리 {8188 / 1024:.2f} GB "
              f"(여유 {(8188 - peak) / 1024:.2f} GB)")
        if peak > 8188 * 0.95:
            print("  [경고] 물리 VRAM 한계에 근접했습니다.")

    print("=" * 72)
    if failures:
        print(f"RESULT: FAIL — 실패한 단계: {', '.join(failures)}")
        raise SystemExit(1)
    print("RESULT: PASS — 세 모델 모두 정상")
    print("=" * 72)


if __name__ == "__main__":
    main()
