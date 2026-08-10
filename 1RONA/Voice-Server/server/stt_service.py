"""
faster-whisper 기반 STT 서비스. 서버 시작 시 한 번만 로드하는 싱글턴 구조.

2026-07-31(실시간 PCM 스트리밍):
- 추론 lock 추가. /ws/voice-stream이 발화 중 partial STT를 돌리는 동안 REST /voice나
  다른 발화의 final이 같은 WhisperModel에 동시에 들어올 수 있는데, faster-whisper는
  모델 인스턴스의 스레드 안전성을 보장하지 않는다. 여기서 직렬화한다.
- warm_up() 추가. TTS와 같은 이유로 첫 실제 요청이 CUDA 커널 초기화 비용을 물지 않게 한다.
- partial/final을 로그에서 구분한다. 두 호출은 목적도 파라미터도 다르다
  (partial=속도 우선 greedy, final=품질 우선 beam search).
"""

import threading
import time
from typing import Callable, Optional

import numpy as np
import torch
from faster_whisper import WhisperModel
from faster_whisper.utils import download_model

from server.config import (
    STT_COMPUTE_TYPE,
    STT_DEVICE,
    STT_FINAL_BEAM_SIZE,
    STT_MODEL_LOCAL_DIR,
    STT_MODEL_SIZE,
    STT_NO_SPEECH_THRESHOLD,
    STT_PARTIAL_BEAM_SIZE,
    STT_VAD_FILTER,
    VOICE_STREAM_SAMPLE_RATE,
)
from server.utils.logger import get_latency_logger, get_logger

logger = get_logger(__name__)
latency_logger = get_latency_logger()

_model: Optional[WhisperModel] = None

# WhisperModel 인스턴스 하나에 대한 동시 추론을 막는다.
# faster-whisper(CTranslate2)는 모델 단위 스레드 안전성을 문서로 보장하지 않고,
# 스트리밍 경로가 생기면서 "발화 중 partial + 다른 요청의 final"이 실제로 겹칠 수
# 있게 됐다. GPU 경합으로 둘 다 느려지는 것도 막아준다.
_inference_lock = threading.Lock()


def load_model() -> WhisperModel:
    """faster-whisper large-v3 모델을 싱글턴으로 로드한다. 이미 로드돼 있으면 그대로 반환한다.

    최초 1회는 STT_MODEL_LOCAL_DIR로 모델을 다운로드한다 (symlink 미사용,
    huggingface_hub 기본 캐시 경로의 Windows symlink 권한 문제를 회피하기 위함)."""
    global _model
    if _model is not None:
        return _model

    if not STT_MODEL_LOCAL_DIR.exists() or not any(STT_MODEL_LOCAL_DIR.iterdir()):
        logger.info(f"faster-whisper({STT_MODEL_SIZE}) 다운로드 시작 → {STT_MODEL_LOCAL_DIR}")
        download_model(STT_MODEL_SIZE, output_dir=str(STT_MODEL_LOCAL_DIR))
        logger.info("다운로드 완료")

    start = time.perf_counter()
    _model = WhisperModel(str(STT_MODEL_LOCAL_DIR), device=STT_DEVICE, compute_type=STT_COMPUTE_TYPE)
    elapsed = time.perf_counter() - start

    # 주의: faster-whisper는 CTranslate2 백엔드를 쓰기 때문에 PyTorch 캐싱 할당자를
    # 거치지 않는 CUDA 메모리를 직접 잡는다. 따라서 torch.cuda.memory_allocated()는
    # CTranslate2가 잡은 VRAM을 반영하지 못할 수 있음 (실측 결과 README에 기록 예정).
    vram_gb = torch.cuda.memory_allocated() / 1024**3
    logger.info(
        f"faster-whisper({STT_MODEL_SIZE}) 로드 완료 ({elapsed:.2f}s, "
        f"device={STT_DEVICE}, compute_type={STT_COMPUTE_TYPE}), "
        f"torch.cuda.memory_allocated()={vram_gb:.3f}GB"
    )
    return _model


def warm_up() -> None:
    """1초짜리 오디오를 한 번 인식시켜 CUDA 커널 초기화 비용을 서버 기동 시점으로 옮긴다.

    TTS의 _warm_up()과 같은 목적이다. 실패해도 치명적이지 않으므로 경고만 남긴다
    (첫 실제 요청이 그만큼 느려질 뿐).

    주의: **여기서는 vad_filter를 반드시 꺼야 한다.** 무음을 넣고 vad_filter를 켜면
    Silero VAD가 전 구간을 잘라내서 Whisper 디코더가 아예 실행되지 않는다 — 실측으로
    확인함(2026-07-31: vad_filter 도입 후 워밍업이 1.53s → 0.06s로 떨어짐). 그러면
    워밍업을 "성공"으로 로그에 남기면서 정작 디코더는 안 데워지고, 그 비용을 첫 실제
    사용자 요청이 대신 문다."""
    try:
        start = time.perf_counter()
        silence = np.zeros(VOICE_STREAM_SAMPLE_RATE, dtype=np.float32)
        # partial/final 두 경로 모두 beam_size가 달라 커널 경로도 다를 수 있어 둘 다 돌린다.
        _transcribe(silence, kind="warmup-partial", beam_size=STT_PARTIAL_BEAM_SIZE,
                    log=False, vad_filter=False)
        _transcribe(silence, kind="warmup-final", beam_size=STT_FINAL_BEAM_SIZE,
                    log=False, vad_filter=False)
        logger.info(f"STT 워밍업 완료 ({time.perf_counter() - start:.2f}s)")
    except Exception as e:
        logger.warning(f"STT 워밍업 실패(치명적이지 않음, 첫 실제 요청이 느릴 수 있음): {e}")


def _transcribe(
    audio_buffer: np.ndarray,
    *,
    kind: str,
    beam_size: int,
    log: bool = True,
    log_context: str = "",
    vad_filter: Optional[bool] = None,
    should_run: Optional[Callable[[], bool]] = None,
) -> str:
    """실제 추론. 추론 lock으로 직렬화한다.

    kind는 로그에서 partial/final을 구분하기 위한 라벨이며 추론 결과에는 영향이 없다.
    vad_filter를 명시하면 설정값(STT_VAD_FILTER)을 덮어쓴다 — warm_up()만 쓴다.

    should_run은 "이 작업이 아직 유효한가"를 묻는 콜백이다. **lock을 잡기 전과 잡은
    직후 두 번** 확인해서, 그 사이에 무효가 된 작업(예: soft_endpoint 취소로 폐기된
    speculative partial)은 GPU 추론을 아예 시작하지 않고 즉시 빈 문자열로 끝낸다.

    이게 없으면 취소된 speculative 작업들이 스레드풀에서 순서대로 lock을 잡고 각자
    풀 추론을 돌아버려서, 뒤에 온 hard endpoint의 final이 그 뒤에 줄을 서게 된다
    (실측: soft 취소가 반복된 발화에서 hard endpoint → stt_final 18.39초).
    asyncio 태스크를 cancel해도 이미 스레드풀로 넘어간 호출은 멈출 수 없기 때문에,
    중단 지점을 스레드 안쪽에 둬야 한다."""
    if vad_filter is None:
        vad_filter = STT_VAD_FILTER

    if should_run is not None and not should_run():
        logger.info(f"STT {kind} 시작 전 폐기 (이미 무효){log_context}")
        return ""

    model = load_model()

    wait_start = time.perf_counter()
    with _inference_lock:
        lock_wait_ms = (time.perf_counter() - wait_start) * 1000
        # lock을 기다리는 동안 무효가 됐을 수 있다 — 추론 직전에 한 번 더 본다.
        if should_run is not None and not should_run():
            logger.info(
                f"STT {kind} lock 획득 후 폐기 (대기 중 무효화, lock_wait={lock_wait_ms:.0f}ms)"
                f"{log_context}"
            )
            return ""
        start = time.perf_counter()
        segments, info = model.transcribe(
            audio_buffer,
            language="ko",
            beam_size=beam_size,
            # partial은 직전 결과에 조건을 걸면 앞부분 인식이 계속 흔들려서 끈다.
            # final도 발화 단위 1회 인식이라 이전 컨텍스트가 없어 동작에 차이가 없다.
            condition_on_previous_text=False,
            # 무음 구간을 인식 전에 잘라내 hallucination을 막는다 (config 주석 참고).
            vad_filter=vad_filter,
        )
        # vad_filter를 통과했더라도 "음성 없음" 확률이 높은 segment는 버린다.
        kept, dropped = [], 0
        for segment in segments:
            if getattr(segment, "no_speech_prob", 0.0) >= STT_NO_SPEECH_THRESHOLD:
                dropped += 1
                continue
            kept.append(segment.text)
        text = "".join(kept)
        elapsed = time.perf_counter() - start

    if log:
        audio_sec = len(audio_buffer) / VOICE_STREAM_SAMPLE_RATE
        latency_logger.info(
            f"STT {kind}: {elapsed * 1000:.0f}ms (lock_wait={lock_wait_ms:.0f}ms, "
            f"audio={audio_sec:.2f}s, beam={beam_size}){log_context}"
        )
        logger.info(
            f"STT {kind} 완료 ({elapsed:.2f}s, lock_wait={lock_wait_ms:.0f}ms, "
            f"audio={audio_sec:.2f}s), 언어={info.language}(prob={info.language_probability:.2f}), "
            f"결과 길이={len(text)}자"
            + (f", 무음 판정으로 버린 segment {dropped}개" if dropped else "")
            + log_context
        )
    return text.strip()


def transcribe(audio_buffer: np.ndarray) -> str:
    """16kHz mono float32 오디오 버퍼(VAD가 잘라준 발화 구간)를 받아 한국어 텍스트로 반환한다.

    기존 호출자(REST /voice, /ws/voice, pipeline.run_pipeline)를 위한 시그니처 그대로.
    내부적으로는 final 품질 설정으로 동작한다."""
    return _transcribe(audio_buffer, kind="final", beam_size=STT_FINAL_BEAM_SIZE)


def transcribe_partial(
    audio_buffer: np.ndarray,
    *,
    log_context: str = "",
    should_run: Optional[Callable[[], bool]] = None,
) -> str:
    """발화 도중 누적된 PCM snapshot을 속도 우선(greedy)으로 인식한다.

    결과는 확정이 아니다 — hard endpoint에서 transcribe_final()이 다시 전체 버퍼를
    인식해 확정한다. 이 호출의 목적은 사용자가 말하는 동안 인식 연산을 미리 시작해
    발화 종료 후 대기 시간을 줄이는 것이다.

    should_run으로 "아직 유효한 speculative 작업인가"를 넘긴다. 무효가 되면 GPU를
    쓰지 않고 즉시 빠져서, 뒤에 온 hard endpoint final이 줄을 서지 않게 한다."""
    return _transcribe(
        audio_buffer, kind="partial", beam_size=STT_PARTIAL_BEAM_SIZE,
        log_context=log_context, should_run=should_run,
    )


def transcribe_final(
    audio_buffer: np.ndarray,
    *,
    log_context: str = "",
    should_run: Optional[Callable[[], bool]] = None,
    kind: str = "final",
) -> str:
    """발화 전체를 품질 우선(beam search)으로 인식해 확정한다.

    두 곳에서 쓴다:
      - hard endpoint의 확정 (should_run 없음 — 취소 대상이 아니라 최우선 처리 대상)
      - soft endpoint의 **선행 확정**(kind="final-speculative"). 재발화로 무효가 될 수
        있으므로 should_run을 받는다. soft~hard 사이 500ms를 미리 써서 hard 도착 시
        대기 시간을 줄이는 용도다 — 같은 오디오면 hard에서 이 결과를 그대로 쓴다."""
    return _transcribe(
        audio_buffer, kind=kind, beam_size=STT_FINAL_BEAM_SIZE,
        log_context=log_context, should_run=should_run,
    )
