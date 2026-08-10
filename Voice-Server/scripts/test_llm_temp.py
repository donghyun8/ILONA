"""
[STEP 6 임시 검증 스크립트] LLM 서비스(llm_service) 동작 확인용.

5턴 정도의 텍스트 대화를 시뮬레이션해서:
- 히스토리가 세션별로 올바르게 유지되는지
- 응답이 페르소나 톤(짧게/안전 유도/반말)에 맞는지
- kss 문장 분리 콜백(yield)이 제대로 트리거되는지
- 모델 로드 시간, 첫 토큰/첫 문장 지연시간, 초당 토큰 수(tok/s) 실측
- STT+TTS+LLM 합산 VRAM이 8GB 예산을 넘지 않는지

를 확인한다. 검증 후 삭제 가능한 일회성 스크립트 — 정식 테스트 스위트가 아님.
"""

import sys
import time
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.llm_service import load_model, generate_stream  # noqa: E402
from server.session_manager import get_history  # noqa: E402

SESSION_ID = "test_session"

TURNS = [
    "안녕",
    "나 지금 좀 졸린 것 같아",
    "오늘 날씨 진짜 좋다 그치",
    "그냥 궁금해서 물어본거야",
    "고마워 조심할게",
]

# STEP 3/5에서 실측한 값 (nvidia-smi 기준)
STT_VRAM_GB = 1.97
TTS_VRAM_GB = 1.68
VRAM_BUDGET_GB = 8.0


def main() -> None:
    print("=== 모델 로드 ===")
    load_start = time.perf_counter()
    model, tokenizer = load_model()
    load_elapsed = time.perf_counter() - load_start
    llm_vram_gb = torch.cuda.memory_allocated() / 1024**3
    print(f"로드 시간: {load_elapsed:.1f}s, VRAM(torch.cuda.memory_allocated): {llm_vram_gb:.2f}GB")

    total_gen_tokens = 0
    total_gen_time = 0.0

    print("\n=== 대화 시뮬레이션 ===")
    for turn_idx, user_text in enumerate(TURNS, start=1):
        print(f"\n--- Turn {turn_idx}: 사용자: {user_text}")
        turn_start = time.perf_counter()
        sentences = []
        for sentence in generate_stream(SESSION_ID, user_text):
            elapsed = time.perf_counter() - turn_start
            print(f"  [{elapsed:.2f}s] AI: {sentence}")
            sentences.append(sentence)
        turn_elapsed = time.perf_counter() - turn_start

        full_text = " ".join(sentences)
        n_tokens = len(tokenizer.encode(full_text))
        total_gen_tokens += n_tokens
        total_gen_time += turn_elapsed
        print(f"  (turn 소요: {turn_elapsed:.2f}s, 생성 토큰수 approx: {n_tokens}, 문장수: {len(sentences)})")

    print("\n=== 세션 히스토리 확인 ===")
    history = get_history(SESSION_ID)
    print(f"히스토리 메시지 수: {len(history)} (turn마다 user+assistant 2개씩 누적)")
    for msg in history:
        print(f"  [{msg['role']}] {msg['content']}")

    print("\n=== 처리량/VRAM 요약 ===")
    tok_per_sec = total_gen_tokens / total_gen_time if total_gen_time > 0 else 0
    print(f"평균 처리량: {tok_per_sec:.1f} tok/s (5턴 합산 {total_gen_tokens} 토큰 / {total_gen_time:.1f}s)")

    total_vram = STT_VRAM_GB + TTS_VRAM_GB + llm_vram_gb
    print(f"VRAM 합산: STT {STT_VRAM_GB}GB + TTS {TTS_VRAM_GB}GB + LLM {llm_vram_gb:.2f}GB = {total_vram:.2f}GB "
          f"(예산 {VRAM_BUDGET_GB}GB, {'초과!' if total_vram > VRAM_BUDGET_GB else '이내'})")


if __name__ == "__main__":
    main()
