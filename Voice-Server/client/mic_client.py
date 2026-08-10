"""
Jetson/Pi(및 로컬 테스트)용: 마이크 캡처 + 발화 단위 감지 + WebSocket 전송.

2026-07-28(3차) 변경: 서버(/ws/voice)가 "메시지 하나 = 완성된 발화 WAV 파일 하나"
방식으로 바뀌면서(엣지 디바이스가 실제로 자체 VAD로 발화를 잘라 보내는 동작에 맞춤,
2026-07-28 1차 변경 참고), 이 클라이언트가 여전히 연속 raw PCM 청크를 계속 보내던
방식은 서버와 프로토콜이 안 맞아 응답이 전혀 오지 않는 문제가 실측으로 확인됐다
(raw PCM을 보내면 서버가 매 프레임을 "Format not recognised"로 조용히 버림).

그래서 클라이언트 쪽에도 VAD(server.vad.VoiceActivityDetector, Silero 기반)를 두어
발화 시작/종료를 직접 감지하고, 발화 하나가 끝나면 그 구간 전체를 WAV 파일(헤더 포함)
하나로 묶어서 한 번의 WebSocket 메시지로 전송하도록 다시 작성했다 — 실제 Jetson
엣지 디바이스가 하는 것과 동일한 방식이라, 이렇게 하면 이 노트북에서 내 마이크로도
서버와 동일한 프로토콜로 실기 테스트를 할 수 있다.

옛 연속 스트리밍 방식은 지우지 않고 파일 맨 아래 주석으로 보존 — 서버가 다시 연속
스트리밍 방식으로 바뀌면 그 블록을 복원하면 된다.

연결 끊김 감지 시 지수 백오프(0.5s, 1s, 2s, 4s... 최대 캡)로 자동 재연결한다.
"""

import asyncio
import io
import sys
from pathlib import Path
from typing import Optional

import numpy as np
import sounddevice as sd
import soundfile as sf
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.audio_utils import int16_to_float32  # noqa: E402
from server.config import VAD_FRAME_SAMPLES, VAD_SAMPLE_RATE  # noqa: E402
from server.utils.logger import get_logger  # noqa: E402
from server.vad import VADState, VoiceActivityDetector  # noqa: E402

logger = get_logger(__name__)

# TODO: 실제 Jetson/Pi 배포 시 하드웨어에 맞는 디바이스 인덱스로 교체
# (sd.query_devices()로 확인). None이면 시스템 기본 입력 장치를 사용한다.
MIC_DEVICE = None
SAMPLE_RATE = VAD_SAMPLE_RATE  # 16000Hz, VAD/STT와 동일해야 함
FRAME_SAMPLES = VAD_FRAME_SAMPLES  # 512 samples(32ms), VAD 프레임 크기와 일치

RECONNECT_BACKOFF_START_SEC = 0.5
RECONNECT_BACKOFF_MAX_SEC = 16.0
# VAD가 어떤 이유로든 무음을 못 잡아 발화가 비정상적으로 길어지는 경우를 대비한 안전장치
MAX_UTTERANCE_SEC = 30.0


def _frames_to_wav_bytes(frames: list) -> bytes:
    """int16 PCM 프레임(512 samples짜리) 리스트를 하나로 합쳐, 서버(_decode_utterance_wav)가
    기대하는 완성된 WAV 파일(헤더 포함) 바이트로 만든다."""
    pcm16 = np.concatenate(frames)
    buf = io.BytesIO()
    sf.write(buf, pcm16, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


async def capture_and_send(websocket, vad: Optional[VoiceActivityDetector] = None) -> None:
    """이미 연결된 websocket에 발화 단위로 감지해 WAV 파일을 전송한다.

    클라이언트 쪽 VAD로 발화 시작/종료를 감지해, 발화 하나가 끝날 때마다 그 구간을
    WAV 파일 하나로 묶어 한 번에 전송한다 (실제 Jetson 엣지 디바이스와 동일한 방식).
    연결이 끊기면(예외 발생) 그대로 상위로 예외를 전파한다 — 재연결은 호출자
    (reconnect_with_backoff) 책임.

    vad를 생략하면 이 함수 안에서 새로 만든다 — 재연결 루프에서 반복 호출할 때는
    매번 Silero 모델을 새로 로드하지 않도록 reconnect_with_backoff가 하나만 만들어
    넘겨준다."""
    if vad is None:
        vad = VoiceActivityDetector()

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def _on_audio(indata, frames, time_info, status):
        if status:
            logger.warning(f"마이크 캡처 상태 경고: {status}")
        loop.call_soon_threadsafe(queue.put_nowait, indata[:, 0].copy())

    speaking = False
    speech_frames: list = []
    max_frames = int(MAX_UTTERANCE_SEC * SAMPLE_RATE / FRAME_SAMPLES)

    with sd.InputStream(
        samplerate=SAMPLE_RATE, channels=1, dtype="int16",
        blocksize=FRAME_SAMPLES, device=MIC_DEVICE, callback=_on_audio,
    ):
        logger.info(
            f"마이크 캡처 시작 (device={MIC_DEVICE}, {SAMPLE_RATE}Hz, {FRAME_SAMPLES} samples/frame) "
            "— 말하면 발화 단위로 감지해서 WAV로 전송합니다."
        )
        while True:
            frame_int16 = await queue.get()
            state = vad.process_frame(int16_to_float32(frame_int16))

            if state == VADState.SPEAKING and not speaking:
                speaking = True
                speech_frames = []
            if speaking:
                speech_frames.append(frame_int16)

            if state == VADState.SPEECH_ENDED:
                speaking = False
                if speech_frames:
                    duration_sec = len(speech_frames) * FRAME_SAMPLES / SAMPLE_RATE
                    wav_bytes = _frames_to_wav_bytes(speech_frames)
                    logger.info(f"발화 종료 감지 ({duration_sec:.2f}s) — WAV 파일 전송 ({len(wav_bytes)} bytes)")
                    await websocket.send(wav_bytes)
                speech_frames = []
            elif speaking and len(speech_frames) >= max_frames:
                logger.warning(f"발화가 {MAX_UTTERANCE_SEC}s를 넘어 강제로 끊어 전송합니다 (VAD 무음 미감지 대비 안전장치).")
                wav_bytes = _frames_to_wav_bytes(speech_frames)
                await websocket.send(wav_bytes)
                speech_frames = []
                speaking = False
                vad.reset()


async def reconnect_with_backoff(server_url: str) -> None:
    """지수 백오프로 WebSocket 연결/재연결을 계속 시도하며, 연결될 때마다 capture_and_send를 돌린다.
    VAD 인스턴스는 재연결마다 새로 로드하지 않도록 여기서 한 번만 만들고 재사용한다
    (재연결 시 내부 상태만 reset()). 재시도 횟수/성공 여부를 로그로 남긴다."""
    vad = VoiceActivityDetector()
    backoff = RECONNECT_BACKOFF_START_SEC
    attempt = 0
    while True:
        attempt += 1
        try:
            async with websockets.connect(server_url, max_size=None) as ws:
                logger.info(f"서버 연결 성공 (시도 {attempt}번째): {server_url}")
                backoff = RECONNECT_BACKOFF_START_SEC
                attempt = 0
                vad.reset()
                await capture_and_send(ws, vad)
        except (websockets.exceptions.ConnectionClosed, OSError) as e:
            logger.warning(f"서버 연결 끊김/실패 ({e}), {backoff:.1f}s 후 재시도 (다음 시도: {attempt + 1}번째)")
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, RECONNECT_BACKOFF_MAX_SEC)


def start_capture_and_stream(server_url: str) -> None:
    """마이크로 발화 단위 WAV를 감지해 WebSocket으로 서버에 전송한다 (독립 실행용 진입점)."""
    asyncio.run(reconnect_with_backoff(server_url))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--server-url", default="ws://127.0.0.1:8000/ws/voice")
    args = parser.parse_args()
    start_capture_and_stream(args.server_url)


# ------------------------------------------------------------------------------------
# --- 2026-07-28(3차) 이전 방식(연속 raw PCM 스트리밍, 헤더 없음) — 주석 보존 ---
# 서버가 다시 "연속 스트리밍 + 서버측 VAD" 방식으로 바뀌면(websocket_handler.py의
# 대응 블록도 함께) 아래를 복원하면 된다.
#
# import collections
#
# RECONNECT_BUFFER_MAX_FRAMES = 500  # 약 16초치 — 재연결 대기 중 무한정 쌓이지 않도록 상한
#
#
# async def capture_and_send_streaming(websocket, buffer_maxlen: int = RECONNECT_BUFFER_MAX_FRAMES) -> None:
#     """이미 연결된 websocket에 마이크 캡처 오디오를 계속 전송한다.
#     연결이 끊기면(예외 발생) 그대로 상위로 예외를 전파한다 — 재연결은 호출자(reconnect_with_backoff) 책임."""
#     loop = asyncio.get_running_loop()
#     queue: asyncio.Queue = asyncio.Queue()
#
#     def _on_audio(indata, frames, time_info, status):
#         if status:
#             logger.warning(f"마이크 캡처 상태 경고: {status}")
#         loop.call_soon_threadsafe(queue.put_nowait, bytes(indata))
#
#     pending = collections.deque(maxlen=buffer_maxlen)
#
#     with sd.InputStream(
#         samplerate=SAMPLE_RATE, channels=1, dtype="int16",
#         blocksize=FRAME_SAMPLES, device=MIC_DEVICE, callback=_on_audio,
#     ):
#         logger.info(f"마이크 캡처 시작 (device={MIC_DEVICE}, {SAMPLE_RATE}Hz, {FRAME_SAMPLES} samples/frame)")
#         while True:
#             frame = await queue.get()
#             dropped = len(pending) == pending.maxlen
#             pending.append(frame)
#             if dropped:
#                 logger.warning("전송 버퍼가 가득 차 가장 오래된 프레임을 버림")
#             while pending:
#                 await websocket.send(pending.popleft())
# ------------------------------------------------------------------------------------
