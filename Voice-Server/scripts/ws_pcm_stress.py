"""Orin 과 같은 방식으로 PCM 을 길게 흘려보내며 **스트림 중간 절단**을 재현한다.

## 왜 필요한가

2026-08-09 Orin 로그에서 실패 66건 중 55건은 서버 재시작·재부팅 시각과 정확히
겹쳐 설명이 끝났다(업그레이드 단계 502/503). 남은 것이 **스트림 중간 절단**이다.

    19:57:17  발화 시작 → PCM 수신
    19:57:41  연결 종료 (24초 뒤)   ← 재시작도 터널 끊김도 없었다

유휴로는 안 끊긴다 — 로컬·터널 둘 다 180초를 버텼다(`ws_hold_test.py`).
그래서 **실제로 PCM 을 밀어 넣는 동안**만 재현되는지를 본다.

## Orin 과 맞춘 것

    프레임      20ms = 640B PCM (int16 mono 16kHz) + ILV1 헤더 60B
    전송 속도   초당 50프레임 (실시간 배속)
    헤더        "!4s16s16sIIQQ" big-endian, magic b"ILV1"

발화를 **끝내지 않고** 계속 보낸다 — endpoint 가 걸리면 턴이 끝나 버려서
장시간 전송이 안 된다. 무음이 아니라 톤을 넣어 VAD 가 계속 말하는 중으로 보게 한다.

## 판정

    터널만 끊긴다   → 전송 구간(아파치/역터널)
    둘 다 끊긴다    → 서버 세션 관리
    둘 다 버틴다    → Orin 클라이언트

## 사용

    python scripts/ws_pcm_stress.py                  # 60초
    python scripts/ws_pcm_stress.py --seconds 120
    python scripts/ws_pcm_stress.py --only tunnel
"""

from __future__ import annotations

import argparse
import asyncio
import json
import ssl
import struct
import sys
import time
import uuid
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import websockets  # noqa: E402

LOCAL = "ws://127.0.0.1:8000/ws/voice-stream"
TUNNEL = "wss://i15a403.p.ssafy.io:8989/ws/voice-stream"

ILV1 = struct.Struct("!4s16s16sIIQQ")
SR = 16000
FRAME_MS = 20
SAMPLES = SR * FRAME_MS // 1000            # 320
FRAME_BYTES = SAMPLES * 2                  # 640


def tone_frames(n: int) -> list:
    """VAD 가 '말하는 중'으로 보도록 무음이 아닌 신호를 만든다.

    무음을 보내면 soft/hard endpoint 가 걸려 턴이 끝나고, 그러면 장시간 전송이
    안 된다. 사람 목소리 대역(200Hz 근처)에 약간의 잡음을 섞는다."""
    rng = np.random.default_rng(42)
    out = []
    ph = 0.0
    for _ in range(n):
        t = (np.arange(SAMPLES) + ph) / SR
        sig = 0.25 * np.sin(2 * np.pi * 200 * t) + 0.02 * rng.standard_normal(SAMPLES)
        ph += SAMPLES
        out.append((np.clip(sig, -1, 1) * 32767).astype("<i2").tobytes())
    return out


async def stress(name: str, url: str, seconds: int) -> dict:
    kw = {"ssl": ssl.create_default_context()} if url.startswith("wss") else {}
    sid, uid = uuid.uuid4(), uuid.uuid4()
    frames = tone_frames(50)               # 1초치를 순환해서 쓴다
    t0 = time.perf_counter()
    sent, got_text, got_bin, err, died_at = 0, 0, 0, None, None
    try:
        async with websockets.connect(url, max_size=None, open_timeout=20,
                                      ping_interval=None, **kw) as ws:
            await ws.send(json.dumps({"type": "session_start", "session_id": str(sid),
                                      "reply_audio_modes": ["pcm_stream"]}))
            while True:
                m = await asyncio.wait_for(ws.recv(), timeout=20)
                if isinstance(m, str) and json.loads(m).get("type") == "session_ready":
                    break
            await ws.send(json.dumps({"type": "utterance_started",
                                      "utterance_id": str(uid),
                                      "context": {"schema_version": 2, "drowsiness_level": 0}}))

            async def drain():
                nonlocal got_text, got_bin
                try:
                    while True:
                        m = await ws.recv()
                        if isinstance(m, (bytes, bytearray)):
                            got_bin += 1
                        else:
                            got_text += 1
                except Exception:
                    pass

            task = asyncio.create_task(drain())
            deadline = t0 + seconds
            i = 0
            while time.perf_counter() < deadline:
                hdr = ILV1.pack(b"ILV1", sid.bytes, uid.bytes, 0, 0, sent,
                                int(time.monotonic() * 1e9))
                await ws.send(hdr + frames[i % len(frames)])
                sent += 1
                i += 1
                # 실시간 배속 유지 — 보낸 만큼 시간이 흐르게 한다
                target = t0 + sent * FRAME_MS / 1000
                lag = target - time.perf_counter()
                if lag > 0:
                    await asyncio.sleep(lag)
            task.cancel()
    except Exception as e:
        died_at = time.perf_counter() - t0
        err = f"{type(e).__name__}: {str(e)[:80]}"
    held = died_at if died_at is not None else (time.perf_counter() - t0)
    return dict(name=name, sent=sent, held=held, err=err,
                text=got_text, binary=got_bin,
                kb=sent * (FRAME_BYTES + ILV1.size) / 1024)


async def main_async(seconds: int, only: str) -> int:
    targets = [("로컬", LOCAL), ("터널", TUNNEL)]
    if only == "local":
        targets = targets[:1]
    elif only == "tunnel":
        targets = targets[1:]
    print(f"20ms PCM 프레임을 초당 50개씩 {seconds}초 연속 전송 (Orin 과 동일 규격)\n")
    res = []
    for name, url in targets:
        r = await stress(name, url, seconds)
        res.append(r)
        mark = "★ 중간 절단" if r["err"] else "완주"
        print(f"  {name:6} 전송 {r['sent']:>5}프레임 / {r['kb']:>7.0f}KB  "
              f"{r['held']:>6.1f}초  수신 텍스트 {r['text']} 바이너리 {r['binary']}  {mark}")
        if r["err"]:
            print(f"         {r['err']}")

    print("\n" + "=" * 66)
    dead = [r for r in res if r["err"]]
    if not dead:
        print("두 경로 다 완주 — 전송 구간·서버는 장시간 스트리밍을 견딥니다.")
        print("Orin 의 중간 절단은 클라이언트 쪽(세션 관리·버퍼)일 가능성이 큽니다.")
    elif len(dead) == len(res):
        print("★ 로컬도 끊깁니다 — 서버 세션 관리 문제입니다. 터널 무관.")
    else:
        d = dead[0]
        print(f"★ {d['name']}만 {d['held']:.1f}초에 끊겼습니다 — 그 구간이 원인입니다.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="PCM 장시간 전송으로 중간 절단 재현")
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--only", choices=["local", "tunnel", "both"], default="both")
    args = ap.parse_args()
    return asyncio.run(main_async(args.seconds, args.only))


if __name__ == "__main__":
    sys.exit(main())
