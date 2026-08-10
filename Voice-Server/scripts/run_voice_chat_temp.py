"""
[STEP 10 실기 테스트용] mic_client + playback_client를 같은 WebSocket 연결 하나로 묶어 실행한다.

주의: server/websocket_handler.py의 /ws/voice는 "연결 하나당 세션 하나"라서,
mic_client.py와 playback_client.py를 각자 독립적으로 실행하면 서로 다른 세션이 되어
마이크로 보낸 음성이 재생 클라이언트로 전달되지 않는다. 실제 "말하면 클론 음성으로
들리는지" 확인은 이 스크립트처럼 연결 하나를 공유해서 캡처(송신)와 재생(수신)을
동시에 돌려야 한다.

사용법: 서버(main.py)를 먼저 띄운 뒤 이 스크립트를 실행하고 마이크에 말해볼 것.
Ctrl+C로 종료.
"""

import asyncio
import sys
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from client.mic_client import capture_and_send  # noqa: E402
from client.playback_client import receive_and_play  # noqa: E402
from server.config import WS_HOST, WS_PORT  # noqa: E402
from server.utils.logger import get_logger  # noqa: E402

logger = get_logger(__name__)

RECONNECT_BACKOFF_START_SEC = 0.5
RECONNECT_BACKOFF_MAX_SEC = 16.0


async def run(server_url: str) -> None:
    backoff = RECONNECT_BACKOFF_START_SEC
    attempt = 0
    while True:
        attempt += 1
        try:
            async with websockets.connect(server_url, max_size=None) as ws:
                logger.info(f"연결 성공 (시도 {attempt}번째): {server_url} — 마이크에 말해보세요.")
                backoff = RECONNECT_BACKOFF_START_SEC
                attempt = 0
                await asyncio.gather(capture_and_send(ws), receive_and_play(ws))
        except (websockets.exceptions.ConnectionClosed, OSError) as e:
            logger.warning(f"연결 끊김/실패 ({e}), {backoff:.1f}s 후 재시도")
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, RECONNECT_BACKOFF_MAX_SEC)


if __name__ == "__main__":
    url = f"ws://{WS_HOST}:{WS_PORT}/ws/voice"
    try:
        asyncio.run(run(url))
    except KeyboardInterrupt:
        print("\n종료합니다.")
