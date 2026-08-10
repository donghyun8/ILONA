"""
Jetson/Pi(및 로컬 테스트)용: 오디오 수신 + 지터버퍼 + 재생.

알림(cached_alerts) 재생은 로컬 재생이라 서버 연결/재연결 로직과 무관하게 동작한다
(play_cached_alert는 WebSocket을 전혀 쓰지 않음).
"""

import asyncio
import json
import sys
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import CACHED_ALERTS_DIR  # noqa: E402
from server.utils.logger import get_logger  # noqa: E402

logger = get_logger(__name__)

# TODO: 실제 Jetson/Pi 배포 시 하드웨어에 맞는 디바이스 인덱스로 교체 (sd.query_devices() 참고)
PLAYBACK_DEVICE = None
JITTER_BUFFER_MS = 150  # 100~200ms 범위 내에서 튜닝
SAMPLE_RATE = 32000  # GPT-SoVITS 출력 샘플레이트 (STEP 5)

RECONNECT_BACKOFF_START_SEC = 0.5
RECONNECT_BACKOFF_MAX_SEC = 16.0


async def receive_and_play(websocket) -> None:
    """이미 연결된 websocket에서 오디오 청크를 받아 지터 버퍼를 거쳐 재생한다.
    처음 JITTER_BUFFER_MS만큼 모일 때까지 재생을 미뤄 네트워크 지연 편차를 흡수하고,
    그 이후로는 도착하는 대로 순서대로 재생한다."""
    loop = asyncio.get_running_loop()
    stream = sd.OutputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", device=PLAYBACK_DEVICE)
    stream.start()
    jitter_buf = bytearray()
    primed = False
    try:
        async for message in websocket:
            if not isinstance(message, bytes):
                continue
            jitter_buf.extend(message)
            if not primed:
                buffered_ms = len(jitter_buf) / 2 / SAMPLE_RATE * 1000
                if buffered_ms < JITTER_BUFFER_MS:
                    continue
                primed = True
            audio = np.frombuffer(bytes(jitter_buf), dtype=np.int16).reshape(-1, 1)
            jitter_buf.clear()
            await loop.run_in_executor(None, stream.write, audio)
    finally:
        stream.stop()
        stream.close()


async def reconnect_with_backoff(server_url: str) -> None:
    """지수 백오프로 WebSocket 연결/재연결을 계속 시도하며, 연결될 때마다 receive_and_play를 돌린다."""
    backoff = RECONNECT_BACKOFF_START_SEC
    attempt = 0
    while True:
        attempt += 1
        try:
            async with websockets.connect(server_url, max_size=None) as ws:
                logger.info(f"재생 클라이언트 서버 연결 성공 (시도 {attempt}번째): {server_url}")
                backoff = RECONNECT_BACKOFF_START_SEC
                attempt = 0
                await receive_and_play(ws)
        except (websockets.exceptions.ConnectionClosed, OSError) as e:
            logger.warning(f"재생 클라이언트 연결 끊김/실패 ({e}), {backoff:.1f}s 후 재시도")
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, RECONNECT_BACKOFF_MAX_SEC)


def start_playback(server_url: str) -> None:
    """서버로부터 오디오 청크 수신 -> 지터 버퍼 적용 -> 스피커 재생 (독립 실행용 진입점)."""
    asyncio.run(reconnect_with_backoff(server_url))


def play_cached_alert(alert_id: str) -> None:
    """cached_alerts/의 사전 합성 오디오를 서버 연결과 무관하게 즉시 로컬 재생한다."""
    manifest_path = CACHED_ALERTS_DIR / "manifest.json"
    if not manifest_path.exists():
        logger.error(f"manifest.json이 없습니다: {manifest_path} (STEP 9 실행 필요)")
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if alert_id not in manifest:
        logger.error(f"알 수 없는 alert_id: {alert_id} (등록된 알림: {list(manifest.keys())})")
        return

    wav_path = CACHED_ALERTS_DIR / manifest[alert_id]["file"]
    audio, sr = sf.read(str(wav_path), dtype="int16")
    logger.info(f"캐시 알림 로컬 재생: {alert_id} ({len(audio) / sr:.2f}s, device={PLAYBACK_DEVICE})")
    sd.play(audio, sr, device=PLAYBACK_DEVICE)
    sd.wait()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--server-url", default="ws://127.0.0.1:8000/ws/voice")
    parser.add_argument("--play-alert", help="서버 연결 없이 지정한 alert_id만 로컬 재생하고 종료")
    args = parser.parse_args()
    if args.play_alert:
        play_cached_alert(args.play_alert)
    else:
        start_playback(args.server_url)
