"""
[검증] 엣지 디바이스처럼 "발화 단위 WAV 파일 통째로 전송" 방식이 실제로 동작하는지 확인.

실제 발화 구간을 뽑아 진짜 WAV 파일(헤더 포함, 16kHz mono 16bit)로 저장한 뒤,
그 파일의 바이트를 한 번의 WebSocket 메시지로 그대로 보내서 서버가 정상적으로
디코딩하고 파이프라인을 돌리는지 확인한다.
"""

import asyncio
import io
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import requests
import soundfile as sf
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import PROJECT_ROOT, VAD_SAMPLE_RATE, WS_HOST, WS_PORT  # noqa: E402
from server.audio_utils import resample_audio  # noqa: E402

BASE_URL = f"http://{WS_HOST}:{WS_PORT}"
WS_URL = f"ws://{WS_HOST}:{WS_PORT}/ws/voice"
TEST_WAV = PROJECT_ROOT.parent / "stt음성파일.wav"


def make_edge_style_wav_bytes() -> bytes:
    """실제 발화 파일에서 발화 구간 하나를 뽑아, 엣지 디바이스가 보낼 법한
    'RIFF/WAVE, PCM 16bit, mono, 16000Hz' 완전한 WAV 파일 바이트로 만든다."""
    audio, sr = sf.read(str(TEST_WAV), dtype="float32")
    audio_16k = resample_audio(audio, sr, VAD_SAMPLE_RATE)
    clip = audio_16k[int(3.3 * VAD_SAMPLE_RATE) : int(7.5 * VAD_SAMPLE_RATE)]

    buf = io.BytesIO()
    sf.write(buf, clip, VAD_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    wav_bytes = buf.getvalue()
    print(f"엣지 스타일 WAV 생성: {len(wav_bytes)} bytes (헤더 포함), 오디오 {len(clip)/VAD_SAMPLE_RATE:.2f}s")
    return wav_bytes


async def run_ws_test(wav_bytes: bytes):
    received = []
    async with websockets.connect(WS_URL, max_size=None) as ws:
        print(f"연결: {WS_URL}")
        start = time.perf_counter()
        await ws.send(wav_bytes)  # 헤더 포함 WAV 파일 통째로 한 번에 전송
        print("WAV 파일 통째로 전송 완료, 응답 대기 중 (최대 60초)...")

        try:
            while True:
                message = await asyncio.wait_for(ws.recv(), timeout=15)
                if isinstance(message, bytes):
                    if not received:
                        print(f"  첫 응답 청크 도착: {time.perf_counter() - start:.2f}s ({len(message)} bytes)")
                    received.append(message)
        except asyncio.TimeoutError:
            print("  (더 이상 수신 없음 — 정상 종료로 간주)")
    return received


def wait_server_ready(timeout=240):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(f"{BASE_URL}/health", timeout=3)
            if r.status_code == 200 and all(r.json()["models_loaded"].values()):
                print(f"서버 준비 완료: {r.json()}")
                return
        except requests.exceptions.RequestException:
            pass
        time.sleep(2)
    raise TimeoutError("서버가 시간 내에 준비되지 않음")


def main():
    wav_bytes = make_edge_style_wav_bytes()

    print("\n=== 서버 기동 ===")
    server_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.main:app", "--host", WS_HOST, "--port", str(WS_PORT)],
        cwd=str(PROJECT_ROOT),
    )
    try:
        wait_server_ready()
        print("\n=== 발화 단위 WAV 파일 전송 테스트 ===")
        received = asyncio.run(run_ws_test(wav_bytes))
        print(f"\n총 {len(received)}개 청크 수신")
        if received:
            audio = np.frombuffer(b"".join(received), dtype=np.int16)
            out_path = PROJECT_ROOT / "logs" / "utterance_wav_test_response.wav"
            sf.write(str(out_path), audio, 32000)
            print(f"응답 저장: {out_path} ({len(audio)/32000:.2f}s)")
            print("PASS: 발화 단위 WAV 파일 입력이 정상 처리됨")
        else:
            print("FAIL: 응답을 받지 못함")
    finally:
        print("\n=== 서버 종료 ===")
        server_proc.terminate()
        try:
            server_proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server_proc.kill()


if __name__ == "__main__":
    main()
