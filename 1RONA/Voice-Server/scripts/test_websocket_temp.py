"""
[STEP 8 임시 검증 스크립트] /ws/voice WebSocket 엔드포인트 동작 확인용.

서버(main.py)를 별도 프로세스로 띄우고, 실제 한국어 발화(더미 오디오)를
WebSocket으로 16kHz mono int16 PCM 청크 단위로 전송한 뒤, 서버가 STT->LLM->TTS
파이프라인을 거쳐 합성 오디오 청크를 돌려주는지 확인한다.

검증 후 삭제 가능한 일회성 스크립트 — 정식 테스트 스위트가 아님.
"""

import asyncio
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
CHUNK_MS = 200  # 200ms씩 나눠 전송 (실시간 스트리밍 흉내)


def _prepare_dummy_audio() -> bytes:
    """실제 발화 구간 + 무음 패딩을 16kHz mono int16 PCM 바이트로 준비한다.

    주의: 원본 파일(stt음성파일.wav)은 앞부분 약 3.5초가 무음(리드인)이라, 그 뒤
    "안녕하세요 오늘도 안전하게 운전해요" 구간(3.3~7.5초)을 잘라 써야 한다
    (실측으로 확인 — 처음에 0~3.5초를 썼다가 VAD가 발화 시작을 전혀 못 잡는 문제가 있었음)."""
    audio, sr = sf.read(str(TEST_WAV), dtype="float32")
    audio_16k = resample_audio(audio, sr, VAD_SAMPLE_RATE)
    start, end = int(3.3 * VAD_SAMPLE_RATE), int(7.5 * VAD_SAMPLE_RATE)
    clip = audio_16k[start:end]
    silence_pad = np.zeros(int(1.0 * VAD_SAMPLE_RATE), dtype=np.float32)  # VAD 무음 판정용 패딩
    clip = np.concatenate([clip, silence_pad])
    pcm16 = (np.clip(clip, -1.0, 1.0) * 32767.0).astype(np.int16)
    return pcm16.tobytes()


async def _receiver(ws, received: list, stop_event: asyncio.Event):
    try:
        async for message in ws:
            if isinstance(message, bytes):
                received.append(message)
                print(f"  <- 오디오 청크 수신: {len(message)} bytes (누적 {len(received)}개)")
    except websockets.exceptions.ConnectionClosed:
        pass
    finally:
        stop_event.set()


async def run_ws_test():
    audio_bytes = _prepare_dummy_audio()
    chunk_size = int(VAD_SAMPLE_RATE * (CHUNK_MS / 1000)) * 2  # int16 = 2 bytes/sample

    print(f"연결: {WS_URL}")
    async with websockets.connect(WS_URL, max_size=None) as ws:
        received: list = []
        stop_event = asyncio.Event()
        recv_task = asyncio.create_task(_receiver(ws, received, stop_event))

        print(f"더미 오디오 전송 시작 ({len(audio_bytes)} bytes, {chunk_size} bytes/청크)")
        for i in range(0, len(audio_bytes), chunk_size):
            await ws.send(audio_bytes[i : i + chunk_size])
            await asyncio.sleep(CHUNK_MS / 1000)
        print("전송 완료, 응답 대기 중 (최대 120초, 발화 구간이 2개라 파이프라인이 순차로 2번 돎)...")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=120)
        except asyncio.TimeoutError:
            print("  (60초 동안 추가 수신 없음 — 응답이 왔으면 정상, 타임아웃 자체는 대기 종료일 뿐)")
        recv_task.cancel()

        return received


def _wait_server_ready(timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(f"{BASE_URL}/health", timeout=3)
            if r.status_code == 200:
                status = r.json()
                if all(status["models_loaded"].values()):
                    print(f"서버 준비 완료: {status}")
                    return
                print(f"  모델 로드 중... {status}")
        except requests.exceptions.RequestException:
            pass
        time.sleep(2)
    raise TimeoutError("서버가 시간 내에 준비되지 않음")


def main():
    print("=== 서버 기동 ===")
    server_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.main:app", "--host", WS_HOST, "--port", str(WS_PORT)],
        cwd=str(PROJECT_ROOT),
    )
    try:
        _wait_server_ready()

        print("\n=== WebSocket 테스트 ===")
        received = asyncio.run(run_ws_test())

        print(f"\n총 {len(received)}개 오디오 청크 수신")
        if received:
            audio_bytes = b"".join(received)
            audio = np.frombuffer(audio_bytes, dtype=np.int16)
            out_path = PROJECT_ROOT / "logs" / "ws_test_response.wav"
            sf.write(str(out_path), audio, 32000)  # TTS 출력은 32kHz
            print(f"응답 오디오 저장: {out_path} ({len(audio) / 32000:.2f}s)")
            print("PASS")
        else:
            print("FAIL: 응답 오디오를 받지 못함")
    finally:
        print("\n=== 서버 종료 ===")
        server_proc.terminate()
        try:
            server_proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server_proc.kill()


if __name__ == "__main__":
    main()
