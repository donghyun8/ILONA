"""
[진단, 수정 전] STT/LLM/TTS 각 단계 latency를 개별적으로, 그리고 "TTS 단독" vs
"TTS + LLM 동시 실행" 조건으로 나눠서 실측한다. "GPU 경합" 같은 뭉뚱그린 설명 대신
구체적인 숫자로 병목을 확인하기 위한 스크립트.

측정 항목:
  1. STT 단독: 여러 길이의 발화에 대해 추론 시간 / 실시간 대비 배율(RTF)
  2. LLM 단독: 첫 토큰 시간, 토큰당 생성 속도(tok/s), 문장 수/토큰 수
  3. TTS 단독 (LLM 미로드 상태): 같은 문장 5회 반복 첫 청크 지연
  4. TTS + LLM 로드만 됨(생성 안 함): TTS 지연이 "VRAM만 차지해도" 느려지는지 확인
  5. TTS + LLM 실제 생성 중(동시 실행): TTS 지연이 "동시 커널 실행"으로 느려지는지 확인
"""

import sys
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import llm_service, stt_service, tts_service  # noqa: E402
from server.audio_utils import resample_audio  # noqa: E402
from server.config import DEFAULT_VOICE_PROFILE_ID, PROJECT_ROOT, VAD_SAMPLE_RATE  # noqa: E402
from server.websocket_handler import _decode_utterance_wav  # noqa: E402

TEST_WAV = PROJECT_ROOT.parent / "stt음성파일.wav"
FIXED_TEXT = "많이 졸려 보여, 지금 바로 안전한 곳에 정차해서 좀 쉬어야 해"


def get_test_clips():
    """길이가 다른 발화 클립 3개를 실제 파일에서 뽑는다."""
    audio, sr = sf.read(str(TEST_WAV), dtype="float32")
    audio_16k = resample_audio(audio, sr, VAD_SAMPLE_RATE)
    return {
        "1.4s": audio_16k[int(3.3 * VAD_SAMPLE_RATE): int(4.74 * VAD_SAMPLE_RATE)],
        "2.5s": audio_16k[int(4.97 * VAD_SAMPLE_RATE): int(7.5 * VAD_SAMPLE_RATE)],
        "4.2s": audio_16k[int(3.3 * VAD_SAMPLE_RATE): int(7.5 * VAD_SAMPLE_RATE)],
    }


def test_1_stt_alone():
    print("=== [1] STT 단독 (여러 길이) ===")
    stt_service.load_model()
    clips = get_test_clips()
    for label, clip in clips.items():
        start = time.perf_counter()
        text = stt_service.transcribe(clip)
        elapsed = time.perf_counter() - start
        duration = len(clip) / VAD_SAMPLE_RATE
        print(f"  {label} 오디오: {elapsed:.2f}s 소요 (RTF={elapsed/duration:.2f}x) -> '{text}'")
    print()


def test_2_llm_alone():
    print("=== [2] LLM 단독 ===")
    llm_service.load_model()
    tokenizer = llm_service._tokenizer
    session_id = "diag_llm"
    start = time.perf_counter()
    sentences = []
    first_sentence_time = None
    for sentence in llm_service.generate_stream(session_id, "나 지금 졸린 것 같아"):
        if first_sentence_time is None:
            first_sentence_time = time.perf_counter() - start
        sentences.append(sentence)
    total = time.perf_counter() - start
    full_text = " ".join(sentences)
    n_tokens = len(tokenizer.encode(full_text))
    print(f"  문장 수: {len(sentences)}, 첫 문장까지: {first_sentence_time:.2f}s, 전체: {total:.2f}s")
    print(f"  총 토큰수 approx: {n_tokens}, 처리량 approx: {n_tokens/total:.1f} tok/s")
    for i, s in enumerate(sentences):
        print(f"    문장{i+1}: {s}")
    print()


def test_3_tts_alone():
    print("=== [3] TTS 단독 (LLM 미로드 상태) ===")
    times = []
    for i in range(5):
        start = time.perf_counter()
        first_chunk_time = None
        chunks = []
        for chunk in tts_service.synthesize_stream(FIXED_TEXT, DEFAULT_VOICE_PROFILE_ID):
            if first_chunk_time is None:
                first_chunk_time = time.perf_counter() - start
            chunks.append(chunk)
        times.append(first_chunk_time)
        print(f"  시도 {i+1}: 첫 청크 {first_chunk_time:.2f}s")
    print(f"  평균: {sum(times)/len(times):.2f}s, 최대: {max(times):.2f}s, 최소: {min(times):.2f}s\n")
    return times


def test_4_tts_with_llm_idle():
    print("=== [4] TTS (LLM 로드됐지만 생성 안 함 — VRAM 점유 효과만) ===")
    llm_service.load_model()  # 이미 로드돼있으면 즉시 반환
    times = []
    for i in range(5):
        start = time.perf_counter()
        first_chunk_time = None
        for chunk in tts_service.synthesize_stream(FIXED_TEXT, DEFAULT_VOICE_PROFILE_ID):
            if first_chunk_time is None:
                first_chunk_time = time.perf_counter() - start
        times.append(first_chunk_time)
        print(f"  시도 {i+1}: 첫 청크 {first_chunk_time:.2f}s")
    print(f"  평균: {sum(times)/len(times):.2f}s, 최대: {max(times):.2f}s, 최소: {min(times):.2f}s\n")
    return times


def test_5_tts_with_llm_active():
    print("=== [5] TTS (LLM이 실제로 토큰 생성 중 — 동시 실행) ===")
    times = []
    for i in range(5):
        done_event = threading.Event()

        def _llm_worker():
            for _ in llm_service.generate_stream(f"diag_concurrent_{i}", "나 지금 졸린 것 같아 좀 더 말해줘"):
                pass
            done_event.set()

        llm_thread = threading.Thread(target=_llm_worker, daemon=True)
        llm_thread.start()
        time.sleep(0.3)  # LLM이 실제로 토큰을 뽑기 시작할 시간을 잠깐 줌

        start = time.perf_counter()
        first_chunk_time = None
        for chunk in tts_service.synthesize_stream(FIXED_TEXT, DEFAULT_VOICE_PROFILE_ID):
            if first_chunk_time is None:
                first_chunk_time = time.perf_counter() - start
        times.append(first_chunk_time)
        llm_still_running = not done_event.is_set()
        print(f"  시도 {i+1}: 첫 청크 {first_chunk_time:.2f}s (LLM 생성 {'진행 중이었음' if llm_still_running else '이미 끝남'})")
        llm_thread.join(timeout=15)
    print(f"  평균: {sum(times)/len(times):.2f}s, 최대: {max(times):.2f}s, 최소: {min(times):.2f}s\n")
    return times


if __name__ == "__main__":
    # 순서 중요: LLM을 로드하기 "전에" TTS 단독 측정부터 해야
    # "LLM 미로드 상태"라는 조건이 성립함.
    test_1_stt_alone()
    t3 = test_3_tts_alone()
    test_2_llm_alone()
    t4 = test_4_tts_with_llm_idle()
    t5 = test_5_tts_with_llm_active()

    print("=== 요약 ===")
    print(f"TTS 단독(LLM 없음):        평균 {sum(t3)/len(t3):.2f}s")
    print(f"TTS + LLM 로드(idle):      평균 {sum(t4)/len(t4):.2f}s")
    print(f"TTS + LLM 실제 생성 중:    평균 {sum(t5)/len(t5):.2f}s")
