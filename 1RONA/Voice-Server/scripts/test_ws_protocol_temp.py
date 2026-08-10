"""
[검증] /ws/voice의 JSON 이벤트 + 바이너리 오디오 프로토콜을 실제로 확인한다.

이미 실행 중인 서버에 붙어서 다음을 검증한다:
  1. 정상 발화 WAV -> accepted/stt_result/llm_result/tts_start/(바이너리)/tts_end 순서
  2. 잘못된 입력(빈 파일, raw PCM, 손상 WAV) -> error 이벤트, 연결은 유지
  3. 처리 중 새 발화 -> busy 이벤트

사용법: python scripts/test_ws_protocol_temp.py [--server-url ws://host:8000/ws/voice]
"""

import argparse
import asyncio
import io
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import VAD_SAMPLE_RATE, WS_HOST, WS_PORT  # noqa: E402

DEFAULT_URL = f"ws://{WS_HOST}:{WS_PORT}/ws/voice"
TEST_WAV = Path(__file__).resolve().parent.parent.parent / "stt음성파일.wav"


def make_utterance_wav() -> bytes:
    """실제 발화 구간(3.3~7.5초)을 잘라 Jetson이 보내는 것과 같은
    16kHz mono PCM16 WAV 파일 바이트로 만든다."""
    audio, sr = sf.read(str(TEST_WAV), dtype="float32")
    from server.audio_utils import resample_audio

    audio_16k = resample_audio(audio, sr, VAD_SAMPLE_RATE)
    clip = audio_16k[int(3.3 * VAD_SAMPLE_RATE): int(7.5 * VAD_SAMPLE_RATE)]
    buf = io.BytesIO()
    sf.write(buf, clip, VAD_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


async def _collect_until_end(ws, timeout=180.0):
    """tts_end 또는 error가 올 때까지 이벤트/오디오를 모은다."""
    events, audio = [], bytearray()
    deadline = time.time() + timeout
    while time.time() < deadline:
        msg = await asyncio.wait_for(ws.recv(), timeout=deadline - time.time())
        if isinstance(msg, bytes):
            audio.extend(msg)
            continue
        ev = json.loads(msg)
        events.append(ev)
        print(f"    <- {ev}")
        if ev["type"] in ("tts_end", "error"):
            break
    return events, bytes(audio)


async def test_normal_flow(url: str, wav: bytes) -> bool:
    print("=== [1] 정상 발화 WAV 전송 ===")
    async with websockets.connect(url, max_size=None) as ws:
        start = time.perf_counter()
        await ws.send(wav)
        print(f"    -> WAV {len(wav)} bytes 전송")
        events, audio = await _collect_until_end(ws)

    types = [e["type"] for e in events]
    print(f"    이벤트 순서: {types}")
    print(f"    수신 오디오: {len(audio)} bytes ({len(audio)/2/32000:.2f}s), 총 {time.perf_counter()-start:.2f}s")

    expected = ["accepted", "stt_result", "llm_result", "tts_start", "tts_end"]
    ok = types == expected and len(audio) > 0
    if ok:
        end_ev = events[-1]
        ok = end_ev.get("total_bytes") == len(audio)
        if not ok:
            print(f"    FAIL: tts_end.total_bytes({end_ev.get('total_bytes')}) != 실제({len(audio)})")
    else:
        print(f"    FAIL: 기대 순서 {expected}")
    print(f"    {'PASS' if ok else 'FAIL'}\n")
    return ok


async def test_invalid_inputs(url: str) -> bool:
    print("=== [2] 잘못된 입력 거부 + 연결 유지 ===")
    cases = [
        ("빈 파일", b""),
        ("raw PCM(헤더 없음)", np.zeros(16000, dtype=np.int16).tobytes()),
        ("손상된 WAV 헤더", b"RIFF____WAVEjunkjunk"),
    ]
    all_ok = True
    async with websockets.connect(url, max_size=None) as ws:
        for label, payload in cases:
            await ws.send(payload)
            msg = await asyncio.wait_for(ws.recv(), timeout=15)
            ev = json.loads(msg)
            ok = ev["type"] == "error" and ev.get("stage") == "protocol"
            print(f"    [{label}] -> {ev['type']}/{ev.get('stage')}: {ev.get('message', '')[:60]}")
            print(f"       {'PASS' if ok else 'FAIL'}")
            all_ok = all_ok and ok
        # 연결이 살아있는지: 정상 요청이 여전히 받아들여지는지 확인
        await ws.send(make_utterance_wav())
        ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
        alive = ev["type"] == "accepted"
        print(f"    [연결 유지 확인] 다음 정상 요청 -> {ev['type']} : {'PASS' if alive else 'FAIL'}")
        all_ok = all_ok and alive
        await _collect_until_end(ws)  # 뒷정리
    print(f"    {'PASS' if all_ok else 'FAIL'}\n")
    return all_ok


async def test_busy(url: str, wav: bytes) -> bool:
    print("=== [3] 처리 중 새 발화 -> busy ===")
    async with websockets.connect(url, max_size=None) as ws:
        await ws.send(wav)
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
        print(f"    1번째 -> {first['type']}")
        await ws.send(wav)  # 처리 중 곧바로 두 번째
        busy_seen = False
        deadline = time.time() + 180
        while time.time() < deadline:
            msg = await asyncio.wait_for(ws.recv(), timeout=deadline - time.time())
            if isinstance(msg, bytes):
                continue
            ev = json.loads(msg)
            if ev["type"] == "busy":
                busy_seen = True
                print(f"    2번째 -> busy: {ev.get('message', '')[:50]}")
            if ev["type"] in ("tts_end", "error"):
                break
    print(f"    {'PASS' if busy_seen else 'FAIL'}\n")
    return busy_seen


async def main(url: str):
    wav = make_utterance_wav()
    print(f"테스트 대상: {url}\n발화 WAV: {len(wav)} bytes\n")
    r1 = await test_normal_flow(url, wav)
    r2 = await test_invalid_inputs(url)
    r3 = await test_busy(url, wav)
    print("=== 결과 ===")
    print(f"  정상 흐름:      {'PASS' if r1 else 'FAIL'}")
    print(f"  잘못된 입력:    {'PASS' if r2 else 'FAIL'}")
    print(f"  busy 거부:      {'PASS' if r3 else 'FAIL'}")
    return 0 if (r1 and r2 and r3) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--server-url", default=DEFAULT_URL)
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.server_url)))
