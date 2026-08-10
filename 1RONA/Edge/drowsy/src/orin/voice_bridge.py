from __future__ import annotations

"""Orin 마이크/스피커와 노트북 음성 서버를 잇는 단일 양방향 WebSocket."""

import asyncio
import logging
import threading
import time
from collections import deque
from typing import Any

import numpy as np

from .audio import AudioOutput

logger = logging.getLogger(__name__)

try:
    import sounddevice as sd
    if getattr(sd, "__ilona_unavailable_stub__", False):
        sd = None
except (ImportError, OSError):
    sd = None

try:
    import websockets
except ImportError:
    websockets = None


class VoiceBridge:
    """하나의 WebSocket에서 마이크 송신과 TTS 수신을 동시에 처리한다."""

    def __init__(self, config: dict[str, Any], audio_output: AudioOutput):
        self.url = str(config.get("server_url", "")).strip()
        raw_input_device = config.get("input_device")
        if isinstance(raw_input_device, str):
            raw_input_device = raw_input_device.strip()
            if not raw_input_device:
                raw_input_device = None
            elif raw_input_device.isdigit():
                raw_input_device = int(raw_input_device)
        self.input_device = raw_input_device
        self.input_sample_rate = int(config.get("input_sample_rate", 16000))
        self.frame_samples = int(config.get("frame_samples", 512))
        self.audio_output = audio_output
        self._enabled = threading.Event()
        self._connected = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._performance_lock = threading.Lock()
        self._mic_send_latency_ms: deque[float] = deque(maxlen=900)
        self._dropped_frames = 0

    @property
    def available(self) -> bool:
        return bool(self.url and sd is not None and websockets is not None)

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    @property
    def enabled(self) -> bool:
        return self._enabled.is_set()

    def start(self) -> None:
        if not self.available:
            logger.warning("음성 브리지를 시작하지 않습니다. URL/sounddevice/websockets를 확인하세요.")
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._thread_main, name="orin-voice-bridge", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._enabled.clear()
        if self._thread:
            self._thread.join(timeout=3)

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self._enabled.set()
        else:
            self._enabled.clear()

    def status(self) -> dict[str, Any]:
        with self._performance_lock:
            values = list(self._mic_send_latency_ms)
            dropped_frames = self._dropped_frames
        performance = None
        if values:
            array = np.asarray(values, dtype=np.float64)
            performance = {
                "count": int(array.size),
                "mean_ms": round(float(array.mean()), 3),
                "p50_ms": round(float(np.percentile(array, 50)), 3),
                "p95_ms": round(float(np.percentile(array, 95)), 3),
                "p99_ms": round(float(np.percentile(array, 99)), 3),
                "max_ms": round(float(array.max()), 3),
                "dropped_frames": dropped_frames,
            }
        return {
            "available": self.available,
            "connected": self.connected,
            "microphone_enabled": self.enabled,
            "server_url": self.url,
            "input_device": self.input_device,
            "input_sample_rate": self.input_sample_rate,
            "frame_duration_ms": round(self.frame_samples / self.input_sample_rate * 1000, 3),
            "mic_callback_to_send": performance,
        }

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._run_forever())
        except Exception:
            logger.exception("음성 브리지 스레드가 종료되었습니다.")

    async def _run_forever(self) -> None:
        backoff = 0.5
        while not self._stop.is_set():
            try:
                async with websockets.connect(
                    self.url,
                    max_size=None,
                    ping_interval=20,
                    ping_timeout=20,
                ) as websocket:
                    self._connected.set()
                    backoff = 0.5
                    logger.info("노트북 음성 서버 연결: %s", self.url)
                    await self._run_connection(websocket)
            except Exception as exc:
                if not self._stop.is_set():
                    logger.warning("음성 서버 연결 실패/종료: %s (%.1f초 후 재시도)", exc, backoff)
            finally:
                self._connected.clear()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 16.0)

    async def _run_connection(self, websocket) -> None:
        loop = asyncio.get_running_loop()
        capture_queue: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue(maxsize=64)

        def on_audio(indata, _frames, _time_info, status) -> None:
            if status:
                logger.debug("마이크 상태: %s", status)
            if not self._enabled.is_set():
                return
            captured_ns = time.monotonic_ns()
            data = bytes(indata)

            def enqueue() -> None:
                if capture_queue.full():
                    try:
                        capture_queue.get_nowait()
                        with self._performance_lock:
                            self._dropped_frames += 1
                    except asyncio.QueueEmpty:
                        pass
                capture_queue.put_nowait((captured_ns, data))

            loop.call_soon_threadsafe(enqueue)

        stream = sd.RawInputStream(
            samplerate=self.input_sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.frame_samples,
            device=self.input_device,
            callback=on_audio,
        )
        stream.start()

        async def sender() -> None:
            while not self._stop.is_set():
                captured_ns, frame = await capture_queue.get()
                await websocket.send(frame)
                latency_ms = (time.monotonic_ns() - captured_ns) / 1_000_000.0
                with self._performance_lock:
                    self._mic_send_latency_ms.append(latency_ms)

        async def receiver() -> None:
            async for message in websocket:
                if isinstance(message, bytes):
                    self.audio_output.play_remote_chunk(message)

        try:
            sender_task = asyncio.create_task(sender())
            receiver_task = asyncio.create_task(receiver())
            done, pending = await asyncio.wait(
                {sender_task, receiver_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            for task in done:
                task.result()
        finally:
            stream.stop()
            stream.close()
