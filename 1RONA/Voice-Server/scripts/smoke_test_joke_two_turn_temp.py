"""아재개그 2턴 문답을 **한 세션 안에서** 검증한다 (임시 검증용).

기존 계약 스크립트(`test_voice_stream_contract_temp.py`)는 실행마다 세션을 새로 열어
발화를 하나만 보낸다. 그래서 출제는 확인되지만 **채점은 확인할 수 없다** —
`joke_router._pending` 이 세션 키라서 같은 세션의 다음 턴이라야 소비된다.

여기서는 세션 하나로 두 발화를 연달아 보낸다.

    턴1  "로나야 재밌는 거 해줘"  →  수수께끼 출제
    턴2  "천도복숭아"            →  정답 채점

세션이 이어지는지도 같이 검증된다. Orin 이 발화마다 재접속한다면 `session_start` 의
`joke_router.reset()` 때문에 채점이 영영 안 되는데, 이 테스트가 그걸 잡아준다.

사용:
    python scripts/smoke_test_joke_two_turn_temp.py
"""

from __future__ import annotations

import asyncio
import io
import json
import struct
import sys
import uuid
import wave
from pathlib import Path

import numpy as np
import websockets
from scipy.signal import resample_poly

sys.stdout.reconfigure(encoding="utf-8")

SERVER = "ws://127.0.0.1:8000/ws/voice-stream"
RATE, FRAME_MS = 16000, 20
FRAME_SAMPLES = RATE * FRAME_MS // 1000
FRAME_BYTES = FRAME_SAMPLES * 2
ROOT = Path(__file__).resolve().parent.parent.parent

TURNS = [("로나야 재밌는 거 해줘", ROOT / "joke_probe.wav"),
         ("천도복숭아", ROOT / "answer_probe.wav")]


def frames(path: Path) -> list:
    """WAV → 16kHz mono s16le 20ms 프레임 목록."""
    with wave.open(str(path)) as w:
        sr, n = w.getframerate(), w.getnframes()
        raw = w.readframes(n)
        ch = w.getnchannels()
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    if sr != RATE:
        from math import gcd
        g = gcd(sr, RATE)
        a = resample_poly(a, RATE // g, sr // g)
    pcm = (np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes()
    return [pcm[i * FRAME_BYTES:(i + 1) * FRAME_BYTES]
            for i in range(len(pcm) // FRAME_BYTES)]


def ilv1(utt_id: str, seq: int, ts_us: int) -> bytes:
    """ILV1 헤더 60B — session_ready 가 알려주는 !4s16s16sIIQQ 규격."""
    return struct.pack("!4s16s16sIIQQ", b"ILV1", utt_id.encode()[:16].ljust(16, b"\0"),
                       b"\0" * 16, 0, 0, seq, ts_us)


async def main() -> int:
    session_id = f"joke-2turn-{uuid.uuid4().hex[:8]}"
    ctx = {"schema_version": 2, "drowsiness_level": 0, "recovery_state": "IDLE"}
    replies = []

    async with websockets.connect(SERVER, max_size=None) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": session_id,
                                  "reply_audio_modes": ["wav_complete"]}))
        while True:
            m = json.loads(await ws.recv())
            if m.get("type") == "session_ready":
                print(f"세션 시작: {session_id}")
                break

        for i, (label, wav) in enumerate(TURNS, 1):
            utt = f"u{i}-{uuid.uuid4().hex[:8]}"
            fs = frames(wav)
            await ws.send(json.dumps({"type": "utterance_started", "utterance_id": utt,
                                      "drowsiness_context": ctx}))
            for seq, f in enumerate(fs):
                await ws.send(ilv1(utt, seq, seq * FRAME_MS * 1000) + f)
            await ws.send(json.dumps({"type": "hard_endpoint", "utterance_id": utt,
                                      "commit_sequence": len(fs) - 1}))

            stt, llm = None, None
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=90)
                if isinstance(raw, bytes):
                    continue
                m = json.loads(raw)
                t = m.get("type")
                if t == "stt_final":
                    stt = m.get("text")
                elif t == "llm_result":
                    llm = m.get("text") or m.get("response_text")
                elif t == "reply_end":
                    break
                elif t == "error":
                    print(f"  오류: {m}")
                    return 1
            print(f"  턴{i}  발화(STT)={stt!r}\n        로나={llm!r}")
            replies.append(llm or "")

    ok = ("과일" in replies[0] or "?" in replies[0]) and "정답" in replies[1]
    print("\n" + ("통과 — 출제·채점 모두 정상" if ok
                  else "실패 — 기대: 턴1 수수께끼 / 턴2 '정답!'"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
