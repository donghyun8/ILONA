"""
마이크 없이 텍스트 입력으로 LLM->TTS 파이프라인만 테스트하는 스크립트.

STT를 건너뛰고 텍스트를 직접 주입해 LLM->TTS 전체 흐름을 검증한다 (정상 케이스).

[2026-07-28(2차) 변경] 음성 3인(Jetson/GPU서버/STT+LLM+TTS) 통합 테스트를 위해
pipeline.py의 타임아웃/폴백 로직을 잠시 비활성화했다. 그에 따라 폴백 동작을
검증하던 아래 3개 테스트(test_realistic_timeout_triggers_fallback,
test_tts_exception_fallback, test_llm_timeout_fallback)는 지금은 의미가 없어져
주석으로 보존만 해두었다 — 폴백 기능을 pipeline.py에서 다시 켤 때 같이 복원할 것.
지금 실제로 도는 건 test_normal_flow()뿐이다.
"""

import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import llm_service, tts_service  # noqa: E402
from server.pipeline import run_text_turn  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent.parent / "logs"


def _run_turn(session_id: str, text: str) -> bytes:
    chunks = []
    start = time.perf_counter()
    run_text_turn(session_id, text, on_audio_chunk=chunks.append)
    elapsed = time.perf_counter() - start
    audio_bytes = b"".join(chunks)
    print(f"  -> {elapsed:.2f}s, 오디오 {len(audio_bytes)} bytes ({len(audio_bytes) / 2 / 32000:.2f}s)", flush=True)
    return audio_bytes


def test_normal_flow():
    """오케스트레이션 배선(LLM 스트리밍 -> 문장별 TTS -> 콜백) 자체가 정상 동작하는지 확인.
    통합 테스트 단계라 타임아웃이 없으니 그냥 끝까지 기다린다."""
    print("=== 정상 흐름 테스트 (타임아웃 없이 끝까지 대기) ===", flush=True)
    audio_bytes = _run_turn("pipeline_test_normal", "나 지금 졸린 것 같아")

    assert len(audio_bytes) > 0, "정상 흐름인데 오디오가 비어있음"
    out_path = OUT_DIR / "pipeline_test_normal.wav"
    sf.write(str(out_path), np.frombuffer(audio_bytes, dtype=np.int16), 32000)
    print(f"  저장: {out_path}")
    print("  PASS (실제 합성 오디오 확인됨)\n", flush=True)


# --- 2026-07-28(2차) 변경: 폴백 검증 테스트 3종, 통합 테스트 기간 동안 비활성화, 주석 보존 ---
# from server.config import DEFAULT_FALLBACK_ALERT_PATH, TIMEOUT_LLM_FIRST_SENTENCE_SEC
# FALLBACK_SIZE = len(Path(DEFAULT_FALLBACK_ALERT_PATH).read_bytes()) - 44  # wav 헤더 44바이트 제외
#
# def test_realistic_timeout_triggers_fallback():
#     """config.py의 실제 타임아웃(TIMEOUT_LLM_FIRST_SENTENCE_SEC=2.0s)으로 같은 문장을 재현.
#
#     STEP 6/7 실측 결과 LLM 첫 문장 지연이 보통 1~4초대(길면 8초대)라 2초 타임아웃을
#     자주 초과한다 — 즉 이 테스트는 '버그로 인한 오작동'이 아니라 '현재 설정값 기준으로
#     안전 폴백이 의도대로 작동하는지'를 보여주는 테스트다."""
#     print("=== [2] 실제 설정값(2초)으로 재현 — 느린 응답 시 폴백이 걸리는지 확인 ===", flush=True)
#     audio_bytes = _run_turn("pipeline_test_realistic", "나 지금 졸린 것 같아")
#     assert len(audio_bytes) > 0, "폴백이 재생되지 않음 (오디오 비어있음)"
#     if len(audio_bytes) == FALLBACK_SIZE:
#         print("  이번 호출은 2초 안에 첫 문장이 안 나와 폴백이 걸림 (현재 타임아웃 설정 기준 예상된 동작)")
#     else:
#         print("  이번 호출은 2초 안에 첫 문장이 나와 정상 합성됨 (LLM 응답 속도 편차로 매번 다를 수 있음)")
#     print("  PASS\n", flush=True)
#
#
# def test_tts_exception_fallback():
#     print("=== [3] TTS 강제 예외 -> 폴백 테스트 ===", flush=True)
#
#     def broken_synthesize_stream(text, profile_id):
#         raise RuntimeError("[테스트 주입] TTS 강제 오류")
#         yield  # pragma: no cover (제너레이터 형태 유지용)
#
#     original = tts_service.synthesize_stream
#     tts_service.synthesize_stream = broken_synthesize_stream
#     try:
#         audio_bytes = _run_turn("pipeline_test_tts_fail", "나 지금 졸린 것 같아")
#     finally:
#         tts_service.synthesize_stream = original
#
#     assert len(audio_bytes) == FALLBACK_SIZE, "폴백 경고음이 재생되지 않음"
#     print("  PASS (폴백 경고음 재생 확인됨)\n", flush=True)
#
#
# def test_llm_timeout_fallback():
#     print("=== [4] LLM 강제 지연(타임아웃) -> 폴백 테스트 ===", flush=True)
#
#     def slow_generate_stream(session_id, user_text, cancel_event=None):
#         time.sleep(TIMEOUT_LLM_FIRST_SENTENCE_SEC + 1.0)
#         yield "이 문장은 타임아웃 때문에 안 나와야 정상입니다."
#
#     original = llm_service.generate_stream
#     llm_service.generate_stream = slow_generate_stream
#     try:
#         audio_bytes = _run_turn("pipeline_test_llm_timeout", "나 지금 졸린 것 같아")
#     finally:
#         llm_service.generate_stream = original
#
#     assert len(audio_bytes) == FALLBACK_SIZE, "폴백 경고음이 재생되지 않음"
#     print("  PASS (타임아웃 감지 및 폴백 경고음 재생 확인됨)\n", flush=True)
# ----------------------------------------------------------------------------------------


def _warm_up():
    print("=== 워밍업: LLM/TTS 모델 미리 로드 ===", flush=True)
    start = time.perf_counter()
    llm_service.load_model()
    tts_service.load_model()
    print(f"  워밍업 완료 ({time.perf_counter() - start:.1f}s)\n", flush=True)


if __name__ == "__main__":
    _warm_up()
    test_normal_flow()
    print("모든 테스트 통과", flush=True)
