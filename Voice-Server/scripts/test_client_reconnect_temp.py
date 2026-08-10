"""
[STEP 10 임시 검증 스크립트] mic_client.py의 재연결(지수 백오프) 로직을 자동으로 확인한다.

실제 GPT-SoVITS/LLM 서버를 띄우면 느리므로, 여기서는 가벼운 더미 WebSocket 서버를 만들어
붙였다 끊었다 하면서 클라이언트가 재연결하는지만 검증한다 (마이크는 실제 장치를 열지만
내용은 안 쓰고 연결/재연결 여부만 확인).

검증 후 삭제 가능한 일회성 스크립트 — 정식 테스트 스위트가 아님.
"""

import asyncio
import sys
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from client.mic_client import reconnect_with_backoff  # noqa: E402

connections = set()


async def _dummy_handler(websocket):
    connections.add(websocket)
    try:
        async for _ in websocket:
            pass
    finally:
        connections.discard(websocket)


async def main():
    port = 8765
    server = await websockets.serve(_dummy_handler, "127.0.0.1", port)
    print("더미 서버 시작")

    client_task = asyncio.create_task(reconnect_with_backoff(f"ws://127.0.0.1:{port}"))

    await asyncio.sleep(2)
    print(f"초기 연결 수: {len(connections)}")
    assert len(connections) == 1, "초기 연결 실패"
    print("PASS: 초기 연결 확인\n")

    print("서버를 강제로 끕니다 (연결 끊김 시뮬레이션)...")
    server.close()
    await server.wait_closed()
    await asyncio.sleep(0.2)
    print(f"연결 끊긴 직후 연결 수: {len(connections)}")

    print("2.5초 대기 (클라이언트가 0.5s/1s 백오프로 재시도하는 동안 서버가 죽어있음)...")
    await asyncio.sleep(2.5)

    print("서버 재시작...")
    server2 = await websockets.serve(_dummy_handler, "127.0.0.1", port)

    await asyncio.sleep(3)
    print(f"재연결 후 연결 수: {len(connections)}")
    assert len(connections) >= 1, "재연결 실패"
    print("PASS: 서버 재시작 후 자동 재연결 확인됨\n")

    client_task.cancel()
    try:
        await client_task
    except asyncio.CancelledError:
        pass
    server2.close()
    await server2.wait_closed()
    print("모든 테스트 통과")


if __name__ == "__main__":
    asyncio.run(main())
