"""턴을 **끝까지** 반복해서 스트림 중간 절단을 재현한다 — 업로드+다운로드 동시.

## 앞선 테스트의 구멍

`ws_pcm_stress.py` 는 PCM 을 60초 올려보내고 완주했지만 **받은 오디오가 0바이트**였다.
발화를 안 끝냈으니 서버가 응답을 보낼 일이 없었다. 그런데 실제 절단은 그 근처에서 났다.

    19:57:41  PCM 받는 중 끊김          ← 업로드 중
    19:59:57  hard_endpoint 33ms 뒤     ← 서버가 응답을 보내려던 순간

그래서 여기서는 **한 턴을 끝까지** 돌린다.

    utterance_started → PCM(발화) → 무음(hard_endpoint 유발)
      → stt_final → llm_result → reply_start → PCM 수신 → reply_end

이걸 N번 반복해 업로드와 다운로드가 겹치는 구간을 실제로 태운다.

## Orin 과 맞춘 것

    프레임    20ms = 640B PCM (int16 mono 16kHz) + ILV1 헤더 60B
    속도      초당 50프레임 (실시간)
    헤더      "!4s16s16sIIQQ" big-endian, magic b"ILV1"

발화 구간은 톤(200Hz)으로 채워 VAD 가 말하는 중으로 보게 하고, 그 뒤 무음을 넣어
hard_endpoint(600ms)를 유발한다. STT 결과는 비어도 상관없다 — 목적은 전송 구간이다.

## 사용

    python scripts/ws_turn_loop.py                    # 터널로 20턴
    python scripts/ws_turn_loop.py --turns 30 --both  # 로컬도 같이
"""

from __future__ import annotations

import argparse
import asyncio
import json
import ssl
import statistics as st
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
SR, FRAME_MS = 16000, 20
SAMPLES = SR * FRAME_MS // 1000        # 320
SPEECH_FRAMES = 90                     # 1.8초 — 오늘 실사용 발화 길이와 같게
SILENCE_FRAMES = 45                    # 0.9초 — hard_endpoint(600ms) 를 넘긴다


def build_frames() -> tuple:
    rng = np.random.default_rng(7)
    sp = []
    for i in range(SPEECH_FRAMES):
        t = (np.arange(SAMPLES) + i * SAMPLES) / SR
        s = 0.25 * np.sin(2 * np.pi * 200 * t) + 0.02 * rng.standard_normal(SAMPLES)
        sp.append((np.clip(s, -1, 1) * 32767).astype("<i2").tobytes())
    si = [(np.zeros(SAMPLES) * 0).astype("<i2").tobytes()] * SILENCE_FRAMES
    return sp, si


async def run(name: str, url: str, turns: int) -> dict:
    kw = {"ssl": ssl.create_default_context()} if url.startswith("wss") else {}
    speech, silence = build_frames()
    sid = uuid.uuid4()
    stats, err, done = [], None, 0
    t_open = time.perf_counter()
    try:
        async with websockets.connect(url, max_size=None, open_timeout=20,
                                      ping_interval=None, **kw) as ws:
            await ws.send(json.dumps({"type": "session_start", "session_id": str(sid),
                                      "reply_audio_modes": ["pcm_stream"]}))
            while True:
                m = await asyncio.wait_for(ws.recv(), timeout=20)
                if isinstance(m, str) and json.loads(m).get("type") == "session_ready":
                    break

            for n in range(turns):
                uid = uuid.uuid4()
                await ws.send(json.dumps({"type": "utterance_started",
                                          "utterance_id": str(uid),
                                          "context": {"schema_version": 2,
                                                      "drowsiness_level": 0}}))
                t0 = time.perf_counter()
                seq = 0
                for buf in (speech, silence):
                    for f in buf:
                        await ws.send(ILV1.pack(b"ILV1", sid.bytes, uid.bytes, 0, 0, seq,
                                                int(time.monotonic() * 1e9)) + f)
                        seq += 1
                        lag = t0 + seq * FRAME_MS / 1000 - time.perf_counter()
                        if lag > 0:
                            await asyncio.sleep(lag)
                # 응답을 reply_end 까지 받는다
                audio, chunks, first = 0, 0, None
                while True:
                    m = await asyncio.wait_for(ws.recv(), timeout=25)
                    if isinstance(m, (bytes, bytearray)):
                        if first is None:
                            first = (time.perf_counter() - t0) * 1000
                        audio += len(m); chunks += 1
                        continue
                    d = json.loads(m)
                    if d.get("type") == "reply_end":
                        break
                    if d.get("type") == "error":
                        raise RuntimeError(d.get("message", "error"))
                done += 1
                stats.append(dict(turn=n + 1, audio=audio, chunks=chunks, first=first,
                                  total=(time.perf_counter() - t0) * 1000))
    except Exception as e:
        err = f"{type(e).__name__}: {str(e)[:90]}"
    return dict(name=name, done=done, want=turns, err=err, stats=stats,
                held=time.perf_counter() - t_open)


def report(r: dict) -> None:
    ok = [s for s in r["stats"] if s["audio"] > 0]
    mark = "★ 중간 절단" if r["err"] else "완주"
    print(f"  {r['name']:6} {r['done']}/{r['want']}턴  {r['held']:>6.0f}초  {mark}")
    if r["err"]:
        print(f"         {r['err']}")
    if ok:
        print(f"         오디오 중앙값 {st.median([s['audio'] for s in ok])/1000:.0f}KB  "
              f"청크 {st.median([s['chunks'] for s in ok]):.0f}개  "
              f"첫바이트 {st.median([s['first'] for s in ok if s['first']]):.0f}ms  "
              f"턴 {st.median([s['total'] for s in ok]):.0f}ms")
    empty = [s for s in r["stats"] if s["audio"] == 0]
    if empty:
        print(f"         ★ 오디오 0바이트 턴 {len(empty)}개 — 소리가 안 나는 케이스")


async def main_async(turns: int, both: bool) -> int:
    print(f"턴 왕복 {turns}회 — 발화 {SPEECH_FRAMES*FRAME_MS/1000:.1f}초 + 무음 "
          f"{SILENCE_FRAMES*FRAME_MS/1000:.1f}초, 응답 수신까지 완결\n")
    res = []
    for name, url in ([("로컬", LOCAL), ("터널", TUNNEL)] if both else [("터널", TUNNEL)]):
        r = await run(name, url, turns)
        res.append(r); report(r); print()
    print("=" * 66)
    dead = [r for r in res if r["err"]]
    if not dead:
        print("전부 완주 — 업로드·다운로드 동시 구간도 견딥니다.")
        print("여기서도 재현이 안 되면 Orin 클라이언트 쪽을 봐야 합니다.")
    else:
        d = dead[0]
        print(f"★ {d['name']} 에서 {d['done']}턴째에 끊겼습니다 — 재현됐습니다.")
        print(f"  {d['err']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="턴 왕복 반복으로 중간 절단 재현")
    ap.add_argument("--turns", type=int, default=20)
    ap.add_argument("--both", action="store_true", help="로컬도 같이 돌린다")
    args = ap.parse_args()
    return asyncio.run(main_async(args.turns, args.both))


if __name__ == "__main__":
    sys.exit(main())
