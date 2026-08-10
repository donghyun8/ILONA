"""STT 지연 원인 진단 (임시).

질문: LLM을 4bit → bf16으로 올린 뒤 STT final이 느려졌는가? 느려졌다면 원인이 무엇인가?

방법: 동일한 오디오로 /ws/voice-stream 턴을 N회 반복하면서
  - 서버 latency.log의 `STT final: Xms (lock_wait=Yms ...)` 를 파싱해 추론 시간만 뽑고
  - 같은 시각의 GPU 상태(VRAM, SM 클럭, 온도, 이용률, throttle 사유)를 샘플링해
  두 값을 붙여 본다.

턴 사이에 --gap 초를 쉬어 직전 턴의 LLM/TTS 꼬리가 STT와 겹치지 않게 한다
(겹치면 "GPU 경합"과 "VRAM 압박"을 구분할 수 없다).

    python scripts/diagnose_stt_slowdown_temp.py --wav ../stt음성파일.wav --offset 3.0 --n 8
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import struct
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
import websockets

SAMPLE_RATE = 16000
FRAME_MS = 20
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2
ILV1 = struct.Struct("!4s16s16sIIQQ")
SESSION_UUID = uuid.uuid5(uuid.NAMESPACE_OID, "diag-session")

_GPU_FIELDS = (
    "memory.used,utilization.gpu,clocks.sm,temperature.gpu,"
    "power.draw,clocks_throttle_reasons.active"
)


class GpuSampler(threading.Thread):
    """백그라운드로 GPU 상태를 주기 샘플링한다."""

    def __init__(self, interval: float = 0.25):
        super().__init__(daemon=True)
        self.interval = interval
        self.samples: list = []
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                out = subprocess.run(
                    ["nvidia-smi", f"--query-gpu={_GPU_FIELDS}",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=5,
                ).stdout.strip().splitlines()[0]
                parts = [p.strip() for p in out.split(",")]
                self.samples.append({
                    "t": time.time(),
                    "vram_mb": float(parts[0]), "util": float(parts[1]),
                    "sm_mhz": float(parts[2]), "temp": float(parts[3]),
                    "power_w": float(parts[4]) if parts[4] not in ("[N/A]", "N/A") else None,
                    "throttle": parts[5],
                })
            except Exception:
                pass
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()

    def window(self, t0: float, t1: float) -> dict:
        """[t0,t1] 구간의 GPU 상태 요약."""
        w = [s for s in self.samples if t0 <= s["t"] <= t1]
        if not w:
            return {}
        return {
            "vram_mb_max": max(s["vram_mb"] for s in w),
            "util_mean": statistics.mean(s["util"] for s in w),
            "sm_mhz_mean": statistics.mean(s["sm_mhz"] for s in w),
            "sm_mhz_min": min(s["sm_mhz"] for s in w),
            "temp_max": max(s["temp"] for s in w),
            "throttle": ",".join(sorted({s["throttle"] for s in w})),
            "n": len(w),
        }


def load_frames(wav: Path, offset: float, seconds: float) -> list:
    audio, sr = sf.read(str(wav), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != SAMPLE_RATE:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(sr, SAMPLE_RATE)
        audio = resample_poly(audio, SAMPLE_RATE // g, sr // g)
    s = int(SAMPLE_RATE * offset)
    audio = audio[s: s + int(SAMPLE_RATE * seconds)]
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()
    return [pcm[i * FRAME_BYTES:(i + 1) * FRAME_BYTES] for i in range(len(pcm) // FRAME_BYTES)]


def frame(seq: int, uid: uuid.UUID, payload: bytes) -> bytes:
    return ILV1.pack(b"ILV1", SESSION_UUID.bytes, uid.bytes, 1, 0, seq, time.monotonic_ns()) + payload


def tail_log(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def read_new_stt(path: Path, since: int) -> list:
    """since 바이트 이후에 추가된 STT final 로그를 파싱한다."""
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        f.seek(since)
        text = f.read()
    out = []
    for m in re.finditer(
        r"STT final: (\d+)ms \(lock_wait=(\d+)ms, audio=([\d.]+)s, beam=(\d+)\)", text
    ):
        out.append({"ms": int(m.group(1)), "lock_wait": int(m.group(2)),
                    "audio": float(m.group(3)), "beam": int(m.group(4))})
    return out


async def one_turn(url: str, frames: list, index: int, realtime: bool) -> tuple:
    """한 턴 실행. (hard_endpoint 시각, stt_final 수신 시각) 반환."""
    uid = uuid.uuid5(uuid.NAMESPACE_OID, f"diag-{index}")
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "diag"}))
        while json.loads(await ws.recv()).get("type") != "session_ready":
            pass
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": f"diag-{index}",
            "generation_id": 1, "audio_version": 0,
        }))
        for seq, payload in enumerate(frames):
            await ws.send(frame(seq, uid, payload))
            if realtime:
                await asyncio.sleep(FRAME_MS / 1000)
        t_hard = time.time()
        await ws.send(json.dumps({
            "type": "hard_endpoint", "utterance_id": f"diag-{index}",
            "commit_sequence": len(frames) - 1,
        }))
        t_final = None
        deadline = time.time() + 180
        while time.time() < deadline:
            raw = await asyncio.wait_for(ws.recv(), timeout=max(1, deadline - time.time()))
            if isinstance(raw, bytes):
                continue
            msg = json.loads(raw)
            if msg.get("type") == "stt_final":
                t_final = time.time()
            if msg.get("type") in ("reply_end", "turn_skipped", "error"):
                break
    return t_hard, t_final


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server-url", default="ws://127.0.0.1:8000")
    ap.add_argument("--wav", required=True)
    ap.add_argument("--offset", type=float, default=3.0)
    ap.add_argument("--seconds", type=float, default=3.5)
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--gap", type=float, default=3.0,
                    help="턴 사이 대기(초). 직전 턴 LLM/TTS 꼬리와 겹치지 않게")
    ap.add_argument("--label", default="run")
    ap.add_argument("--log", default="logs/latency.log")
    args = ap.parse_args()

    frames = load_frames(Path(args.wav), args.offset, args.seconds)
    log_path = Path(args.log)
    gpu = GpuSampler()
    gpu.start()

    print(f"[{args.label}] {len(frames)}프레임({len(frames)*FRAME_MS}ms) × {args.n}턴, "
          f"턴 간격 {args.gap}s\n")
    print(f"{'#':>3} {'STT final':>10} {'lock_wait':>10} {'VRAM max':>10} "
          f"{'SM mean':>9} {'SM min':>8} {'util':>6} {'temp':>5}  throttle")
    print("-" * 88)

    rows = []
    for i in range(args.n):
        await asyncio.sleep(args.gap)
        mark = tail_log(log_path)
        t_hard, t_final = await one_turn(args.server_url, frames, i, realtime=False)
        await asyncio.sleep(0.5)  # 로그 flush 여유
        stt = read_new_stt(log_path, mark)
        finals = [s for s in stt if s["beam"] >= 2]
        if not finals or t_final is None:
            print(f"{i:>3}  (stt_final 로그를 못 찾음)")
            continue
        f0 = finals[-1]
        g = gpu.window(t_hard, t_final)
        rows.append({**f0, **g})
        print(f"{i:>3} {f0['ms']:>9}ms {f0['lock_wait']:>9}ms "
              f"{g.get('vram_mb_max', 0):>9.0f}M {g.get('sm_mhz_mean', 0):>8.0f} "
              f"{g.get('sm_mhz_min', 0):>7.0f} {g.get('util_mean', 0):>5.0f}% "
              f"{g.get('temp_max', 0):>4.0f}C  {g.get('throttle', '')}")

    gpu.stop()
    if rows:
        ms = sorted(r["ms"] for r in rows)
        print("-" * 88)
        print(f"[{args.label}] STT final  n={len(ms)}  mean={statistics.mean(ms):.0f}ms  "
              f"p50={statistics.median(ms):.0f}ms  min={ms[0]}ms  max={ms[-1]}ms")
        print(f"[{args.label}] lock_wait  mean={statistics.mean([r['lock_wait'] for r in rows]):.0f}ms")
        print(f"[{args.label}] VRAM max   {max(r.get('vram_mb_max', 0) for r in rows):.0f}MB / 8188MB")
        print(f"[{args.label}] SM 클럭    mean={statistics.mean([r.get('sm_mhz_mean',0) for r in rows]):.0f}MHz "
              f"(최대 3105MHz), 최저 {min(r.get('sm_mhz_min',0) for r in rows):.0f}MHz")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
