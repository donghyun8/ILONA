"""로컬 직결과 EC2 터널 경유로 **같은 응답을 받아** 오디오가 온전히 오는지 비교한다.

## 왜 필요한가

Orin 에서 "응답은 오는데 재생이 안 된다"가 나온다. 서버 로그는 깨끗하다 —
2026-08-09 기준 173턴 전부 오디오를 다 보냈고 reply_end 도 다 나갔다
(`total_bytes=0` 인 턴 0건). 그러면 남는 건 **터널 구간**이다.

여기서는 개입 요청(`intervention_request`)을 쓴다. 사용자 음성이 필요 없어서
같은 문장을 두 경로로 똑같이 받아 **바이트 수를 직접 비교**할 수 있다.

    로컬   ws://127.0.0.1:8000        서버 → 클라이언트 직결
    터널   wss://<host>:8989          Orin 이 실제로 쓰는 경로

바이트가 다르면 터널에서 잘리는 것이고, 같으면 Orin 쪽 재생 문제다.

## 사용

    python scripts/check_tunnel_audio.py
    python scripts/check_tunnel_audio.py --repeat 5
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
TUNNEL = "wss://server.example.com:8989/ws/voice-stream"

# 4차 개입 — 가장 긴 응답이라 터널 부하가 제일 크다
CONTEXT = {
    "schema_version": 2, "drowsiness_level": 2, "previous_drowsiness_level": 2,
    "warning_count_in_episode": 3, "required_action": "REST_STOP_GUIDANCE",
    "management_active": True, "event": "DROWSINESS_RECONFIRMED",
    "user_response_type": "DENIES_DROWSINESS",
}


async def one(url: str) -> dict:
    """개입 요청 1회. 받은 오디오 바이트·청크·소요시간을 돌려준다."""
    # ⚠ verify=False 류로 인증서 검증을 끄지 않는다. 인증서가 *.example.com 라
    #   호스트명으로 붙으면 정상 검증된다.
    kw = {"ssl": ssl.create_default_context()} if url.startswith("wss") else {}
    t0 = time.perf_counter()
    audio, chunks, first_ms, err = 0, 0, None, None
    try:
        async with websockets.connect(url, max_size=None, open_timeout=20, **kw) as ws:
            await ws.send(json.dumps({"type": "session_start",
                                      "session_id": uuid.uuid4().hex,
                                      "reply_audio_modes": ["pcm_stream", "wav_complete"]}))
            while True:
                m = await asyncio.wait_for(ws.recv(), timeout=20)
                if isinstance(m, str) and json.loads(m).get("type") == "session_ready":
                    break
            rid = uuid.uuid4().hex
            await ws.send(json.dumps({"type": "intervention_request", "request_id": rid,
                                      "context": CONTEXT}))
            while True:
                m = await asyncio.wait_for(ws.recv(), timeout=30)
                if isinstance(m, (bytes, bytearray)):
                    if first_ms is None:
                        first_ms = (time.perf_counter() - t0) * 1000
                    audio += len(m); chunks += 1
                    continue
                d = json.loads(m)
                if d.get("type") == "reply_end":
                    break
                if d.get("type") == "error":
                    err = d.get("message", "error"); break
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    return dict(bytes=audio, chunks=chunks, first_ms=first_ms,
                total_ms=(time.perf_counter() - t0) * 1000, err=err)


async def main_async(repeat: int) -> int:
    print(f"개입 요청 {repeat}회씩 · 같은 문장 · 두 경로 비교\n")
    print(f"  {'경로':10}{'회':>4}{'오디오':>12}{'청크':>6}{'첫바이트':>10}{'총':>9}  비고")
    summary = {}
    for name, url in (("로컬", LOCAL), ("터널", TUNNEL)):
        got = []
        for i in range(repeat):
            r = await one(url)
            got.append(r)
            fb = f"{r['first_ms']:.0f}ms" if r["first_ms"] else "-"
            print(f"  {name:8}{i+1:>4}{r['bytes']:>11,}B{r['chunks']:>6}{fb:>10}"
                  f"{r['total_ms']:>8.0f}ms  {r['err'] or ''}")
        ok = [r for r in got if not r["err"] and r["bytes"] > 0]
        summary[name] = ok
        print()

    a, b = summary.get("로컬", []), summary.get("터널", [])
    print("=" * 66)
    if not a:
        print("로컬조차 실패 — 서버를 먼저 확인하세요.")
        return 1
    la = max(r["bytes"] for r in a)
    print(f"로컬 최대 {la:,}B")
    if not b:
        print("★ 터널로는 한 번도 오디오를 못 받았습니다 — 터널/Apache 구간 문제입니다.")
        return 0
    lb = max(r["bytes"] for r in b)
    print(f"터널 최대 {lb:,}B  ({lb/la*100:.0f}%)")
    short = [r for r in b if r["bytes"] < la * 0.95]
    if short:
        print(f"\n★ 터널에서 오디오가 잘린 회차 {len(short)}/{len(b)} — 전송 구간에서 유실됩니다.")
        for r in short:
            print(f"    {r['bytes']:,}B / {la:,}B  ({r['bytes']/la*100:.0f}%)")
    else:
        print("\n터널로도 오디오가 온전히 옵니다 — 서버·전송은 정상이고 "
              "재생 문제는 Orin 쪽입니다.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="터널 구간 오디오 유실 확인")
    ap.add_argument("--repeat", type=int, default=3)
    args = ap.parse_args()
    return asyncio.run(main_async(args.repeat))


if __name__ == "__main__":
    sys.exit(main())
