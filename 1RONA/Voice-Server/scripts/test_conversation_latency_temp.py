"""
[사용자 요청] 실제 대화 응답 속도 측정: "발화 종료 -> AI 응답(첫 오디오) 시작"까지 시간.

실제 마이크/스피커 없이도(이어폰 문제와 무관하게) 측정 가능하도록, 실제 녹음된
한국어 발화(stt음성파일.wav)에서 VAD로 여러 개의 자연스러운 발화 구간을 뽑아낸 뒤,
각각을 server.pipeline.run_pipeline()에 직접 주입해서 반복 측정한다.
(run_pipeline은 실제 서버가 VAD로부터 SPEECH_ENDED를 받는 시점부터 시작하는 것과
동일한 진입점이라, 이 측정이 실제 상황과 동일하다.)
"""

import logging
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

# Windows 콘솔의 기본 cp949 인코딩으로는 LLM이 가끔 흘리는 중국어 글리치 문자(예: 遥)를
# 못 찍어서 print()가 UnicodeEncodeError로 스크립트 전체를 죽인다 (2026-07-28 실측,
# TTS 서브프로세스에서도 같은 종류의 문제를 PYTHONIOENCODING으로 고쳤던 것과 동일한 원인).
# 이 스크립트는 리포팅용이라 죽는 대신 깨진 문자를 그대로 보여주고 계속 진행하게 한다.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import llm_service, pipeline, stt_service, tts_service  # noqa: E402
from server.audio_utils import int16_to_float32, resample_audio  # noqa: E402
from server.config import DEFAULT_VOICE_PROFILE_ID, PROJECT_ROOT, VAD_FRAME_SAMPLES, VAD_SAMPLE_RATE  # noqa: E402
from server.vad import VADState, VoiceActivityDetector  # noqa: E402

TEST_WAV = PROJECT_ROOT.parent / "stt음성파일.wav"


def extract_utterances(max_seconds: float = 30.0) -> list:
    """실제 발화 파일 앞부분에서 VAD 프레임 버퍼링으로 자연스러운 발화 구간 여러 개를 뽑아낸다.

    2026-07-28: 서버의 _VoiceSession(연속 스트리밍용 VAD 세션)이 엣지 디바이스가
    발화 단위 WAV 파일을 직접 보내는 방식으로 바뀌면서 websocket_handler.py에서
    주석 처리됐다. 이 테스트 스크립트는 여전히 "발화 여러 개를 실제 음성에서 뽑아
    반복 측정"하는 용도로 VAD가 필요하므로, 동일한 프레임 버퍼링 로직을 여기 직접
    인라인한다(서버 프로덕션 경로와는 무관, 순수 테스트 데이터 추출용)."""
    audio, sr = sf.read(str(TEST_WAV), dtype="float32")
    audio_16k = resample_audio(audio, sr, VAD_SAMPLE_RATE)[: int(max_seconds * VAD_SAMPLE_RATE)]
    pcm16 = (np.clip(audio_16k, -1.0, 1.0) * 32767.0).astype(np.int16)

    vad = VoiceActivityDetector()
    speaking = False
    speech_frames: list = []
    utterances = []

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
                utt = int16_to_float32(np.concatenate(speech_frames))
                if len(utt) / VAD_SAMPLE_RATE >= 0.8:  # 너무 짧은 조각(0.8초 미만)은 제외
                    utterances.append(utt)
            speech_frames = []
    return utterances


def warm_up():
    print("=== 워밍업 ===")
    stt_service.load_model()
    llm_service.load_model()
    tts_service.load_model()
    print()


class _CaptureHandler(logging.Handler):
    """트라이얼 하나 동안 발생한 로그 메시지를 모아서, 실제로 폴백이 재생됐는지 /
    LLM이 몇 문장을 냈는지를 사후에 판정하기 위한 임시 핸들러."""

    def __init__(self):
        super().__init__()
        self.messages: list = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def run_trial(idx: int, audio_buffer: np.ndarray) -> dict:
    session_id = f"latency_test_{idx}"
    first_chunk_time = None
    start = time.perf_counter()

    def on_chunk(chunk: bytes):
        nonlocal first_chunk_time
        if first_chunk_time is None:
            first_chunk_time = time.perf_counter() - start

    handler = _CaptureHandler()
    root_logger = logging.getLogger()
    root_logger.addHandler(handler)
    try:
        pipeline.run_pipeline(session_id, audio_buffer, on_chunk, DEFAULT_VOICE_PROFILE_ID)
    finally:
        root_logger.removeHandler(handler)

    sentences = [m.split(": ", 1)[1] for m in handler.messages if "LLM 문장 완성" in m]
    fallback = any("폴백 경고음 재생 완료" in m for m in handler.messages)
    return {
        "first_chunk_time": first_chunk_time,
        "sentence_count": len(sentences),
        "sentences": sentences,
        "fallback": fallback,
    }


if __name__ == "__main__":
    warm_up()

    print("=== 발화 구간 추출 ===")
    utterances = extract_utterances(30.0)
    print(f"발화 구간 {len(utterances)}개 추출됨: {[f'{len(u)/VAD_SAMPLE_RATE:.2f}s' for u in utterances]}\n")

    print("=== 반복 측정 (발화 종료 -> 첫 응답 오디오) ===")
    results = []
    for i, utt in enumerate(utterances):
        r = run_trial(i, utt)
        t = r["first_chunk_time"]
        status = f"{t:.2f}s" if t is not None else "응답 없음"
        fb = "폴백" if r["fallback"] else "정상 응답"
        print(f"  트라이얼 {i + 1} ({len(utt) / VAD_SAMPLE_RATE:.2f}s 발화): {status} [{fb}], 문장수={r['sentence_count']}")
        for s in r["sentences"]:
            print(f"      -> {s}")
        results.append(r)

    ok_results = [r for r in results if r["first_chunk_time"] is not None and not r["fallback"]]
    times = [r["first_chunk_time"] for r in ok_results]
    fallback_count = sum(1 for r in results if r["fallback"])
    sentence_compliant = sum(1 for r in results if r["sentence_count"] <= 1)

    print("\n=== 요약 ===")
    if times:
        print(f"평균(폴백 제외): {sum(times) / len(times):.2f}s, 최대: {max(times):.2f}s, 최소: {min(times):.2f}s")
        print(f"목표(2초 이내) 달성 횟수: {sum(1 for t in times if t <= 2.0)}/{len(results)}")
    else:
        print("정상 응답이 하나도 없어 평균을 계산할 수 없음")
    print(f"폴백 발생: {fallback_count}/{len(results)}")
    print(f"문장수 1개 준수: {sentence_compliant}/{len(results)}")
