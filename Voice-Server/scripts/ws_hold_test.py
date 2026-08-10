"""WebSocket 을 **가만히 열어두고** 언제 끊기는지 잰다 — 로컬 vs EC2 터널.

## 왜 필요한가

Orin 에서 "통신이 계속 끊긴다"가 나온다. 서버 로그를 보면 유휴 0~84초에서 제각각
끊기고, 발화 처리 **직후·도중**에도 끊긴다. 유휴 타임아웃 하나로는 설명이 안 된다.

의심: uvicorn 은 WS ping 옵션을 안 주면 **20초마다 Ping, 20초 안에 Pong 이 없으면
종료**한다(기본값). Apache mod_proxy_wstunnel 이나 역 SSH 터널이 제어 프레임을
제대로 못 넘기면 그 자리에서 끊긴다.

두 경로를 같은 방식으로 열어두고 비교하면 **어디서 끊는지**가 갈린다.

    로컬만 살아남는다   → 터널/Apache 구간 문제
    둘 다 끊긴다        → 서버(uvicorn ping) 설정 문제
    둘 다 살아남는다    → Orin 클라이언트 문제

## 사용

    python scripts/ws_hold_test.py                # 각 180초
    python scripts/ws_hold_test.py --seconds 300
"""

from __future__ import annotations

import argparse
import asyncio
import json
import ssl
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import websockets  # noqa: E402

LOCAL = "ws://127.0.0.1:8000/ws/voice-stream"
TUNNEL = "wss://i15a403.p.ssafy.io:8989/ws/voice-stream"


async def hold(name: str, url: str, seconds: int) -> dict:
    """세션만 열고 아무것도 안 보낸 채 버틴다. 끊기면 그 시각과 사유를 남긴다."""
    kw = {"ssl": ssl.create_default_context()} if url.startswith("wss") else {}
    t0 = time.perf_counter()
    ready_ms, closed_at, reason = None, None, None
    try:
        # ping_interval=None → **클라이언트는 ping 을 안 보낸다.** 서버(uvicorn)의
        # ping 만 오가게 해서, 서버 ping 이 이 경로를 넘어오는지를 본다.
        async with websockets.connect(url, max_size=None, open_timeout=20,
                                      ping_interval=None, **kw) as ws:
            await ws.send(json.dumps({"type": "session_start",
                                      "session_id": uuid.uuid4().hex,
                                      "reply_audio_modes": ["pcm_stream"]}))
            while True:
                m = await asyncio.wait_for(ws.recv(), timeout=20)
                if isinstance(m, str) and json.loads(m).get("type") == "session_ready":
                    ready_ms = (time.perf_counter() - t0) * 1000
                    break
            deadline = time.perf_counter() + seconds
            while time.perf_counter() < deadline:
                try:
                    await asyncio.wait_for(ws.recv(), timeout=5)
                except asyncio.TimeoutError:
                    continue                      # 조용한 건 정상이다
    except Exception as e:
        closed_at = time.perf_counter() - t0
        reason = f"{type(e).__name__}: {str(e)[:70]}"
    held = closed_at if closed_at is not None else seconds
    return dict(name=name, ready_ms=ready_ms, held=held, reason=reason)


async def main_async(seconds: int) -> int:
    print(f"세션만 열고 {seconds}초 대기 — 클라이언트 ping 끔 (서버 ping 만 확인)\n")
    results = await asyncio.gather(hold("로컬", LOCAL, seconds),
                                   hold("터널", TUNNEL, seconds))
    print(f"  {'경로':8}{'session_ready':>15}{'버틴 시간':>12}  결과")
    for r in results:
        rm = f"{r['ready_ms']:.0f}ms" if r["ready_ms"] else "실패"
        mark = "★ 끊김" if r["reason"] else "유지"
        print(f"  {r['name']:6}{rm:>15}{r['held']:>10.0f}s  {mark}  {r['reason'] or ''}")

    a, b = results
    print("\n" + "=" * 60)
    if not a["reason"] and not b["reason"]:
        print("두 경로 다 유지됩니다 — 서버·터널은 정상이고 Orin 클라이언트를 봐야 합니다.")
    elif a["reason"] and b["reason"]:
        print("★ 로컬도 끊깁니다 — 서버(uvicorn ws ping) 설정 문제입니다.")
        print("  --ws-ping-interval / --ws-ping-timeout 을 늘리거나 꺼야 합니다.")
    elif b["reason"]:
        print(f"★ 터널만 끊깁니다({b['held']:.0f}s) — Apache/역터널 구간이 원인입니다.")
        print("  EC2 Apache 의 ProxyPass timeout, 또는 SSH 채널을 확인해야 합니다.")
    else:
        print("로컬만 끊깁니다 — 예상 밖입니다. 서버 로그를 확인하세요.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="WS 연결 유지 시간 비교")
    ap.add_argument("--seconds", type=int, default=180)
    args = ap.parse_args()
    return asyncio.run(main_async(args.seconds))


if __name__ == "__main__":
    sys.exit(main())
